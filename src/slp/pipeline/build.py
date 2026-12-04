"""Phase 1: 수집 결과 → 정제 → H3 조인·안분 → DuckDB 적재 (PRD 5장 테이블).

실행: uv run slp-build
재실행 가능: 매번 DuckDB 파일의 데이터 테이블을 새로 만든다 (후보지 저장 테이블은 보존).
"""
from __future__ import annotations

import json
from datetime import datetime

import duckdb
import numpy as np
import pandas as pd

from slp.adapters import registry
from slp.config import DB_PATH, PROCESSED_DIR, get_settings
from slp.features.trend import add_relative, to_long, trend_wide
from slp.geo.dasymetric import allocate, allocate_wide
from slp.geo.h3grid import cells_latlng, latlng_to_cell, polygon_to_cells

USER_TABLES_DDL = """
CREATE TABLE IF NOT EXISTS candidate_site (
  site_id VARCHAR PRIMARY KEY, name VARCHAR, lat DOUBLE, lon DOUBLE, brand VARCHAR, category VARCHAR,
  area_m2 DOUBLE, trade_area_type VARCHAR, trade_area_geom VARCHAR, radii VARCHAR, memo VARCHAR,
  created_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS pred_result (
  site_id VARCHAR, model VARCHAR, metric VARCHAR, period VARCHAR, p10 DOUBLE, p50 DOUBLE, p90 DOUBLE,
  cannibal_amt DOUBLE, run_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS pred_profile (site_id VARCHAR, dim VARCHAR, bucket VARCHAR, share DOUBLE);
CREATE TABLE IF NOT EXISTS site_summary (site_id VARCHAR, payload VARCHAR);
"""


def build_dim_admin_dong(st):
    gdf = registry.reference("boundary", st).load()
    rows = []
    for adm, geom in zip(gdf["adm_cd"], gdf["geometry"]):
        for c in polygon_to_cells(geom, st.h3_res):
            rows.append((c, adm))
    cell_map = pd.DataFrame(rows, columns=["h3_id", "adm_cd"]).drop_duplicates("h3_id")
    simp = gdf.copy()
    simp["geometry"] = simp.geometry.simplify(0.0004, preserve_topology=True)
    cen = gdf.geometry.representative_point()
    dim = pd.DataFrame({
        "adm_cd": gdf["adm_cd"], "adm_nm": gdf["adm_nm"], "sigungu_cd": gdf["sigungu_cd"],
        "sigungu_nm": gdf["sigungu_nm"], "lat": cen.y, "lon": cen.x, "geometry": simp.geometry.to_wkt(),
    })
    return dim, cell_map


def build_dim_h3(st, cell_map, dim_dong, dong_pop, apt, ref_month):
    feats = pd.concat([a.load() for a in registry.features(st)], ignore_index=True)
    latest = feats[feats["period"] == "latest"].pivot_table(index="h3_id", columns="feature_name", values="value")
    price = feats[feats["feature_name"] == "apt_price_median"]
    price_latest = price[price["period"] == price["period"].max()].set_index("h3_id")["value"]
    price_prev = price[price["period"] == str(int(price["period"].max()) - 1)].set_index("h3_id")["value"]
    h = cell_map.set_index("h3_id").join(latest, how="left")
    h["apt_price_median"] = price_latest
    h["apt_price_yoy"] = price_latest / price_prev - 1
    zoning = registry.reference("zoning", st).load().set_index("h3_id")["zoning"]
    h["zoning"] = zoning.reindex(h.index).fillna("미확인")
    ll = cells_latlng(h.index.to_list())
    h["lat"], h["lon"] = ll[:, 0], ll[:, 1]
    h = h.join(dim_dong.set_index("adm_cd")[["sigungu_cd"]], on="adm_cd")
    for c in ["pop", "households", "workers", "biz_cnt"]:
        h[c] = h[c].fillna(0.0)
    # 세대수 3년 전 추정: 셀 세대 × (행정동 3년 전 세대 / 행정동 현재 세대)
    m36 = (pd.Period(ref_month, "M") - 36).strftime("%Y-%m")
    dp = dong_pop.pivot_table(index="adm_cd", columns="yyyymm", values="households")
    ratio = (dp[m36] / dp[ref_month]).replace([np.inf, -np.inf], np.nan).fillna(1.0)
    h["households_3y_ago"] = h["households"] * h["adm_cd"].map(ratio).fillna(1.0)
    # 최근 3년 신규 입주 세대 (단지 사용승인일 기준)
    ref_ts = pd.Period(ref_month, "M").to_timestamp(how="end")
    apt = apt.copy()
    apt["h3_id"] = [latlng_to_cell(a, b, st.h3_res) for a, b in zip(apt["lat"], apt["lon"])]
    recent = apt[(apt["approval_dt"] > ref_ts - pd.DateOffset(years=3)) & (apt["approval_dt"] <= ref_ts)]
    h["new_households_3y"] = recent.groupby("h3_id")["households"].sum().reindex(h.index).fillna(0.0)
    h = h.reset_index()
    return h, apt


def main() -> None:
    st = get_settings()
    t0 = datetime.now()
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[build] region={st.region} data_mode={st.data_mode} res={st.h3_res}")

    dim_dong, cell_map = build_dim_admin_dong(st)
    sales = registry.target("demand", st).load()
    fact_dong_sales = sales.rename(columns={"unit_id": "adm_cd", "period": "yyyymm"})[
        ["adm_cd", "yyyymm", "industry_cd", "sales_amt"]]
    months = sorted(fact_dong_sales["yyyymm"].unique())
    ref_month = months[-1]
    dong_pop = registry.reference("dong_pop", st).load()
    apt = registry.reference("apt_complex", st).load()
    dim_h3, apt = build_dim_h3(st, cell_map, dim_dong, dong_pop, apt, ref_month)

    # 행정동 유통업(마트·슈퍼) 매출 → H3 안분 (세대 가중). 시각화·수요 풀 용.
    gro = fact_dong_sales[fact_dong_sales["industry_cd"].isin(st.grocery_codes)]
    gro_wide = gro.pivot_table(index="adm_cd", columns="yyyymm", values="sales_amt", aggfunc="sum")
    last12 = months[-12:]
    dong_last12 = gro_wide[last12].mean(axis=1).rename("grocery_sales_m")
    hidx = dim_h3.set_index("h3_id")
    dim_h3["dong_sales_alloc_m"] = allocate(dong_last12, hidx["adm_cd"], hidx["households"]).to_numpy()
    # 거주지 기준 수요 풀: 시군 매출 합계를 세대 × 구매력 가중으로 셀에 안분 (가맹점 소재지 ≠ 거주지 보정)
    sg_wide = gro_wide.join(dim_dong.set_index("adm_cd")["sigungu_cd"]).groupby("sigungu_cd").sum()
    w = hidx["households"] * (hidx["apt_price_median"].fillna(hidx["apt_price_median"].median()) ** 0.3)
    demand_wide = allocate_wide(sg_wide[months], hidx["sigungu_cd"], w)
    dim_h3["demand_m"] = demand_wide[last12].mean(axis=1).to_numpy()
    fact_h3_demand = demand_wide.stack().rename("demand").reset_index()
    fact_h3_demand.columns = ["h3_id", "yyyymm", "demand"]

    stores = registry.reference("stores", st).load().copy()
    stores["h3_id"] = [latlng_to_cell(a, b, st.h3_res) for a, b in zip(stores["lat"], stores["lon"])]
    stores = stores.merge(cell_map, on="h3_id", how="left")
    # 경계 밖 좌표(경계선 근처)는 가장 가까운 셀의 행정동으로 보정
    out = stores["adm_cd"].isna()
    if out.any():
        from scipy.spatial import cKDTree

        from slp.geo.proj import to_xy_km
        tree = cKDTree(to_xy_km(dim_h3["lat"], dim_h3["lon"]))
        _, nn = tree.query(to_xy_km(stores.loc[out, "lat"], stores.loc[out, "lon"]))
        stores.loc[out, "adm_cd"] = dim_h3["adm_cd"].to_numpy()[nn]
    start_ts = pd.Period(months[0], "M").to_timestamp() + pd.DateOffset(months=12)
    end_ts = pd.Period(months[-1], "M").to_timestamp() - pd.DateOffset(months=6)
    big = stores["category"].isin(["대형마트", "SSM"])
    ev_open = stores[big & stores["open_dt"].between(start_ts, end_ts)].assign(event_type="open",
                                                                              event_dt=lambda d: d["open_dt"])
    ev_close = stores[big & stores["close_dt"].between(start_ts, end_ts)].assign(event_type="close",
                                                                               event_dt=lambda d: d["close_dt"])
    event = pd.concat([ev_open, ev_close])[["store_id", "event_type", "event_dt"]].sort_values("event_dt")
    event.insert(0, "event_id", [f"EV{i:04d}" for i in range(len(event))])

    card = registry.reference("card_pattern", st).load()
    s1 = registry.target("small_format", st)
    fact_ta = s1.load().rename(columns={"unit_id": "ta_id", "period": "yyyyq", "industry_cd": "ksic_cd",
                                        "txn_cnt": "sales_cnt"})[["ta_id", "yyyyq", "ksic_cd", "sales_amt", "sales_cnt"]]
    ta, ta_cells = s1.areas()

    # mart_trend: 행정동 × 월 (매출, 세대수) + 상대성장
    tr = trend_wide(gro_wide[months])
    total = gro_wide[months].sum().to_frame().T
    mk = trend_wide(total)
    add_relative(tr, mk["yoy"].iloc[0], mk["l3m_yoy"].iloc[0])
    mt_sales = to_long(tr, "adm_dong", "sales")
    hh_wide = dong_pop.pivot_table(index="adm_cd", columns="yyyymm", values="households")
    mt_hh = to_long(trend_wide(hh_wide), "adm_dong", "households")
    mt_mk = to_long(mk, "region", "sales").assign(unit_id=st.region)
    mart_trend = pd.concat([mt_sales, mt_hh, mt_mk], ignore_index=True)

    con = duckdb.connect(str(DB_PATH))
    tables = {
        "dim_admin_dong": dim_dong, "h3_adm_map": cell_map, "dim_h3": dim_h3, "fact_dong_sales": fact_dong_sales,
        "fact_dong_card": card, "dim_trade_area": ta, "trade_area_cells": ta_cells, "fact_ta_sales": fact_ta,
        "dim_store": stores, "dim_apt_complex": apt, "fact_dong_pop": dong_pop, "fact_h3_demand": fact_h3_demand,
        "mart_trend": mart_trend, "event": event,
    }
    for name, df in tables.items():
        con.register("_tmp", df)
        con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM _tmp")
        con.unregister("_tmp")
    con.execute(USER_TABLES_DDL)
    meta = {"region": st.region, "data_mode": st.data_mode, "period_start": months[0], "period_end": ref_month,
            "s3_period": [card["yyyymm"].min(), card["yyyymm"].max()], "built_at": datetime.now().isoformat()}
    con.execute("CREATE OR REPLACE TABLE meta AS SELECT * FROM (VALUES (?)) t(payload)", [json.dumps(meta)])

    # 품질 리포트
    miss = {k: float(v) for k, v in dim_h3[["pop", "households", "apt_price_median", "workers"]].isna().mean().items()}
    sums_ok = np.allclose(dim_h3.groupby("adm_cd")["dong_sales_alloc_m"].sum().reindex(dong_last12.index).fillna(0),
                          dong_last12.fillna(0), rtol=1e-6)
    report = {
        **meta,
        "n_sigungu": int(dim_dong["sigungu_cd"].nunique()), "n_adm_dong": len(dim_dong),
        "n_h3_cells": len(dim_h3), "n_months": len(months), "n_stores": len(stores),
        "n_events": {k: int(v) for k, v in event["event_type"].value_counts().items()},
        "missing_rate_dim_h3": miss,
        "missing_rate_fact_dong_sales": float(fact_dong_sales["sales_amt"].isna().mean()),
        "zero_grocery_dongs": int((dong_last12 <= 0).sum()),
        "dasymetric_sum_preserved": bool(sums_ok),
        "stores_outside_dongs": int(stores["adm_cd"].isna().sum()),
        "rows": {k: len(v) for k, v in tables.items()},
        "elapsed_sec": round((datetime.now() - t0).total_seconds(), 1),
    }
    (PROCESSED_DIR / "quality_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                     encoding="utf-8")
    con.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
