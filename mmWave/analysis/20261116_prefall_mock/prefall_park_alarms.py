"""Why does the Pi model alarm so often on park's trials without a fall? (2026-11-17, analysis only)

Replays every trial of each person through mmWave/prefall_predictor.py (Pi v3, threshold 0.50) and, for each alarm in a
control trial, records the cue step it fell in, the body height against the upright cut (0.8 x reference walking height),
and the gait inputs at that moment. Also per person: body height while walking and the height reached while crouching /
sitting / stopping, to see whether the upright gate still lets those moments through.
Usage: python prefall_park_alarms.py   → prefall_park_alarms_result.json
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
import real_scenario_profiles as RS  # noqa: E402

THR = 0.50


def cue_at(cues, t):
    lab = cues[0][0]
    for name, at in cues:
        if at - cues[0][1] <= t:
            lab = name
    return lab


def main():
    ss = X.scenario_sessions()
    pred = PreFallPredictor()
    cut = pred.upright * float(pred.meta["reference_walk_z"])
    out = {"upright_cut_m": round(cut, 3), "people": {}}
    for person in ("lee", "kim", "vic", "park"):
        rows, heights = [], {"walk": [], "low_point": {}}
        for t in C.trials(ss[person]):
            cues = RS.load_cues(os.path.join(C.SES, t["session"]))[t["trial"]]
            f = t["frames"]
            heights["walk"].append(float(np.median(f[(f[:, 0] >= 3) & (f[:, 0] <= 14), 3])))
            if t["drop"] is None:
                heights["low_point"].setdefault(t["kind"], []).append(float(np.percentile(f[f[:, 0] > 15, 3], 5)))
                pred.reset(start=0.0)
                for row in f:
                    r = pred.update(*row)
                    if r and r["alarm"] and r["mean3"] >= THR:
                        end = max(pred.rows)
                        g = pred.rows[end]
                        zs = [q[3] for q in pred.recent if end - 0.5 < q[0] <= end]
                        rows.append({"trial": f"{t['session'][-6:]}#{t['trial']}", "kind": t["kind"], "t": round(r["t"], 1),
                                     "cue": cue_at(cues, r["t"]), "score": round(r["mean3"], 2), "z": round(float(np.median(zs)), 2),
                                     "speed_ratio": round(g["speed"] / pred.base["speed"], 2),
                                     "speed_cv_ratio": round(g["speed_cv"] / pred.base["speed_cv"], 2),
                                     "sway_ratio": round(g["sway"] / max(pred.base["sway"], 0.01), 2),
                                     "freeze": round(g["freeze_ratio"], 2), "straightness": round(g["straightness"], 2)})
                        break      # first alarm of the trial is enough
        summary = {"walk_height_m": round(float(np.median(heights["walk"])), 2),
                   "low_point_m": {k: round(float(np.median(v)), 2) for k, v in heights["low_point"].items()},
                   "first_alarms": rows}
        out["people"][person] = summary
        print(f"\n== {person}: walking height {summary['walk_height_m']} m (upright cut {cut:.2f} m), "
              f"lowest point in controls {summary['low_point_m']}")
        for r in rows:
            print("  ", r)
    json.dump(out, open(os.path.join(HERE, "prefall_park_alarms_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
