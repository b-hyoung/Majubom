"""Pre-fall model with 'weave' (back-and-forth change of walking direction) added, all 8 people, each left out in turn
(2026-12-18, analysis only, Pi not changed).

weave = total |heading change| - |net heading change| over the last 5 s of the tracker path (heading from a 1 s
smoothed path, ignored below 0.15 m/s), in degrees. Mock data does not reproduce it (mock normal 90 deg vs real 36),
so mock windows get weave = missing (XGBoost learns it from the real trials only).
Setups (v3 recipe: 3 s windows / 0.5 s, label = drop within 8 s, XGBoost, mean of last 3 >= threshold while upright):
  base      : 15 inputs, mock + real                        (current recipe)
  +weave    : 16 inputs, mock (weave missing) + real
  real      : 15 inputs, real trials + real walking only
  real+weave: 16 inputs, real only
  each also '(clean)': real fall windows after the '매트앉기' cue are left out of training (walking to the mat)
Scoring, threshold sweep 0.20-0.80, compared at the same number of control trials with an alarm:
  'to drop'   : caught = alarm between the warning cue and the drop (as before)
  'before mat': caught = alarm between the warning cue and the '매트앉기' cue (stumbling itself, not the walk to the mat)
Label variant: LABEL=warn → label = window ends after the warning cue (with (clean): and before the mat cue)
  → prefall_weave_warnlabel_result.json
Usage: python prefall_weave.py → prefall_weave_result.json
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import compare_pi_models as C  # noqa: E402
import prefall_cross_person as X  # noqa: E402
import prefall_lead as L  # noqa: E402
import prefall_popbase as B  # noqa: E402
import prefall_real_aug as A  # noqa: E402
import prefall_threshold_sweep as S  # noqa: E402
import real_scenario_profiles as RS  # noqa: E402
import upper_slow as U  # noqa: E402

LIMITS = (8, 11, 16)


def weave_at(f, ends):
    t = f[:, 0]
    if len(t) < 30:
        return np.full(len(ends), np.nan)
    tf = U.turn_feats(t, f[:, 1:3])
    out = []
    for e in ends:
        m = (t > e - 5.0) & (t <= e)
        out.append(tf(m)["weave"] if m.sum() >= 20 else np.nan)
    return np.array(out)


def real_eps(sessions, ref):
    out = []
    cues = {s: RS.load_cues(os.path.join(C.SES, s)) for s in sessions}
    for t in C.trials(sessions):
        w = B.windows(t["frames"], t["drop"] if t["drop"] is not None else t["frames"][-1, 0], ref)
        if not w:
            continue
        c = cues[t["session"]][t["trial"]]
        mat = next((tt - c[0][1] for lab, tt in c if lab == "매트앉기"), None)
        out.append({**{k: t[k] for k in ("session", "trial", "kind", "drop", "warn")}, **w, "mat": mat,
                    "weave": weave_at(t["frames"], w["ends"]), "gate": w["gates"]["none"]})
    return out


def walk_eps(ref, exclude):
    X_ = []
    for f in B.walking_frames(exclude):
        w = B.windows(f, f[-1, 0], ref)
        if w:
            X_.append(np.column_stack([w["X"], weave_at(f, w["ends"])]))
    return np.vstack(X_)


def with_weave(eps, use):
    return [{**e, "X": np.column_stack([e["X"], e["weave"]]) if use else e["X"]} for e in eps]


def clean(eps):
    out = []
    for e in eps:
        if e["drop"] is not None and e.get("mat") is not None:
            keep = e["ends"] < e["mat"]
            e = {**e, "X": e["X"][keep], "ends": e["ends"][keep], "gate": e["gate"][keep]}
        out.append(e)
    return out


def train(mock, real, W, target=("h", 8.0)):
    yr = np.concatenate([L.labels(e, target) for e in real] + [np.zeros(len(W), int)])
    Xr = np.vstack([e["X"] for e in real] + [W])
    if not mock:
        return L.I.make("xgboost").fit(Xr, yr)
    Xm = np.vstack([e["X"] for e in mock]); ym = np.concatenate([L.labels(e, target) for e in mock])
    wr = L.F.REAL_SHARE / (1 - L.F.REAL_SHARE) * len(ym) / len(yr)
    return L.I.make("xgboost").fit(np.vstack([Xm, Xr]), np.concatenate([ym, yr]),
                                   sample_weight=np.concatenate([np.ones(len(ym)), np.full(len(yr), wr)]))


def sweep(eps, probs, who, mode):
    if mode == "before mat":
        eps = [{**e, "drop": e["mat"]} if e["drop"] is not None and e.get("mat") is not None else e for e in eps]
    rows = []
    for thr in S.THRESHOLDS:
        c, f, ca, cn, leads, _ = S.counts(eps, probs, thr)
        by = {}
        for p in dict.fromkeys(who):
            i = [k for k, q in enumerate(who) if q == p]
            pc, pf, pca, pcn, _, _ = S.counts([eps[k] for k in i], [probs[k] for k in i], thr)
            by[p] = [pc, pf, pca, pcn]
        rows.append({"threshold": thr, "caught": c, "falls": f, "control_alarm": ca, "controls": cn,
                     "mean_lead": round(float(np.mean(leads)), 2) if leads else None, "by_person": by})
    best = {}
    for lim in LIMITS:
        ok = [r for r in rows if r["control_alarm"] <= lim]
        best[f"ctrl_le_{lim}"] = max(ok, key=lambda r: (r["caught"], -r["control_alarm"])) if ok else None
    return {"best": best, "rows": rows}


def main():
    ss = X.scenario_sessions()
    order = ["lee", "kim", "vic", "park"] + sorted(p for p in ss if p.startswith("s"))
    ss = {p: ss[p] for p in order if p in ss}
    per = {}
    for p in ss:
        refp = B.reference(exclude=p)
        mock = A.sub(A.old_mock(p, refp))
        mock = [{**e, "weave": np.full(len(e["ends"]), np.nan)} for e in mock]
        per[p] = {"mock": mock, "other": real_eps([s for q in ss if q != p for s in ss[q]], refp),
                  "own": real_eps(ss[p], refp), "walk": walk_eps(refp, p)}
        print(p, "ready", len(per[p]["mock"]), len(per[p]["other"]), len(per[p]["own"]), flush=True)
    setups = {"base": (True, False), "+weave": (True, True), "real": (False, False), "real+weave": (False, True)}
    if os.environ.get("LABEL") == "warn":
        setups = {"base": (True, False), "+weave": (True, True), "real+weave": (False, True)}
        out_name = "prefall_weave_warnlabel_result.json"
    else:
        out_name = "prefall_weave_result.json"
    target = ("w",) if os.environ.get("LABEL") == "warn" else ("h", 8.0)
    out_path = os.path.join(HERE, out_name)
    result = {"people": {p: len(v) for p, v in ss.items()}, "setups": {}}
    for name, (use_mock, use_w) in setups.items():
        for cl in (False, True):
            label = name + (" (clean)" if cl else "")
            eps, probs, who = [], [], []
            for p, d in per.items():
                real = with_weave(d["other"], use_w)
                real = clean(real) if cl else real
                W = d["walk"] if use_w else d["walk"][:, :-1]
                m = train(with_weave(d["mock"], use_w) if use_mock else [], real, W, target)
                for e in with_weave(d["own"], use_w):
                    eps.append(e); probs.append(m.predict_proba(e["X"])[:, 1]); who.append(p)
            res = {mode: sweep(eps, probs, who, mode) for mode in ("to drop", "before mat")}
            result["setups"][label] = res
            line = []
            for mode in ("to drop", "before mat"):
                for lim, b in res[mode]["best"].items():
                    line.append(f"{mode[:6]} {lim[-2:].strip('_')}: {b['caught']}/{b['falls']}" if b else f"{mode[:6]} {lim}: -")
            print(f"{label:20s} " + " | ".join(line), flush=True)
            b = res["before mat"]["best"]["ctrl_le_11"]
            if b:
                print(f"{'':20s} before-mat ctrl<=11 thr {b['threshold']}: " + " ".join(f"{p} {v[0]}/{v[1]} c{v[2]}" for p, v in b["by_person"].items()), flush=True)
            json.dump(result, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
