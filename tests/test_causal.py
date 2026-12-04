import numpy as np
import pandas as pd

from slp.causal.did import did_att, event_study
from slp.causal.synth import fit_weights, synth_control


def _panel(effect=0.10, n_tr=6, n_ct=30, pre=12, post=12, pretrend=0.0, seed=0):
    rng = np.random.default_rng(seed)
    rels = np.arange(-pre, post + 1)
    common = 0.01 * rels + 0.05 * np.sin(rels / 2)
    rows = []
    for u in range(n_tr + n_ct):
        tr = u < n_tr
        base = rng.normal(10, 0.3)
        for k in rels:
            ly = base + common[k + pre] + rng.normal(0, 0.01)
            if tr:
                ly += pretrend * k + (np.log1p(effect) if k >= 0 else 0)
            rows.append((f"U{u}", f"m{k + pre:02d}", float(np.exp(ly)), int(tr), int(k)))
    return pd.DataFrame(rows, columns=["unit", "month", "y", "treated", "rel"])


def test_did_recovers_effect_and_passes_pretrend():
    p = _panel(0.10)
    att = did_att(p)
    assert abs(att["effect_pct"] - 0.10) < 0.02
    assert att["ci_pct"][0] < 0.10 < att["ci_pct"][1]
    es = event_study(p)
    assert es["pretrend"]["pass"]
    post = es["coefs"][es["coefs"]["rel"] >= 0]["coef"]
    assert np.allclose(np.exp(post) - 1, 0.10, atol=0.03)


def test_pretrend_detected():
    es = event_study(_panel(0.10, pretrend=0.01))
    assert not es["pretrend"]["pass"]


def test_synth_weights_simplex_and_effect():
    rng = np.random.default_rng(1)
    Y0 = rng.normal(1, 0.1, (12, 8))
    w_true = np.array([0.5, 0.3, 0.2, 0, 0, 0, 0, 0])
    w = fit_weights(Y0 @ w_true, Y0)
    assert np.isclose(w.sum(), 1) and (w >= 0).all()
    assert np.allclose(w, w_true, atol=0.05)
    sc = synth_control(_panel(0.10, n_tr=3, n_ct=20), n_placebo=10)
    assert abs(sc["effect_pct"] - 0.10) < 0.03
