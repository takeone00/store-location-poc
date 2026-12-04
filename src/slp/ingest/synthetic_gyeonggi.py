"""경기도 합성(가짜) 데이터 생성기.

실데이터(Phase 0)를 받기 전에 파이프라인 전체를 돌려보기 위한 데이터다.
- 31개 시군 이름과 대략적인 중심 좌표·인구 규모만 현실을 흉내 내고, 나머지(행정동, 점포, 매출)는 전부 난수로 만든다.
- 행정동 이름은 "○○시 합성NN동" 형식이라 실제 행정동과 헷갈리지 않는다.
- 점포 브랜드는 실존 체인이 아닌 가상 브랜드다.
- 결과 파일은 실데이터 소스 ID(S1, S2, S3, G2~G10)와 같은 역할로 나눠서 data/raw/synthetic/gyeonggi/ 에 쓴다.
- data/raw/synthetic/gyeonggi/_truth/ 에는 '정답'(점포 실매출, 참 Huff 파라미터)을 둔다. 검증·테스트에만 쓰고
  앱·모델 학습에서는 읽지 않는다 (공공데이터에는 점포 매출이 없으므로).

실행: uv run slp-generate
"""
from __future__ import annotations

import json
import math

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
from shapely.geometry import Polygon
from shapely.ops import unary_union

from slp.config import get_settings
from slp.geo.proj import to_xy_km
from slp.models.huff import HuffParams, distance_matrix, probabilities, utility

SEED = 42
START, END = "2019-01", "2025-12"
S3_START = "2024-01"

# (시군명, 위도, 경도, 인구(만명), 아파트 가격지수, 신도시 중심 [(위도, 경도, 입주 중간시점 'YYYY-MM')])
SIGUNGU = [
    ("수원시", 37.263, 127.029, 119, 1.10, [(37.290, 126.975, "2020-06")]),
    ("용인시", 37.270, 127.150, 108, 1.15, []),
    ("고양시", 37.658, 126.832, 107, 1.05, []),
    ("화성시", 37.200, 127.070, 95, 1.05, [(37.170, 127.105, "2021-09")]),
    ("성남시", 37.420, 127.127, 92, 1.60, []),
    ("부천시", 37.503, 126.766, 78, 0.95, []),
    ("남양주시", 37.636, 127.216, 73, 0.90, [(37.615, 127.160, "2022-03")]),
    ("안산시", 37.322, 126.831, 63, 0.80, []),
    ("평택시", 36.992, 127.113, 59, 0.75, [(37.045, 127.055, "2022-09")]),
    ("안양시", 37.394, 126.957, 54, 1.20, []),
    ("시흥시", 37.380, 126.803, 52, 0.85, [(37.370, 126.735, "2021-03")]),
    ("파주시", 37.760, 126.780, 50, 0.75, [(37.715, 126.745, "2021-12")]),
    ("김포시", 37.615, 126.716, 49, 0.85, [(37.645, 126.665, "2020-09")]),
    ("의정부시", 37.738, 127.034, 46, 0.85, []),
    ("광주시", 37.429, 127.255, 39, 0.90, []),
    ("하남시", 37.539, 127.215, 33, 1.40, [(37.565, 127.190, "2020-03")]),
    ("광명시", 37.478, 126.865, 28, 1.40, []),
    ("군포시", 37.362, 126.935, 26, 1.05, []),
    ("양주시", 37.785, 127.046, 25, 0.70, [(37.820, 127.090, "2022-06")]),
    ("오산시", 37.150, 127.077, 23, 0.80, []),
    ("이천시", 37.272, 127.435, 22, 0.70, []),
    ("안성시", 37.008, 127.280, 19, 0.65, []),
    ("구리시", 37.594, 127.130, 19, 1.10, []),
    ("의왕시", 37.345, 126.968, 16, 1.10, []),
    ("포천시", 37.895, 127.200, 15, 0.55, []),
    ("양평군", 37.492, 127.488, 12, 0.65, []),
    ("여주시", 37.298, 127.637, 11, 0.60, []),
    ("동두천시", 37.904, 127.061, 9, 0.55, []),
    ("과천시", 37.429, 126.988, 8, 2.00, []),
    ("가평군", 37.831, 127.510, 6, 0.60, []),
    ("연천군", 38.096, 127.075, 4, 0.50, []),
]

# 가상 브랜드 (실존 체인 아님)
BRANDS = {
    "대형마트": [("한빛마트", 0.40, 1.05), ("누리마트", 0.35, 1.00), ("다온마트", 0.25, 0.95)],
    "SSM": [("새봄SSM", 0.32, 1.05), ("이음SSM", 0.28, 1.00), ("가온SSM", 0.22, 0.95), ("바로SSM", 0.18, 0.92)],
    "식자재마트": [("식자재마트(개인)", 1.0, 1.00)],
    "슈퍼": [("개인슈퍼", 1.0, 1.00)],
    "편의점": [("편의점A", 0.4, 1.0), ("편의점B", 0.35, 1.0), ("편의점C", 0.25, 1.0)],
}
# 포맷: (인구 몇 명당 1개, 면적 범위 m2)
FORMATS = {
    "대형마트": (150_000, (7_000, 15_000)),
    "SSM": (40_000, (700, 2_000)),
    "식자재마트": (35_000, (400, 1_500)),
    "슈퍼": (5_000, (80, 400)),
    "편의점": (2_000, (50, 100)),
}
TRUE_HUFF = HuffParams(lam=1.8, alpha=0.85)

# 명절 월 (설, 추석)
HOLIDAY_MONTHS = {"2019-02", "2019-09", "2020-01", "2020-10", "2021-02", "2021-09", "2022-02", "2022-09",
                  "2023-01", "2023-09", "2024-02", "2024-09", "2025-01", "2025-10"}


def _months() -> pd.PeriodIndex:
    return pd.period_range(START, END, freq="M")


def _cells_for_city(rng, lat, lon, pop_10k, res):
    """시군 하나의 도시화 셀(H3)과 셀별 상대 밀도."""
    n_sub = max(1, int(round(pop_10k / 14)))
    spread_km = 1.5 + math.sqrt(pop_10k) * 0.55
    subs = [(lat, lon, 1.0)]
    for _ in range(n_sub - 1):
        ang = rng.uniform(0, 2 * math.pi)
        r = rng.uniform(0.4, 1.0) * spread_km
        subs.append((lat + r * math.sin(ang) / 110.57, lon + r * math.cos(ang) / 88.4, rng.uniform(0.5, 1.0)))
    dens: dict[str, float] = {}
    for slat, slon, w in subs:
        center = h3.latlng_to_cell(slat, slon, res)
        k = int(rng.integers(5, 8))
        for cell in h3.grid_disk(center, k):
            d = h3.grid_distance(center, cell)
            dens[cell] = dens.get(cell, 0.0) + w * math.exp(-(d / (k * 0.6)) ** 2)
    return dens, subs


def generate(seed: int = SEED) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    st = get_settings()
    res = st.h3_res
    months = _months()
    T = len(months)
    ym = months.strftime("%Y-%m")

    # ── 1. 셀 · 시군 · 행정동 ──────────────────────────────────────────
    cell_rows = []
    taken: set[str] = set()
    newtown_cells: dict[str, str] = {}
    sub_centers = []
    for i, (name, lat, lon, pop, price, newtowns) in enumerate(SIGUNGU):
        sg_cd = f"41{(i + 1) * 10:03d}"
        dens, subs = _cells_for_city(rng, lat, lon, pop, res)
        for nlat, nlon, mid in newtowns:
            c = h3.latlng_to_cell(nlat, nlon, res)
            for cell in h3.grid_disk(c, 6):
                dens[cell] = dens.get(cell, 0.0) + 0.9 * math.exp(-(h3.grid_distance(c, cell) / 4.0) ** 2)
                newtown_cells.setdefault(cell, mid)
        cells = [c for c in dens if c not in taken and dens[c] > 0.03]
        taken.update(cells)
        w = np.array([dens[c] for c in cells])
        popc = w / w.sum() * pop * 10_000
        for c, p in zip(cells, popc):
            cell_rows.append((c, sg_cd, name, p, price))
        sub_centers += [(sg_cd, s[0], s[1]) for s in subs]
    cells = pd.DataFrame(cell_rows, columns=["h3_id", "sigungu_cd", "sigungu_nm", "pop", "price_idx"])
    latlng = np.array([h3.cell_to_latlng(c) for c in cells["h3_id"]])
    cells["lat"], cells["lon"] = latlng[:, 0], latlng[:, 1]
    xy = to_xy_km(cells["lat"], cells["lon"])

    # 행정동: 시군 안에서 인구 가중 시드 → 최근접 시드로 셀 배정
    cells["adm_cd"] = ""
    dong_rows = []
    for sg_cd, grp in cells.groupby("sigungu_cd"):
        pop = grp["pop"].sum()
        n_dong = max(3, int(round(pop / 25_000)))
        n_dong = min(n_dong, len(grp))
        seeds = rng.choice(grp.index.to_numpy(), size=n_dong, replace=False, p=grp["pop"] / pop)
        sxy = xy[seeds]
        gxy = xy[grp.index]
        nearest = np.argmin(((gxy[:, None, :] - sxy[None, :, :]) ** 2).sum(-1), axis=1)
        codes = [f"{sg_cd}{k + 1:03d}00" for k in range(n_dong)]
        cells.loc[grp.index, "adm_cd"] = [codes[k] for k in nearest]
        nm = grp["sigungu_nm"].iloc[0]
        for k, code in enumerate(codes):
            dong_rows.append((code, f"합성{k + 1:02d}동", sg_cd, nm))
    dongs = pd.DataFrame(dong_rows, columns=["adm_cd", "adm_nm", "sigungu_cd", "sigungu_nm"])
    dongs = dongs[dongs["adm_cd"].isin(cells["adm_cd"])].reset_index(drop=True)

    # 셀 속성
    n = len(cells)
    hh_size = rng.uniform(2.1, 2.7, n)
    cells["households_final"] = cells["pop"] / hh_size
    cells["one_person_ratio"] = np.clip(rng.normal(0.33, 0.07, n), 0.12, 0.6)
    cells["age3050_ratio"] = np.clip(rng.normal(0.36, 0.05, n), 0.2, 0.55)
    nt = cells["h3_id"].map(newtown_cells)
    cells["newtown_mid"] = nt
    cells["apt_ratio"] = np.clip(rng.normal(0.62, 0.15, n) + nt.notna() * 0.3, 0.05, 0.98)
    cells["apt_price_median"] = (cells["price_idx"] * 45_000 * np.exp(rng.normal(0, 0.15, n))).round(-2)
    dens_rank = cells.groupby("sigungu_cd")["pop"].rank(pct=True)
    cells["workers"] = (cells["pop"] * (0.15 + 0.6 * dens_rank ** 3) * np.exp(rng.normal(0, 0.4, n))).round()
    cells["biz_cnt"] = (cells["workers"] / rng.uniform(3, 6, n)).round()
    cells["zoning"] = np.where(dens_rank > 0.93, "일반상업", np.where(dens_rank > 0.8, "준주거", "제2종일반주거"))
    cells.loc[cells["pop"] < cells["pop"].quantile(0.05), "zoning"] = "자연녹지"

    # 월별 세대수 (신도시: 로지스틱 입주, 그 외: 시군별 완만한 증감)
    t = np.arange(T)
    g_city = {sg: rng.uniform(-0.012, 0.018) for sg in cells["sigungu_cd"].unique()}
    growth = np.ones((n, T))
    for i, (mid, sg) in enumerate(zip(cells["newtown_mid"], cells["sigungu_cd"])):
        if isinstance(mid, str):
            mid_t = (pd.Period(mid, "M") - months[0]).n
            growth[i] = 0.35 + 0.65 / (1 + np.exp(-(t - mid_t) / 5.0))
        else:
            growth[i] = 1 + g_city[sg] * (t - (T - 1)) / 12
    hh = cells["households_final"].to_numpy()[:, None] * growth
    popm = cells["pop"].to_numpy()[:, None] * growth

    # ── 2. 점포 ────────────────────────────────────────────────────
    store_rows = []
    total_pop = cells["pop"].sum()
    pop_p = (cells["pop"] / total_pop).to_numpy()
    comm = cells["zoning"].isin(["일반상업", "준주거"]).to_numpy()
    for cat, (per, (amin, amax)) in FORMATS.items():
        n_st = int(total_pop / per)
        p = pop_p * (np.where(comm, 4.0, 1.0) if cat in ("대형마트", "SSM", "식자재마트") else 1.0)
        p = p / p.sum()
        idx = rng.choice(n, size=n_st, replace=True, p=p)
        names, probs, quals = zip(*BRANDS[cat])
        b = rng.choice(len(names), size=n_st, p=np.array(probs) / sum(probs))
        for k, (ci, bi) in enumerate(zip(idx, b)):
            # 좌표 흔들기는 같은 H3 셀 안에서만 (행정동 소속이 바뀌지 않게)
            c_id, clat, clon = cells.at[ci, "h3_id"], cells.at[ci, "lat"], cells.at[ci, "lon"]
            for _ in range(10):
                jlat, jlon = clat + rng.normal(0, 0.0007), clon + rng.normal(0, 0.0009)
                if h3.latlng_to_cell(jlat, jlon, res) == c_id:
                    break
            else:
                jlat, jlon = clat, clon
            store_rows.append({
                "category": cat, "brand": names[bi], "brand_quality": quals[bi],
                "floor_area_m2": float(np.round(rng.uniform(amin, amax), -1)),
                "lat": jlat, "lon": jlon, "h3_cell_idx": int(ci),
            })
    stores = pd.DataFrame(store_rows)
    S = len(stores)
    # 개점일: 대부분 2019 이전. 신도시 셀의 대형 포맷은 입주 중간시점 이후에 개점(=이벤트)
    open_dt = pd.to_datetime("2000-01-01") + pd.to_timedelta(rng.integers(0, 365 * 19, S), unit="D")
    close_dt = pd.Series(pd.NaT, index=stores.index, dtype="datetime64[ns]")
    stores["open_dt"] = open_dt
    big = stores["category"].isin(["대형마트", "SSM"])
    for i in stores.index[big]:
        mid = cells.at[stores.at[i, "h3_cell_idx"], "newtown_mid"]
        if isinstance(mid, str):
            stores.at[i, "open_dt"] = (pd.Period(mid, "M") + int(rng.integers(2, 14))).to_timestamp() + \
                pd.Timedelta(days=int(rng.integers(0, 27)))
    # 이벤트 추가: 비신도시 대형 포맷 일부 신규 개점 / 폐점 (2020-07 ~ 2024-06)
    window = (pd.Timestamp("2020-07-01"), pd.Timestamp("2024-06-30"))
    span = (window[1] - window[0]).days
    non_nt = stores.index[big & cells.loc[stores["h3_cell_idx"], "newtown_mid"].isna().to_numpy()]
    open_ev = rng.choice(non_nt, size=14, replace=False)
    stores.loc[open_ev, "open_dt"] = window[0] + pd.to_timedelta(rng.integers(0, span, 14), unit="D")
    rest = np.setdiff1d(non_nt, open_ev)
    mart_rest = [i for i in rest if stores.at[i, "category"] == "대형마트"]
    ssm_rest = [i for i in rest if stores.at[i, "category"] == "SSM"]
    close_ev = list(rng.choice(mart_rest, size=7, replace=False)) + list(rng.choice(ssm_rest, size=9, replace=False))
    close_dt.loc[close_ev] = window[0] + pd.to_timedelta(rng.integers(0, span, len(close_ev)), unit="D")
    # 소형 점포 자연 개폐업
    small = stores.index[stores["category"].isin(["슈퍼", "편의점", "식자재마트"])]
    churn = rng.choice(small, size=int(len(small) * 0.12), replace=False)
    close_dt.loc[churn] = pd.Timestamp("2019-01-01") + pd.to_timedelta(rng.integers(0, 365 * 7, len(churn)), unit="D")
    stores["close_dt"] = close_dt
    stores["store_quality"] = np.exp(rng.normal(0, 0.15, S))
    stores["store_id"] = [f"ST{i:06d}" for i in range(S)]
    cat_prefix = {"대형마트": "", "SSM": "", "식자재마트": "", "슈퍼": "", "편의점": ""}
    stores["name"] = [
        f"{b} {cells.at[ci, 'sigungu_nm'][:-1]}{k % 97 + 1}호점" if c in ("대형마트", "SSM", "편의점")
        else f"{cat_prefix[c]}합성{c}{k:05d}"
        for k, (b, c, ci) in enumerate(zip(stores["brand"], stores["category"], stores["h3_cell_idx"]))
    ]
    stores["h3_id"] = cells.loc[stores["h3_cell_idx"], "h3_id"].to_numpy()
    stores["adm_cd"] = cells.loc[stores["h3_cell_idx"], "adm_cd"].to_numpy()

    # ── 3. 수요 → 참 점포 매출 (Huff 진실 모델) ──────────────────────────
    season = np.array([1.10 if m in HOLIDAY_MONTHS else 1.0 for m in ym])
    days = np.array([p.days_in_month for p in months]) / 30.4
    nominal = 1.035 ** (t / 12)
    covid = np.where((ym >= "2020-03") & (ym <= "2020-12"), 1.04, 1.0)  # 집밥 수요 증가
    inc = (cells["price_idx"].to_numpy() ** 0.3) * (1 + 0.5 * (cells["age3050_ratio"].to_numpy() - 0.36))
    spend = 280_000  # 세대당 월 식료품(마트·슈퍼) 카드지출, 원
    demand = hh * (spend * inc)[:, None] * (season * days * nominal * covid)[None, :]
    demand *= np.exp(rng.normal(0, 0.02, demand.shape))

    huff_stores = stores[stores["category"] != "편의점"].copy()
    hs_idx = huff_stores.index.to_numpy()
    dist = distance_matrix(xy, huff_stores)
    area = huff_stores["floor_area_m2"].to_numpy()
    qual = (huff_stores["brand_quality"] * huff_stores["store_quality"]).to_numpy()
    mstart = months.to_timestamp(how="start")
    mend = months.to_timestamp(how="end")
    od = huff_stores["open_dt"].to_numpy()
    cd = huff_stores["close_dt"].to_numpy()
    active = (od[:, None] <= mend.to_numpy()[None, :]) & (
        pd.isna(cd)[:, None] | (cd[:, None] > mstart.to_numpy()[None, :]))
    sales_true = np.zeros((len(huff_stores), T))
    # 활성 점포 집합이 같은 구간끼리 묶어서 계산
    keys = [active[:, j].tobytes() for j in range(T)]
    for key in dict.fromkeys(keys):
        cols = [j for j in range(T) if keys[j] == key]
        act = active[:, cols[0]]
        prob = probabilities(utility(dist, area, qual, TRUE_HUFF, act))
        sales_true[:, cols] = prob.T @ demand[:, cols]
    # 대형마트 의무휴업 등 포맷별 효율 차이
    sales_true *= np.exp(rng.normal(0, 0.03, sales_true.shape))
    sales_true[~active] = 0.0

    # ── 4. S2: 행정동 × 월 × 업종 카드매출 (가맹점 소재지 기준) ────────────
    hs_cat = huff_stores["category"].to_numpy()
    hs_dong = huff_stores["adm_cd"].to_numpy()
    card_share = 0.88  # 카드 결제 비중 (현금·간편결제 일부 누락)
    s2 = []
    for code, mask in (("R01", hs_cat == "대형마트"), ("R02", hs_cat != "대형마트")):
        df = pd.DataFrame(sales_true[mask] * card_share, columns=ym)
        df["adm_cd"] = hs_dong[mask]
        g = df.groupby("adm_cd").sum()
        g = g.reindex(dongs["adm_cd"], fill_value=0.0)
        long = g.stack().rename("sales_amt").reset_index()
        long.columns = ["adm_cd", "yyyymm", "sales_amt"]
        long["industry_cd"] = code
        s2.append(long)
    # R03 편의점, F01 음식료품: 거주 수요 비례 (가맹점 기준 단순화)
    dong_hh = pd.DataFrame(hh, columns=ym).assign(adm_cd=cells["adm_cd"].to_numpy()).groupby("adm_cd").sum()
    dong_hh = dong_hh.reindex(dongs["adm_cd"])
    for code, per_hh in (("R03", 52_000), ("F01", 38_000)):
        long = (dong_hh * per_hh * (season * nominal)[None, :]).stack().rename("sales_amt").reset_index()
        long.columns = ["adm_cd", "yyyymm", "sales_amt"]
        long["industry_cd"] = code
        s2.append(long)
    s2 = pd.concat(s2, ignore_index=True)
    s2["sales_amt"] = (s2["sales_amt"] * np.exp(rng.normal(0, 0.025, len(s2)))).round(-3)

    # ── 5. S3: 행정동 × 월 × 업종 × (시간대 | 요일) 매출·건수 (2024-01~) ────────
    s3_months = [m for m in ym if m >= S3_START]
    hour_bands = ["00-06", "06-09", "09-12", "12-15", "15-18", "18-21", "21-24"]
    weekdays = ["월", "화", "수", "목", "금", "토", "일"]
    base_hour = {"R01": [0.01, 0.04, 0.17, 0.20, 0.22, 0.28, 0.08], "R02": [0.02, 0.07, 0.15, 0.16, 0.20, 0.29, 0.11]}
    base_wd = {"R01": [0.12, 0.11, 0.12, 0.12, 0.14, 0.21, 0.18], "R02": [0.135, 0.135, 0.14, 0.14, 0.15, 0.16, 0.14]}
    dong_work = cells.groupby("adm_cd")[["workers", "pop"]].sum()
    work_ratio = (dong_work["workers"] / dong_work["pop"]).reindex(dongs["adm_cd"]).fillna(0.2)
    dong_inc = pd.Series(inc, index=cells["adm_cd"]).groupby(level=0).mean().reindex(dongs["adm_cd"])
    s2_idx = s2.set_index(["adm_cd", "yyyymm", "industry_cd"])["sales_amt"]
    s3 = []
    for code, basket0 in (("R01", 62_000), ("R02", 21_000)):
        for adm in dongs["adm_cd"]:
            wr = work_ratio[adm]
            hp = np.array(base_hour[code]) + np.array([0, 0.01, 0, 0.04, 0, -0.04, -0.01]) * min(wr * 3, 1.5)
            hp = np.clip(hp + rng.normal(0, 0.005, 7), 0.002, None)
            hp /= hp.sum()
            wp = np.array(base_wd[code]) + np.array([0.01] * 5 + [-0.025, -0.025]) * min(wr * 3, 1.5)
            wp = np.clip(wp + rng.normal(0, 0.004, 7), 0.01, None)
            wp /= wp.sum()
            basket = basket0 * dong_inc[adm] * np.exp(rng.normal(0, 0.06))
            for m in s3_months:
                amt = s2_idx.get((adm, m, code), 0.0)
                if amt <= 0:
                    continue
                for dim, labels, shares in (("hour", hour_bands, hp), ("weekday", weekdays, wp)):
                    for lab, sh in zip(labels, shares):
                        a = amt * sh
                        b = basket * (1.12 if (dim == "weekday" and lab in ("토", "일")) else 1.0)
                        s3.append((adm, m, code, dim, lab, round(a, -3), max(1, int(a / b))))
    s3 = pd.DataFrame(s3, columns=["adm_cd", "yyyymm", "industry_cd", "dim", "bucket", "sales_amt", "sales_cnt"])

    # ── 6. S1 / G1: 발달·골목상권 (소형 슈퍼 매출만 포함, 대규모점포 제외) ─────
    ta_rows, ta_cells_rows = [], []
    comm_cells = cells.index[cells["zoning"] == "일반상업"].to_numpy()
    chosen = rng.choice(comm_cells, size=min(160, len(comm_cells)), replace=False)
    used: set[str] = set()
    for k, ci in enumerate(chosen):
        c0 = cells.at[ci, "h3_id"]
        if c0 in used:
            continue
        ring = [c for c in h3.grid_disk(c0, 2) if c not in used]
        used.update(ring)
        ta_id = f"TA{k:04d}"
        ta_rows.append((ta_id, f"{cells.at[ci, 'sigungu_nm']} 합성상권{k:03d}", rng.choice(["발달상권", "골목상권"])))
        ta_cells_rows += [(ta_id, c) for c in ring]
    ta = pd.DataFrame(ta_rows, columns=["ta_id", "ta_name", "ta_type"])
    ta_cells = pd.DataFrame(ta_cells_rows, columns=["ta_id", "h3_id"])
    small_mask = hs_cat == "슈퍼"
    small_df = pd.DataFrame(sales_true[small_mask], columns=ym)
    small_df["h3_id"] = huff_stores.loc[small_mask, "h3_id"].to_numpy()
    small_df = small_df.merge(ta_cells, on="h3_id")
    q = pd.PeriodIndex(ym, freq="M").asfreq("Q").strftime("%YQ%q")
    s1 = small_df.groupby("ta_id")[list(ym)].sum().T.groupby(q).sum().T
    s1 = s1.stack().rename("sales_amt").reset_index()
    s1.columns = ["ta_id", "yyyyq", "sales_amt"]
    s1["ksic_cd"] = "47121"
    s1["sales_amt"] = (s1["sales_amt"] * card_share * np.exp(rng.normal(0, 0.05, len(s1)))).round(-3)
    s1["sales_cnt"] = (s1["sales_amt"] / 19_000).round().astype(int)

    # ── 7. G8 단지, G5 실거래가(연도별) ─────────────────────────────────
    apt_rows = []
    k = 0
    for ci in cells.index[cells["apt_ratio"] > 0.5]:
        apt_hh = cells.at[ci, "households_final"] * cells.at[ci, "apt_ratio"]
        if apt_hh < 250:
            continue
        n_cx = max(1, int(apt_hh // 900))
        mid = cells.at[ci, "newtown_mid"]
        for j in range(n_cx):
            if isinstance(mid, str):
                appr = pd.Period(mid, "M").to_timestamp() + pd.Timedelta(days=int(rng.integers(-420, 540)))
            else:
                appr = pd.Timestamp("1988-01-01") + pd.Timedelta(days=int(rng.integers(0, 365 * 30)))
            apt_rows.append({
                "complex_id": f"APT{k:06d}", "name": f"합성{cells.at[ci, 'sigungu_nm'][:2]}아파트{k:05d}",
                "households": int(apt_hh / n_cx), "approval_dt": appr,
                "lat": cells.at[ci, "lat"] + rng.normal(0, 0.0007), "lon": cells.at[ci, "lon"] + rng.normal(0, 0.0009),
            })
            k += 1
    apt = pd.DataFrame(apt_rows)
    years = range(2019, 2026)
    yr_growth = {sg: rng.normal(0.04, 0.05) for sg in cells["sigungu_cd"].unique()}
    g5 = []
    for yr in years:
        f = np.array([(1 + yr_growth[sg]) ** (yr - 2025) for sg in cells["sigungu_cd"]])
        g5.append(pd.DataFrame({"h3_id": cells["h3_id"], "year": yr,
                                "apt_price_median": (cells["apt_price_median"] * f).round(-2)}))
    g5 = pd.concat(g5, ignore_index=True)

    # ── 8. G10 행정동 × 월 인구·세대 ────────────────────────────────────
    g10_hh = dong_hh.stack().rename("households").reset_index()
    g10_hh.columns = ["adm_cd", "yyyymm", "households"]
    g10_pop = pd.DataFrame(popm, columns=ym).assign(adm_cd=cells["adm_cd"].to_numpy()).groupby("adm_cd").sum()
    g10_pop = g10_pop.reindex(dongs["adm_cd"]).stack().rename("population").reset_index()
    g10_pop.columns = ["adm_cd", "yyyymm", "population"]
    g10 = g10_hh.merge(g10_pop, on=["adm_cd", "yyyymm"])
    g10[["households", "population"]] = g10[["households", "population"]].round().astype(int)

    # ── 9. G2 행정동 경계 (셀 합집합 폴리곤) ──────────────────────────────
    geoms = []
    for adm, grp in cells.groupby("adm_cd"):
        polys = [Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(c)]) for c in grp["h3_id"]]
        geoms.append((adm, unary_union(polys).buffer(0)))
    g2 = gpd.GeoDataFrame(pd.DataFrame(geoms, columns=["adm_cd", "geometry"]), geometry="geometry", crs="EPSG:4326")
    g2 = g2.merge(dongs, on="adm_cd")

    # ── 출력 정리 ──────────────────────────────────────────────────
    g4_pop = cells[["h3_id", "pop", "households_final", "one_person_ratio", "age3050_ratio", "apt_ratio"]].rename(
        columns={"households_final": "households"})
    g4_pop[["pop", "households"]] = g4_pop[["pop", "households"]].round()
    g4_biz = cells[["h3_id", "biz_cnt", "workers"]]
    g7 = cells[["h3_id", "zoning"]]
    store_out = stores[["store_id", "name", "brand", "category", "floor_area_m2", "lat", "lon", "open_dt", "close_dt"]]
    store_out = store_out.assign(source=np.where(stores["category"].isin(["대형마트", "SSM"]), "G6+G3", "G3"))

    truth_sales = pd.DataFrame(sales_true, columns=ym)
    truth_sales.insert(0, "store_id", stores.loc[hs_idx, "store_id"].to_numpy())
    # 2019~2025 세대수 증가 (셀 → 신규입주 피처 검증용)
    return {
        "s2_dong_card_sales": s2,
        "s3_dong_card_pattern": s3,
        "s1_trade_area_sales": s1,
        "g1_trade_area": ta,
        "g1_trade_area_cells": ta_cells,
        "g2_admin_dong": g2,
        "g4_h3_population": g4_pop,
        "g4_h3_business": g4_biz,
        "g5_apt_price": g5,
        "g6_g3_stores": store_out,
        "g7_zoning": g7,
        "g8_apt_complex": apt,
        "g10_dong_population": g10,
        "_truth/store_sales_true": truth_sales,
        "_truth/huff_params": pd.DataFrame([{"lam": TRUE_HUFF.lam, "alpha": TRUE_HUFF.alpha}]),
    }


def main() -> None:
    st = get_settings()
    out = st.raw_dir
    (out / "_truth").mkdir(parents=True, exist_ok=True)
    data = generate()
    for name, df in data.items():
        path = out / f"{name}.parquet"
        df.to_parquet(path, index=False)
        print(f"  {name:<28} {len(df):>9,} rows -> {path.relative_to(out.parents[2])}")
    meta = {"seed": SEED, "period": [START, END], "s3_period": [S3_START, END],
            "note": "합성 데이터. 실데이터 아님. 검증용 정답은 _truth/ 에만 있음."}
    (out / "README.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
