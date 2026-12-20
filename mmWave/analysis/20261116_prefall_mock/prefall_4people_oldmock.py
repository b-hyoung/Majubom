"""Why did the 4-person retrain (prefall_4people.py) score lower? Separate the two changes. Analysis only.

Same left-out test (each of lee, kim, vic, park), 15 inputs, threshold sweep. Three training setups:
  A  old mock (lee+kim profiles) + real trials of the other people from lee/kim only   = the deployed recipe (Pi v3)
  B  old mock (lee+kim profiles) + real trials of the other 3 people                   = only more real people
  C  new mock (4-person profiles) + real trials of the other 3 people                  = prefall_4people.py
Old mock made without the left-out person: mock_*_not_lee / not_kim; for vic and park the old train sets never saw them.
Usage: python prefall_4people_oldmock.py   → prefall_4people_oldmock_result.json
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

OLD = ("lee", "kim")


def sub(eps):
    return [{**e, "gate": e["gates"]["none"]} for e in eps]


def old_mock(p, refp):
    if p in OLD:
        return B.mock(f"mock_lead_not_{p}.pkl", refp, f"not{p}") + B.mock(f"mock_exit_not_{p}.pkl", refp, f"not{p}")
    return B.mock("mock_lead_train.pkl", refp, f"not{p}") + B.mock("mock_exit_train.pkl", refp, f"not{p}")


def new_mock(p, refp):
    return B.mock(f"mock_lead_not_{p}_4p.pkl", refp, f"not{p}") + B.mock(f"mock_exit_not_{p}_4p.pkl", refp, f"not{p}")


def main():
    ss = X.scenario_sessions()
    setups = {"A old mock + lee/kim real": (old_mock, OLD), "B old mock + 3 other people real": (old_mock, None),
              "C new 4-person mock + 3 other people real": (new_mock, None)}
    result = {}
    for name, (mk, real_people) in setups.items():
        eps, probs, who = [], [], []
        for p in sorted(ss):
            refp = B.reference(exclude=p)
            others = [q for q in ss if q != p and (real_people is None or q in real_people)]
            model = L.train(sub(mk(p, refp)), sub(B.real([s for q in others for s in ss[q]], refp)), B.walk_X(refp, p), ("h", 8.0))
            own = sub(B.real(ss[p], refp))
            eps += own
            probs += [model.predict_proba(e["X"])[:, 1] for e in own]
            who += [p] * len(own)
        rows = []
        for thr in S.THRESHOLDS:
            by = {}
            for p in sorted(ss):
                idx = [i for i, q in enumerate(who) if q == p]
                c, f, ca, cn, leads, _ = S.counts([eps[i] for i in idx], [probs[i] for i in idx], thr)
                by[p] = (c, f, ca, cn)
            tot = [sum(v[i] for v in by.values()) for i in range(4)]
            rows.append({"threshold": thr, "caught": tot[0], "falls": tot[1], "control_alarm": tot[2], "controls": tot[3], "by_person": by})
        result[name] = rows
        print(f"\n== {name}")
        for r in rows:
            if 0.35 <= r["threshold"] <= 0.6:
                print(f"thr {r['threshold']:.3f} | {r['caught']:2d}/{r['falls']} ctrl {r['control_alarm']:2d}/{r['controls']} | "
                      + " ".join(f"{p} {v[0]}/{v[1]} c{v[2]}" for p, v in r["by_person"].items()), flush=True)
        json.dump(result, open(os.path.join(HERE, "prefall_4people_oldmock_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
