"""Re-check of upper_slow.py with clean segments (2026-12-18). The old stumble segment (warning + 1 s .. drop - 0.3 s)
also held ~4.5 s of walking to the mat after the '매트앉기' cue, a deliberate change of direction. Here:
  normal        : walk_normal from 8 s + the 8 s before the warning cue in fall trials
  stumble_only  : '비틀' cue + 1 s .. '매트앉기' cue   (unsteady_fall)
  to_mat        : '매트앉기' cue .. drop - 0.3 s        (unsteady_fall; deliberate walk to a target)
  to_chair      : '의자앉기' cue .. + 5 s               (sit_chair; deliberate walk to a target, no fall)
Window 5 s for slow-band / weave, 3 s for step-band sway (windows must lie fully inside a segment).
Usage: python upper_slow_clean.py → upper_slow_clean_result.json"""
import json, os, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import compare_pi_models as C, real_scenario_profiles as RS, raw_points_doppler as R, sway_preproc as S, upper_slow as U

def cue_table(data):
    out = {}
    for s in data:
        c = RS.load_cues(os.path.join(C.SES, s))
        out[s] = {n: {lab: t - v[0][1] for lab, t in v} for n, v in c.items()}
    return out

def segs(tr, cues):
    if tr["kind"] == "walk_normal":
        return [("normal", 8.0, tr["t"][-1])]
    if tr["kind"] == "unsteady_fall" and "매트앉기" in cues:
        return [("normal", tr["warn"] - 8, tr["warn"]), ("stumble_only", tr["warn"] + 1, cues["매트앉기"]),
                ("to_mat", cues["매트앉기"], tr["drop"] - 0.3)]
    if tr["kind"] == "sit_chair" and "의자앉기" in cues:
        return [("to_chair", cues["의자앉기"], cues["의자앉기"] + 5.0)]
    return []

def run(data, cues, make_xy, label):
    W = []
    for s, d in data.items():
        for n, tr in d["trials"].items():
            sg = segs(tr, cues[s].get(n, {}))
            if not sg:
                continue
            t = tr["t"]; xy, _ = make_xy(tr)
            ok = ~np.isnan(xy[:, 0])
            if ok.sum() < 40:
                continue
            xy = np.column_stack([np.interp(t, t[ok], xy[ok, i]) for i in (0, 1)])
            step = R.smooth_sway(t, xy); slow = U.slow_offset(t, xy); tf = U.turn_feats(t, xy)
            for name, a, b in sg:
                for win, feats in ((3.0, ("step_sway",)), (5.0, ("slow_sway", "weave", "net_turn"))):
                    for e in np.arange(a + win, b + 1e-9, 0.5):
                        m = (t > e - win) & (t <= e)
                        if m.sum() < 20:
                            continue
                        f = {}
                        if "step_sway" in feats:
                            f["step_sway"] = float(np.std(step[m]))
                        else:
                            if slow is None:
                                continue
                            f["slow_sway"] = float(np.std(slow[m])); f.update(tf(m))
                        W.append((d["person"], n, name, f))
    res = {}
    def auc_between(key, pos, neg):
        P = [w[3][key] for w in W if w[2] == pos and key in w[3]]; N = [w[3][key] for w in W if w[2] == neg and key in w[3]]
        return (round(S.auc(P, N), 3) if P and N else None), len(P), len(N)
    print(f"\n-- {label}")
    for key in ("step_sway", "slow_sway", "weave", "net_turn"):
        row = {}
        for pos, neg in (("stumble_only", "normal"), ("to_mat", "normal"), ("to_chair", "normal"), ("stumble_only", "to_mat"), ("stumble_only", "to_chair")):
            row[f"{pos} vs {neg}"] = auc_between(key, pos, neg)
        med = {g: round(float(np.median([w[3][key] for w in W if w[2] == g and key in w[3]])) * (100 if "sway" in key else 1), 1)
               for g in ("normal", "stumble_only", "to_mat", "to_chair") if any(w[2] == g and key in w[3] for w in W)}
        # missed trials, stumble_only vs own normal
        mz = {}
        for p, n in S.MISSED:
            ref = [w[3][key] for w in W if w[0] == p and w[2] == "normal" and key in w[3]]
            v = [w[3][key] for w in W if w[0] == p and w[1] == n and w[2] == "stumble_only" and key in w[3]]
            mz[f"{p}#{n}"] = round(float((np.median(v) - np.median(ref)) / (np.std(ref) + 1e-9)), 2) if v and ref else None
        res[key] = {"auc": row, "median": med, "missed_z": mz}
        print(f"{key:10s} median {med}")
        print("           AUC " + " | ".join(f"{k}: {v[0]} (n {v[1]}/{v[2]})" for k, v in row.items()))
        print("           missed z (stumble_only vs own normal): " + " ".join(f"{k} {v:+.2f}" if v is not None else f"{k} -" for k, v in mz.items()), flush=True)
    return res

def main():
    data = S.load(); cues = cue_table(data)
    out = {"tracker": run(data, cues, lambda tr: (tr["track"][:, :2].copy(), None), "tracker"),
           "U-hold": run(data, cues, lambda tr: U.centre(tr["pts"], U.sel_fixed, True, hold=True), "upper-body points (U-hold)")}
    json.dump(out, open(os.path.join(HERE, "upper_slow_clean_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
