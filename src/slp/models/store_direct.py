"""실전 경로 (PRD F6 '모델 학습 단위 분기', 부록 B): 타깃이 store면 점포 단위 직접 학습.

PoC에서는 mock 어댑터로 이 경로가 지역 설정(nationwide 포함)과 무관하게 끝까지 도는지만 검증한다.
- 입력: TargetAdapter(unit_type=store) 출력 + FeatureAdapter long format 출력들
- 점포 좌표 → H3 → k-ring 안 피처 합/평균 → LightGBM 분위수 회귀 → 공간 CV(H3 res5 블록)
- Huff λ 보정 분기: 멤버십 실측 거리 분포가 있으면 그것으로, 없으면 지역 매출 합계로 (train.py)
"""
from __future__ import annotations

import h3
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

from slp.adapters.base import TargetAdapter


def store_feature_matrix(target: pd.DataFrame, features: list[pd.DataFrame], res: int, k: int = 3) -> pd.DataFrame:
    stores = target.groupby("unit_id").agg(sales=("sales_amt", "mean"), lat=("lat", "first"), lon=("lon", "first"))
    feat = pd.concat(features, ignore_index=True)
    wide = feat.pivot_table(index="h3_id", columns="feature_name", values="value", aggfunc="sum")
    rows = {}
    for sid, s in stores.iterrows():
        cell = h3.latlng_to_cell(float(s["lat"]), float(s["lon"]), res)
        ring = [c for c in h3.grid_disk(cell, k) if c in wide.index]
        rows[sid] = wide.loc[ring].sum() if ring else pd.Series(0.0, index=wide.columns)
    X = pd.DataFrame(rows).T.fillna(0.0)
    X["block"] = [h3.cell_to_parent(h3.latlng_to_cell(float(a), float(b), res), max(res - 4, 0))
                  for a, b in zip(stores["lat"], stores["lon"])]
    X["y"] = np.log(stores["sales"].reindex(X.index).to_numpy())
    return X


def train_store_direct(target_adapter: TargetAdapter, feature_adapters: list, res: int = 9,
                       n_splits: int = 3) -> dict:
    target = target_adapter.load()
    if not (target["unit_type"] == "store").all():
        raise ValueError("store 단위 타깃이 아님 → 수요 모델 + Huff 경로(train.py)를 써야 함")
    X = store_feature_matrix(target, [a.load() for a in feature_adapters], res)
    feats = [c for c in X.columns if c not in ("block", "y")]
    n_splits = min(n_splits, X["block"].nunique())
    oof = np.zeros(len(X))
    params = dict(objective="quantile", alpha=0.5, n_estimators=200, learning_rate=0.05, num_leaves=7,
                  min_child_samples=5, verbose=-1)
    for tr, te in GroupKFold(n_splits=n_splits).split(X, groups=X["block"]):
        m = lgb.LGBMRegressor(**params).fit(X.iloc[tr][feats], X.iloc[tr]["y"])
        oof[te] = m.predict(X.iloc[te][feats])
    y = np.exp(X["y"].to_numpy())
    p = np.exp(oof)
    return {"n_stores": len(X), "features": feats, "WAPE": float(np.abs(y - p).sum() / y.sum()),
            "cv": f"GroupKFold({n_splits}) by H3 res{max(res - 4, 0)} block"}


def lambda_from_membership(membership: pd.DataFrame) -> float:
    """멤버십 실측 고객 거리 분포 → Huff 거리감쇠 λ.

    고리(거리 d) 안 고객 비중 ∝ 2πd · d^(-λ) 이므로 log(share/d) = c − λ·log d 의 기울기를 추정한다.
    """
    m = membership[membership["customer_share"] > 0]
    x = np.log(m["dist_km"].to_numpy())
    y = np.log(m["customer_share"].to_numpy() / m["dist_km"].to_numpy())
    slope = np.polyfit(x, y, 1)[0]
    return float(-slope)
