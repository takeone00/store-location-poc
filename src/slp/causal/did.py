"""DiD 이벤트 스터디 + 평행추세 사전검정 (PRD F4).

log(y_it) = a_i + g_t + Σ_{k≠-1} β_k · 1[treated_i & rel_t = k] + e_it   (행정동 군집 표준오차)
평행추세 검정 (메인): 사전기간만 써서 log(y) = a_i + g_t + θ · treated_i × rel_t 의 기울기 θ = 0 검정.
  처치 행정동이 몇 개뿐이면 군집 공분산이 특이에 가까워져 사전 계수 결합 Wald 검정이 과대 기각되므로,
  제약 1개짜리 기울기 검정을 메인으로 쓰고 결합 검정은 HC1 공분산으로 참고만 한다.
ATT: log(y_it) = a_i + g_t + δ · treated_i × post_t + e_it → 효과 = exp(δ) - 1.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

MIN_TREATED_FOR_CLUSTER = 3


def _fit(formula: str, df: pd.DataFrame):
    """처치 단위가 3개 이상이면 행정동 군집 표준오차, 아니면 HC1 (군집 추론 불가 → 합성통제 우선 참고)."""
    if df.loc[df["treated"] == 1, "unit"].nunique() >= MIN_TREATED_FOR_CLUSTER:
        return smf.ols(formula, data=df).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(df["unit"])[0]})
    return smf.ols(formula, data=df).fit(cov_type="HC1")


def event_study(panel: pd.DataFrame, ref: int = -1) -> dict:
    df = panel.copy()
    df["ly"] = np.log(df["y"])
    rels = sorted(df["rel"].unique())
    names = []
    for k in rels:
        if k == ref:
            continue
        nm = f"ev_m{-k}" if k < 0 else f"ev_p{k}"
        df[nm] = ((df["treated"] == 1) & (df["rel"] == k)).astype(float)
        names.append((k, nm))
    formula = "ly ~ C(unit) + C(month) + " + " + ".join(n for _, n in names)
    res = _fit(formula, df)
    rows = []
    for k, nm in names:
        b, se = res.params[nm], res.bse[nm]
        rows.append({"rel": k, "coef": b, "se": se, "lo": b - 1.96 * se, "hi": b + 1.96 * se})
    rows.append({"rel": ref, "coef": 0.0, "se": 0.0, "lo": 0.0, "hi": 0.0})
    coefs = pd.DataFrame(rows).sort_values("rel").reset_index(drop=True)
    leads = [nm for k, nm in names if k <= -2]
    pt = None
    if leads:
        pre = df[df["rel"] < 0].assign(trel=lambda d: d["treated"] * d["rel"])
        slope = _fit("ly ~ C(unit) + C(month) + trel", pre)
        joint = smf.ols(formula, data=df).fit(cov_type="HC1").f_test(" , ".join(f"{n} = 0" for n in leads))
        pt = {"slope": float(slope.params["trel"]), "pvalue": float(slope.pvalues["trel"]),
              "joint_F_pvalue_hc1": float(joint.pvalue), "df": len(leads),
              "pass": bool(slope.pvalues["trel"] > 0.05)}
    n_tr = df.loc[df["treated"] == 1, "unit"].nunique()
    warn = None if n_tr >= MIN_TREATED_FOR_CLUSTER else         f"처치 행정동이 {n_tr}개라 군집 표준오차를 쓸 수 없어 HC1을 썼음. 신뢰구간이 좁게 나올 수 있으니 합성통제 결과를 우선 참고."
    return {"coefs": coefs, "pretrend": pt, "n_obs": int(res.nobs), "warning": warn}


def did_att(panel: pd.DataFrame) -> dict:
    df = panel.copy()
    df["ly"] = np.log(df["y"])
    df["tp"] = ((df["treated"] == 1) & (df["rel"] >= 0)).astype(float)
    res = _fit("ly ~ C(unit) + C(month) + tp", df)
    b, se = res.params["tp"], res.bse["tp"]
    return {"coef": float(b), "se": float(se), "effect_pct": float(np.exp(b) - 1),
            "ci_pct": [float(np.exp(b - 1.96 * se) - 1), float(np.exp(b + 1.96 * se) - 1)],
            "pvalue": float(res.pvalues["tp"]), "n_treated": int(df.loc[df.treated == 1, "unit"].nunique()),
            "n_control": int(df.loc[df.treated == 0, "unit"].nunique())}
