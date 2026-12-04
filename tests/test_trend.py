import numpy as np
import pandas as pd

from slp.features.trend import judge, trend_series, trend_wide

MONTHS = pd.period_range("2022-01", "2024-12", freq="M").strftime("%Y-%m")


def test_indicators_on_known_series():
    s = pd.Series(100 * 1.01 ** np.arange(len(MONTHS)), index=MONTHS)   # 매월 +1%
    t = trend_series(s)
    assert np.isclose(t["mom"].iloc[-1], 0.01)
    assert np.isclose(t["mom2"].iloc[-1], 1.01 ** 2 - 1)
    assert np.isclose(t["yoy"].iloc[-1], 1.01 ** 12 - 1)
    assert np.isclose(t["l3m_yoy"].iloc[-1], 1.01 ** 12 - 1)
    assert np.isclose(t["l3m_vs_p3m"].iloc[-1], 1.01 ** 3 - 1)
    assert np.isclose(t["ytd_yoy"].iloc[-1], 1.01 ** 12 - 1)
    assert np.isclose(t["ma3"].iloc[-1], s.iloc[-3:].mean())
    # 13개월 미만 구간은 YoY 계산 불가
    assert t["yoy"].iloc[:12].isna().all() and t["yoy"].iloc[12:].notna().all()
    assert t["l3m_yoy"].iloc[:14].isna().all()


def test_ytd_resets_each_year():
    s = pd.Series(1.0, index=MONTHS)
    s[MONTHS.str.startswith("2024")] = 2.0
    t = trend_series(s)
    assert np.isclose(t.loc["2024-01", "ytd_yoy"], 1.0) and np.isclose(t.loc["2024-12", "ytd_yoy"], 1.0)


def test_relative_growth_against_market():
    a = pd.Series(100 * 1.02 ** np.arange(len(MONTHS)), index=MONTHS)
    m = pd.Series(100 * 1.01 ** np.arange(len(MONTHS)), index=MONTHS)
    w = trend_wide(pd.DataFrame([a, m], index=["area", "market"]))
    rel = w["yoy"].loc["area"] - w["yoy"].loc["market"]
    assert np.isclose(rel.iloc[-1], 1.02 ** 12 - 1.01 ** 12)


def test_judge_rules():
    up = trend_series(pd.Series(100 * 1.01 ** np.arange(len(MONTHS)), index=MONTHS))
    assert judge(up, 0.03, 0)["badge"] == "성장"
    assert "경쟁 심화 중" in judge(up, 0.03, 2)["flags"]
    down = trend_series(pd.Series(100 * 0.99 ** np.arange(len(MONTHS)), index=MONTHS))
    assert judge(down, -0.05)["badge"] == "쇠퇴"
    flat = trend_series(pd.Series(100.0, index=MONTHS))
    r = judge(flat, 0.0, households_yoy=0.03)
    assert r["badge"] == "정체" and any("소비 유출" in f for f in r["flags"])
    short = trend_series(pd.Series(100.0, index=MONTHS[:10]))
    assert judge(short, 0.0)["badge"] == "데이터 부족"
