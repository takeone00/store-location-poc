"""상권 트렌드 지표 (PRD F7).

모든 함수는 '단위 × 월' wide 행렬(행=단위, 열=YYYY-MM 정렬)을 받는다.
YoY 계열은 13개월 미만 구간에서 NaN (화면에 '데이터 부족' 표시).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from slp.config import trend_rules

METRICS = ["value", "mom", "mom2", "l3m_vs_p3m", "yoy", "l3m_yoy", "ytd_yoy", "ma3"]
METRIC_LABELS = {
    "mom": "MoM (전월비)", "mom2": "MoM-2 (전전월비)", "l3m_vs_p3m": "L3M vs P3M (3개월 모멘텀)",
    "yoy": "YoY (전년 동월비)", "l3m_yoy": "L3M YoY (판단 메인)", "ytd_yoy": "YTD YoY (누계 전년비)",
    "rel_yoy": "상대성장 (vs 경기도)", "ma3": "3MMA",
}


def _ratio(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    out = a / b.replace(0, np.nan) - 1
    return out.replace([np.inf, -np.inf], np.nan)


def trend_wide(wide: pd.DataFrame) -> dict[str, pd.DataFrame]:
    wide = wide.sort_index(axis=1).astype(float)
    s = wide
    l3 = s.T.rolling(3).sum().T
    years = pd.Index([c[:4] for c in s.columns])
    ytd = s.T.groupby(years.to_numpy()).cumsum().T
    return {
        "value": s,
        "mom": _ratio(s, s.shift(1, axis=1)),
        "mom2": _ratio(s, s.shift(2, axis=1)),
        "l3m_vs_p3m": _ratio(l3, l3.shift(3, axis=1)),
        "yoy": _ratio(s, s.shift(12, axis=1)),
        "l3m_yoy": _ratio(l3, l3.shift(12, axis=1)),
        "ytd_yoy": _ratio(ytd, ytd.shift(12, axis=1)),
        "ma3": s.T.rolling(3).mean().T,
    }


def trend_series(series: pd.Series) -> pd.DataFrame:
    """단일 시계열 → 월 × 지표 표."""
    res = trend_wide(series.to_frame().T)
    return pd.DataFrame({k: v.iloc[0] for k, v in res.items()})


def add_relative(tr: dict[str, pd.DataFrame], market_yoy: pd.Series, market_l3m_yoy: pd.Series) -> None:
    tr["rel_yoy"] = tr["yoy"] - market_yoy.reindex(tr["yoy"].columns).to_numpy()[None, :]
    tr["rel_l3m_yoy"] = tr["l3m_yoy"] - market_l3m_yoy.reindex(tr["l3m_yoy"].columns).to_numpy()[None, :]


def to_long(tr: dict[str, pd.DataFrame], unit_type: str, metric: str) -> pd.DataFrame:
    """mart_trend 테이블 형식 (unit_id, unit_type, metric, yyyymm, value, mom, ... )"""
    frames = []
    for k, w in tr.items():
        x = w.stack(future_stack=True).rename(k)
        frames.append(x)
    df = pd.concat(frames, axis=1).reset_index()
    df.columns = ["unit_id", "yyyymm"] + list(tr.keys())
    df.insert(1, "unit_type", unit_type)
    df.insert(2, "metric", metric)
    return df


def judge(sales_tr: pd.DataFrame, rel_l3m: float | None, competitor_net_12m: int | None = None,
          households_yoy: float | None = None, rules: dict | None = None) -> dict:
    """추세 판정 (룰 기반). sales_tr: trend_series 결과 (월 × 지표), 마지막 행이 기준월."""
    rules = rules or trend_rules()
    g, d, f = rules["growth"], rules["decline"], rules["flags"]
    last = sales_tr.iloc[-1]
    l3m = last.get("l3m_yoy")
    if l3m is None or pd.isna(l3m):
        return {"badge": "데이터 부족", "flags": [], "l3m_yoy": None, "rel": rel_l3m}
    recent = sales_tr["yoy"].iloc[-g["lookback_months"]:]
    pos = int((recent > 0).sum())
    rel = rel_l3m if rel_l3m is not None and not pd.isna(rel_l3m) else 0.0
    if l3m > g["l3m_yoy_min"] and rel > g["rel_yoy_min"] and pos >= g["positive_yoy_months"]:
        badge = "성장"
    elif l3m < d["l3m_yoy_max"] and rel < d["rel_yoy_max"]:
        badge = "쇠퇴"
    else:
        badge = "정체"
    flags = []
    if badge == "성장" and competitor_net_12m is not None and \
            competitor_net_12m > f["competition"]["net_new_competitors_min"]:
        flags.append("경쟁 심화 중")
    if households_yoy is not None and households_yoy > f["leakage"]["households_yoy_min"] and badge != "성장":
        flags.append("소비 유출 의심 (인근 대형 상권으로 빠짐)")
    return {"badge": badge, "flags": flags, "l3m_yoy": float(l3m), "rel": rel, "positive_months": pos}
