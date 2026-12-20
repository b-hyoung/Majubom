"""Deployed Pi model on people it has never seen: vic and park (recorded 2026-11-17).

Replays each trial frame by frame through mmWave/prefall_predictor.py exactly as the Pi reader runs it (v3, 15 features,
fixed reference walking, mean of last 3 windows, upright gate). Same scoring as the other experiments:
  fall trial caught = first alarm after the warning cue (stagger / short steps) and before the drop starts; lead = drop - alarm
  alarm before the warning cue is counted separately; control trial = any alarm at all.
Thresholds 0.40-0.60 (Pi uses 0.50).
Usage: python prefall_new_people.py [person ...]   → prefall_new_people_result.json
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
from prefall_predictor import PreFallPredictor  # noqa: E402
import compare_pi_models as C  # noqa: E402
import prefall_cross_person as X  # noqa: E402

THRESHOLDS = [0.40, 0.45, 0.50, 0.55, 0.60]


def replay(pred, t):
    pred.reset(start=0.0)
    stop = t["drop"] if t["drop"] is not None else t["frames"][-1, 0] + 1
    out = []
    for row in t["frames"]:
        if row[0] >= stop:
            break
        r = pred.update(*row)
        if r:
            out.append((r["t"], r["mean3"], r["upright"], len(pred.probs) == 3))
    return out


def main():
    people = sys.argv[1:] or ["vic", "park"]
    ss = X.scenario_sessions()
    pred = PreFallPredictor()
    result = {"model": f"v{pred.meta['version']}", "pi_threshold": pred.thr, "people": {}}
    for person in people:
        trials = C.trials(ss[person])
        scored = [(t, replay(pred, t)) for t in trials]
        rows = []
        for thr in THRESHOLDS:
            r = {"threshold": thr, "falls": 0, "caught": 0, "early_alarm": 0, "leads": [], "controls": 0, "control_alarm": 0,
                 "by_kind": {}}
            for t, s in scored:
                alarms = [a for a, m, up, full in s if full and up and m >= thr]
                k = r["by_kind"].setdefault(t["kind"], {"n": 0, "alarm_or_caught": 0})
                k["n"] += 1
                if t["drop"] is not None:
                    r["falls"] += 1
                    ok = [a for a in alarms if t["warn"] <= a < t["drop"]]
                    r["early_alarm"] += any(a < t["warn"] for a in alarms)
                    if ok:
                        r["caught"] += 1
                        k["alarm_or_caught"] += 1
                        r["leads"].append(round(t["drop"] - ok[0], 2))
                else:
                    r["controls"] += 1
                    r["control_alarm"] += bool(alarms)
                    k["alarm_or_caught"] += bool(alarms)
            r["mean_lead"] = round(float(np.mean(r["leads"])), 2) if r["leads"] else None
            rows.append(r)
            print(f"{person} thr {thr:.2f}: caught {r['caught']}/{r['falls']} lead {r['mean_lead']} early {r['early_alarm']} | "
                  f"controls alarm {r['control_alarm']}/{r['controls']} | {r['by_kind']}", flush=True)
        result["people"][person] = rows
    json.dump(result, open(os.path.join(HERE, "prefall_new_people_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
