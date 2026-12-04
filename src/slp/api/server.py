"""FastAPI 백엔드: 기존 엔진(SpatialContext, Predictor, causal)을 JSON으로 내보내고 web/ 프론트를 서빙한다.

실행: uv run slp-api  →  http://localhost:8600
"""
from __future__ import annotations

import json
import math
import os
import uuid
from datetime import datetime
from functools import lru_cache

import duckdb
import h3
import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from shapely import wkt
from shapely.geometry import mapping

from slp.app.report import excel_report, pdf_report
from slp.causal.did import did_att, event_study
from slp.causal.events import CAVEATS, build_panel
from slp.causal.synth import synth_control
from slp.config import DB_PATH, PROCESSED_DIR, ROOT, env, get_settings
from slp.features.site import FEATURE_LABELS, AreaSpec, SpatialContext
from slp.features.trend import METRIC_LABELS
from slp.models.predict import Predictor
from slp.pipeline.build import USER_TABLES_DDL

WEB = ROOT / "web"
FORMAT_AREA = {"대형마트": 10_000, "SSM": 1_200, "식자재마트": 900, "슈퍼": 250}
app = FastAPI(title="출점·상권분석 POC API")
app.add_middleware(GZipMiddleware, minimum_size=1000)   # 지도 레이어 GeoJSON이 커서 압축하면 5~10배 작아진다


# ── 직렬화 ────────────────────────────────────────────────────────

def clean(o):
    """NaN/inf → None, numpy/pandas → 기본형. 응답 JSON이 항상 유효하게."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, list | tuple):
        return [clean(v) for v in o]
    if isinstance(o, pd.DataFrame):
        return clean(o.to_dict(orient="records"))
    if isinstance(o, pd.Series):
        return clean(o.to_dict())
    if isinstance(o, np.ndarray):
        return clean(o.tolist())
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, float | np.floating):
        f = float(o)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(o, pd.Timestamp | datetime):
        return None if pd.isna(o) else o.isoformat()
    if o is pd.NaT or (o is not None and not isinstance(o, str | bool | int) and pd.isna(o) is True):
        return None
    return o


def jresp(o) -> JSONResponse:
    return JSONResponse(clean(o))


def _round_coords(c, nd: int = 5):
    """좌표를 소수 5자리(약 1m)로 줄여 응답 크기를 줄인다."""
    return round(c, nd) if isinstance(c, float) else [_round_coords(x, nd) for x in c]


def _round_geom(g: dict) -> dict:
    return {**g, "coordinates": _round_coords(list(g["coordinates"]) if isinstance(g["coordinates"], tuple) else g["coordinates"])}


CACHE_HDR = {"Cache-Control": "public, max-age=3600"}


def cached_json(b: bytes) -> Response:
    return Response(b, media_type="application/json", headers=CACHE_HDR)


# ── 엔진 (한 번만 로드) ──────────────────────────────────────────

@lru_cache(maxsize=1)
def engine():
    ctx = SpatialContext.load()
    con = duckdb.connect(str(DB_PATH))
    con.execute(USER_TABLES_DDL)
    con.close()
    return ctx, Predictor(ctx)


def db(sql: str, params=None, write: bool = False) -> pd.DataFrame | None:
    con = duckdb.connect(str(DB_PATH), read_only=not write)
    try:
        r = con.execute(sql, params or [])
        return None if write else r.df()
    finally:
        con.close()


@lru_cache(maxsize=1)
def events() -> pd.DataFrame:
    return db("""SELECT e.*, s.name, s.brand, s.category, s.floor_area_m2, s.lat, s.lon, s.adm_cd,
                 d.sigungu_nm, d.adm_nm FROM event e JOIN dim_store s USING(store_id)
                 LEFT JOIN dim_admin_dong d ON s.adm_cd = d.adm_cd ORDER BY e.event_dt""")


# ── 메타 · 지도 레이어 ────────────────────────────────────────────

@app.get("/api/meta")
def meta():
    ctx, pred = engine()
    st = get_settings()
    brands = sorted(ctx.stores.loc[ctx.stores["category"].isin(["대형마트", "SSM"]), "brand"].unique())
    ev = events()
    return jresp({
        "region": st.region_info, "data_mode": ctx.meta["data_mode"],
        "period": [ctx.meta["period_start"], ctx.meta["period_end"]], "months": ctx.months,
        "formats": FORMAT_AREA, "brands": brands, "trade_area": st.section("trade_area"),
        "causal": st.section("causal"), "metric_labels": METRIC_LABELS,
        "model": {k: pred.meta[k] for k in ("label_period", "training_scope", "huff", "cv", "qhat")},
        "vworld_key": env("VWORLD_KEY"), "vworld_domain": env("VWORLD_DOMAIN", "localhost"),
        "events": [{"event_id": r.event_id, "date": f"{r.event_dt:%Y-%m-%d}", "type": r.event_type,
                    "category": r.category, "name": r.name, "area": f"{r.sigungu_nm} {r.adm_nm}",
                    "lat": r.lat, "lon": r.lon} for r in ev.itertuples()],
    })


@lru_cache(maxsize=1)
def _dongs_geojson() -> dict:
    ctx, _ = engine()
    sales = ctx.dong_sales[ctx.dong_sales.columns[-12:]].mean(axis=1)
    feats = [{"type": "Feature", "id": i, "geometry": _round_geom(mapping(wkt.loads(d["geometry"]))),
              "properties": {"adm_cd": d["adm_cd"], "name": f"{d['sigungu_nm']} {d['adm_nm']}",
                             "sales": float(sales.get(d["adm_cd"], 0.0))}}
             for i, d in ctx.dongs.iterrows()]
    return {"type": "FeatureCollection", "features": feats}


@lru_cache(maxsize=1)
def _dongs_bytes() -> bytes:
    return json.dumps(clean(_dongs_geojson()), ensure_ascii=False, separators=(",", ":")).encode()


@app.get("/api/layers/dongs")
def dongs():
    return cached_json(_dongs_bytes())


@app.get("/api/layers/trend")
def trend_layer(metric: str = "l3m_yoy", month: str | None = None):
    if metric not in {"mom", "mom2", "l3m_vs_p3m", "yoy", "l3m_yoy", "ytd_yoy", "rel_yoy"}:
        raise HTTPException(400, "unknown metric")
    return cached_json(_trend_bytes(metric, month or engine()[0].ref_month))


@lru_cache(maxsize=256)
def _trend_bytes(metric: str, month: str) -> bytes:
    df = db(f"SELECT unit_id, {metric} AS v FROM mart_trend WHERE unit_type='adm_dong' AND metric='sales' "
            "AND yyyymm=?", [month])
    return json.dumps(clean(dict(zip(df["unit_id"], df["v"]))), separators=(",", ":")).encode()


RANGE_MODES = {"yoy": "전년 같은 기간 대비", "prev": "바로 앞 같은 길이 기간 대비", "rel": "경기도 평균보다 더 성장한 정도"}


@app.get("/api/layers/trend_range")
def trend_range(start: str, end: str, mode: str = "yoy"):
    """시작월~종료월 동네별 카드매출 합계를 비교 기간과 견준 증감률. rel은 경기도 전체 증감률을 뺀 값(%p)."""
    if mode not in RANGE_MODES:
        raise HTTPException(400, "unknown mode")
    months = engine()[0].months
    if start not in months or end not in months or start > end:
        raise HTTPException(400, f"기간은 {months[0]} ~ {months[-1]} 사이에서 시작월 ≤ 종료월로 골라 주세요")
    i0, i1 = months.index(start), months.index(end)
    lag = i1 - i0 + 1 if mode == "prev" else 12
    if i0 - lag < 0:
        first = months[lag] if lag < len(months) else months[-1]
        raise HTTPException(400, f"비교할 앞 기간 데이터가 없어요. 시작월을 {first} 이후로 골라 주세요")
    return cached_json(_range_bytes(i0, i1, lag, mode))


@lru_cache(maxsize=256)
def _range_bytes(i0: int, i1: int, lag: int, mode: str) -> bytes:
    w = engine()[0].dong_sales
    cur = w.iloc[:, i0:i1 + 1].sum(axis=1)
    base = w.iloc[:, i0 - lag:i1 + 1 - lag].sum(axis=1)
    g = (cur / base.replace(0, np.nan) - 1).replace([np.inf, -np.inf], np.nan)
    market = float(cur.sum() / base.sum() - 1)
    if mode == "rel":
        g = g - market
    cols = w.columns
    out = {"v": dict(zip(g.index, g.astype(float))), "market": market,
           "period": [cols[i0], cols[i1]], "base": [cols[i0 - lag], cols[i1 - lag]], "label": RANGE_MODES[mode]}
    return json.dumps(clean(out), ensure_ascii=False, separators=(",", ":")).encode()


@app.get("/api/layers/stores")
def stores_layer():
    return cached_json(_stores_bytes())


@lru_cache(maxsize=1)
def _stores_bytes() -> bytes:
    ctx, _ = engine()
    s = ctx.stores[ctx.active_mask() & ctx.stores["category"].isin(["대형마트", "SSM", "식자재마트"]).to_numpy()]
    return json.dumps(clean({"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(r.lon, 5), round(r.lat, 5)]},
         "properties": {"id": r.store_id, "name": r.name, "brand": r.brand, "category": r.category,
                        "area": r.floor_area_m2}} for r in s.itertuples()]}), ensure_ascii=False,
        separators=(",", ":")).encode()


@lru_cache(maxsize=1)
def _h3_heat() -> dict:
    ctx, _ = engine()
    par = [h3.cell_to_parent(c, 7) for c in ctx.cells["h3_id"]]
    agg = ctx.cells.assign(p=par).groupby("p")["households"].sum()
    return {"type": "FeatureCollection", "max": float(agg.max()), "features": [
        {"type": "Feature", "properties": {"hh": float(v)},
         "geometry": {"type": "Polygon", "coordinates": [[[round(lng, 5), round(lat, 5)] for lat, lng in
                                                          list(h3.cell_to_boundary(c)) + [h3.cell_to_boundary(c)[0]]]]}}
        for c, v in agg.items()]}


@app.get("/api/layers/h3")
def h3_layer():
    return cached_json(_h3_bytes())


@lru_cache(maxsize=1)
def _h3_bytes() -> bytes:
    return json.dumps(clean(_h3_heat()), separators=(",", ":")).encode()


# ── 예측 ──────────────────────────────────────────────────────────

class SiteReq(BaseModel):
    lat: float
    lon: float
    radii: list[float] = [1.0, 2.0, 3.0]
    polygon: list[list[float]] | None = None    # [[lat, lon], ...]
    category: str = "SSM"
    area: float = 1200.0
    brand: str | None = None


@lru_cache(maxsize=64)
def _predict(key: str) -> dict:
    q = SiteReq(**json.loads(key))
    _, pred = engine()
    spec = AreaSpec(q.lat, q.lon, tuple(q.radii), [tuple(p) for p in q.polygon] if q.polygon else None)
    return pred.predict(spec, q.category, q.area, q.brand or None)


def run(q: SiteReq) -> dict:
    if q.category not in FORMAT_AREA:
        raise HTTPException(400, "unknown category")
    return _predict(q.model_dump_json())


def to_payload(r: dict, q: SiteReq) -> dict:
    summ = r["summary"]
    s = summ["summary"]
    tr = r["trend"]
    series = {}
    for k, v in tr["series"].items():
        sal = v["sales"]
        series[str(k)] = {"months": list(sal.index), "value": sal["value"].tolist(), "ma3": sal["ma3"].tolist(),
                          "prev": sal["value"].shift(12).tolist()}
    sh = r["ml"]["shap"].head(12)
    apt = summ["apt"]
    comp = summ["competitors"]
    hf = r["huff"]
    can = hf.get("table")
    return {
        "site": q.model_dump(), "address": summ["address"], "zoning": summ["zoning"],
        "badge": tr["badge"], "market_l3m_yoy": tr["market_l3m_yoy"], "competitors_12m": tr["competitors_12m"],
        "sales_m": r["sales_m"], "sales_y": r["sales_y"], "sales_d": r["sales_d"], "open_days": r["open_days"], "txn_d": r["txn_d"], "txn_m": r["txn_m"],
        "basket": r["basket"], "cannibal_m": r["cannibal_m"], "net_m": r["net_m"], "trend_1y_p50": r["trend_1y_p50"],
        "methods": {"ml": {k: r["ml"][k] for k in ("p10", "p50", "p90")},
                    "analog": {k: r["analog"][k] for k in ("p10", "p50", "p90")},
                    "huff": {"p50": hf["new_sales"]}},
        "summary": {"rows": list(s.index), "cols": list(s.columns), "values": s.to_numpy().tolist()},
        "apt": apt[["name", "households", "입주년도", "상태", "차수", "거리(km)", "lat", "lon"]].head(200)
        .rename(columns={"입주년도": "year", "상태": "status", "차수": "tier", "거리(km)": "dist"}),
        "competitors": comp[["store_id", "name", "brand", "category", "floor_area_m2", "차수", "거리(km)", "lat", "lon"]]
        .head(400).rename(columns={"floor_area_m2": "area", "차수": "tier", "거리(km)": "dist"}),
        "nearest_big": comp[comp["category"].isin(["대형마트", "SSM"])].head(1)[["name", "category", "floor_area_m2",
                                                                              "거리(km)"]]
        .rename(columns={"floor_area_m2": "area", "거리(km)": "dist"}),
        "analog": r["analog"]["table"][["store_id", "category", "brand", "floor_area_m2", "similarity", "label",
                                        "adj_sales", "lat", "lon"]].rename(columns={"floor_area_m2": "area"}),
        "huff": {"new_sales": hf["new_sales"], "own_cannibal": hf["own_cannibal"], "net_gain": hf["net_gain"],
                 "cannibal_rate": hf["cannibal_rate"], "lambda": engine()[1].huff.lam,
                 "alpha": engine()[1].huff.alpha,
                 "table": [] if can is None else can[["name", "brand", "category", "거리(km)", "base_sales", "loss",
                                                      "loss_rate"]].head(20).rename(columns={"거리(km)": "dist"})},
        "trend": {"table": tr["table"], "series": series},
        "profile": {"hour": r["profile"]["hour"], "weekday": r["profile"]["weekday"], "period": r["profile"]["period"]},
        "shap": [{"feature": FEATURE_LABELS.get(k, k), "value": v} for k, v in sh.items()],
        "meta": r["meta"],
    }


@app.post("/api/predict")
def predict(q: SiteReq):
    return jresp(to_payload(run(q), q))


def _site_desc(q: SiteReq) -> str:
    return "그린 다각형 (+1km/+2km)" if q.polygon else " / ".join(f"{x:g}km" for x in q.radii)


@app.post("/api/report.pdf")
def report_pdf(q: SiteReq):
    site = {"lat": q.lat, "lon": q.lon, "category": q.category, "area_m2": q.area, "brand": q.brand,
            "area_desc": _site_desc(q)}
    return Response(pdf_report(run(q), site), media_type="application/pdf")


@app.post("/api/report.xlsx")
def report_xlsx(q: SiteReq):
    site = {"lat": q.lat, "lon": q.lon, "category": q.category, "area_m2": q.area, "brand": q.brand,
            "area_desc": _site_desc(q)}
    return Response(excel_report(run(q), site),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ── 후보지 저장 · 비교 ────────────────────────────────────────────

class SaveReq(SiteReq):
    name: str
    memo: str = ""


@app.get("/api/sites")
def sites():
    df = db("SELECT c.site_id, c.name, c.category, c.area_m2, c.brand, c.lat, c.lon, c.radii, c.trade_area_geom, "
            "c.memo, c.created_at, s.payload FROM candidate_site c LEFT JOIN site_summary s USING(site_id) "
            "ORDER BY c.created_at")
    out = []
    for r in df.itertuples():
        out.append({"site_id": r.site_id, "name": r.name, "category": r.category, "area": r.area_m2,
                    "brand": r.brand, "lat": r.lat, "lon": r.lon, "memo": r.memo,
                    "radii": json.loads(r.radii) if r.radii else [1, 2, 3],
                    "polygon": json.loads(r.trade_area_geom) if r.trade_area_geom else None,
                    "created_at": r.created_at, **(json.loads(r.payload) if r.payload else {})})
    return jresp(out)


@app.post("/api/sites")
def save_site(q: SaveReq):
    base = SiteReq(**q.model_dump(exclude={"name", "memo"}))
    r = run(base)
    sid, now = uuid.uuid4().hex[:10], datetime.now()
    db("INSERT INTO candidate_site VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
       [sid, q.name, q.lat, q.lon, q.brand, q.category, q.area, "polygon" if q.polygon else "radius",
        json.dumps(q.polygon) if q.polygon else None, json.dumps(q.radii), q.memo, now], write=True)
    for model, metric, period, v in [("ml", "sales", "M", r["sales_m"]), ("ml", "sales", "Y", r["sales_y"]),
                                     ("ml", "txn_cnt", "M", r["txn_m"]), ("s3", "basket", "M", r["basket"]),
                                     ("analog", "sales", "M", r["analog"]),
                                     ("huff", "sales", "M", {"p10": None, "p50": r["huff"]["new_sales"], "p90": None})]:
        db("INSERT INTO pred_result VALUES (?,?,?,?,?,?,?,?,?)",
           [sid, model, metric, period, clean(v["p10"]), clean(v["p50"]), clean(v["p90"]),
            r["cannibal_m"] if (model, period) == ("ml", "M") and metric == "sales" else None, now], write=True)
    for dim in ("hour", "weekday"):
        if r["profile"][dim] is not None:
            for b, sh in r["profile"][dim].items():
                db("INSERT INTO pred_profile VALUES (?,?,?,?)", [sid, dim, b, float(sh)], write=True)
    s = r["summary"]["summary"]
    payload = {"address": r["summary"]["address"], "sales_p50": r["sales_m"]["p50"],
               "sales_p10": r["sales_m"]["p10"], "sales_p90": r["sales_m"]["p90"], "txn_d": r["txn_d"]["p50"],
               "basket": r["basket"]["p50"], "net": r["net_m"],
               "cannibal_rate": r["huff"]["cannibal_rate"] if q.brand else None,
               "hh_t1": float(s.loc["총세대수", "1차"]), "big_comp_t3": float(s.loc[["대형마트 수", "SSM 수"]].sum().sum()),
               "badge": r["trend"]["badge"]["badge"], "area_desc": _site_desc(base)}
    db("INSERT INTO site_summary VALUES (?,?)", [sid, json.dumps(clean(payload), ensure_ascii=False)], write=True)
    return jresp({"site_id": sid})


@app.delete("/api/sites/{sid}")
def delete_site(sid: str):
    for t in ("candidate_site", "pred_result", "pred_profile", "site_summary"):
        db(f"DELETE FROM {t} WHERE site_id = ?", [sid], write=True)
    return jresp({"ok": True})


# ── 효과 측정 ─────────────────────────────────────────────────────

class EffectReq(BaseModel):
    event_id: str
    host_only: bool = False
    treat_radius: float = 2.0
    control_buffer: float = 5.0
    pre: int = 12
    post: int = 12


EFFECT_CACHE = PROCESSED_DIR / "effect_cache.json"
# 저장소에 함께 올린 미리 계산본. 합성 데이터는 시드가 고정이라 어느 PC에서 만들어도 같다.
# 배포 빌드(무료 서버)에서 효과측정 69건을 다시 계산하면 20분 넘게 걸려서 이 파일을 쓴다.
EFFECT_CACHE_SHIPPED = ROOT / "precomputed" / "effect_cache.json"


def _effect_key(q: EffectReq) -> str:
    return json.dumps(q.model_dump(), sort_keys=True)


@lru_cache(maxsize=1)
def _effect_cache() -> dict:
    """slp-precompute-effects가 만든 기본 설정 결과. 느린 서버(무료 호스팅)에서 바로 응답하려고 쓴다."""
    ctx, _ = engine()
    for path in (EFFECT_CACHE, EFFECT_CACHE_SHIPPED):
        if path.exists():
            c = json.loads(path.read_text(encoding="utf-8"))
            if c.get("_data") == _data_sig(ctx):          # 지금 데이터로 만든 결과일 때만 쓴다
                return c["results"]
    return {}


def _data_sig(ctx) -> dict:
    return {k: ctx.meta.get(k) for k in ("data_mode", "period_start", "period_end")} | {"n_events": len(events())}


@app.post("/api/effect")
def effect(q: EffectReq):
    hit = _effect_cache().get(_effect_key(q))
    return JSONResponse(hit) if hit is not None else jresp(compute_effect(q))


def compute_effect(q: EffectReq) -> dict:
    ctx, _ = engine()
    ev = events()
    row = ev[ev["event_id"] == q.event_id]
    if row.empty:
        raise HTTPException(404, "event not found")
    e = row.iloc[0]
    try:
        p = build_panel(e, ctx.dongs, ctx.dong_sales, ev, q.treat_radius, q.control_buffer, q.pre, q.post,
                        host_only=q.host_only)
    except ValueError as x:
        raise HTTPException(422, str(x)) from x
    es, att, sc = event_study(p["panel"]), did_att(p["panel"]), synth_control(p["panel"])
    names = ctx.dongs.set_index("adm_cd")
    w = sc["weights"].head(10)
    return clean({
        "event": {"name": e["name"], "type": e["event_type"], "category": e["category"], "date": f"{e['event_dt']:%Y-%m-%d}",
                  "lat": e["lat"], "lon": e["lon"]},
        "did": att, "event_study": es["coefs"], "pretrend": es["pretrend"], "warning": es.get("warning"),
        "synth": {"effect_pct": sc["effect_pct"], "ci_pct": sc["ci_pct"], "pvalue": sc["pvalue"],
                  "n_placebo": sc["n_placebo"], "series": sc["series"],
                  "weights": [{"adm_cd": a, "name": f"{names.at[a, 'sigungu_nm']} {names.at[a, 'adm_nm']}",
                               "w": float(v)} for a, v in w.items()]},
        "treated": p["treated"], "controls": p["controls"], "pool_size": p["pool_size"],
        "excluded": p["excluded_by_other_events"], "caveats": CAVEATS,
    })


@app.get("/api/info")
def info():
    return jresp({"quality": json.loads((PROCESSED_DIR / "quality_report.json").read_text(encoding="utf-8")),
                  "model_report": (ROOT / "docs" / "model_report.md").read_text(encoding="utf-8"),
                  "adapters": get_settings().adapters, "model": _model_brief()})


def _model_brief() -> dict:
    """데이터·모델 탭 설명용 숫자 (학습 메타에서)."""
    from slp.models.huff import DEFAULT_REACH_KM
    from slp.models.predict import ANALOG_FEATS
    m = engine()[1].meta
    return {"label_period": m["label_period"], "feature_as_of": m["feature_as_of"],
            "training_scope": m["training_scope"], "n_features": len(m["features"]),
            "n_stores": m["cv"]["all"]["n"], "wape": m["cv"]["all"]["WAPE"],
            "coverage": m["cv"]["all"]["coverage_p10_p90"],
            "by_category": {k: v["WAPE"] for k, v in m["cv"].get("by_category", {}).items()},
            "huff": m["huff"], "reach_km": DEFAULT_REACH_KM, "n_analog_feats": len(ANALOG_FEATS)}


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/", StaticFiles(directory=WEB), name="web")


def precompute_effects() -> None:
    """모든 이벤트 × (반경 내 전체, 점포 소재 동만)을 config 기본 설정으로 미리 계산해 캐시 파일로 저장."""
    c = get_settings().section("causal")
    out, ev = {}, events()
    for eid in ev["event_id"]:
        for host_only in (False, True):
            q = EffectReq(event_id=eid, host_only=host_only, treat_radius=c["treat_radius_km"],
                          control_buffer=c["control_buffer_km"], pre=c["pre_months"], post=c["post_months"])
            try:
                out[_effect_key(q)] = compute_effect(q)
            except HTTPException:
                continue
    EFFECT_CACHE.write_text(json.dumps({"_data": _data_sig(engine()[0]), "results": out}, ensure_ascii=False),
                            encoding="utf-8")
    print(f"effect cache: {len(out)} results -> {EFFECT_CACHE}")


def warm() -> None:
    """서버 시작 때 무거운 레이어를 미리 만들어 첫 요청을 빠르게."""
    engine()
    _dongs_bytes(), _stores_bytes(), _h3_bytes(), _effect_cache()


def main() -> None:
    import uvicorn
    warm()
    # 로컬 기본값은 127.0.0.1:8600, 컨테이너(HF Spaces 등)에서는 SLP_HOST=0.0.0.0, PORT=7860
    uvicorn.run(app, host=os.environ.get("SLP_HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8600")),
                log_level="info")


if __name__ == "__main__":
    main()
