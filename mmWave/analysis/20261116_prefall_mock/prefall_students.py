"""All acted pre-fall recordings so far: 4 people from 11-16/11-17 (lee, kim, vic, park; 3 rounds each, old room) +
students s01-s04 (12-04, 12-11; 1 round each, dizzy skipped, new room). Analysis only, Pi not changed.

1. Recording check per student session: trials, falls with a drop found, walking height and speed vs the reference.
2. Deployed Pi model v3 (mmWave/models/prefall_xgb.json, threshold from its meta) run as-is on every trial.
   lee/kim were in its training data; vic, park and the students were never seen.
3. Retrain with the v3 recipe, each person left out in turn (old mock + the other people's real trials):
   a) trained on the 4 old-room people only   b) trained on everyone else (old-room people + other students).
   Same threshold sweep; caught falls compared at the same number of control trials with an alarm.
Usage: python prefall_students.py   → prefall_students_result.json
"""
import json
import os
import sys

import numpy as np
import xgboost as xgb

HERE = os.path.dirname(os.path.abspath(__file__))
MMW = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
import compare_pi_models as C  # noqa: E402
import prefall_cross_person as X  # noqa: E402
import prefall_lead as L  # noqa: E402
import prefall_popbase as B  # noqa: E402
import prefall_real_aug as A  # noqa: E402
import prefall_threshold_sweep as S  # noqa: E402

OLD = ("lee", "kim", "vic", "park")


def check(ss, ref):
    out = {}
    for p, sessions in ss.items():
        if p in OLD:
            continue
        for s in sessions:
            ts = C.trials([s])
            rows = []
            for t in ts:
                f = t["frames"]
                w = f[(f[:, 0] >= 2) & (f[:, 0] <= 10)]
                rows.append({"trial": t["trial"], "kind": t["kind"], "dur": round(float(f[-1, 0]), 1),
                             "drop": None if t["drop"] is None else round(t["drop"], 1),
                             "walk_z": round(float(np.median(w[:, 3])), 2) if len(w) else None,
                             "walk_speed": round(float(np.median(w[:, 4])), 2) if len(w) else None,
                             "y_range": [round(float(f[:, 2].min()), 1), round(float(f[:, 2].max()), 1)]})
            out[p] = {"session": s, "usable": len(ts), "trials": rows}
            print(p, s, "usable", len(ts), [(r["kind"][:8], r["drop"], r["walk_z"], r["walk_speed"]) for r in rows], flush=True)
    return out


def per_person(eps, probs, who, thr):
    by = {}
    for p in dict.fromkeys(who):
        idx = [i for i, q in enumerate(who) if q == p]
        c, f, ca, cn, leads, _ = S.counts([eps[i] for i in idx], [probs[i] for i in idx], thr)
        by[p] = {"caught": c, "falls": f, "control_alarm": ca, "controls": cn,
                 "mean_lead": round(float(np.mean(leads)), 2) if leads else None}
    return by


def deployed(ss):
    meta = json.load(open(os.path.join(MMW, "models", "prefall_xgb_meta.json"), encoding="utf-8"))
    m = xgb.XGBClassifier()
    m.load_model(os.path.join(MMW, "models", "prefall_xgb.json"))
    ref = {**meta["reference"], "walk_z": meta["reference_walk_z"]}
    eps, probs, who = [], [], []
    for p, sessions in ss.items():
        for e in A.sub(B.real(sessions, ref)):
            eps.append(e); probs.append(m.predict_proba(e["X"])[:, 1]); who.append(p)
    thr = meta["threshold"]
    by = per_person(eps, probs, who, thr)
    print(f"\n== deployed v3 at its threshold {thr}", flush=True)
    for p, v in by.items():
        print(f"  {p:5s} caught {v['caught']}/{v['falls']} ctrl alarm {v['control_alarm']}/{v['controls']} lead {v['mean_lead']}", flush=True)
    return {"threshold": thr, "seen_in_training": ["lee", "kim"], "by_person": by}


def sweep(eps, probs, who):
    rows = []
    for thr in S.THRESHOLDS:
        c, f, ca, cn, leads, _ = S.counts(eps, probs, thr)
        rows.append({"threshold": thr, "caught": c, "falls": f, "control_alarm": ca, "controls": cn,
                     "mean_lead": round(float(np.mean(leads)), 2) if leads else None, "by_person": per_person(eps, probs, who, thr)})
    return rows


def best_at(rows, lim):
    ok = [r for r in rows if r["control_alarm"] <= lim]
    return max(ok, key=lambda r: (r["caught"], -r["control_alarm"])) if ok else None


def lopo(ss, train_people):
    """Each person left out; trained on old mock + real trials of train_people(p) (never p itself)."""
    eps, probs, who = [], [], []
    for p in ss:
        refp = B.reference(exclude=p)
        others = [s for q in train_people(p) for s in ss[q]]
        model = L.train(A.sub(A.old_mock(p, refp)), A.sub(B.real(others, refp)), B.walk_X(refp, p), ("h", 8.0))
        for e in A.sub(B.real(ss[p], refp)):
            eps.append(e); probs.append(model.predict_proba(e["X"])[:, 1]); who.append(p)
    return eps, probs, who


def show(name, rows, limits):
    print(f"\n== {name}", flush=True)
    for lim in limits:
        b = best_at(rows, lim)
        if b:
            print(f"  ctrl<={lim}: thr {b['threshold']:.3f} caught {b['caught']}/{b['falls']} ctrl {b['control_alarm']}/{b['controls']} lead {b['mean_lead']} | "
                  + " ".join(f"{p} {v['caught']}/{v['falls']} c{v['control_alarm']}" for p, v in b["by_person"].items()), flush=True)
    at = next(r for r in rows if abs(r["threshold"] - 0.5) < 1e-9)
    print(f"  thr 0.50: caught {at['caught']}/{at['falls']} ctrl {at['control_alarm']}/{at['controls']} | "
          + " ".join(f"{p} {v['caught']}/{v['falls']} c{v['control_alarm']}" for p, v in at["by_person"].items()), flush=True)


def main():
    ss = X.scenario_sessions()
    ss = {p: ss[p] for p in sorted(ss, key=lambda p: (p not in OLD, OLD.index(p) if p in OLD else p))}
    students = [p for p in ss if p not in OLD]
    print("people:", {k: len(v) for k, v in ss.items()}, flush=True)
    ref = B.reference()
    result = {"people": ss, "reference": ref, "check": check(ss, ref), "deployed_v3": deployed(ss)}
    out = os.path.join(HERE, "prefall_students_result.json")
    json.dump(result, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)

    setups = {"a_old_room_people_only": lambda p: [q for q in OLD if q != p],
              "b_everyone_else": lambda p: [q for q in ss if q != p]}
    result["retrain"] = {}
    for name, tp in setups.items():
        eps, probs, who = lopo(ss, tp)
        rows = sweep(eps, probs, who)
        si = [i for i, q in enumerate(who) if q in students]
        srows = sweep([eps[i] for i in si], [probs[i] for i in si], [who[i] for i in si])
        nc_all, nc_st = rows[0]["controls"], srows[0]["controls"]
        show(f"{name}: all people (controls {nc_all})", rows, (round(nc_all / 8), round(nc_all / 6), round(nc_all / 4)))
        show(f"{name}: students only (controls {nc_st})", srows, (1, 2, 3, 4))
        result["retrain"][name] = {"all": rows, "students": srows}
        json.dump(result, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)


if __name__ == "__main__":
    main()
