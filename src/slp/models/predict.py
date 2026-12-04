"""후보지 예측 오케스트레이터 (F2, F3, F7). 지도 클릭 1회 → 결과 패널 전체."""
from __future__ import annotations

import json
import time

import lightgbm as lgb
import numpy as np
import pandas as pd
import shap

from slp.config import MODEL_DIR
from slp.features.site import TIERS, AreaSpec, SpatialContext, area_features, area_summary, competitor_net
from slp.features.trend import judge, trend_series
from slp.geo.proj import to_xy_km
from slp.models.huff import DEFAULT_REACH_KM, HuffParams, cannibalization, distance_matrix

ANALOG_FEATS = ["log_area", "hh_t1", "hh_t2", "hh_t3", "demand_t1", "demand_t2", "demand_t3", "price_t1",
                "workers_t1", "comp_area_t1", "comp_area_t2", "comp_area_t3", "nearest_big_km"]
INDUSTRY_OF = {"대형마트": "R01", "SSM": "R02", "식자재마트": "R02", "슈퍼": "R02"}
OPEN_DAYS_PER_MONTH = 28   # 한 달 30일 − 정기휴무 2일. 일매출·일객수는 영업일 기준


def _wq(values, weights, q):
    v, w = np.asarray(values, float), np.asarray(weights, float)
    m = ~np.isnan(v) & (w > 0)
    if not m.any():
        return np.nan
    v, w = v[m], w[m]
    o = np.argsort(v)
    cw = np.cumsum(w[o]) / w.sum()
    return float(np.interp(q, cw, v[o]))


class Predictor:
    def __init__(self, ctx: SpatialContext):
        self.ctx = ctx
        self.meta = json.loads((MODEL_DIR / "meta.json").read_text(encoding="utf-8"))
        self.feats = self.meta["features"]
        self.models = {k: lgb.Booster(model_file=str(MODEL_DIR / f"lgb_{k}.txt")) for k in ("p10", "p50", "p90")}
        self.explainer = shap.TreeExplainer(self.models["p50"])
        self.train = pd.read_parquet(MODEL_DIR / "train_table.parquet")
        est = pd.read_parquet(MODEL_DIR / "store_estimates.parquet").set_index("store_id")
        self.store_est = est["label"].fillna(est["huff_sales"])
        self.huff = HuffParams(self.meta["huff"]["lambda"], self.meta["huff"]["alpha"])
        a = self.train[ANALOG_FEATS].astype(float)
        self.a_mu, self.a_sd = a.mean(), a.std().replace(0, 1)
        self.a_z = ((a - self.a_mu) / self.a_sd).fillna(0).to_numpy()

    # ── ML ───────────────────────────────────────────────
    def ml(self, f: dict) -> dict:
        X = pd.DataFrame([f])[self.feats]
        off = self.huff.alpha * f["log_area"]
        q = dict(zip(("p10", "p50", "p90"), sorted(float(self.models[k].predict(X)[0]) + off
                                                     for k in ("p10", "p50", "p90"))))
        qh = self.meta["qhat"]
        sv = self.explainer.shap_values(X)[0]
        shap_s = pd.Series(sv, index=self.feats).sort_values(key=np.abs, ascending=False)
        return {"p10": float(np.exp(q["p10"] - qh)), "p50": float(np.exp(q["p50"])),
                "p90": float(np.exp(q["p90"] + qh)), "shap": shap_s,
                "shap_base": float(np.ravel(self.explainer.expected_value)[0]), "X": X}

    # ── 유사점포법 ────────────────────────────────────────
    def analog(self, f: dict, category: str, area_m2: float, n: int = 10) -> dict:
        z = ((pd.Series({k: f[k] for k in ANALOG_FEATS}) - self.a_mu) / self.a_sd).fillna(0).to_numpy()
        same = (self.train["category"] == category).to_numpy()
        d = np.sqrt(((self.a_z - z) ** 2).sum(1))
        d[~same] = np.inf
        top = np.argsort(d)[:n]
        t = self.train.iloc[top].copy()
        t["distance"] = d[top]
        t["similarity"] = 1 / (1 + t["distance"])
        # 면적 차이는 Huff 면적 지수로 보정
        t["adj_sales"] = t["label"] * (area_m2 / t["floor_area_m2"]) ** self.huff.alpha
        w = t["similarity"] / t["similarity"].sum()
        est = float((w * t["adj_sales"]).sum())
        p10, p90 = _wq(t["adj_sales"], w, 0.1), _wq(t["adj_sales"], w, 0.9)
        return {"p50": est, "p10": p10, "p90": p90, "table": t}

    # ── Huff + 잠식 ───────────────────────────────────────
    def huff_and_cannibal(self, lat: float, lon: float, category: str, area_m2: float,
                          own_brand: str | None) -> dict:
        ctx = self.ctx
        reach = DEFAULT_REACH_KM.get(category, 5.0)
        c = to_xy_km([lat], [lon], ctx.ref_lat)[0]
        cidx = np.array(ctx.cell_tree.query_ball_point(c, reach), dtype=int)
        if len(cidx) == 0:
            return {"new_sales": 0.0, "own_cannibal": 0.0, "net_gain": 0.0, "cannibal_rate": 0.0, "table": None}
        act = ctx.active_mask() & ctx.stores["category"].isin(list(DEFAULT_REACH_KM)).to_numpy()
        sidx = np.array(ctx.store_tree.query_ball_point(c, reach + max(DEFAULT_REACH_KM.values())), dtype=int)
        sidx = sidx[act[sidx]]
        st = ctx.stores.iloc[sidx].reset_index(drop=True)
        cxy = ctx.cell_xy[cidx]
        dist = distance_matrix(cxy, st, DEFAULT_REACH_KM, ctx.ref_lat)
        cd = np.hypot(*(cxy - c).T)
        cand = np.where(cd <= reach, np.maximum(cd, 0.3), 0.0)
        demand = ctx.cells["demand_m"].to_numpy()[cidx]
        own = (st["brand"] == own_brand).to_numpy() if own_brand else np.zeros(len(st), bool)
        r = cannibalization(dist, st["floor_area_m2"].to_numpy(), demand, self.huff, cand, area_m2, own)
        loss = r["before"] - r["after"]
        tab = st.assign(loss=loss)
        tab = tab[(tab["loss"] > 0) & own] if own_brand else tab[tab["loss"] > 0]
        tab = tab.assign(base_sales=tab["store_id"].map(self.store_est))
        tab["loss_rate"] = tab["loss"] / tab["base_sales"]
        tab["거리(km)"] = np.hypot(*(to_xy_km(tab["lat"], tab["lon"], ctx.ref_lat) - c).T)
        r["table"] = tab.sort_values("loss", ascending=False)
        r["competitor_loss"] = float(loss[~own].sum())
        return r

    # ── 객단가 · 시간대/요일 ─────────────────────────────────
    def basket_and_profile(self, dong_w: pd.Series, category: str, months: int = 12) -> dict:
        card = self.ctx.card
        ind = INDUSTRY_OF.get(category, "R02")
        last = sorted(card["yyyymm"].unique())[-months:]
        c = card[(card["industry_cd"] == ind) & card["yyyymm"].isin(last) & card["adm_cd"].isin(dong_w.index)]
        if c.empty:
            return {"basket": {"p10": np.nan, "p50": np.nan, "p90": np.nan}, "hour": None, "weekday": None,
                    "period": None}
        wd = c[c["dim"] == "weekday"].groupby("adm_cd")[["sales_amt", "sales_cnt"]].sum()
        wd["basket"] = wd["sales_amt"] / wd["sales_cnt"]
        w = dong_w.reindex(wd.index).fillna(0) * wd["sales_amt"]
        basket = {"p50": float((wd["sales_amt"] * dong_w.reindex(wd.index)).sum()
                               / (wd["sales_cnt"] * dong_w.reindex(wd.index)).sum()),
                  "p10": _wq(wd["basket"], w, 0.1), "p90": _wq(wd["basket"], w, 0.9)}
        prof = {}
        for dim in ("hour", "weekday"):
            x = c[c["dim"] == dim].assign(w=lambda d: d["adm_cd"].map(dong_w).fillna(0) * d["sales_amt"])
            s = x.groupby("bucket")["w"].sum()
            prof[dim] = s / s.sum()
        prof["weekday"] = prof["weekday"].reindex(["월", "화", "수", "목", "금", "토", "일"])
        return {"basket": basket, **prof, "period": [last[0], last[-1]]}

    # ── 추세 (F7) ─────────────────────────────────────────
    def trend(self, spec: AreaSpec, tiers_cells) -> dict:
        ctx = self.ctx
        cidx, ctier = tiers_cells
        out = {}
        mk_l3m = ctx.market["l3m_yoy"]
        mk_yoy = ctx.market["yoy"]
        cols = ["mom", "mom2", "l3m_vs_p3m", "yoy", "l3m_yoy", "rel_yoy"]
        rows = []
        for t in list(TIERS) + ["전체"]:
            sel = cidx if t == "전체" else cidx[ctier == t]
            dw = ctx.dong_weights(sel)
            if dw.empty:
                continue
            sales = (ctx.dong_sales.reindex(dw.index).mul(dw, axis=0)).sum()
            hh = (ctx.dong_hh.reindex(dw.index).mul(dw, axis=0)).sum()
            ts = trend_series(sales)
            ts["rel_yoy"] = ts["yoy"] - mk_yoy
            ts["rel_l3m_yoy"] = ts["l3m_yoy"] - mk_l3m
            th = trend_series(hh)
            out[t] = {"sales": ts, "households": th}
            name = "전체" if t == "전체" else f"{t}차"
            rows.append({"상권": name, "지표": "매출", **ts.iloc[-1][cols].to_dict()})
            rows.append({"상권": name, "지표": "세대수", **th.iloc[-1][cols[:-1]].to_dict()})
            # 객수·객단가 (S3 기간만)
            card = ctx.card[(ctx.card["dim"] == "weekday") & ctx.card["adm_cd"].isin(dw.index)]
            if not card.empty:
                g = card.assign(w=card["adm_cd"].map(dw)).assign(
                    a=lambda d: d["sales_amt"] * d["w"], n=lambda d: d["sales_cnt"] * d["w"]
                ).groupby("yyyymm")[["a", "n"]].sum()
                tn, tb = trend_series(g["n"]), trend_series(g["a"] / g["n"])
                out[t]["txn"], out[t]["basket"] = tn, tb
                rows.append({"상권": name, "지표": "객수(카드건수)", **tn.iloc[-1][cols[:-1]].to_dict()})
                rows.append({"상권": name, "지표": "객단가", **tb.iloc[-1][cols[:-1]].to_dict()})
        comp = competitor_net(ctx, spec, ctx.ref_month)
        for t in ("전체",):
            if t in out:
                rows.append({"상권": "전체", "지표": "경쟁점 순증(12개월)", "yoy": comp["net"]})
        whole = out.get("전체")
        badge = judge(whole["sales"], whole["sales"]["rel_l3m_yoy"].iloc[-1], comp["net"],
                      whole["households"]["yoy"].iloc[-1]) if whole else {"badge": "데이터 부족", "flags": []}
        return {"series": out, "table": pd.DataFrame(rows), "badge": badge, "competitors_12m": comp,
                "market_l3m_yoy": float(mk_l3m.iloc[-1])}

    # ── 전체 ─────────────────────────────────────────────
    def predict(self, spec: AreaSpec, category: str, area_m2: float, own_brand: str | None = None) -> dict:
        t0 = time.perf_counter()
        f = area_features(self.ctx, spec, category, area_m2)
        summ = area_summary(self.ctx, spec)
        ml = self.ml(f)
        an = self.analog(f, category, area_m2)
        hf = self.huff_and_cannibal(spec.lat, spec.lon, category, area_m2, own_brand)
        cidx, ctier = summ["cells"]
        near = cidx[ctier <= 2] if (ctier <= 2).any() else cidx
        bp = self.basket_and_profile(self.ctx.dong_weights(near), category)
        tr = self.trend(spec, summ["cells"])
        b50 = bp["basket"]["p50"]
        sales = {k: ml[k] for k in ("p10", "p50", "p90")}
        txn = {k: (v / b50 if b50 and not np.isnan(b50) else np.nan) for k, v in sales.items()}
        cannibal = hf["own_cannibal"] if own_brand else 0.0
        # 잠식률은 Huff 기준 비율을 ML P50에 적용
        cannibal_ml = sales["p50"] * hf["cannibal_rate"] if own_brand else 0.0
        l3m = tr["badge"].get("l3m_yoy")
        return {
            "features": f, "summary": summ, "ml": ml, "analog": an, "huff": hf, "basket": bp["basket"],
            "profile": {"hour": bp["hour"], "weekday": bp["weekday"], "period": bp["period"]},
            "sales_m": sales, "sales_y": {k: v * 12 for k, v in sales.items()},
            "txn_m": txn, "txn_d": {k: v / OPEN_DAYS_PER_MONTH for k, v in txn.items()},
            "sales_d": {k: v / OPEN_DAYS_PER_MONTH for k, v in sales.items()}, "open_days": OPEN_DAYS_PER_MONTH,
            "cannibal_m": cannibal_ml, "cannibal_huff_m": cannibal, "net_m": sales["p50"] - cannibal_ml,
            "trend": tr, "trend_1y_p50": sales["p50"] * (1 + l3m) if l3m is not None else None,
            "meta": {"label_period": self.meta["label_period"], "training_scope": self.meta["training_scope"],
                     "data_period": [self.ctx.meta["period_start"], self.ctx.meta["period_end"]],
                     "data_mode": self.ctx.meta["data_mode"], "elapsed_sec": time.perf_counter() - t0},
        }
