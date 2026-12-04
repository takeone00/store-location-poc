"""후보지 상권 생성(F1)과 상권 피처·요약.

- 상권은 1차/2차/3차로 나눈다. 반경 모드는 동심원 고리(예: 0~1 / 1~2 / 2~3km),
  다각형 모드는 1차 = 그린 다각형, 2차 = 다각형 바깥 1km, 3차 = 바깥 1~2km.
- 모든 집계는 DuckDB에서 미리 계산한 H3 셀 테이블(dim_h3)을 메모리 KD-tree로 조회해서 3초 안에 끝낸다.
- 학습(기존 점포)과 예측(후보지)이 같은 함수(area_features)를 쓰게 해서 피처 불일치를 막는다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import duckdb
import numpy as np
import pandas as pd
import shapely
from scipy.spatial import cKDTree
from shapely import contains_xy
from shapely.geometry import Polygon

from slp.config import DB_PATH, get_settings
from slp.features.trend import trend_wide
from slp.geo.proj import to_xy_km

CATEGORIES = ["대형마트", "SSM", "식자재마트", "슈퍼", "편의점"]
BIG = ["대형마트", "SSM", "식자재마트"]
TIERS = (1, 2, 3)


@dataclass
class AreaSpec:
    lat: float
    lon: float
    radii: tuple[float, float, float] = (1.0, 2.0, 3.0)
    polygon: list[tuple[float, float]] | None = None   # [(lat, lon), ...] 사용자가 그린 다각형
    polygon_buffers: tuple[float, float] = (1.0, 2.0)

    @property
    def mode(self) -> str:
        return "polygon" if self.polygon else "radius"

    def reach_km(self, ref_lat: float) -> float:
        if not self.polygon:
            return self.radii[2]
        xy = to_xy_km([p[0] for p in self.polygon], [p[1] for p in self.polygon], ref_lat)
        c = to_xy_km([self.lat], [self.lon], ref_lat)[0]
        return float(np.max(np.hypot(*(xy - c).T))) + self.polygon_buffers[1]

    def tiers(self, xy: np.ndarray, ref_lat: float) -> np.ndarray:
        """점(xy km) → 차수(1,2,3, 밖이면 0)."""
        c = to_xy_km([self.lat], [self.lon], ref_lat)[0]
        if not self.polygon:
            d = np.hypot(xy[:, 0] - c[0], xy[:, 1] - c[1])
            r1, r2, r3 = self.radii
            return np.select([d <= r1, d <= r2, d <= r3], [1, 2, 3], 0)
        pxy = to_xy_km([p[0] for p in self.polygon], [p[1] for p in self.polygon], ref_lat)
        poly = Polygon(pxy)
        inside = contains_xy(poly, xy[:, 0], xy[:, 1])
        b1, b2 = self.polygon_buffers
        d = shapely.distance(poly.exterior, shapely.points(xy)) if len(xy) else np.array([])
        return np.select([inside, d <= b1, d <= b2], [1, 2, 3], 0)

    def to_dict(self) -> dict:
        return {"lat": self.lat, "lon": self.lon, "radii": list(self.radii), "polygon": self.polygon}


def _wavg(v, w):
    w = np.asarray(w, float)
    v = np.asarray(v, float)
    m = ~np.isnan(v) & (w > 0)
    return float(np.sum(v[m] * w[m]) / np.sum(w[m])) if m.any() else np.nan


@dataclass
class SpatialContext:
    """DuckDB → 메모리 인덱스. 앱에서는 한 번만 만들어 캐시한다."""
    cells: pd.DataFrame
    stores: pd.DataFrame
    apt: pd.DataFrame
    dongs: pd.DataFrame
    dong_sales: pd.DataFrame        # 행정동 × 월 (마트·슈퍼 합)
    dong_sales_ind: dict            # industry_cd → 행정동 × 월
    dong_hh: pd.DataFrame           # 행정동 × 월 세대수
    card: pd.DataFrame              # S3
    meta: dict
    ref_lat: float
    cell_xy: np.ndarray = field(init=False)
    store_xy: np.ndarray = field(init=False)
    apt_xy: np.ndarray = field(init=False)

    def __post_init__(self):
        self.cell_xy = to_xy_km(self.cells["lat"], self.cells["lon"], self.ref_lat)
        self.store_xy = to_xy_km(self.stores["lat"], self.stores["lon"], self.ref_lat)
        self.apt_xy = to_xy_km(self.apt["lat"], self.apt["lon"], self.ref_lat)
        self.cell_tree = cKDTree(self.cell_xy)
        self.store_tree = cKDTree(self.store_xy)
        self.apt_tree = cKDTree(self.apt_xy)
        self.months = list(self.dong_sales.columns)
        self.ref_month = self.months[-1]
        self.cell_adm = self.cells["adm_cd"].to_numpy()
        self.dong_hh_cells = self.cells.groupby("adm_cd")["households"].sum()
        tr = trend_wide(self.dong_sales)
        self.dong_l3m_yoy = tr["l3m_yoy"]
        mk = trend_wide(self.dong_sales.sum().to_frame().T)
        self.market = {k: v.iloc[0] for k, v in mk.items()}
        self.dong_hh_yoy = trend_wide(self.dong_hh)["yoy"]

    @classmethod
    def load(cls, db_path=DB_PATH) -> SpatialContext:
        st = get_settings()
        con = duckdb.connect(str(db_path), read_only=True)
        q = lambda s: con.execute(s).df()
        cells = q("SELECT * FROM dim_h3")
        stores = q("SELECT * FROM dim_store")
        apt = q("SELECT * FROM dim_apt_complex")
        dongs = q("SELECT * FROM dim_admin_dong")
        codes = ",".join(f"'{c}'" for c in st.grocery_codes)
        sales = q(f"SELECT adm_cd, yyyymm, industry_cd, sales_amt FROM fact_dong_sales WHERE industry_cd IN ({codes})")
        hh = q("SELECT adm_cd, yyyymm, households FROM fact_dong_pop")
        card = q("SELECT * FROM fact_dong_card")
        meta = json.loads(q("SELECT payload FROM meta")["payload"].iloc[0])
        con.close()
        wide = sales.pivot_table(index="adm_cd", columns="yyyymm", values="sales_amt", aggfunc="sum").fillna(0)
        ind = {k: g.pivot_table(index="adm_cd", columns="yyyymm", values="sales_amt").fillna(0)
               for k, g in sales.groupby("industry_cd")}
        hhw = hh.pivot_table(index="adm_cd", columns="yyyymm", values="households")
        return cls(cells=cells, stores=stores, apt=apt, dongs=dongs, dong_sales=wide, dong_sales_ind=ind,
                   dong_hh=hhw, card=card, meta=meta, ref_lat=st.region_info["center"][0])

    # ── 조회 ───────────────────────────────────────────────
    def active_mask(self, as_of: str | None = None) -> np.ndarray:
        ts = pd.Period(as_of or self.ref_month, "M").to_timestamp(how="end")
        s = self.stores
        return ((s["open_dt"] <= ts) & (s["close_dt"].isna() | (s["close_dt"] > ts))).to_numpy()

    def area_cells(self, spec: AreaSpec) -> tuple[np.ndarray, np.ndarray]:
        c = to_xy_km([spec.lat], [spec.lon], self.ref_lat)[0]
        idx = np.array(self.cell_tree.query_ball_point(c, spec.reach_km(self.ref_lat) + 0.2), dtype=int)
        tier = spec.tiers(self.cell_xy[idx], self.ref_lat) if len(idx) else np.array([], int)
        keep = tier > 0
        return idx[keep], tier[keep]

    def area_stores(self, spec: AreaSpec, as_of: str | None = None, exclude: str | None = None):
        c = to_xy_km([spec.lat], [spec.lon], self.ref_lat)[0]
        idx = np.array(self.store_tree.query_ball_point(c, spec.reach_km(self.ref_lat) + 0.2), dtype=int)
        if len(idx) == 0:
            return idx, idx
        act = self.active_mask(as_of)[idx]
        idx = idx[act]
        if exclude is not None:
            idx = idx[self.stores["store_id"].to_numpy()[idx] != exclude]
        tier = spec.tiers(self.store_xy[idx], self.ref_lat)
        keep = tier > 0
        return idx[keep], tier[keep]

    def nearest_cell(self, lat: float, lon: float) -> pd.Series:
        _, i = self.cell_tree.query(to_xy_km([lat], [lon], self.ref_lat)[0])
        return self.cells.iloc[int(i)]

    def dong_weights(self, cidx: np.ndarray) -> pd.Series:
        """상권에 걸친 행정동별 포함 비율 (셀 세대 기준)."""
        if len(cidx) == 0:
            return pd.Series(dtype=float)
        inside = pd.Series(self.cells["households"].to_numpy()[cidx], index=self.cell_adm[cidx]).groupby(level=0).sum()
        return (inside / self.dong_hh_cells.reindex(inside.index)).clip(0, 1).fillna(0)


# ── 피처 ─────────────────────────────────────────────────────────

FEATURE_LABELS = {
    "log_area": "매장면적(log)", "fmt_대형마트": "포맷: 대형마트", "fmt_SSM": "포맷: SSM",
    "fmt_식자재마트": "포맷: 식자재마트", "fmt_슈퍼": "포맷: 슈퍼", "nearest_big_km": "가장 가까운 대형 경쟁점 거리",
    "area_l3m_yoy": "상권 L3M YoY", "area_hh_yoy": "상권 세대수 YoY", "comp_net_12m": "최근 12개월 경쟁점 순증",
}
for t in TIERS:
    FEATURE_LABELS.update({
        f"hh_t{t}": f"{t}차 세대수", f"pop_t{t}": f"{t}차 인구", f"workers_t{t}": f"{t}차 종사자",
        f"demand_t{t}": f"{t}차 식료품 수요(카드)", f"price_t{t}": f"{t}차 아파트 중위가격",
        f"one_t{t}": f"{t}차 1인가구 비율", f"age_t{t}": f"{t}차 30~50대 비율", f"hhg3y_t{t}": f"{t}차 세대 3년 증감",
        f"newhh_t{t}": f"{t}차 최근 3년 입주 세대", f"comp_area_t{t}": f"{t}차 대형 경쟁점 면적합",
    })
    for c in CATEGORIES:
        FEATURE_LABELS[f"n_{c}_t{t}"] = f"{t}차 {c} 수"


def area_features(ctx: SpatialContext, spec: AreaSpec, category: str, area_m2: float, as_of: str | None = None,
                  exclude_store: str | None = None) -> dict:
    cidx, ctier = ctx.area_cells(spec)
    sidx, stier = ctx.area_stores(spec, as_of=as_of, exclude=exclude_store)
    cells = ctx.cells
    f: dict[str, float] = {"log_area": float(np.log(max(area_m2, 1.0)))}
    for c in ["대형마트", "SSM", "식자재마트", "슈퍼"]:
        f[f"fmt_{c}"] = float(category == c)
    hh = cells["households"].to_numpy()[cidx]
    for t in TIERS:
        m = ctier == t
        ci = cidx[m]
        w = hh[m]
        f[f"hh_t{t}"] = float(w.sum())
        f[f"pop_t{t}"] = float(cells["pop"].to_numpy()[ci].sum())
        f[f"workers_t{t}"] = float(cells["workers"].to_numpy()[ci].sum())
        f[f"demand_t{t}"] = float(cells["demand_m"].to_numpy()[ci].sum())
        f[f"price_t{t}"] = _wavg(cells["apt_price_median"].to_numpy()[ci], w)
        f[f"one_t{t}"] = _wavg(cells["one_person_ratio"].to_numpy()[ci], w)
        f[f"age_t{t}"] = _wavg(cells["age3050_ratio"].to_numpy()[ci], w)
        h3y = cells["households_3y_ago"].to_numpy()[ci].sum()
        f[f"hhg3y_t{t}"] = float(w.sum() / h3y - 1) if h3y > 0 else 0.0
        f[f"newhh_t{t}"] = float(cells["new_households_3y"].to_numpy()[ci].sum())
        cats = ctx.stores["category"].to_numpy()[sidx[stier == t]]
        areas = ctx.stores["floor_area_m2"].to_numpy()[sidx[stier == t]]
        for c in CATEGORIES:
            f[f"n_{c}_t{t}"] = float((cats == c).sum())
        f[f"comp_area_t{t}"] = float(areas[np.isin(cats, BIG)].sum())
    # 가장 가까운 대형 경쟁점
    c0 = to_xy_km([spec.lat], [spec.lon], ctx.ref_lat)[0]
    act = ctx.active_mask(as_of)
    big = act & ctx.stores["category"].isin(["대형마트", "SSM"]).to_numpy()
    if exclude_store is not None:
        big &= ctx.stores["store_id"].to_numpy() != exclude_store
    d = np.hypot(*(ctx.store_xy[big] - c0).T)
    f["nearest_big_km"] = float(d.min()) if len(d) else 10.0
    # 추세 (시점 정합: as_of 기준월 값만 사용)
    month = as_of or ctx.ref_month
    dw = ctx.dong_weights(cidx)
    if len(dw):
        f["area_l3m_yoy"] = _wavg(ctx.dong_l3m_yoy[month].reindex(dw.index).to_numpy(),
                                  (dw * ctx.dong_sales[month].reindex(dw.index)).to_numpy())
        f["area_hh_yoy"] = _wavg(ctx.dong_hh_yoy[month].reindex(dw.index).to_numpy(),
                                 (dw * ctx.dong_hh[month].reindex(dw.index)).to_numpy())
    else:
        f["area_l3m_yoy"] = f["area_hh_yoy"] = np.nan
    f["comp_net_12m"] = float(competitor_net(ctx, spec, month, exclude_store)["net"])
    return f


def competitor_net(ctx: SpatialContext, spec: AreaSpec, month: str, exclude: str | None = None) -> dict:
    """최근 12개월 대형 포맷(대형마트·SSM·식자재마트) 개점/폐점 수 (3차 상권 안)."""
    end = pd.Period(month, "M").to_timestamp(how="end")
    start = end - pd.DateOffset(months=12)
    c = to_xy_km([spec.lat], [spec.lon], ctx.ref_lat)[0]
    idx = np.array(ctx.store_tree.query_ball_point(c, spec.reach_km(ctx.ref_lat)), dtype=int)
    if len(idx) == 0:
        return {"open": 0, "close": 0, "net": 0}
    s = ctx.stores.iloc[idx]
    s = s[s["category"].isin(BIG)]
    if exclude is not None:
        s = s[s["store_id"] != exclude]
    tiers = spec.tiers(to_xy_km(s["lat"], s["lon"], ctx.ref_lat), ctx.ref_lat)
    s = s[tiers > 0]
    o = int(s["open_dt"].between(start, end).sum())
    cl = int(s["close_dt"].between(start, end).sum())
    return {"open": o, "close": cl, "net": o - cl}


# ── 화면용 요약 (F1 출력) ──────────────────────────────────────────

def area_summary(ctx: SpatialContext, spec: AreaSpec, as_of: str | None = None) -> dict:
    cidx, ctier = ctx.area_cells(spec)
    sidx, stier = ctx.area_stores(spec, as_of=as_of)
    cells = ctx.cells
    rows = {}
    for t in TIERS:
        m = ctier == t
        ci = cidx[m]
        hh = cells["households"].to_numpy()[ci]
        apt_ratio = _wavg(cells["apt_ratio"].to_numpy()[ci], hh)
        h3y = cells["households_3y_ago"].to_numpy()[ci].sum()
        demand = cells["demand_m"].to_numpy()[ci].sum()
        cats = ctx.stores["category"].to_numpy()[sidx[stier == t]]
        rows[f"{t}차"] = {
            "총세대수": hh.sum(), "총인구": cells["pop"].to_numpy()[ci].sum(),
            "1인가구 비율": _wavg(cells["one_person_ratio"].to_numpy()[ci], hh),
            "30~50대 비율": _wavg(cells["age3050_ratio"].to_numpy()[ci], hh),
            "최근 3년 세대 증감": hh.sum() / h3y - 1 if h3y > 0 else np.nan,
            "아파트 세대 비중": apt_ratio,
            "아파트 중위가격(만원)": _wavg(cells["apt_price_median"].to_numpy()[ci], hh),
            "식료품 카드소비(월, 거주지 기준)": demand,
            "세대당 소비(월)": demand / hh.sum() if hh.sum() > 0 else np.nan,
            "사업체 수": cells["biz_cnt"].to_numpy()[ci].sum(),
            "종사자 수": cells["workers"].to_numpy()[ci].sum(),
            **{f"{c} 수": int((cats == c).sum()) for c in CATEGORIES},
        }
    summary = pd.DataFrame(rows)
    # 단지 목록
    c0 = to_xy_km([spec.lat], [spec.lon], ctx.ref_lat)[0]
    aidx = np.array(ctx.apt_tree.query_ball_point(c0, spec.reach_km(ctx.ref_lat)), dtype=int)
    apt = ctx.apt.iloc[aidx].copy()
    if len(aidx):
        apt["차수"] = spec.tiers(ctx.apt_xy[aidx], ctx.ref_lat)
        apt["거리(km)"] = np.hypot(*(ctx.apt_xy[aidx] - c0).T)
    else:
        apt["차수"] = pd.Series(dtype=int)
        apt["거리(km)"] = pd.Series(dtype=float)
    apt = apt[apt["차수"] > 0].copy()
    ref_ts = pd.Period(as_of or ctx.ref_month, "M").to_timestamp(how="end")
    apt["입주년도"] = apt["approval_dt"].dt.year
    apt["상태"] = np.where(apt["approval_dt"] > ref_ts, "입주 예정", "입주")
    apt = apt.sort_values("households", ascending=False)
    # 경쟁점 목록
    comp = ctx.stores.iloc[sidx].copy()
    comp["차수"] = stier
    comp["거리(km)"] = np.hypot(*(ctx.store_xy[sidx] - c0).T) if len(sidx) else []
    comp = comp.sort_values("거리(km)")
    apt_hh = summary.loc["총세대수"]
    upcoming = apt[apt["상태"] == "입주 예정"].groupby("차수")["households"].sum()
    for t in TIERS:
        summary.loc["향후 입주 예정 세대", f"{t}차"] = float(upcoming.get(t, 0))
    nearest_big = comp[comp["category"].isin(["대형마트", "SSM"])].head(1)
    cell = ctx.nearest_cell(spec.lat, spec.lon)
    dong = ctx.dongs.set_index("adm_cd").loc[cell["adm_cd"]]
    return {
        "summary": summary, "apt": apt, "competitors": comp, "nearest_big": nearest_big,
        "address": f"{dong['sigungu_nm']} {dong['adm_nm']}", "adm_cd": cell["adm_cd"], "zoning": cell["zoning"],
        "cells": (cidx, ctier), "hh_total": float(apt_hh.sum()),
    }
