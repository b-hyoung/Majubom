"""Fix test for park's false alarms: switch from the fixed reference to the person's own walking once it is known.

prefall_park_alarms.py showed park walks with a higher radar body height (1.18 m vs 0.88-1.0 m) and more sway than the
fixed reference (0.028 m), so (1) the fixed upright cut (0.78 m) does not block crouching / sitting, and (2) park's normal
walking already looks unsteady. The Pi model keeps the reference so it can warn right after getting out of bed.
Variants (same Pi v3 model file, no retraining; replayed frame by frame like the Pi reader):
  pi            = as deployed
  own_height    = after 10 s of walking, upright cut = 0.8 x the person's own walking height
  own_all       = after 10 s of walking, also the gait ratios use the person's own walking (as v2 did), reference before
Usage: python prefall_personal_switch.py   → prefall_personal_switch_result.json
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

THRESHOLDS = [0.45, 0.50, 0.55]
SWITCH_SEC = 10.0


class Switching(PreFallPredictor):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode

    def reset(self, start=None):
        super().reset(start)
        self.switched = False
        self.own = None

    def update(self, t, x, y, z, speed, npts=0):
        r = super().update(t, x, y, z, speed, npts)
        if self.mode != "pi" and not self.switched and self.t0 is not None and t - self.t0 >= SWITCH_SEC:
            self.switched = True
            own = self._baseline()
            zs = [f[3] for f in self.first if 1.0 <= f[0] <= SWITCH_SEC]
            if own and zs and own["speed"] >= self.min_walk_speed:     # only if those 10 s were walking
                self.own = own
                self.walk_z = float(np.median(zs))
                if self.mode == "own_all":
                    self.base = own
        return r


def score(pred, trials):
    out = {thr: {"caught": 0, "falls": 0, "ctrl_alarm": 0, "controls": 0, "leads": []} for thr in THRESHOLDS}
    bases = []
    for t in trials:
        pred.reset(start=0.0)
        stop = t["drop"] if t["drop"] is not None else t["frames"][-1, 0] + 1
        s = []
        for row in t["frames"]:
            if row[0] >= stop:
                break
            r = pred.update(*row)
            if r:
                s.append((r["t"], r["mean3"], r["upright"], len(pred.probs) == 3))
        if getattr(pred, "own", None):
            bases.append((pred.own["speed"], pred.own["sway"], pred.walk_z))
        for thr in THRESHOLDS:
            al = [a for a, m, up, full in s if full and up and m >= thr]
            o = out[thr]
            if t["drop"] is not None:
                o["falls"] += 1
                ok = [a for a in al if t["warn"] <= a < t["drop"]]
                if ok:
                    o["caught"] += 1
                    o["leads"].append(t["drop"] - ok[0])
            else:
                o["controls"] += 1
                o["ctrl_alarm"] += bool(al)
    return out, bases


def main():
    ss = X.scenario_sessions()
    result = {}
    for mode in ("pi", "own_height", "own_all"):
        pred = Switching(mode)
        result[mode] = {}
        print(f"\n== {mode}")
        for person in ("lee", "kim", "vic", "park"):
            out, bases = score(pred, C.trials(ss[person]))
            result[mode][person] = {str(k): {**{x: v[x] for x in ("caught", "falls", "ctrl_alarm", "controls")},
                                             "mean_lead": round(float(np.mean(v["leads"])), 2) if v["leads"] else None}
                                    for k, v in out.items()}
            if bases:
                b = np.median(np.array(bases), axis=0)
                result[mode][person]["own_walking"] = {"speed": round(float(b[0]), 3), "sway": round(float(b[1]), 3), "height": round(float(b[2]), 2)}
            print(f"{person:5s}", " | ".join(f"thr {k:.2f}: falls {v['caught']}/{v['falls']} ctrl {v['ctrl_alarm']}/{v['controls']}" for k, v in out.items()),
                  result[mode][person].get("own_walking", ""), flush=True)
    json.dump(result, open(os.path.join(HERE, "prefall_personal_switch_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
