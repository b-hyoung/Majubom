"""Mock data made from the real acted trials themselves, so all real data is used and the mock looks like what the radar
really sees (2026-11-18, analysis only, Pi not changed).

The old mock generator draws walking from a simple model and only copies a few ratios from the real trials; its stops,
sits and crouches start abruptly and every virtual person is about 0.98 m tall on the radar. park (1.27 m) and vic
alarmed mostly while slowing down to stop / sit / crouch, which the old mock never showed.
Here every real trial of the training people is copied K times, each copy changed like a different person would be:
  * body height on the radar x 0.85-1.35   (park walks at 1.27 m, the reference is 0.98 m)
  * slower / faster: time stretched x 0.85-1.20 (speed / cadence change together), then resampled to the recording's frame spacing
  * step length: path scaled x 0.90-1.10 around its centre
  * extra radar noise on x/y (AR, sd 0-0.015 m) and short point dropouts
  * 0-5 s cut from the start (half of the copies) so some start right after standing up
Fall labels move with the copy (warning cue and drop start are stretched too).
Setups, each person left out in turn (15 inputs, label = drop within 8 s, threshold sweep):
  B  old mock + real trials of the other 3 people                     (all real data, old mock)
  D  real-trial mock of the other 3 people + their real trials        (no old mock)
  E  old mock + real-trial mock + real trials
  F  new generator mock (mock_generator.py --wide-z --decel 1 4: people slow down 1-4 s before a deliberate stop / sit /
     crouch, body height 0.85-1.35 x) + real trials
  G  F's mock + real-trial mock + real trials
  H  generator calibrated to the real pre-fall moments (--fall-var 1.5 --fall-sway 1.3: real warnings vary more step to
     step than the old mock) and to real stops (--still-speed 0.03 0.12: people shift weight while standing) + real trials
  I  H + slow-down + heights (F's options)
Usage: python prefall_real_aug.py   → prefall_real_aug_result.json
"""
import json
import os
import pickle
import sys
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import compare_pi_models as C  # noqa: E402
import prefall_cross_person as X  # noqa: E402
import prefall_lead as L  # noqa: E402
import prefall_popbase as B  # noqa: E402
import prefall_threshold_sweep as S  # noqa: E402

K = int(os.environ.get("AUG_K", "20"))
CTRL_LIMITS = (6, 9, 12)          # control trials with an alarm (of 48) for the fair comparison
AUG = {"z": (0.85, 1.35), "time": (0.85, 1.20), "xy": (0.90, 1.10), "noise": (0.0, 0.015), "cut_p": 0.5, "cut": (0.0, 5.0)}


def augment(rng, t, aug=AUG):
    f = t["frames"]
    s_t, s_xy, s_z = rng.uniform(*aug["time"]), rng.uniform(*aug["xy"]), rng.uniform(*aug["z"])
    cut = rng.uniform(*aug["cut"]) if rng.random() < aug["cut_p"] else 0.0
    limit = t["warn"] - 3.5 if t["drop"] is not None else f[-1, 0] - 8.0
    cut = min(cut, max(0.0, limit))
    tt = (f[:, 0] - cut) * s_t
    keep = tt >= 0
    tt, g = tt[keep], f[keep]
    grid = np.arange(0.0, tt[-1], float(np.median(np.diff(f[:, 0]))))     # keep the recording's own frame spacing
    c = g[:, 1:3].mean(axis=0)
    xy = np.column_stack([np.interp(grid, tt, g[:, i]) for i in (1, 2)])
    xy = c + (xy - c) * s_xy
    sd = rng.uniform(*aug["noise"])
    if sd > 0:
        e = np.zeros_like(xy)
        for i in range(1, len(e)):
            e[i] = 0.85 * e[i - 1] + np.sqrt(1 - 0.85 ** 2) * rng.normal(0, sd, 2)
        xy = xy + e
    z = np.interp(grid, tt, g[:, 3]) * s_z
    sp = np.interp(grid, tt, g[:, 4]) * s_xy / s_t
    npts = g[np.clip(np.searchsorted(tt, grid), 0, len(tt) - 1), 5].copy()
    for _ in range(rng.poisson(len(grid) / 400)):              # short dropouts like the radar has
        i = rng.integers(len(grid)); npts[i:i + rng.integers(2, 6)] = 0
    out = np.column_stack([grid, xy, z, sp, npts])
    tr = lambda v: None if v is None else (v - cut) * s_t
    return {"kind": t["kind"], "frames": out, "drop": tr(t["drop"]), "warn": tr(t["warn"])}


def _windows(args):
    t, ref = args
    w = B.windows(t["frames"], t["drop"] if t["drop"] is not None else t["frames"][-1, 0], ref)
    return {**{k: t[k] for k in ("kind", "drop", "warn")}, **w} if w else None


def aug_eps(person, sessions, ref, tag, pool, k=K, aug=AUG, seed=0):
    path = os.path.join(HERE, f"aug_cache_{tag}_{person}_k{k}_s{seed}.pkl")
    if os.path.exists(path):
        return pickle.load(open(path, "rb"))
    rng = np.random.default_rng(1000 + seed * 17 + sum(map(ord, person)))
    trials = C.trials(sessions)
    copies = [augment(rng, t, aug) for t in trials for _ in range(k)]
    out = [e for e in pool.map(_windows, [(c, ref) for c in copies], chunksize=8) if e]
    pickle.dump(out, open(path, "wb"))
    return out


def sub(eps):
    return [{**e, "gate": e["gates"]["none"]} for e in eps]


def old_mock(p, refp, sfx=""):
    if p in ("lee", "kim"):
        return B.mock(f"mock_lead_not_{p}{sfx}.pkl", refp, f"not{p}") + B.mock(f"mock_exit_not_{p}{sfx}.pkl", refp, f"not{p}")
    return B.mock(f"mock_lead_train{sfx}.pkl", refp, f"not{p}") + B.mock(f"mock_exit_train{sfx}.pkl", refp, f"not{p}")


def evaluate(name, per, build):
    eps, probs, who = [], [], []
    for p, d in per.items():
        mock = build(p, d)
        model = L.train(sub(mock), sub(d["real_other"]), d["walk"], ("h", 8.0))
        own = sub(d["own"])
        eps += own
        probs += [model.predict_proba(e["X"])[:, 1] for e in own]
        who += [p] * len(own)
    rows = []
    for thr in S.THRESHOLDS:
        by = {}
        for p in per:
            idx = [i for i, q in enumerate(who) if q == p]
            c, f, ca, cn, leads, _ = S.counts([eps[i] for i in idx], [probs[i] for i in idx], thr)
            by[p] = [c, f, ca, cn]
        tot = [sum(v[i] for v in by.values()) for i in range(4)]
        c, f, ca, cn, leads, _ = S.counts(eps, probs, thr)
        rows.append({"threshold": thr, "caught": tot[0], "falls": tot[1], "control_alarm": tot[2], "controls": tot[3],
                     "mean_lead": round(float(np.mean(leads)), 2) if leads else None, "by_person": by})
    best = {}
    for lim in CTRL_LIMITS:
        ok = [r for r in rows if r["control_alarm"] <= lim]
        b = max(ok, key=lambda r: (r["caught"], -r["control_alarm"])) if ok else None
        best[f"ctrl_le_{lim}"] = b
    print(f"\n== {name}", flush=True)
    for lim, b in best.items():
        if b:
            print(f"  {lim}: thr {b['threshold']:.3f} caught {b['caught']}/{b['falls']} ctrl {b['control_alarm']}/{b['controls']} lead {b['mean_lead']} "
                  + " ".join(f"{p} {v[0]}/{v[1]} c{v[2]}" for p, v in b["by_person"].items()), flush=True)
    at = next(r for r in rows if abs(r["threshold"] - 0.5) < 1e-9)
    print(f"  thr 0.50: caught {at['caught']}/{at['falls']} ctrl {at['control_alarm']}/{at['controls']} "
          + " ".join(f"{p} {v[0]}/{v[1]} c{v[2]}" for p, v in at["by_person"].items()), flush=True)
    return {"best": best, "rows": rows}


def main():
    ss = X.scenario_sessions()
    setups = sys.argv[1:] or ["B", "D", "E"]
    pool = Pool(6)
    per = {}
    for p in sorted(ss):
        refp = B.reference(exclude=p)
        tag = f"not{p}"
        per[p] = {"refp": refp, "tag": tag,
                  "real_other": B.real([s for q, v in ss.items() if q != p for s in v], refp),
                  "walk": B.walk_X(refp, p), "own": B.real(ss[p], refp),
                  "aug": {q: aug_eps(q, ss[q], refp, tag, pool) for q in ss if q != p}}
        print(p, "ready:", {q: len(v) for q, v in per[p]["aug"].items()}, flush=True)
    builders = {"B": lambda p, d: old_mock(p, d["refp"]),
                "D": lambda p, d: [e for v in d["aug"].values() for e in v],
                "E": lambda p, d: old_mock(p, d["refp"]) + [e for v in d["aug"].values() for e in v],
                "F": lambda p, d: old_mock(p, d["refp"], "_dz"),
                "G": lambda p, d: old_mock(p, d["refp"], "_dz") + [e for v in d["aug"].values() for e in v],
                "H": lambda p, d: old_mock(p, d["refp"], "_cal"),
                "I": lambda p, d: old_mock(p, d["refp"], "_calz"),
                "H2": lambda p, d: old_mock(p, d["refp"], "_cals2"),
                "J": lambda p, d: old_mock(p, d["refp"], "_cal2")}
    names = {"B": "B old mock + 3 people real", "D": "D real-trial mock + 3 people real", "E": "E old mock + real-trial mock + 3 people real",
             "F": "F new generator (slow-down + heights) + 3 people real",
             "G": "G new generator + real-trial mock + 3 people real",
             "H": "H calibrated generator + 3 people real",
             "I": "I calibrated generator + slow-down + heights + 3 people real",
             "H2": "H2 same as H, other random seed",
             "J": "J stronger calibration (fall-var 2.0, fall-sway 1.5) + 3 people real"}
    out_path = os.path.join(HERE, "prefall_real_aug_result.json")
    result = json.load(open(out_path, encoding="utf-8")) if os.path.exists(out_path) else {}
    result["augment"] = {**AUG, "copies_per_trial": K}
    for s in setups:
        result[names[s]] = evaluate(names[s], per, builders[s])
        json.dump(result, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    pool.close()


if __name__ == "__main__":
    main()
