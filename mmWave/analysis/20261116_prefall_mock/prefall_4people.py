"""Retrain the pre-fall model with 4 real people: lee, kim (11-16) + vic, park (11-17). Analysis only, Pi not changed.

Same recipe as the deployed v3 (prefall_final_v3.py): fixed reference walking, 3 s windows every 0.5 s, label = drop
within 8 s, XGBoost, alarm = mean of last 3 windows >= threshold while upright. What changes:
  * the mock scenario profiles are measured from all 12 acted rounds (real_scenario_profiles_4p.json)
  * new mock sets (*_4p.pkl): train / val / test, walk-first ("lead") and right-after-getting-up ("exit")
  * real training trials from all 4 people
Test: each person left out in turn (model trained on the other 3 people + mock made without that person's rounds).
Both the deployed 15 inputs and 14 inputs (no stride variation) are scored, at thresholds 0.20-0.80.
Usage: python prefall_4people.py   → prefall_4people_result.json
"""
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import compare_pi_models as C  # noqa: E402
import prefall_cross_person as X  # noqa: E402
import prefall_final as F  # noqa: E402
import prefall_lead as L  # noqa: E402
import prefall_popbase as B  # noqa: E402
import prefall_threshold_sweep as S  # noqa: E402

PROFILE = "real_scenario_profiles_4p.json"
VARIANTS = {"15 inputs (Pi v3 recipe)": list(range(15)), "14 inputs (no stride variation)": [i for i in range(15) if i != 4]}
CTRL_MAX_PCT = 25.0


def gen_jobs(ss):
    jobs = []
    for name, seed in (("train", 9100), ("val", 9200), ("test", 9300)):
        jobs.append((f"mock_lead_{name}_4p.pkl", [], seed, False))
        jobs.append((f"mock_exit_{name}_4p.pkl", [], seed + 50, True))
    for i, p in enumerate(sorted(ss)):
        jobs.append((f"mock_lead_not_{p}_4p.pkl", ss[p], 9400 + i, False))
        jobs.append((f"mock_exit_not_{p}_4p.pkl", ss[p], 9600 + i, True))
    return jobs


def make_mock(ss):
    if not os.path.exists(os.path.join(HERE, PROFILE)):
        subprocess.run([sys.executable, os.path.join(HERE, "real_scenario_profiles.py")] + [os.path.join(C.SES, s) for v in ss.values() for s in v],
                       check=True, env={**os.environ, "PROFILE_OUT": PROFILE})
    running = []
    for pkl, excl, seed, exit_start in gen_jobs(ss):
        if os.path.exists(os.path.join(HERE, pkl)):
            continue
        cmd = [sys.executable, os.path.join(HERE, "mock_generator.py"), "--people", "40", "--per-kind", "4", "--seed", str(seed),
               "--profile", os.path.join(HERE, PROFILE), "--out", pkl, "--mix", "--skip-kind", F.SKIP]
        if exit_start:
            cmd += ["--lead-walk", "0", "3", "--start-stand"]
        for s in excl:
            cmd += ["--exclude-session", s]
        running.append(subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.DEVNULL))
        if len(running) >= 4:
            running.pop(0).wait()
    for p in running:
        p.wait()


def sub(eps, sel):
    return [{**e, "X": e["X"][:, sel], "gate": e["gates"]["none"]} for e in eps]


def main():
    ss = X.scenario_sessions()
    print("people:", {k: len(v) for k, v in ss.items()}, flush=True)
    make_mock(ss)
    print("mock ready", flush=True)
    ref = B.reference()
    tr = B.mock("mock_lead_train_4p.pkl", ref, "all") + B.mock("mock_exit_train_4p.pkl", ref, "all")
    te = B.mock("mock_lead_test_4p.pkl", ref, "all") + B.mock("mock_exit_test_4p.pkl", ref, "all")
    va = B.mock("mock_lead_val_4p.pkl", ref, "all") + B.mock("mock_exit_val_4p.pkl", ref, "all")
    R_all, W_all = B.real([s for v in ss.values() for s in v], ref), B.walk_X(ref)
    per = {}
    for p in sorted(ss):
        refp = B.reference(exclude=p)
        per[p] = (B.mock(f"mock_lead_not_{p}_4p.pkl", refp, f"not{p}") + B.mock(f"mock_exit_not_{p}_4p.pkl", refp, f"not{p}"),
                  B.real([s for q, v in ss.items() if q != p for s in v], refp), B.walk_X(refp, p), B.real(ss[p], refp))
    result = {"people": {k: len(v) for k, v in ss.items()}, "models": {}}
    for var, sel in VARIANTS.items():
        full = L.train(sub(tr, sel), sub(R_all, sel), W_all[:, sel], ("h", 8.0))
        ts, vs = sub(te, sel), sub(va, sel)
        mock_p = [full.predict_proba(e["X"])[:, 1] for e in ts]
        val_thr = L.pick(vs, [full.predict_proba(e["X"])[:, 1] for e in vs], 3, 0.5)
        real_eps, real_p, who = [], [], []
        for p, (m_not, r_other, w_not, own) in per.items():
            mp = L.train(sub(m_not, sel), sub(r_other, sel), w_not[:, sel], ("h", 8.0))
            o = sub(own, sel)
            real_eps += o
            real_p += [mp.predict_proba(e["X"])[:, 1] for e in o]
            who += [p] * len(o)
        rows = []
        for thr in S.THRESHOLDS:
            c, f, ca, cn, leads, _ = S.counts(real_eps, real_p, thr)
            mc, mf, mca, mcn, mleads, mfar = S.counts(ts, mock_p, thr)
            by = {}
            for p in per:
                idx = [i for i, q in enumerate(who) if q == p]
                pc, pf, pca, pcn, pl, _ = S.counts([real_eps[i] for i in idx], [real_p[i] for i in idx], thr)
                by[p] = {"caught": pc, "falls": pf, "control_alarm": pca, "controls": pcn,
                         "mean_lead": round(float(np.mean(pl)), 2) if pl else None}
            rows.append({"threshold": thr, "real_caught": c, "real_falls": f, "real_control_alarm": ca, "real_controls": cn,
                         "real_mean_lead": round(float(np.mean(leads)), 2) if leads else None, "by_person": by,
                         "mock_caught_pct": round(100 * mc / mf, 1), "mock_false_alarms_per_h": round(mfar, 2),
                         "mock_mean_lead": round(float(np.mean(mleads)), 2) if mleads else None})
        at = next(r for r in rows if abs(r["threshold"] - 0.5) < 1e-9)
        ok = [r for r in rows if 100 * r["real_control_alarm"] / r["real_controls"] <= CTRL_MAX_PCT]
        best = max(ok, key=lambda r: (r["real_caught"], r["threshold"])) if ok else None
        result["models"][var] = {"validation_threshold_2_per_h": round(float(val_thr), 3), "at_0.50": at,
                                 f"best_with_controls_le_{int(CTRL_MAX_PCT)}pct": best, "rows": rows}
        print(f"\n== {var}  (threshold for <=2 false alarms/h on validation mock: {val_thr:.3f})")
        for r in rows:
            if 0.35 <= r["threshold"] <= 0.65:
                print(f"thr {r['threshold']:.3f} | real {r['real_caught']:2d}/{r['real_falls']} ctrl {r['real_control_alarm']:2d}/{r['real_controls']} lead {r['real_mean_lead']} "
                      f"{ {p: (v['caught'], v['falls'], v['control_alarm']) for p, v in r['by_person'].items()} } | mock {r['mock_caught_pct']:5.1f}% FA/h {r['mock_false_alarms_per_h']:5.2f}",
                      flush=True)
        json.dump(result, open(os.path.join(HERE, "prefall_4people_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
