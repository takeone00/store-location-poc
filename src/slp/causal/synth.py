"""합성통제 (Synthetic Control, PRD F4).

pysyncon 대신 같은 원리(Abadie 2010: 사전기간 결과변수 적합, w ≥ 0, Σw = 1)를 SLSQP로 직접 구현했다.
의존성을 줄이고 테스트를 쉽게 하기 위해서다. 공변량 가중(V 행렬)은 쓰지 않는다.
추론: 대조 행정동 각각을 가짜 처치군으로 돌린 공간 위약검정(in-space placebo).
  - p값: 사후/사전 RMSPE 비율 순위
  - 신뢰구간: 위약 사후 평균 격차 분포의 2.5~97.5% 분위로 효과를 뒤집어 구한 근사 구간
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize


def fit_weights(y1_pre: np.ndarray, Y0_pre: np.ndarray) -> np.ndarray:
    J = Y0_pre.shape[1]
    obj = lambda w: float(np.sum((y1_pre - Y0_pre @ w) ** 2))
    res = minimize(obj, np.full(J, 1 / J), method="SLSQP", bounds=[(0, 1)] * J,
                   constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1}], options={"maxiter": 500})
    w = np.clip(res.x, 0, None)
    return w / w.sum()


def _norm(df: pd.DataFrame, pre_cols) -> pd.DataFrame:
    return df.div(df[pre_cols].mean(axis=1), axis=0)


def synth_control(panel: pd.DataFrame, n_placebo: int = 30) -> dict:
    wide = panel.pivot_table(index="unit", columns="rel", values="y")
    treated = panel.loc[panel.treated == 1, "unit"].unique()
    controls = [u for u in wide.index if u not in set(treated)]
    rels = wide.columns.to_numpy()
    pre_cols = rels[rels < 0]
    post = rels >= 0
    y1 = wide.loc[treated].sum()
    y1n = y1 / y1[pre_cols].mean()
    Y0n = _norm(wide.loc[controls], pre_cols)

    def run(y, Y0):
        w = fit_weights(y[pre_cols].to_numpy(), Y0[pre_cols].T.to_numpy())
        synth = Y0.T.to_numpy() @ w
        gap = y.to_numpy() - synth
        pre_rmspe = np.sqrt(np.mean(gap[~post] ** 2))
        post_rmspe = np.sqrt(np.mean(gap[post] ** 2))
        return w, synth, gap, post_rmspe / max(pre_rmspe, 1e-9)

    w, synth, gap, ratio = run(y1n, Y0n)
    effect = float(np.mean(y1n.to_numpy()[post] / synth[post] - 1))
    placebo_ratios, placebo_effects = [], []
    for u in controls[:n_placebo]:
        others = [c for c in controls if c != u]
        _, s_p, _, r_p = run(Y0n.loc[u], Y0n.loc[others])
        placebo_ratios.append(r_p)
        placebo_effects.append(float(np.mean(Y0n.loc[u].to_numpy()[post] / s_p[post] - 1)))
    pr = np.array(placebo_ratios)
    pe = np.array(placebo_effects)
    pval = float((np.sum(pr >= ratio) + 1) / (len(pr) + 1))
    ci = [effect - float(np.quantile(pe, 0.975)), effect - float(np.quantile(pe, 0.025))] if len(pe) else [None, None]
    weights = pd.Series(w, index=controls).sort_values(ascending=False)
    scale = float(y1[pre_cols].mean())
    series = pd.DataFrame({"rel": rels, "treated": y1.to_numpy(), "synthetic": synth * scale})
    pre_fit = float(np.sqrt(np.mean(gap[~post] ** 2)))
    return {"effect_pct": effect, "ci_pct": ci, "pvalue": pval, "weights": weights[weights > 0.001],
            "series": series, "pre_rmspe_norm": pre_fit, "placebo_effects": pe, "n_placebo": len(pe)}
