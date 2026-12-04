"""슈퍼 맵기반 출점 및 상권분석 효과측정 POC — 지도 UI (PRD F5).

실행: uv run streamlit run src/slp/app/streamlit_app.py
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime

import branca.colormap as cm
import duckdb
import folium
import h3
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from folium.plugins import Draw, Fullscreen, MeasureControl
from shapely import wkt
from shapely.geometry import mapping
from streamlit_folium import st_folium

from slp.app.report import eok, excel_report, fmt_num, pdf_report, summary_display
from slp.causal.did import did_att, event_study
from slp.causal.events import CAVEATS, build_panel
from slp.causal.synth import synth_control
from slp.config import DB_PATH, MODEL_DIR, PROCESSED_DIR, ROOT, env, get_settings
from slp.features.site import AreaSpec, SpatialContext
from slp.features.trend import METRIC_LABELS
from slp.geo.proj import haversine_km
from slp.models.predict import Predictor

st.set_page_config(page_title="출점·상권분석 POC", layout="wide")
SET = get_settings()
FORMAT_AREA = {"대형마트": 10_000, "SSM": 1_200, "식자재마트": 900, "슈퍼": 250}
CAT_COLOR = {"대형마트": "#2b2622", "SSM": "#1f5fa8", "식자재마트": "#0f7d45", "슈퍼": "#8a6f5c", "편의점": "#a29c99"}
UP, DOWN = "#b3261e", "#1f5fa8"   # 국내 관행: + 빨강 ▲, − 파랑 ▼

st.markdown("""
<style>
@import url("https://fonts.googleapis.com/css2?family=Geist:wght@400..700&family=Geist+Mono:wght@400..500&display=swap");
@import url("https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css");
:root { --bg:#ebe5e3; --surface:#e1dad7; --panel:#f4f0ee; --ink:#2b2622; --muted:#655c58; --action:#0f7d45;
        --line:color-mix(in oklab, #2b2622 11%, transparent); --line-strong:color-mix(in oklab, #2b2622 20%, transparent);
        --up:#b3261e; --down:#1f5fa8; --ease:cubic-bezier(.2,.8,.2,1); --dur:180ms;
        --font:"Geist","Pretendard Variable",Pretendard,system-ui,sans-serif; }
html, body, [class*="st-"], .stMarkdown, button, input, select, textarea { font-family: var(--font); }
.block-container {padding-top: 3rem; padding-bottom: 1rem; max-width: 1680px;}
h1, h2, h3, h4 { font-weight: 500 !important; letter-spacing: -0.02em; }
.num, .big-num { font-variant-numeric: tabular-nums; }
.big-num {font-size: 1.85rem; font-weight: 500; line-height: 1.1; letter-spacing: -0.03em; color: var(--ink);}
.sub-num {color: var(--muted); font-size: 13px; line-height: 1.5;}
.kpi {background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 14px 16px; height: 100%;}
.badge {display:inline-block; padding:2px 10px; border-radius:4px; font-size:13px; font-weight:500; margin-right:6px;
        border:1px solid transparent;}
.b-성장 {background:#f3dedb; color:var(--up);} .b-쇠퇴 {background:#dde6f1; color:var(--down);}
.b-정체 {background:var(--panel); color:var(--muted); border-color:var(--line-strong);}
.b-flag {background:#f5ead6; color:#7a4b00;} .b-데이터 {background:var(--panel); color:var(--muted);}
.notice {font-size:13px; color:var(--muted); border-top:1px solid var(--line); padding-top:8px; margin-top:12px;}
.trend-table {font-size:13px; width:100%; border-collapse:collapse; font-variant-numeric: tabular-nums;}
.trend-table th {text-align:left; font-weight:500; color:var(--muted); border-bottom:1px solid var(--line-strong); padding:6px 8px;}
.trend-table td {border-bottom:1px solid var(--line); padding:6px 8px;}
/* 버튼: 마우스를 올리면 한 단계 진해지고, 누르면 눌린다 */
.stButton button, .stDownloadButton button, .stFormSubmitButton button {
  border-radius:4px; font-weight:500; transition: background var(--dur) var(--ease), transform var(--dur) var(--ease), border-color var(--dur) var(--ease); }
.stButton button:hover, .stDownloadButton button:hover, .stFormSubmitButton button:hover { transform: translateY(-1px); border-color: var(--line-strong); }
.stButton button:active, .stDownloadButton button:active, .stFormSubmitButton button:active { transform: translateY(1px) scale(.985); }
:focus-visible { outline: 2px solid var(--action) !important; outline-offset: 2px; }
[data-testid="stMetric"] {background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 12px 16px;}
[data-testid="stMetricValue"] {font-weight: 500; letter-spacing: -0.02em; font-variant-numeric: tabular-nums;}
.stTabs [data-baseweb="tab"] {font-weight: 500;}
.stTabs [aria-selected="true"] {color: var(--ink) !important;}
[data-testid="stSidebar"] h3 {font-size: 18px;}
iframe[title="streamlit_folium.st_folium"] {border: 1px solid var(--line); border-radius: 6px;}
@media print { [data-testid="stSidebar"], header, [data-testid="stToolbar"], .stTabs [role="tablist"] {display:none !important;} }
</style>
""", unsafe_allow_html=True)


import plotly.io as pio

pio.templates["slp"] = go.layout.Template(layout=dict(
    font=dict(family="Geist, Pretendard Variable, Pretendard, sans-serif", color="#2b2622", size=13),
    paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
    xaxis=dict(gridcolor="#d6cecb", linecolor="#c9c0bc", zerolinecolor="#c9c0bc"),
    yaxis=dict(gridcolor="#d6cecb", linecolor="#c9c0bc", zerolinecolor="#c9c0bc"),
    colorway=["#2b2622", "#0f7d45", "#a29c99", "#1f5fa8", "#b3261e"]))
pio.templates.default = "plotly_white+slp"


# ── 캐시 ──────────────────────────────────────────────────────────

@st.cache_resource(show_spinner="데이터·모델 불러오는 중...")
def load_engine():
    ctx = SpatialContext.load()
    return ctx, Predictor(ctx)


@st.cache_data
def dong_geojson() -> dict:
    ctx, _ = load_engine()
    last12 = ctx.dong_sales.columns[-12:]
    sales = ctx.dong_sales[last12].mean(axis=1)
    feats = []
    for _, d in ctx.dongs.iterrows():
        feats.append({"type": "Feature", "geometry": mapping(wkt.loads(d["geometry"])),
                      "properties": {"adm_cd": d["adm_cd"], "name": f"{d['sigungu_nm']} {d['adm_nm']}",
                                     "sales": float(sales.get(d["adm_cd"], 0.0))}})
    return {"type": "FeatureCollection", "features": feats}


@st.cache_data
def trend_values(metric: str, month: str) -> dict:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    df = con.execute(f"SELECT unit_id, {metric} AS v FROM mart_trend WHERE unit_type='adm_dong' AND "
                     "metric='sales' AND yyyymm=?", [month]).df()
    con.close()
    return dict(zip(df["unit_id"], df["v"]))


@st.cache_data
def h3_heat(res: int = 7) -> dict:
    ctx, _ = load_engine()
    par = [h3.cell_to_parent(c, res) for c in ctx.cells["h3_id"]]
    agg = ctx.cells.assign(p=par).groupby("p")["households"].sum()
    feats = [{"type": "Feature", "properties": {"hh": float(v)},
              "geometry": {"type": "Polygon", "coordinates": [[(lng, lat) for lat, lng in h3.cell_to_boundary(c)]]}}
             for c, v in agg.items()]
    return {"type": "FeatureCollection", "features": feats, "max": float(agg.max())}


@st.cache_data
def trade_area_geojson() -> dict:
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    con = duckdb.connect(str(DB_PATH), read_only=True)
    ta = con.execute("SELECT * FROM dim_trade_area").df()
    cells = con.execute("SELECT * FROM trade_area_cells").df()
    con.close()
    feats = []
    for tid, g in cells.groupby("ta_id"):
        poly = unary_union([Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(c)]) for c in g["h3_id"]])
        row = ta[ta["ta_id"] == tid].iloc[0]
        feats.append({"type": "Feature", "geometry": mapping(poly),
                      "properties": {"name": row["ta_name"], "type": row["ta_type"]}})
    return {"type": "FeatureCollection", "features": feats}


@st.cache_data(show_spinner=False, max_entries=64)
def run_prediction(lat, lon, radii, polygon, category, area, brand):
    _, pred = load_engine()
    spec = AreaSpec(lat, lon, tuple(radii), [tuple(p) for p in polygon] if polygon else None)
    return pred.predict(spec, category, area, brand)


@st.cache_data
def events_table() -> pd.DataFrame:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    ev = con.execute("""SELECT e.*, s.name, s.brand, s.category, s.floor_area_m2, s.lat, s.lon, s.adm_cd,
                        d.sigungu_nm, d.adm_nm FROM event e JOIN dim_store s USING(store_id)
                        LEFT JOIN dim_admin_dong d ON s.adm_cd = d.adm_cd ORDER BY e.event_dt""").df()
    con.close()
    return ev


def db_write(sql: str, params=None):
    con = duckdb.connect(str(DB_PATH))
    try:
        con.execute(sql, params or [])
    finally:
        con.close()


def db_read(sql: str, params=None) -> pd.DataFrame:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        return con.execute(sql, params or []).df()
    finally:
        con.close()


# ── 상태 (공유 URL 복원) ────────────────────────────────────────────

ss = st.session_state
if "init" not in ss:
    qp = st.query_params
    ss.init = True
    ss.site = None
    ss.polygon = None
    ss.last_click = None
    ss.radii = (1.0, 2.0, 3.0)
    ss.category = "SSM"
    ss.area = FORMAT_AREA["SSM"]
    ss.brand = "(없음)"
    if "lat" in qp and "lon" in qp:
        try:
            ss.site = (float(qp["lat"]), float(qp["lon"]))
            if "r" in qp:
                ss.radii = tuple(float(x) for x in qp["r"].split(","))
            if qp.get("fmt") in FORMAT_AREA:
                ss.category = qp["fmt"]
            if "area" in qp:
                ss.area = float(qp["area"])
            if "brand" in qp:
                ss.brand = qp["brand"]
            if "poly" in qp:
                ss.polygon = json.loads(qp["poly"])
        except (ValueError, json.JSONDecodeError):
            st.warning("공유 URL 파라미터를 읽지 못했어요.")

ctx, predictor = load_engine()
meta_model = predictor.meta


# ── 사이드바 ──────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("### 출점·상권분석 POC")
    if ctx.meta["data_mode"] == "synthetic":
        st.error("**합성(가짜) 데이터** 모드예요. 숫자는 파이프라인 검증용이며 실제 상권과 무관해요.")
    st.caption(f"지역: {SET.region_info['name']} · 데이터 {ctx.meta['period_start']}~{ctx.meta['period_end']}")

    st.markdown("**후보 점포**")
    cats = list(FORMAT_AREA)
    cat = st.selectbox("포맷", cats, index=cats.index(ss.category))
    if cat != ss.category:
        ss.category, ss.area = cat, FORMAT_AREA[cat]
    ss.area = st.number_input("매장면적(㎡)", 50.0, 30_000.0, float(ss.area), step=50.0)
    big_brands = sorted(ctx.stores.loc[ctx.stores["category"].isin(["대형마트", "SSM"]), "brand"].unique())
    opts = ["(없음)"] + big_brands
    ss.brand = st.selectbox("자사 브랜드 (잠식 분석)", opts, index=opts.index(ss.brand) if ss.brand in opts else 0)

    st.markdown("**상권 설정**")
    mode = st.radio("상권 방식", ["반경", "그린 다각형", "isochrone(근사)"], horizontal=True,
                    index=1 if ss.polygon else 0)
    if mode == "반경":
        r1 = st.slider("1차 반경(km)", 0.3, 3.0, float(ss.radii[0]), 0.1)
        r2 = st.slider("2차 반경(km)", r1 + 0.1, 4.0, max(float(ss.radii[1]), r1 + 0.1), 0.1)
        r3 = st.slider("3차 반경(km)", r2 + 0.1, SET.section("trade_area")["max_radius_km"],
                       max(float(ss.radii[2]), r2 + 0.1), 0.1)
        ss.radii = (r1, r2, r3)
        ss.polygon = None
    elif mode == "isochrone(근사)":
        iso = st.radio("이동수단", ["차량 10분", "도보 10분"], horizontal=True)
        ss.radii = (1.0, 2.0, 3.0) if iso == "차량 10분" else (0.3, 0.5, 0.7)
        st.caption("OSMnx 도로망 isochrone 대신 평균 속도 기반 반경으로 근사했어요 "
                   "(차량 10분 ≈ 3km, 도보 10분 ≈ 0.7km).")
        ss.polygon = None
    else:
        if ss.polygon:
            st.success(f"그린 다각형 사용 중 (꼭짓점 {len(ss.polygon)}개). 2차/3차 = 바깥 1km/2km")
            if st.button("다각형 해제"):
                ss.polygon = None
                st.rerun()
        else:
            st.info("지도 왼쪽 그리기 도구(⬟)로 다각형을 그린 뒤 '이 영역을 상권으로 사용'을 누르세요.")

    st.markdown("**테마 레이어**")
    layer_opts = ["행정동 소비 단계구분도", "매출 증감 분포도", "H3 세대 히트맵", "경쟁점(대형 포맷)", "자사점",
                  "아파트 단지(상권 내)", "상권 폴리곤(S1)", "유사점포 TOP10", "지적편집도(VWorld)"]
    layers = st.multiselect("레이어", layer_opts, default=["경쟁점(대형 포맷)", "자사점", "유사점포 TOP10"],
                            label_visibility="collapsed")
    t_metric, t_month = "l3m_yoy", ctx.months[-1]
    if "매출 증감 분포도" in layers:
        mopts = ["mom", "l3m_vs_p3m", "yoy", "l3m_yoy", "rel_yoy"]
        t_metric = st.selectbox("증감 지표", mopts, index=3, format_func=lambda k: METRIC_LABELS[k])
        t_month = st.select_slider("기준월", options=ctx.months[12:], value=ctx.months[-1])
    vworld_key = env("VWORLD_KEY")
    if "지적편집도(VWorld)" in layers and not vworld_key:
        st.caption("`.env`에 VWORLD_KEY가 없어 지적편집도를 표시할 수 없어요.")

    with st.expander("좌표 직접 입력"):
        lat_in = st.number_input("위도", value=ss.site[0] if ss.site else 37.27, format="%.5f")
        lon_in = st.number_input("경도", value=ss.site[1] if ss.site else 127.03, format="%.5f")
        if st.button("이 좌표로 분석"):
            ss.site = (lat_in, lon_in)
            st.rerun()

tab_map, tab_cmp, tab_ev, tab_info = st.tabs(["출점 분석", "후보지 비교", "효과 측정", "데이터·모델"])


# ── 지도 ──────────────────────────────────────────────────────────

def build_map(result: dict | None) -> folium.Map:
    center = ss.site or SET.region_info["center"]
    m = folium.Map(location=center, zoom_start=13 if ss.site else SET.region_info["zoom"],
                   tiles="OpenStreetMap", control_scale=True)
    gj = dong_geojson()
    if "행정동 소비 단계구분도" in layers:
        vals = np.array([f["properties"]["sales"] for f in gj["features"]])
        bins = list(np.quantile(vals[vals > 0], [0, .2, .4, .6, .8, 1.0]))
        cmap = cm.StepColormap(["#fff5eb", "#fdd0a2", "#fd8d3c", "#e6550d", "#a63603"], index=bins,
                               vmin=bins[0], vmax=bins[-1], caption="행정동 마트·슈퍼 카드매출(월평균, 원)")
        folium.GeoJson(gj, name="행정동 소비 단계구분도", style_function=lambda f: {
            "fillColor": cmap(f["properties"]["sales"]) if f["properties"]["sales"] > 0 else "#f0f0f0",
            "color": "#999", "weight": 0.4, "fillOpacity": 0.55},
            tooltip=folium.GeoJsonTooltip(["name", "sales"], ["행정동", "월평균 매출"], localize=True)).add_to(m)
        cmap.add_to(m)
    if "매출 증감 분포도" in layers:
        tv = trend_values(t_metric, t_month)
        arr = np.array([v for v in tv.values() if v is not None and not np.isnan(v)])
        lim = float(np.quantile(np.abs(arr), 0.95)) if len(arr) else 0.1
        dmap = cm.LinearColormap([DOWN, "#f7f7f7", UP], vmin=-lim, vmax=lim,
                                 caption=f"{METRIC_LABELS[t_metric]} · {t_month} (+ 성장 / − 감소)")
        gj2 = json.loads(json.dumps(gj))
        for f in gj2["features"]:
            v = tv.get(f["properties"]["adm_cd"])
            f["properties"]["tv"] = None if v is None or np.isnan(v) else float(v)
            f["properties"]["tv_txt"] = "데이터 부족" if f["properties"]["tv"] is None else f"{v * 100:+.1f}%"
        folium.GeoJson(gj2, name="매출 증감 분포도", style_function=lambda f: {
            "fillColor": "#dddddd" if f["properties"]["tv"] is None else dmap(max(-lim, min(lim, f["properties"]["tv"]))),
            "color": "#888", "weight": 0.4, "fillOpacity": 0.7},
            tooltip=folium.GeoJsonTooltip(["name", "tv_txt"], ["행정동", METRIC_LABELS[t_metric]])).add_to(m)
        dmap.add_to(m)
    if "H3 세대 히트맵" in layers:
        hg = h3_heat()
        hmap = cm.LinearColormap(["#ffffcc", "#41b6c4", "#253494"], vmin=0, vmax=hg["max"], caption="세대수 (H3 res7)")
        folium.GeoJson({"type": "FeatureCollection", "features": hg["features"]}, name="H3 세대 히트맵",
                       style_function=lambda f: {"fillColor": hmap(f["properties"]["hh"]), "weight": 0,
                                                 "fillOpacity": 0.55}).add_to(m)
    if "상권 폴리곤(S1)" in layers:
        folium.GeoJson(trade_area_geojson(), name="상권 폴리곤(S1)",
                       style_function=lambda f: {"color": "#ff6f00", "weight": 1.5, "fillOpacity": 0.1},
                       tooltip=folium.GeoJsonTooltip(["name", "type"], ["상권", "유형"])).add_to(m)
    if "지적편집도(VWorld)" in layers and vworld_key:
        folium.WmsTileLayer(url="https://api.vworld.kr/req/wms", layers="lp_pa_cbnd_bubun,lp_pa_cbnd_bonbun",
                            styles="lp_pa_cbnd_bubun_line,lp_pa_cbnd_bonbun_line", fmt="image/png", transparent=True,
                            version="1.3.0", name="지적편집도(VWorld)", overlay=True, key=vworld_key,
                            domain=env("VWORLD_DOMAIN", "localhost")).add_to(m)
    act = ctx.active_mask()
    if "경쟁점(대형 포맷)" in layers:
        fg = folium.FeatureGroup(name="경쟁점(대형 포맷)")
        big = ctx.stores[act & ctx.stores["category"].isin(["대형마트", "SSM", "식자재마트"]).to_numpy()]
        if ss.brand != "(없음)":
            big = big[big["brand"] != ss.brand]
        for _, s in big.iterrows():
            folium.CircleMarker([s["lat"], s["lon"]], radius={"대형마트": 7, "SSM": 5}.get(s["category"], 4),
                                color=CAT_COLOR[s["category"]], fill=True, fill_opacity=0.8, weight=1,
                                tooltip=f"{s['name']} ({s['category']}, {s['floor_area_m2']:,.0f}㎡)").add_to(fg)
        fg.add_to(m)
    if "자사점" in layers and ss.brand != "(없음)":
        fg = folium.FeatureGroup(name="자사점")
        own = ctx.stores[act & (ctx.stores["brand"] == ss.brand).to_numpy()]
        for _, s in own.iterrows():
            folium.CircleMarker([s["lat"], s["lon"]], radius=8, color="#0f7d45", weight=3, fill=True,
                                fill_color="#ffffff", fill_opacity=1, tooltip=f"자사점 {s['name']}").add_to(fg)
        fg.add_to(m)
    if result is not None:
        summ = result["summary"]
        if "아파트 단지(상권 내)" in layers:
            fg = folium.FeatureGroup(name="아파트 단지")
            for _, a in summ["apt"].head(150).iterrows():
                folium.CircleMarker([a["lat"], a["lon"]], radius=2 + np.sqrt(a["households"]) / 12, color="#2e7d32",
                                    fill=True, fill_opacity=0.5, weight=0.5,
                                    tooltip=f"{a['name']} {a['households']:,}세대 ({a['상태']} {a['입주년도']})").add_to(fg)
            fg.add_to(m)
        small = summ["competitors"][summ["competitors"]["category"].isin(["슈퍼", "편의점"])].head(300)
        fg = folium.FeatureGroup(name="슈퍼·편의점(상권 내)", show=False)
        for _, s in small.iterrows():
            folium.CircleMarker([s["lat"], s["lon"]], radius=2.5, color=CAT_COLOR[s["category"]], weight=1,
                                fill=True, tooltip=f"{s['name']} ({s['category']})").add_to(fg)
        fg.add_to(m)
        if "유사점포 TOP10" in layers:
            fg = folium.FeatureGroup(name="유사점포 TOP10")
            for i, (_, a) in enumerate(result["analog"]["table"].iterrows(), 1):
                folium.Marker([a["lat"], a["lon"]], tooltip=f"유사 #{i} {a['category']} {eok(a['label'])}/월",
                              icon=folium.DivIcon(html=f"<div style='background:#0f7d45;color:#fff;border-radius:50%;"
                                                       f"width:20px;height:20px;text-align:center;font-size:11px;"
                                                       f"line-height:20px;font-weight:700'>{i}</div>")).add_to(fg)
            fg.add_to(m)
        # 상권
        if ss.polygon:
            folium.Polygon(ss.polygon, color="#2b2622", weight=2.5, fill=True, fill_opacity=0.08,
                           tooltip="1차 상권 (그린 다각형)").add_to(m)
        else:
            for r, c, w in zip(ss.radii[::-1], ["#a29c99", "#655c58", "#2b2622"], [1, 1.5, 2.5]):
                folium.Circle(ss.site, radius=r * 1000, color=c, weight=w, fill=False,
                              tooltip=f"{ss.radii.index(r) + 1}차 상권 {r}km").add_to(m)
        folium.Marker(ss.site, tooltip="후보지", icon=folium.Icon(color="black", icon="map-marker")).add_to(m)
    Draw(export=False, position="topleft",
         draw_options={"polyline": {"shapeOptions": {"color": "#ff5722"}}, "polygon": True, "circle": True,
                       "rectangle": False, "marker": False, "circlemarker": False}).add_to(m)
    MeasureControl(position="topleft", primary_length_unit="meters", primary_area_unit="sqmeters").add_to(m)
    Fullscreen(position="topleft").add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    return m


def handle_map_output(out: dict | None):
    if not out:
        return
    click = out.get("last_clicked")
    if click and click != ss.last_click:
        ss.last_click = click
        # 다각형 모드에서는 클릭이 그리기 꼭짓점이라 후보지를 옮기지 않는다
        if not ss.polygon and mode != "그린 다각형":
            ss.site = (round(click["lat"], 6), round(click["lng"], 6))
            st.rerun()
    drawing = out.get("last_active_drawing")
    if not drawing:
        return
    g = drawing.get("geometry", {})
    if g.get("type") == "Polygon":
        ring = [(lat, lng) for lng, lat in g["coordinates"][0]]
        from shapely.geometry import Polygon

        from slp.geo.proj import to_xy_km
        xy = to_xy_km([p[0] for p in ring], [p[1] for p in ring], ctx.ref_lat)
        area_m2 = Polygon(xy).area * 1e6
        st.info(f"다각형 면적: {area_m2:,.0f}㎡ ({area_m2 / 1e6:.2f}㎢)")
        if st.button("이 영역을 상권으로 사용", type="primary"):
            ss.polygon = ring[:-1]
            c = Polygon([(p[1], p[0]) for p in ring]).centroid
            ss.site = (c.y, c.x)
            st.rerun()
    elif g.get("type") == "LineString":
        pts = g["coordinates"]
        d = sum(float(haversine_km(a[1], a[0], b[1], b[0])) for a, b in zip(pts[:-1], pts[1:]))
        st.info(f"거리 측정: {d * 1000:,.0f} m")
    elif g.get("type") == "Point" and drawing.get("properties", {}).get("radius"):
        r = drawing["properties"]["radius"] / 1000
        st.info(f"그린 원: 반경 {r:.2f} km")
        if st.button("이 원을 상권으로 사용 (1/2/3차 = 1/3, 2/3, 전체)", type="primary"):
            ss.site = (g["coordinates"][1], g["coordinates"][0])
            ss.radii = (round(r / 3, 2), round(2 * r / 3, 2), round(r, 2))
            ss.polygon = None
            st.rerun()


# ── 결과 패널 ─────────────────────────────────────────────────────

def pct(v, digits=1, arrow=True) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "<span style='color:#999'>데이터 부족</span>"
    color = UP if v > 0 else DOWN if v < 0 else "#555"
    a = ("▲" if v > 0 else "▼" if v < 0 else "") if arrow else ""
    return f"<span style='color:{color}'>{a}{v * 100:+.{digits}f}%</span>"


def metric_block(title, p50, p10, p90, fmt, unit=""):
    st.markdown(f"<div class='kpi'><div class='sub-num'>{title}</div><div class='big-num'>{fmt(p50)}{unit}</div>"
                f"<div class='sub-num'>P10 {fmt(p10)} ~ P90 {fmt(p90)}</div></div>", unsafe_allow_html=True)


def site_desc() -> str:
    if ss.polygon:
        return "그린 다각형 (+1km/+2km)"
    return " / ".join(f"{r:g}km" for r in ss.radii)


def render_panel(r: dict):
    summ = r["summary"]
    lat, lon = ss.site
    st.markdown(f"#### {summ['address']}")
    st.caption(f"용도지역 **{summ['zoning']}** · ({lat:.5f}, {lon:.5f}) · 상권 {site_desc()} · "
               f"[카카오 로드뷰](https://map.kakao.com/link/roadview/{lat},{lon}) · "
               f"[네이버 지도](https://map.naver.com/p?c={lon},{lat},17,0,0,0,dh)")
    b = r["trend"]["badge"]
    badge_html = f"<span class='badge b-{b['badge'].split()[0]}'>{b['badge']}</span>" + "".join(
        f"<span class='badge b-flag'>{f}</span>" for f in b.get("flags", []))
    if b.get("l3m_yoy") is not None:
        badge_html += f" <span class='sub-num'>L3M YoY {pct(b['l3m_yoy'])} · 상대성장 {pct(b['rel'])}</span>"
    st.markdown(badge_html, unsafe_allow_html=True)

    c1, c2 = st.columns(2)
    with c1:
        s = r["sales_m"]
        metric_block("예상 매출 (월)", s["p50"], s["p10"], s["p90"], eok)
        st.caption(f"연 {eok(r['sales_y']['p50'])} · 1년 후(추세 연장) {eok(r['trend_1y_p50'])}")
    with c2:
        t = r["txn_d"]
        metric_block("예상 객수 (일)", t["p50"], t["p10"], t["p90"], fmt_num, "명")
        st.caption(f"월 {fmt_num(r['txn_m']['p50'])}명 · 카드 결제건수 기반 대용치")
    c3, c4 = st.columns(2)
    with c3:
        bk = r["basket"]
        metric_block("객단가", bk["p50"], bk["p10"], bk["p90"], fmt_num, "원")
    with c4:
        if ss.brand != "(없음)":
            st.markdown(f"<div class='kpi'><div class='sub-num'>잠식 후 순증 (월)</div><div class='big-num'>"
                        f"{eok(r['net_m'])}</div><div class='sub-num'>잠식 {eok(r['cannibal_m'])} "
                        f"({r['huff']['cannibal_rate'] * 100:.1f}%) · {ss.brand}</div></div>", unsafe_allow_html=True)
        else:
            st.markdown("<div class='kpi'><div class='sub-num'>잠식 후 순증</div><div class='sub-num'>사이드바에서 "
                        "자사 브랜드를 지정하면 계산돼요</div></div>", unsafe_allow_html=True)
    cmp = pd.DataFrame({"방법": ["ML (LightGBM 분위수)", "유사점포법 (TOP10)", "Huff 모델"],
                        "P50 (월)": [eok(r["ml"]["p50"]), eok(r["analog"]["p50"]), eok(r["huff"]["new_sales"])],
                        "범위": [f"{eok(r['ml']['p10'])} ~ {eok(r['ml']['p90'])}",
                               f"{eok(r['analog']['p10'])} ~ {eok(r['analog']['p90'])}", "-"]})
    st.dataframe(cmp, hide_index=True, width="stretch")

    st.markdown("**상권 요약** (1차 / 2차 / 3차)")
    sd = summary_display(summ["summary"])
    show = ["총세대수", "총인구", "1인가구 비율", "30~50대 비율", "최근 3년 세대 증감", "아파트 세대 비중",
            "향후 입주 예정 세대", "아파트 중위가격(만원)", "세대당 소비(월)", "종사자 수", "대형마트 수", "SSM 수",
            "식자재마트 수", "슈퍼 수", "편의점 수"]
    st.dataframe(sd.loc[show], width="stretch", height=330)
    nb = summ["nearest_big"]
    if len(nb):
        n0 = nb.iloc[0]
        st.caption(f"가장 가까운 대형 경쟁점: **{n0['name']}** ({n0['category']}, {n0['floor_area_m2']:,.0f}㎡, "
                   f"{n0['거리(km)']:.2f}km)")
    apt = summ["apt"].head(5)
    if len(apt):
        st.markdown("**아파트 단지 TOP5 (세대수)**")
        st.dataframe(apt[["name", "households", "입주년도", "상태", "차수", "거리(km)"]].rename(
            columns={"name": "단지명", "households": "세대수"}).style.format({"거리(km)": "{:.2f}"}),
            hide_index=True, width="stretch")


def render_detail_tabs(r: dict):
    t1, t2, t3, t4, t5, t6 = st.tabs(["추세", "시간대·요일", "SHAP", "유사점포", "잠식", "경쟁점·단지"])
    with t1:
        tr = r["trend"]
        whole = tr["series"].get("전체")
        if whole:
            s = whole["sales"]
            fig = go.Figure()
            fig.add_scatter(x=s.index, y=s["value"] / 1e8, name="상권 매출(추정)", line=dict(color="#a29c99", width=1.5))
            fig.add_scatter(x=s.index, y=s["ma3"] / 1e8, name="3MMA", line=dict(color="#2b2622", width=2.5))
            fig.add_scatter(x=s.index, y=s["value"].shift(12) / 1e8, name="전년 동월",
                            line=dict(color="#90a4ae", dash="dot"))
            fig.update_layout(height=330, margin=dict(l=10, r=10, t=40, b=10), yaxis_title="억원/월",
                              legend=dict(orientation="h", y=-0.15), title="상권 마트·슈퍼 매출 (행정동 안분 합)")
            st.plotly_chart(fig, width="stretch")
        tb = tr["table"].copy()
        cols = ["mom", "mom2", "l3m_vs_p3m", "yoy", "l3m_yoy", "rel_yoy"]
        html = "<table class='trend-table'><tr><th>상권</th><th>지표</th>" + "".join(
            f"<th>{METRIC_LABELS.get(c, c).split(' (')[0]}</th>" for c in cols) + "</tr>"
        for _, row in tb.iterrows():
            if row["지표"].startswith("경쟁점"):
                v = row["yoy"]
                html += (f"<tr><td>{row['상권']}</td><td>{row['지표']}</td><td colspan=6>"
                         f"{int(v):+d}개 (개점 {tr['competitors_12m']['open']} / 폐점 "
                         f"{tr['competitors_12m']['close']})</td></tr>")
                continue
            html += f"<tr><td>{row['상권']}</td><td>{row['지표']}</td>" + "".join(
                "<td>-</td>" if (c == "rel_yoy" and row["지표"] != "매출") else f"<td>{pct(row.get(c))}</td>"
                for c in cols) + "</tr>"
        st.markdown(html + "</table>", unsafe_allow_html=True)
        st.caption(f"MoM은 명절·일수 영향이 커서 참고만. 판단은 L3M YoY와 상대성장(경기도 L3M YoY "
                   f"{tr['market_l3m_yoy'] * 100:+.1f}% 대비). 객수·객단가는 S3 기간만 있어 YoY가 짧아요. "
                   f"명목 기준(물가 미보정).")
    with t2:
        prof = r["profile"]
        if prof["hour"] is not None:
            p50 = r["sales_m"]["p50"]
            c1, c2 = st.columns(2)
            with c1:
                fig = go.Figure(go.Bar(x=prof["hour"].index, y=prof["hour"].to_numpy() * p50 / 1e8,
                                       marker_color="#2b2622", text=[f"{v * 100:.0f}%" for v in prof["hour"]]))
                fig.update_layout(height=280, title="시간대별 예상 매출(월, 억)", margin=dict(l=10, r=10, t=40, b=10))
                st.plotly_chart(fig, width="stretch")
            with c2:
                fig = go.Figure(go.Bar(x=prof["weekday"].index, y=prof["weekday"].to_numpy() * p50 / 1e8,
                                       marker_color="#0f7d45", text=[f"{v * 100:.0f}%" for v in prof["weekday"]]))
                fig.update_layout(height=280, title="요일별 예상 매출(월, 억)", margin=dict(l=10, r=10, t=40, b=10))
                st.plotly_chart(fig, width="stretch")
            st.caption(f"S3 카드 소비 {prof['period'][0]}~{prof['period'][1]}, 1·2차 상권 행정동 가중 비중 × P50 매출.")
        else:
            st.info("주변 행정동에 S3 데이터가 없어요.")
    with t3:
        from slp.features.site import FEATURE_LABELS
        sh = r["ml"]["shap"].head(12)[::-1]
        fig = go.Figure(go.Bar(x=sh.to_numpy(), y=[FEATURE_LABELS.get(k, k) for k in sh.index], orientation="h",
                               marker_color=[UP if v > 0 else DOWN for v in sh.to_numpy()]))
        fig.update_layout(height=380, margin=dict(l=10, r=10, t=30, b=10), title="P50 예측 기여도 (log 매출 기준)")
        st.plotly_chart(fig, width="stretch")
        st.caption("값이 +면 예상 매출을 올린 변수, −면 낮춘 변수. 매장면적 효과의 기본분(α·log 면적)은 모델 "
                   "타깃 오프셋에 들어가서 여기 기여도에는 나머지만 보여요.")
    with t4:
        a = r["analog"]["table"].copy()
        a.insert(0, "#", range(1, len(a) + 1))
        st.dataframe(a[["#", "store_id", "category", "brand", "floor_area_m2", "similarity", "label", "adj_sales"]]
                     .rename(columns={"floor_area_m2": "면적㎡", "similarity": "유사도", "label": "추정매출(월)",
                                      "adj_sales": "면적보정 매출"})
                     .style.format({"유사도": "{:.3f}", "추정매출(월)": eok, "면적보정 매출": eok, "면적㎡": "{:,.0f}"}),
                     hide_index=True, width="stretch")
        st.caption("지도의 주황 번호 마커가 유사점포 위치예요. 표준화 피처(세대·수요·경쟁·면적) 유클리드 거리 기준, "
                   "같은 포맷만 비교.")
    with t5:
        hf = r["huff"]
        if ss.brand == "(없음)":
            st.info("사이드바에서 자사 브랜드를 지정하면 기존 자사점 잠식을 계산해요. 아래는 전체 경쟁점 영향이에요.")
        c1, c2, c3 = st.columns(3)
        c1.metric("신규점 매출 (Huff, 월)", eok(hf["new_sales"]))
        c2.metric("자사점 잠식액 (월)", eok(hf["own_cannibal"]))
        c3.metric("순증 (Huff, 월)", eok(hf["net_gain"]))
        tab = hf.get("table")
        if tab is not None and len(tab):
            st.dataframe(tab[["name", "brand", "category", "거리(km)", "base_sales", "loss", "loss_rate"]].head(20)
                         .rename(columns={"base_sales": "기존 추정매출", "loss": "감소액", "loss_rate": "감소율"})
                         .style.format({"거리(km)": "{:.2f}", "기존 추정매출": eok, "감소액": eok,
                                        "감소율": "{:.1%}"}), hide_index=True, width="stretch")
        st.caption(f"Huff λ={predictor.huff.lam:.2f}, α={predictor.huff.alpha:.2f} (행정동 매출 합계로 보정). "
                   f"순증 = 총매출 − 자사점 잠식액. 결과 패널의 잠식액은 Huff 잠식률을 ML P50에 적용한 값.")
    with t6:
        comp = r["summary"]["competitors"]
        st.dataframe(comp[["name", "brand", "category", "floor_area_m2", "차수", "거리(km)"]].head(200)
                     .rename(columns={"floor_area_m2": "면적㎡"}).style.format({"거리(km)": "{:.2f}", "면적㎡": "{:,.0f}"}),
                     hide_index=True, width="stretch", height=260)
        ap = r["summary"]["apt"]
        st.dataframe(ap[["name", "households", "입주년도", "상태", "차수", "거리(km)"]].rename(
            columns={"name": "단지명", "households": "세대수"}).style.format({"거리(km)": "{:.2f}"}),
            hide_index=True, width="stretch", height=260)


def render_actions(r: dict):
    site = {"lat": ss.site[0], "lon": ss.site[1], "category": ss.category, "area_m2": ss.area,
            "brand": None if ss.brand == "(없음)" else ss.brand, "area_desc": site_desc()}
    st.markdown("**저장 · 다운로드 · 인쇄 · 공유**")
    with st.form("save", clear_on_submit=True):
        c1, c2 = st.columns([1, 2])
        name = c1.text_input("후보지 이름", value=f"{r['summary']['address']} {ss.category}")
        memo = c2.text_input("메모")
        if st.form_submit_button("후보지 저장"):
            save_site(r, site, name, memo)
            st.success("저장했어요. [후보지 비교] 탭에서 볼 수 있어요.")
    c1, c2, c3, c4 = st.columns(4)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    c1.download_button("PDF 리포트 받기", pdf_report(r, site), f"후보지_{stamp}.pdf", "application/pdf")
    c2.download_button("Excel 받기", excel_report(r, site), f"후보지_{stamp}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    c3.download_button("상권요약 CSV 받기", r["summary"]["summary"].to_csv().encode("utf-8-sig"),
                       f"상권요약_{stamp}.csv", "text/csv")
    with c4:
        st.iframe("<button onclick='window.parent.print()' style='padding:6px 12px;border:1px solid #ccc;"
                  "border-radius:4px;background:#f4f0ee;cursor:pointer;font:500 14px Geist,Pretendard,sans-serif;height:40px'>인쇄하기</button>", height=42)
    qp = {"lat": f"{ss.site[0]:.6f}", "lon": f"{ss.site[1]:.6f}", "r": ",".join(f"{x:g}" for x in ss.radii),
          "fmt": ss.category, "area": f"{ss.area:g}"}
    if ss.brand != "(없음)":
        qp["brand"] = ss.brand
    if ss.polygon:
        qp["poly"] = json.dumps([[round(a, 6), round(b, 6)] for a, b in ss.polygon])
    st.query_params.update(qp)
    url = "http://localhost:8501/?" + "&".join(f"{k}={v}" for k, v in qp.items())
    st.code(url, language=None)
    st.caption("위 공유 URL로 열면 같은 후보지·상권·설정이 복원돼요 (로컬 실행 기준).")


def save_site(r: dict, site: dict, name: str, memo: str):
    sid = uuid.uuid4().hex[:10]
    now = datetime.now()
    db_write("INSERT INTO candidate_site VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
             [sid, name, site["lat"], site["lon"], site["brand"], site["category"], site["area_m2"],
              "polygon" if ss.polygon else "radius", json.dumps(ss.polygon) if ss.polygon else None,
              json.dumps(list(ss.radii)), memo, now])
    rows = [("ml", "sales", "M", r["sales_m"]), ("ml", "sales", "Y", r["sales_y"]), ("ml", "txn_cnt", "M", r["txn_m"]),
            ("s3", "basket", "M", r["basket"]),
            ("analog", "sales", "M", {k: r["analog"][k] for k in ("p10", "p50", "p90")}),
            ("huff", "sales", "M", {"p10": None, "p50": r["huff"]["new_sales"], "p90": None})]
    for model, metric, period, v in rows:
        db_write("INSERT INTO pred_result VALUES (?,?,?,?,?,?,?,?,?)",
                 [sid, model, metric, period, v["p10"], v["p50"], v["p90"],
                  r["cannibal_m"] if (model, metric, period) == ("ml", "sales", "M") else None, now])
    for dim in ("hour", "weekday"):
        if r["profile"][dim] is not None:
            for bucket, share in r["profile"][dim].items():
                db_write("INSERT INTO pred_profile VALUES (?,?,?,?)", [sid, dim, bucket, float(share)])
    summ = r["summary"]["summary"]
    payload = {"address": r["summary"]["address"], "sales_p50": r["sales_m"]["p50"], "sales_p10": r["sales_m"]["p10"],
               "sales_p90": r["sales_m"]["p90"], "txn_d": r["txn_d"]["p50"], "basket": r["basket"]["p50"],
               "net": r["net_m"], "cannibal_rate": r["huff"]["cannibal_rate"] if site["brand"] else None,
               "hh_t1": float(summ.loc["총세대수", "1차"]),
               "big_comp_t3": float(summ.loc[["대형마트 수", "SSM 수"]].sum().sum()),
               "badge": r["trend"]["badge"]["badge"], "area_desc": site["area_desc"]}
    db_write("INSERT INTO site_summary VALUES (?,?)", [sid, json.dumps(payload, ensure_ascii=False)])


# ── 탭 1: 출점 분석 ──────────────────────────────────────────────

with tab_map:
    result = None
    if ss.site:
        with st.spinner("상권 집계·예측 중..."):
            result = run_prediction(ss.site[0], ss.site[1], tuple(ss.radii),
                                    tuple(map(tuple, ss.polygon)) if ss.polygon else None,
                                    ss.category, float(ss.area), None if ss.brand == "(없음)" else ss.brand)
    col_map, col_panel = st.columns([1.35, 1])
    with col_map:
        out = st_folium(build_map(result), key="map", height=760, use_container_width=True,
                        returned_objects=["last_clicked", "last_active_drawing"])
        handle_map_output(out)
        if not ss.site:
            st.info("지도에서 후보지를 클릭하면 예상 매출과 상권 요약이 나와요.")
    with col_panel:
        if result:
            render_panel(result)
            st.caption(f"계산 {result['meta']['elapsed_sec']:.2f}초")
        else:
            st.markdown("#### 사용 방법")
            st.markdown("1. 지도에서 후보지를 클릭하세요. 반경 1/2/3차 상권이 그려져요.\n"
                        "2. 사이드바에서 포맷·면적·자사 브랜드·상권 방식을 바꿀 수 있어요.\n"
                        "3. 다각형 도구로 직접 상권을 그리면 그 영역으로 다시 계산해요.\n"
                        "4. 거리 도구로 경쟁점까지 거리를 재요.\n"
                        "5. 결과는 저장해서 [후보지 비교] 탭에서 나란히 비교해요.")
    if result:
        render_detail_tabs(result)
        render_actions(result)
        m = result["meta"]
        st.markdown(f"<div class='notice'>공공데이터·카드매출 기반 추정치. 현금·일부 간편결제는 빠질 수 있어요. "
                    f"데이터 기준 기간 {m['data_period'][0]}~{m['data_period'][1]} · 모델 타깃 기간 "
                    f"{m['label_period'][0]}~{m['label_period'][1]} · 학습 범위: {m['training_scope']}."
                    + (" <b>합성(가짜) 데이터 결과예요.</b>" if m["data_mode"] == "synthetic" else "")
                    + "</div>", unsafe_allow_html=True)


# ── 탭 2: 후보지 비교 (US-6) ─────────────────────────────────────

with tab_cmp:
    sites = db_read("SELECT c.site_id, c.name, c.category, c.area_m2, c.brand, c.lat, c.lon, c.memo, c.created_at, "
                    "s.payload FROM candidate_site c LEFT JOIN site_summary s USING(site_id) ORDER BY c.created_at")
    if sites.empty:
        st.info("저장한 후보지가 없어요. [출점 분석] 탭에서 '후보지 저장'을 누르세요.")
    else:
        pl = sites["payload"].apply(lambda x: json.loads(x) if x else {})
        tbl = pd.DataFrame({
            "이름": sites["name"], "포맷": sites["category"], "면적㎡": sites["area_m2"],
            "예상매출 P50(월)": pl.apply(lambda p: eok(p.get("sales_p50"))),
            "P10~P90": pl.apply(lambda p: f"{eok(p.get('sales_p10'))} ~ {eok(p.get('sales_p90'))}"),
            "객수(일)": pl.apply(lambda p: fmt_num(p.get("txn_d"))),
            "객단가": pl.apply(lambda p: fmt_num(p.get("basket"))),
            "순증(월)": pl.apply(lambda p: eok(p.get("net"))),
            "잠식률": pl.apply(lambda p: "-" if p.get("cannibal_rate") is None else f"{p['cannibal_rate']:.1%}"),
            "1차 세대수": pl.apply(lambda p: fmt_num(p.get("hh_t1"))),
            "대형 경쟁점(마트+SSM)": pl.apply(lambda p: fmt_num(p.get("big_comp_t3"))),
            "추세": pl.apply(lambda p: p.get("badge", "-")), "상권": pl.apply(lambda p: p.get("area_desc", "-")),
            "메모": sites["memo"],
        })
        st.dataframe(tbl, hide_index=True, width="stretch")
        p50 = pl.apply(lambda p: p.get("sales_p50") or 0) / 1e8
        fig = go.Figure(go.Bar(x=sites["name"], y=p50, error_y=dict(
            type="data", symmetric=False, array=pl.apply(lambda p: (p.get("sales_p90") or 0) / 1e8) - p50,
            arrayminus=p50 - pl.apply(lambda p: (p.get("sales_p10") or 0) / 1e8)), marker_color="#2b2622"))
        fig.update_layout(height=320, title="후보지별 예상 매출 (P50, P10~P90)", yaxis_title="억원/월",
                          margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig, width="stretch")
        c1, c2, c3 = st.columns([1, 1, 2])
        c1.download_button("비교표 CSV", tbl.to_csv(index=False).encode("utf-8-sig"), "후보지_비교.csv", "text/csv")
        pick = c2.selectbox("후보지 선택", sites["site_id"], format_func=lambda s: sites.set_index("site_id").at[s, "name"])
        b1, b2 = c3.columns(2)
        if b1.button("지도에서 열기"):
            row = sites.set_index("site_id").loc[pick]
            ss.site, ss.category, ss.area = (row["lat"], row["lon"]), row["category"], row["area_m2"]
            ss.brand = row["brand"] or "(없음)"
            st.rerun()
        if b2.button("삭제"):
            for t in ("candidate_site", "pred_result", "pred_profile", "site_summary"):
                db_write(f"DELETE FROM {t} WHERE site_id = ?", [pick])
            st.rerun()


# ── 탭 3: 효과 측정 (F4) ─────────────────────────────────────────

with tab_ev:
    ev = events_table()
    st.markdown("#### 대형마트·SSM 개점/폐점 → 주변 행정동 마트·슈퍼 카드매출 순효과")
    c1, c2 = st.columns([2, 1])
    label = lambda i: (f"{ev.at[i, 'event_dt']:%Y-%m-%d} · {'개점' if ev.at[i, 'event_type'] == 'open' else '폐점'} · "
                       f"{ev.at[i, 'category']} · {ev.at[i, 'name']} ({ev.at[i, 'sigungu_nm']} {ev.at[i, 'adm_nm']})")
    idx = c1.selectbox(f"이벤트 ({len(ev)}건, G6 인허가 기준)", ev.index, format_func=label)
    cs = SET.section("causal")
    with c2:
        tmode = st.radio("처치군", ["반경 내 행정동 전체(순효과)", "점포 소재 행정동만"], horizontal=False)
    c3, c4, c5, c6 = st.columns(4)
    trad = c3.number_input("처치 반경(km)", 0.5, 5.0, float(cs["treat_radius_km"]), 0.5)
    buf = c4.number_input("대조군 제외 버퍼(km)", 2.0, 15.0, float(cs["control_buffer_km"]), 1.0)
    pre = c5.number_input("사전 개월", 6, 24, int(cs["pre_months"]))
    post = c6.number_input("사후 개월", 6, 24, int(cs["post_months"]))
    if st.button("효과 측정 실행", type="primary"):
        e = ev.loc[idx]
        try:
            with st.spinner("DiD 이벤트 스터디 · 합성통제 · 위약검정 계산 중..."):
                p = build_panel(e, ctx.dongs, ctx.dong_sales, ev, trad, buf, int(pre), int(post),
                                host_only=tmode.startswith("점포"))
                es, att, sc = event_study(p["panel"]), did_att(p["panel"]), synth_control(p["panel"])
            ss.ev_result = {"p": p, "es": es, "att": att, "sc": sc, "event": e.to_dict()}
        except ValueError as x:
            st.error(f"분석 불가: {x}")
            ss.ev_result = None
    res = ss.get("ev_result")
    if res:
        p, es, att, sc = res["p"], res["es"], res["att"], res["sc"]
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("DiD 순효과", f"{att['effect_pct'] * 100:+.1f}%",
                  f"95% CI {att['ci_pct'][0] * 100:+.1f}% ~ {att['ci_pct'][1] * 100:+.1f}%", delta_color="off")
        k2.metric("합성통제 효과", f"{sc['effect_pct'] * 100:+.1f}%",
                  f"근사 CI {sc['ci_pct'][0] * 100:+.1f}% ~ {sc['ci_pct'][1] * 100:+.1f}%", delta_color="off")
        pt = es["pretrend"]
        k3.metric("평행추세 사전검정", "통과" if pt["pass"] else "기각",
                  f"기울기 p={pt['pvalue']:.3f}", delta_color="normal" if pt["pass"] else "inverse")
        k4.metric("위약검정 p값 (합성통제)", f"{sc['pvalue']:.3f}", f"위약 {sc['n_placebo']}개", delta_color="off")
        if es.get("warning"):
            st.warning(es["warning"])
        if not pt["pass"]:
            st.warning("사전기간에 처치군과 대조군 추세가 달라요 (평행추세 가정 위반 가능). 신도시 입주 등 인구 급변 "
                       "지역이면 DiD 결과를 그대로 믿기 어려워요. 합성통제 사전 적합도와 함께 보세요.")
        c1, c2 = st.columns(2)
        with c1:
            co = es["coefs"]
            fig = go.Figure()
            fig.add_scatter(x=co["rel"], y=(np.exp(co["coef"]) - 1) * 100, mode="markers+lines", name="효과",
                            line=dict(color="#37474f"),
                            error_y=dict(type="data", symmetric=False, array=(np.exp(co["hi"]) - np.exp(co["coef"])) * 100,
                                         arrayminus=(np.exp(co["coef"]) - np.exp(co["lo"])) * 100))
            fig.add_hline(y=0, line_dash="dot")
            fig.add_vline(x=-0.5, line_color=UP, line_dash="dash")
            fig.update_layout(height=340, title="DiD 이벤트 스터디 (월별 동적 효과, 기준 -1개월)",
                              xaxis_title="이벤트 기준 개월", yaxis_title="%", margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig, width="stretch")
        with c2:
            s = sc["series"]
            fig = go.Figure()
            fig.add_scatter(x=s["rel"], y=s["treated"] / 1e8, name="처치군 실제", line=dict(color=UP))
            fig.add_scatter(x=s["rel"], y=s["synthetic"] / 1e8, name="합성통제(반사실)", line=dict(color="#607d8b",
                                                                                            dash="dash"))
            fig.add_vline(x=-0.5, line_color=UP, line_dash="dash")
            fig.update_layout(height=340, title="처치군 vs 반사실", xaxis_title="이벤트 기준 개월", yaxis_title="억원/월",
                              legend=dict(orientation="h", y=-0.25), margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig, width="stretch")
        c1, c2 = st.columns([1.2, 1])
        with c1:
            em = folium.Map(location=[res["event"]["lat"], res["event"]["lon"]], zoom_start=11, tiles="OpenStreetMap")
            gj = dong_geojson()
            tset, cset = set(p["treated"]), set(sc["weights"].index)
            folium.GeoJson({"type": "FeatureCollection", "features": [
                f for f in gj["features"] if f["properties"]["adm_cd"] in tset | set(p["controls"])]},
                style_function=lambda f: {
                    "fillColor": UP if f["properties"]["adm_cd"] in tset else (
                        "#1565c0" if f["properties"]["adm_cd"] in cset else "#90caf9"),
                    "color": "#555", "weight": 0.5, "fillOpacity": 0.55},
                tooltip=folium.GeoJsonTooltip(["name"], ["행정동"])).add_to(em)
            folium.Marker([res["event"]["lat"], res["event"]["lon"]], tooltip=res["event"]["name"],
                          icon=folium.Icon(color="red" if res["event"]["event_type"] == "open" else "gray")).add_to(em)
            st_folium(em, key="evmap", height=360, use_container_width=True, returned_objects=[])
            st.caption("빨강 = 처치군, 진파랑 = 합성통제 가중치 > 0 대조군, 연파랑 = 그 외 DiD 대조군")
        with c2:
            w = sc["weights"].head(10)
            names = ctx.dongs.set_index("adm_cd")
            st.dataframe(pd.DataFrame({"대조 행정동": [f"{names.at[a, 'sigungu_nm']} {names.at[a, 'adm_nm']}" for a in w.index],
                                       "가중치": w.to_numpy()}).style.format({"가중치": "{:.3f}"}),
                         hide_index=True, width="stretch")
            st.caption(f"처치 {att['n_treated']}개 / DiD 대조 {att['n_control']}개 (후보 {p['pool_size']}개 중 사전추세 "
                       f"유사 순) · 다른 이벤트 근처 {p['excluded_by_other_events']}개 제외")
        st.markdown("**해석 시 주의**")
        st.markdown("\n".join(f"- {c}" for c in CAVEATS))


# ── 탭 4: 데이터·모델 ────────────────────────────────────────────

with tab_info:
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### 데이터 품질 리포트 (Phase 1)")
        q = json.loads((PROCESSED_DIR / "quality_report.json").read_text(encoding="utf-8"))
        st.json(q, expanded=False)
        st.markdown("#### 어댑터 구성 (`config/sources.yaml`)")
        st.json(SET.adapters, expanded=True)
    with c2:
        st.markdown((ROOT / "docs" / "model_report.md").read_text(encoding="utf-8"))
        st.caption(f"모델 파일: {MODEL_DIR}")
