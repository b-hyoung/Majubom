"""v3 without stride variation (2026-11-17, analysis only, not deployed).

Stride metrics were dropped from the server's fall-risk rule earlier (stride is estimated as speed / cadence and is
unreliable in a 3 s window), but the deployed pre-fall model v3 still uses stride_cv_ratio (column 4 of 15).
This retrains v3 without it (14 features), and with only the 4 server-rule metrics (13: also no straightness), and compares on the same tests as prefall_threshold_sweep.py:
  real = lee and kim, each left out (23 falls, 24 controls); mock = new mock test (walk-first + right after getting up)
at thresholds 0.20-0.80, at the deployed 0.50, and at the best threshold with <= 6/24 control trials alarming.
Usage: python prefall_no_stride.py   → prefall_no_stride_result.json
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prefall_cross_person as X  # noqa: E402
import prefall_lead as L  # noqa: E402
import prefall_popbase as B  # noqa: E402
import prefall_threshold_sweep as S  # noqa: E402
import prefall_v3_path as V  # noqa: E402

VARIANTS = {"v3 (15, deployed)": list(range(15)), "v3 without stride_cv (14)": [i for i in range(15) if i != 4],
            # only the server rule's 4 metrics (speed, speed_cv, sway, freeze) and their changes: no stride_cv, no straightness
            "4 metrics only (13)": [i for i in range(15) if i not in (4, 5)]}
CTRL_MAX = 6


def main():
    ss = X.scenario_sessions()
    ref = B.reference()
    tr = V.mock("mock_lead_train.pkl", ref, "all") + V.mock("mock_exit_train.pkl", ref, "all")
    te = V.mock("mock_lead_test.pkl", ref, "all") + V.mock("mock_exit_test.pkl", ref, "all")
    R_all, W_all = V.real([s for v in ss.values() for s in v], ref), V.walk_X(ref)
    per = {}
    for p in sorted(ss):
        refp = B.reference(exclude=p)
        per[p] = (V.mock(f"mock_lead_not_{p}.pkl", refp, f"not{p}") + V.mock(f"mock_exit_not_{p}.pkl", refp, f"not{p}"),
                  V.real([s for q, v in ss.items() if q != p for s in v], refp), V.walk_X(refp, p), V.real(ss[p], refp))
    result = {"control_limit": CTRL_MAX, "models": {}}
    for var, sel in VARIANTS.items():
        model = L.train(V.sub(tr, sel), V.sub(R_all, sel), W_all[:, sel], ("h", 8.0))
        ts = V.sub(te, sel)
        mock_p = [model.predict_proba(e["X"])[:, 1] for e in ts]
        real_eps, real_p, person = [], [], []
        for p, (m_not, r_other, w_not, own) in per.items():
            mp = L.train(V.sub(m_not, sel), V.sub(r_other, sel), w_not[:, sel], ("h", 8.0))
            o = V.sub(own, sel)
            real_eps += o
            real_p += [mp.predict_proba(e["X"])[:, 1] for e in o]
            person += [p] * len(o)
        rows = []
        for thr in S.THRESHOLDS:
            c, f, ca, cn, leads, _ = S.counts(real_eps, real_p, thr)
            mc, mf, mca, mcn, mleads, mfar = S.counts(ts, mock_p, thr)
            by = {}
            for p in per:
                idx = [i for i, q in enumerate(person) if q == p]
                pc, pf, pca, pcn, pl, _ = S.counts([real_eps[i] for i in idx], [real_p[i] for i in idx], thr)
                by[p] = {"caught": pc, "falls": pf, "control_alarm": pca, "controls": pcn}
            rows.append({"threshold": thr, "real_caught": c, "real_falls": f, "real_control_alarm": ca, "real_controls": cn,
                         "real_mean_lead": round(float(np.mean(leads)), 2) if leads else None, "by_person": by,
                         "mock_caught_pct": round(100 * mc / mf, 1), "mock_false_alarms_per_h": round(mfar, 2),
                         "mock_mean_lead": round(float(np.mean(mleads)), 2) if mleads else None})
        at = next(r for r in rows if abs(r["threshold"] - 0.5) < 1e-9)
        ok = [r for r in rows if r["real_control_alarm"] <= CTRL_MAX]
        best = max(ok, key=lambda r: (r["real_caught"], r["threshold"]))
        result["models"][var] = {"at_0.50": at, f"best_with_controls_le_{CTRL_MAX}": best, "rows": rows}
        print(f"\n== {var}")
        for r in rows:
            print(f"thr {r['threshold']:.3f} | real {r['real_caught']:2d}/{r['real_falls']} ctrl {r['real_control_alarm']:2d}/24 lead {r['real_mean_lead']} "
                  f"{ {p: (v['caught'], v['falls']) for p, v in r['by_person'].items()} } | mock {r['mock_caught_pct']:5.1f}% FA/h {r['mock_false_alarms_per_h']:5.2f} lead {r['mock_mean_lead']}",
                  flush=True)
        json.dump(result, open(os.path.join(HERE, "prefall_no_stride_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
