"""모델 학습 (Phase 2 / 2.5).

1) Huff λ, α 보정: 셀 수요 풀(시군 매출 → 세대·구매력 가중 안분)을 점포로 배분한 결과가
   행정동 관측 매출(마트·슈퍼)에 맞도록 보정한다.
2) 점포 추정매출(pseudo label): Huff 배분값을 행정동 × 업종(R01 대형마트 / R02 그 외) 관측 합계에 맞춰 재조정.
   공공데이터에는 점포 매출이 없으므로, 이 값이 '점포 단위 타깃'의 대용치다. (실전: StoreSalesAdapter로 교체)
3) LightGBM 분위수 회귀(P10/P50/P90) + 공간 블록 CV(시군 Group K-Fold) + 분위 구간 보정(CQR, 목표 80%).
4) 유사점포법용 피처 행렬 저장.

실행: uv run slp-train
"""
from __future__ import annotations

import json
from datetime import datetime

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

from slp.config import MODEL_DIR, ROOT, get_settings
from slp.features.site import AreaSpec, SpatialContext, area_features
from slp.models.huff import (
    DEFAULT_REACH_KM,
    HuffParams,
    calibrate,
    distance_matrix,
    probabilities,
    store_sales,
    utility,
)

TRAIN_CATS = ["대형마트", "SSM", "식자재마트", "슈퍼"]
QUANTILES = {"p10": 0.1, "p50": 0.5, "p90": 0.9}
LGB_PARAMS = dict(n_estimators=500, learning_rate=0.03, num_leaves=15, min_child_samples=15, subsample=0.8,
                  subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, verbose=-1)
TARGET_COVERAGE = 0.8


def huff_labels(ctx: SpatialContext, label_months: list[str]) -> tuple[pd.DataFrame, HuffParams, dict]:
    st = get_settings()
    act = ctx.active_mask(ctx.ref_month)
    hs = ctx.stores[act & ctx.stores["category"].isin(TRAIN_CATS).to_numpy()].reset_index(drop=True)
    dist = distance_matrix(ctx.cell_xy, hs, DEFAULT_REACH_KM, ctx.ref_lat)
    area = hs["floor_area_m2"].to_numpy()
    demand = ctx.cells["demand_m"].to_numpy()
    obs = ctx.dong_sales[label_months].mean(axis=1)
    init = HuffParams(st.section("huff")["init_lambda"], st.section("huff")["init_alpha"])
    params, info = calibrate(dist, area, demand, hs["adm_cd"].to_numpy(), obs, init)
    raw = store_sales(probabilities(utility(dist, area, None, params)), demand)
    hs["huff_sales"] = raw
    hs["ind"] = np.where(hs["category"] == "대형마트", "R01", "R02")
    obs_ind = pd.concat({k: v[label_months].mean(axis=1) for k, v in ctx.dong_sales_ind.items()}, names=["ind"])
    grp = hs.groupby(["ind", "adm_cd"])["huff_sales"].transform("sum")
    target = [obs_ind.get((i, a), np.nan) for i, a in zip(hs["ind"], hs["adm_cd"])]
    hs["label"] = hs["huff_sales"] / grp.replace(0, np.nan) * np.array(target, float)
    info.update({"lambda": params.lam, "alpha": params.alpha})
    return hs, params, info


def build_training(ctx: SpatialContext, hs: pd.DataFrame, as_of: str, radii=(1.0, 2.0, 3.0)) -> pd.DataFrame:
    rows = []
    open_cut = pd.Period(as_of, "M").to_timestamp(how="end")
    cand = hs[(hs["open_dt"] <= open_cut) & hs["label"].notna() & (hs["label"] > 0)]
    for _, s in cand.iterrows():
        spec = AreaSpec(s["lat"], s["lon"], radii)
        f = area_features(ctx, spec, s["category"], s["floor_area_m2"], as_of=as_of, exclude_store=s["store_id"])
        f.update({"store_id": s["store_id"], "category": s["category"], "brand": s["brand"], "lat": s["lat"],
                  "lon": s["lon"], "floor_area_m2": s["floor_area_m2"], "adm_cd": s["adm_cd"],
                  "sigungu_cd": s["adm_cd"][:5], "label": s["label"], "huff_sales": s["huff_sales"]})
        rows.append(f)
    return pd.DataFrame(rows)


def _fit(X, y, alpha):
    m = lgb.LGBMRegressor(objective="quantile", alpha=alpha, **LGB_PARAMS)
    m.fit(X, y)
    return m


def target_offset(df: pd.DataFrame, alpha: float) -> np.ndarray:
    """log 매출에서 빼는 오프셋 = α·log(면적). 포맷 간 규모 차이를 없애 분위수 학습을 안정시킨다."""
    return alpha * df["log_area"].to_numpy()


def spatial_cv(df: pd.DataFrame, feats: list[str], alpha: float, n_splits: int = 5) -> pd.DataFrame:
    off = target_offset(df, alpha)
    X, y = df[feats], np.log(df["label"]) - off
    oof = pd.DataFrame(index=df.index, columns=list(QUANTILES), dtype=float)
    for tr, te in GroupKFold(n_splits=n_splits).split(X, y, groups=df["sigungu_cd"]):
        for k, a in QUANTILES.items():
            oof.iloc[te, oof.columns.get_loc(k)] = _fit(X.iloc[tr], y.iloc[tr], a).predict(X.iloc[te]) + off[te]
    oof[:] = np.sort(oof.to_numpy(), axis=1)  # 분위 교차 방지
    return oof


def metrics(y_true: np.ndarray, p50: np.ndarray, lo=None, hi=None) -> dict:
    out = {"WAPE": float(np.sum(np.abs(y_true - p50)) / np.sum(y_true)),
           "MAPE": float(np.mean(np.abs(y_true - p50) / y_true)), "n": len(y_true)}
    if lo is not None:
        out["coverage_p10_p90"] = float(np.mean((y_true >= lo) & (y_true <= hi)))
    return out


def main() -> None:
    st = get_settings()
    t0 = datetime.now()
    ctx = SpatialContext.load()
    label_months = ctx.months[-12:]
    as_of = (pd.Period(label_months[0], "M") - 1).strftime("%Y-%m")
    print(f"[train] label {label_months[0]}~{label_months[-1]} (월평균), feature as_of {as_of}")

    hs, params, huff_info = huff_labels(ctx, label_months)
    print(f"[huff] λ={params.lam:.3f} α={params.alpha:.3f} loss {huff_info['init_loss']:.4f}→{huff_info['loss']:.4f}")
    df = build_training(ctx, hs, as_of)
    feats = [c for c in df.columns if c not in {"store_id", "category", "brand", "lat", "lon", "floor_area_m2",
                                                "adm_cd", "sigungu_cd", "label", "huff_sales"}]
    print(f"[train] {len(df)} stores × {len(feats)} features")

    oof = spatial_cv(df, feats, params.alpha)
    y = df["label"].to_numpy()
    raw_cov = metrics(y, np.exp(oof["p50"]), np.exp(oof["p10"]), np.exp(oof["p90"]))
    # CQR: 분위 구간을 OOF 잔차로 넓혀 목표 커버리지에 맞춘다 (log 공간)
    ly = np.log(y)
    scores = np.maximum(oof["p10"] - ly, ly - oof["p90"])
    qhat = float(np.quantile(scores, TARGET_COVERAGE))
    lo, hi = np.exp(oof["p10"] - qhat), np.exp(oof["p90"] + qhat)
    cv = metrics(y, np.exp(oof["p50"]), lo, hi)
    by_cat = {c: metrics(y[m], np.exp(oof["p50"].to_numpy()[m]), lo[m], hi[m])
              for c in TRAIN_CATS if (m := (df["category"] == c).to_numpy()).sum() > 0}
    print(f"[cv] WAPE {cv['WAPE']:.3f} MAPE {cv['MAPE']:.3f} coverage raw {raw_cov['coverage_p10_p90']:.2f}"
          f" → CQR {cv['coverage_p10_p90']:.2f}")

    truth_eval = None
    truth_path = st.raw_dir / "_truth" / "store_sales_true.parquet"
    if st.data_mode == "synthetic" and truth_path.exists():
        tr = pd.read_parquet(truth_path).set_index("store_id")[label_months].mean(axis=1)
        tt = tr.reindex(df["store_id"]).to_numpy()
        k_label = np.sum(y) / np.sum(tt)
        k_pred = np.sum(np.exp(oof["p50"])) / np.sum(tt)
        truth_eval = {
            "note": "합성 정답(점포 실매출) 대비. 카드 비중 차이는 합계 비율로 보정. 검증용으로만 사용.",
            "pseudo_label_vs_truth": metrics(tt * k_label, y),
            "cv_p50_vs_truth": metrics(tt * k_pred, np.exp(oof["p50"].to_numpy())),
            "true_lambda_alpha": json.loads(pd.read_parquet(st.raw_dir / "_truth" / "huff_params.parquet")
                                            .iloc[0].to_json()),
        }
        print(f"[truth] pseudo label WAPE {truth_eval['pseudo_label_vs_truth']['WAPE']:.3f}, "
              f"CV P50 WAPE {truth_eval['cv_p50_vs_truth']['WAPE']:.3f}")

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    X, ly_all = df[feats], np.log(df["label"]) - target_offset(df, params.alpha)
    for k, a in QUANTILES.items():
        _fit(X, ly_all, a).booster_.save_model(str(MODEL_DIR / f"lgb_{k}.txt"))
    df.to_parquet(MODEL_DIR / "train_table.parquet", index=False)
    hs[["store_id", "huff_sales", "label"]].to_parquet(MODEL_DIR / "store_estimates.parquet", index=False)
    meta = {
        "trained_at": datetime.now().isoformat(), "region": st.region, "data_mode": st.data_mode,
        "label_period": [label_months[0], label_months[-1]], "feature_as_of": as_of,
        "label": "끌림 모델로 나눈 값을 행정동 실제 카드매출에 맞춰 다시 나눈 점포 추정매출 (월평균)",
        "training_scope": f"{st.region_info['name']} {', '.join(TRAIN_CATS)} {len(df)}개 점포",
        "features": feats, "qhat": qhat, "target_offset": "huff_alpha * log_area", "huff": {"lambda": params.lam, "alpha": params.alpha, **huff_info},
        "cv": {"method": "GroupKFold(5) by 시군", "all": cv, "raw_quantile_coverage": raw_cov["coverage_p10_p90"],
               "by_category": by_cat},
        "truth_eval": truth_eval, "elapsed_sec": round((datetime.now() - t0).total_seconds(), 1),
    }
    (MODEL_DIR / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2, default=float),
                                         encoding="utf-8")
    write_report(meta)
    print(f"[train] saved → {MODEL_DIR} ({meta['elapsed_sec']}s)")


def write_report(meta: dict) -> None:
    """docs/model_report.md 생성. 화면과 같은 쉬운 한글 용어를 쓰고, 통계 용어는 괄호로 한 번만 붙인다."""
    cv = meta["cv"]
    pct = lambda v: f"{v * 100:.1f}%"
    lines = [
        "# 모델 리포트 (자동 생성: uv run slp-train)", "",
        f"- 학습 시각: {meta['trained_at']}", f"- 데이터: {meta['data_mode']} / {meta['region']}",
        f"- 학습 정답: {meta['label']}", f"- 정답 기간: {meta['label_period'][0]} ~ {meta['label_period'][1]}",
        f"- 입력 요인 기준월 (미래 정보가 섞이지 않게 정답 기간 직전 달): {meta['feature_as_of']}",
        f"- 학습 범위: {meta['training_scope']}",
        "- 일매출·하루 손님 수: 월 값 ÷ 영업일 28일 (30일 − 정기휴무 2일)", "",
        "## 거리·면적 끌림 모델 보정 (Huff)", "",
        f"- 거리 민감도 (λ) = {meta['huff']['lambda']:.3f}, 면적 민감도 (α) = {meta['huff']['alpha']:.3f}",
        f"- 행정동 매출과의 차이 (log 매출 평균제곱오차): {meta['huff']['init_loss']:.4f} → {meta['huff']['loss']:.4f}"
        f" (행정동 {meta['huff']['n_dongs']}개)", "",
        "## AI 예측 모델 검증 (시군 단위 공간 교차검증, 무작위 분할은 쓰지 않음)", "",
        "| 구분 | 점포 수 | 평균 오차율 (WAPE) | 점포별 평균 오차율 (MAPE) | 보수적~낙관적 안에 든 비율 |",
        "|---|---|---|---|---|",
        f"| 전체 | {cv['all']['n']:,} | {pct(cv['all']['WAPE'])} | {pct(cv['all']['MAPE'])} | "
        f"{pct(cv['all']['coverage_p10_p90'])} (보정 전 {pct(cv['raw_quantile_coverage'])}) |",
    ]
    for c, m in cv["by_category"].items():
        lines.append(f"| {c} | {m['n']:,} | {pct(m['WAPE'])} | {pct(m['MAPE'])} | {pct(m['coverage_p10_p90'])} |")
    lines += ["", "- 보수적(하위 10%)~낙관적(상위 10%) 구간은 검증용 예측의 오차를 기준으로, 실제값이 10번 중 8번 "
              "들어가도록 넓혔다 (CQR).",
              "- 평균 오차율 = 전체 오차 합 ÷ 전체 실제 매출 합. 점포별 평균 오차율 = 점포마다 오차율을 구해 평균한 값."]
    if meta.get("truth_eval"):
        te = meta["truth_eval"]
        lines += ["", "## 합성 정답과 비교 (합성 데이터일 때만)", "",
                  f"- {te['note']}",
                  f"- 데이터를 만들 때 쓴 참값: 거리 민감도 {te['true_lambda_alpha']['lam']}, "
                  f"면적 민감도 {te['true_lambda_alpha']['alpha']}",
                  f"- 점포 추정매출 vs 정답 매출: 평균 오차율 {pct(te['pseudo_label_vs_truth']['WAPE'])}",
                  f"- 교차검증 중간값 예측 vs 정답 매출: 평균 오차율 {pct(te['cv_p50_vs_truth']['WAPE'])}"]
    (ROOT / "docs" / "model_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
