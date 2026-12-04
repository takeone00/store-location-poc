"""Huff 모델 (PRD F2, F3).

P(i→j) = A_j / d_ij^λ  /  Σ_k A_k / d_ik^λ,   A_j = area_j^α × quality_j
- 포맷별 최대 도달거리(reach)를 둬서 희소 행렬로 계산한다.
- 선택확률 행 합 = 1 (도달 가능한 점포가 하나라도 있는 셀 기준). pytest로 보장한다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import minimize
from scipy.spatial import cKDTree

from slp.geo.proj import to_xy_km

DEFAULT_REACH_KM = {"대형마트": 8.0, "SSM": 5.0, "식자재마트": 5.0, "슈퍼": 2.0}
MIN_DIST_KM = 0.3


@dataclass
class HuffParams:
    lam: float = 1.5
    alpha: float = 1.0


def distance_matrix(cell_xy: np.ndarray, stores: pd.DataFrame, reach_km: dict | None = None,
                    ref_lat: float = 37.4) -> sparse.csr_matrix:
    """셀 × 점포 희소 거리행렬(km). 도달거리 밖은 0(=비어 있음). 거리 0은 MIN_DIST로 바꾼다."""
    reach_km = reach_km or DEFAULT_REACH_KM
    st_xy = to_xy_km(stores["lat"].to_numpy(), stores["lon"].to_numpy(), ref_lat)
    tree_c = cKDTree(cell_xy)
    rows, cols, vals = [], [], []
    cats = stores["category"].to_numpy()
    for cat, r in reach_km.items():
        idx = np.where(cats == cat)[0]
        if len(idx) == 0:
            continue
        tree_s = cKDTree(st_xy[idx])
        m = tree_c.sparse_distance_matrix(tree_s, r, output_type="coo_matrix")
        rows.append(m.row)
        cols.append(idx[m.col])
        vals.append(np.maximum(m.data, MIN_DIST_KM))
    if not rows:
        return sparse.csr_matrix((len(cell_xy), len(stores)))
    r = np.concatenate(rows)
    c = np.concatenate(cols)
    v = np.concatenate(vals)
    mat = sparse.coo_matrix((v, (r, c)), shape=(len(cell_xy), len(stores))).tocsr()
    mat.sum_duplicates()
    return mat


def utility(dist: sparse.csr_matrix, area: np.ndarray, quality: np.ndarray | None,
            params: HuffParams, active: np.ndarray | None = None) -> sparse.csr_matrix:
    u = dist.copy()
    u.data = u.data ** (-params.lam)
    attr = np.power(np.maximum(area, 1.0), params.alpha)
    if quality is not None:
        attr = attr * quality
    if active is not None:
        attr = attr * active.astype(float)
    return (u @ sparse.diags(attr)).tocsr()


def probabilities(util: sparse.csr_matrix) -> sparse.csr_matrix:
    rs = np.asarray(util.sum(axis=1)).ravel()
    inv = np.divide(1.0, rs, out=np.zeros_like(rs), where=rs > 0)
    return (sparse.diags(inv) @ util).tocsr()


def store_sales(prob: sparse.csr_matrix, demand: np.ndarray) -> np.ndarray:
    """demand: 셀 수요 (N,) 또는 (N, T) → 점포 매출 (S,) 또는 (S, T)."""
    return prob.T @ demand


def calibrate(dist: sparse.csr_matrix, area: np.ndarray, demand: np.ndarray, store_dong: np.ndarray,
              dong_obs: pd.Series, init: HuffParams | None = None) -> tuple[HuffParams, dict]:
    """행정동 매출 합계(관측)에 맞춰 λ, α를 보정한다 (PRD F2).

    store_dong: 점포별 행정동 코드, dong_obs: 행정동별 관측 매출(마트·슈퍼 합).
    손실: log(예측 행정동 매출+1) vs log(관측+1)의 제곱오차 합.
    """
    init = init or HuffParams()
    dongs = dong_obs.index.to_numpy()
    dong_pos = {d: i for i, d in enumerate(dongs)}
    s_idx = np.array([dong_pos.get(d, -1) for d in store_dong])
    keep = s_idx >= 0
    agg = sparse.coo_matrix((np.ones(keep.sum()), (s_idx[keep], np.where(keep)[0])),
                            shape=(len(dongs), len(store_dong))).tocsr()
    raw_obs = dong_obs.to_numpy(dtype=float)
    # 경계 근처 점포의 지오코딩 오차로 0↔양수 불일치가 생기면 log 손실이 폭주하므로
    # 관측 매출이 있는 행정동만 쓰고, 중앙값 5% 오프셋으로 작은 값의 영향을 줄인다.
    use = raw_obs > 0
    off = 0.05 * float(np.median(raw_obs[use])) if use.any() else 1.0
    obs = np.log(raw_obs[use] + off)

    def loss(theta):
        p = HuffParams(lam=theta[0], alpha=theta[1])
        prob = probabilities(utility(dist, area, None, p))
        pred = (agg @ store_sales(prob, demand))[use]
        return float(np.mean((np.log(pred + off) - obs) ** 2))

    res = minimize(loss, x0=[init.lam, init.alpha], method="L-BFGS-B",
                   bounds=[(0.5, 3.5), (0.3, 1.8)])
    best = HuffParams(lam=float(res.x[0]), alpha=float(res.x[1]))
    info = {"loss": float(res.fun), "success": bool(res.success), "n_dongs": len(dongs),
            "init_loss": loss([init.lam, init.alpha])}
    return best, info


def cannibalization(dist_before: sparse.csr_matrix, area_before: np.ndarray, demand: np.ndarray,
                    params: HuffParams, cand_dist: np.ndarray, cand_area: float,
                    own_mask: np.ndarray) -> dict:
    """신규점 투입 전/후 Huff 재계산 (PRD F3).

    cand_dist: 셀별 후보지까지 거리(km, 도달 밖은 0). own_mask: 기존 점포 중 자사점 여부.
    """
    before = store_sales(probabilities(utility(dist_before, area_before, None, params)), demand)
    cd = sparse.csr_matrix(cand_dist.reshape(-1, 1))
    dist_after = sparse.hstack([dist_before, cd]).tocsr()
    area_after = np.append(area_before, cand_area)
    after_all = store_sales(probabilities(utility(dist_after, area_after, None, params)), demand)
    after = after_all[:-1]
    new_sales = float(after_all[-1])
    loss = before - after
    own_loss = float(loss[own_mask].sum())
    return {
        "before": before, "after": after, "new_sales": new_sales,
        "own_cannibal": own_loss, "net_gain": new_sales - own_loss,
        "cannibal_rate": own_loss / new_sales if new_sales > 0 else 0.0,
    }
