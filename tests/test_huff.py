import numpy as np
import pandas as pd

from slp.models.huff import (
    HuffParams,
    calibrate,
    cannibalization,
    distance_matrix,
    probabilities,
    store_sales,
    utility,
)


def _world(seed=0, n_cells=400, n_stores=25):
    rng = np.random.default_rng(seed)
    cells = rng.uniform(0, 10, (n_cells, 2))
    stores = pd.DataFrame({"x": rng.uniform(0, 10, n_stores), "y": rng.uniform(0, 10, n_stores),
                           "category": "SSM", "floor_area_m2": rng.uniform(500, 3000, n_stores)})
    # to_xy_km을 거치므로 위경도로 변환해서 넘긴다 (ref_lat=0 → 1도=111km 근사 무시하고 거리 일관성만 사용)
    stores["lat"] = stores["y"] / 110.574
    stores["lon"] = stores["x"] / 111.320
    cell_xy = np.column_stack([cells[:, 0], cells[:, 1]])
    dist = distance_matrix(cell_xy, stores, {"SSM": 6.0}, ref_lat=0.0)
    demand = rng.uniform(50, 150, n_cells)
    return stores, dist, demand


def test_probabilities_rows_sum_to_one():
    stores, dist, demand = _world()
    p = probabilities(utility(dist, stores["floor_area_m2"].to_numpy(), None, HuffParams(1.7, 0.9)))
    rs = np.asarray(p.sum(axis=1)).ravel()
    reach = np.asarray((dist > 0).sum(axis=1)).ravel() > 0
    assert np.allclose(rs[reach], 1.0)
    assert np.allclose(rs[~reach], 0.0)
    # 도달 가능한 셀의 수요는 점포 매출로 전부 배분된다
    assert np.isclose(store_sales(p, demand).sum(), demand[reach].sum())


def test_calibration_recovers_parameters():
    stores, dist, demand = _world(1, 900, 40)
    true = HuffParams(1.8, 0.85)
    sales = store_sales(probabilities(utility(dist, stores["floor_area_m2"].to_numpy(), None, true)), demand)
    dong = np.array([f"D{i % 12}" for i in range(len(stores))])
    obs = pd.Series(sales).groupby(dong).sum()
    est, info = calibrate(dist, stores["floor_area_m2"].to_numpy(), demand, dong, obs, HuffParams(1.2, 1.2))
    assert info["loss"] < info["init_loss"]
    assert abs(est.lam - 1.8) < 0.3 and abs(est.alpha - 0.85) < 0.3


def test_cannibalization_accounting():
    stores, dist, demand = _world(2)
    cand = np.where(np.asarray(dist[:, 0].todense()).ravel() > 0, np.asarray(dist[:, 0].todense()).ravel(), 0.0)
    own = np.zeros(len(stores), bool)
    own[[0, 1, 2]] = True
    r = cannibalization(dist, stores["floor_area_m2"].to_numpy(), demand, HuffParams(), cand, 1500.0, own)
    loss = r["before"] - r["after"]
    assert (loss >= -1e-9).all()
    # 신규점 매출 = 기존 점포 감소 합 + 새로 도달한 수요
    assert r["new_sales"] >= loss.sum() - 1e-6
    assert np.isclose(r["net_gain"], r["new_sales"] - loss[own].sum())
