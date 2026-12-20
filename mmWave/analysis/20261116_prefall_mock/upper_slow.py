"""(a) better ways to pick the upper-body points, (b) slow-band sway with turns told apart (2026-12-18, analysis only).

(a) Upper-body point selection, each alone and with outlier removal (points > 0.30 m from the frame's median):
   U-fixed   : z >= 1.0 m                                   (previous test)
   U-head    : z >= frame top - 0.5 m   (frame top = 90th percentile of the frame's point heights)
   U-torso   : frame top - 0.9 m <= z <= frame top - 0.3 m   (shoulders to hips, scaled to the person)
   U-gap     : drop the floor/leg cluster: z >= 0.5 x frame top
   U-snr     : U-fixed, then keep the stronger half by SNR
   U-hold    : U-fixed + outlier, then a 3-frame running median of the centre (removes single-frame jumps)
   Scored like sway_preproc.py: noise in normal walking, AUC stumble vs normal (3 s windows), z of missed trials.
(b) Slow band. Path reference = 6 s moving average; sideways offset band-passed to 0.1-0.5 Hz (periods 2-10 s);
   window 5 s (step 0.5 s). Turn measures from the 1 s smoothed heading:
     net_turn  = |heading change over the window|          (a corner gives a large value)
     weave     = sum |heading change| - net_turn           (back-and-forth, cancels a single clean turn)
   Features: slow_sway (all windows), slow_sway with turn windows (net_turn > 60 deg) left out, weave,
   and the 3 s step-band sway of the tracker for reference. Sources: tracker and the best upper-body centre.
Usage: python upper_slow.py   → upper_slow_result.json
"""
import json
import os
import sys

import numpy as np
from scipy.signal import butter, filtfilt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import raw_points_doppler as R  # noqa: E402
import sway_preproc as S  # noqa: E402

TURN_DEG = 60.0


def sel_fixed(P):
    return P[P[:, 2] >= 1.0]


def sel_head(P):
    return P[P[:, 2] >= np.percentile(P[:, 2], 90) - 0.5]


def sel_torso(P):
    top = np.percentile(P[:, 2], 90)
    return P[(P[:, 2] >= top - 0.9) & (P[:, 2] <= top - 0.3)]


def sel_gap(P):
    return P[P[:, 2] >= 0.5 * np.percentile(P[:, 2], 90)]


def sel_snr(P):
    U = sel_fixed(P)
    return U[U[:, 4] >= np.median(U[:, 4])] if len(U) else U


SELECT = {"U-fixed": sel_fixed, "U-head": sel_head, "U-torso": sel_torso, "U-gap": sel_gap, "U-snr": sel_snr}


def centre(pts, sel, outlier, hold=False):
    c = np.full((len(pts), 2), np.nan)
    kept = []
    for i, P in enumerate(pts):
        if not len(P):
            kept.append(0); continue
        P = sel(P)
        if outlier and len(P):
            med = np.median(P[:, :2], axis=0)
            P = P[np.hypot(P[:, 0] - med[0], P[:, 1] - med[1]) <= S.OUTLIER_M]
        kept.append(len(P))
        if len(P):
            c[i] = np.average(P[:, :2], axis=0, weights=np.maximum(P[:, 4], 1e-3))
    if hold:
        ok = ~np.isnan(c[:, 0])
        idx = np.where(ok)[0]
        cc = c.copy()
        for j in range(len(idx)):
            w = idx[max(0, j - 1):j + 2]
            cc[idx[j]] = np.median(c[w], axis=0)
        c = cc
    return c, np.array(kept)


def eval_offsets(data, make_xy, make_off, win, feat_fn=None):
    """Generic: windows of SD(offset) (+ optional extra features) → AUC / noise / missed z."""
    W, noise_sway, noise_jump, kept_all = [], [], [], []
    for s, d in data.items():
        for n, tr in d["trials"].items():
            t = tr["t"]
            xy, kept = make_xy(tr)
            ok = ~np.isnan(xy[:, 0])
            if ok.sum() < 40:
                continue
            xy = np.column_stack([np.interp(t, t[ok], xy[ok, i]) for i in (0, 1)])
            off = make_off(t, xy)
            if off is None:
                continue
            extra = feat_fn(t, xy) if feat_fn else None
            for e in np.arange(t[0] + win, t[-1], 0.5):
                m = (t > e - win) & (t <= e)
                if m.sum() < 20:
                    continue
                seg = segment(tr, e, win)
                if seg:
                    f = {"sway": float(np.std(off[m]))}
                    if extra:
                        f.update(extra(m))
                    W.append((d["person"], n, seg, f))
            if tr["kind"] == "walk_normal":
                m = t >= 8
                noise_sway.append(np.std(off[m]))
                noise_jump.append(np.median(np.hypot(*np.diff(xy[m & ok], axis=0).T)))
                if kept is not None:
                    kept_all.append(np.median(kept[m]))
    return W, noise_sway, noise_jump, kept_all


def segment(tr, end, win):
    if tr["kind"] == "walk_normal" and end >= 8.0:
        return "normal"
    if tr["kind"] == "unsteady_fall":
        if tr["warn"] - 8 + win <= end <= tr["warn"]:
            return "normal"
        if tr["warn"] + 1 + win <= end <= tr["drop"] - 0.3:
            return "stumble"
    return None


def score(W, key, keep=lambda f: True):
    W = [w for w in W if keep(w[3]) and not np.isnan(w[3][key])]
    people = sorted({w[0] for w in W})
    ref = {}
    for p in people:
        v = [w[3][key] for w in W if w[0] == p and w[2] == "normal"]
        ref[p] = (np.median(v), np.std(v) + 1e-9) if v else (np.nan, np.nan)
    z = [(w, (w[3][key] - ref[w[0]][0]) / ref[w[0]][1]) for w in W]
    per = {}
    for w, v in z:
        if w[2] == "stumble":
            per.setdefault((w[0], w[1]), []).append(v)
    pos = [w[3][key] for w in W if w[2] == "stumble"]
    neg = [w[3][key] for w in W if w[2] == "normal"]
    zp = [v for w, v in z if w[2] == "stumble" and not np.isnan(v)]
    zn = [v for w, v in z if w[2] == "normal" and not np.isnan(v)]
    return {"auc_all": round(S.auc(pos, neg), 3), "auc_own": round(S.auc(zp, zn), 3),
            "missed_z": {f"{p}#{n}": round(float(np.median(per[(p, n)])), 2) if (p, n) in per else None for p, n in S.MISSED},
            "windows": {"stumble": len(pos), "normal": len(neg)}}


def slow_offset(t, xy):
    g = np.arange(t[0], t[-1], 1 / S.FS)
    if len(g) < 200:
        return None
    gx = np.column_stack([np.interp(g, t, xy[:, i]) for i in (0, 1)])
    k = int(6.0 * S.FS)
    pad = np.pad(gx, ((k // 2, k - 1 - k // 2), (0, 0)), mode="edge")
    path = np.column_stack([np.convolve(pad[:, i], np.ones(k) / k, mode="valid") for i in (0, 1)])
    dvec = np.gradient(path, axis=0)
    dvec /= np.linalg.norm(dvec, axis=1, keepdims=True) + 1e-9
    r = gx - path
    lat = r[:, 0] * dvec[:, 1] - r[:, 1] * dvec[:, 0]
    b, a = butter(2, [0.1 / (S.FS / 2), 0.5 / (S.FS / 2)], btype="band")
    return np.interp(t, g, filtfilt(b, a, lat))


def turn_feats(t, xy):
    g = np.arange(t[0], t[-1], 1 / S.FS)
    gx = np.column_stack([np.interp(g, t, xy[:, i]) for i in (0, 1)])
    k = int(1.0 * S.FS)
    pad = np.pad(gx, ((k // 2, k - 1 - k // 2), (0, 0)), mode="edge")
    sm = np.column_stack([np.convolve(pad[:, i], np.ones(k) / k, mode="valid") for i in (0, 1)])
    v = np.gradient(sm, axis=0) * S.FS
    sp = np.linalg.norm(v, axis=1)
    hd = np.unwrap(np.arctan2(v[:, 1], v[:, 0]))
    dh = np.diff(hd, prepend=hd[0])
    dh[sp < 0.15] = 0.0                     # heading is meaningless when nearly standing
    hd_t = np.interp(t, g, np.cumsum(dh))
    dh_abs_t = np.interp(t, g, np.cumsum(np.abs(dh)))

    def f(m):
        i = np.where(m)[0]
        net = abs(hd_t[i[-1]] - hd_t[i[0]])
        tot = dh_abs_t[i[-1]] - dh_abs_t[i[0]]
        return {"net_turn": float(np.degrees(net)), "weave": float(np.degrees(tot - net))}
    return f


def main():
    data = S.load()
    res = {"upper_body": {}, "slow_band": {}}
    track_xy = lambda tr: (tr["track"][:, :2].copy(), None)
    step_off = lambda t, xy: R.smooth_sway(t, xy)

    print("== (a) upper-body selection  (3 s windows, 1.5 s path)")
    print(f"{'variant':20s} {'pts kept':>8s} {'noise':>6s} {'jump':>5s} {'AUC':>6s} {'AUCown':>6s} | missed z s01#1 s02#2 s02#6 s03#8 s04#1 s04#5")
    runs = [("tracker", track_xy)]
    for name, sel in SELECT.items():
        for out in (False, True):
            runs.append((name + (" +3" if out else ""), (lambda sel, out: lambda tr: centre(tr["pts"], sel, out))(sel, out)))
    runs.append(("U-hold (fixed+3+median3)", lambda tr: centre(tr["pts"], sel_fixed, True, hold=True)))
    best = None
    for name, mk in runs:
        W, ns, nj, kept = eval_offsets(data, mk, step_off, 3.0)
        r = {**score(W, "sway"), "noise_sway_cm": round(float(np.median(ns)) * 100, 2), "noise_jump_cm": round(float(np.median(nj)) * 100, 2),
             "points_kept_median": float(np.median(kept)) if kept else None}
        res["upper_body"][name] = r
        if name != "tracker" and (best is None or r["auc_own"] > res["upper_body"][best]["auc_own"]):
            best = name
        print(f"{name:20s} {str(r['points_kept_median']):>8s} {r['noise_sway_cm']:6.2f} {r['noise_jump_cm']:5.2f} {r['auc_all']:6.3f} {r['auc_own']:6.3f} | "
              + " ".join(f"{v:+5.2f}" if v is not None else "  -  " for v in r["missed_z"].values()), flush=True)
    res["best_upper"] = best
    json.dump(res, open(os.path.join(HERE, "upper_slow_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)

    print(f"\n== (b) slow band 0.1-0.5 Hz, 5 s windows, turn = net heading change > {TURN_DEG:.0f} deg   (best upper-body: {best})")
    sel_best = [mk for nm, mk in runs if nm == best][0]
    for src, mk in (("tracker", track_xy), (best, sel_best)):
        W, ns, nj, _ = eval_offsets(data, mk, slow_offset, 5.0, feat_fn=turn_feats)
        Wstep, *_ = eval_offsets(data, mk, step_off, 5.0)
        turns_n = np.mean([w[3]["net_turn"] > TURN_DEG for w in W if w[2] == "normal"])
        turns_s = np.mean([w[3]["net_turn"] > TURN_DEG for w in W if w[2] == "stumble"])
        rows = {"step-band sway (1.5 s path), 5 s windows": score(Wstep, "sway"),
                "slow sway, all windows": score(W, "sway"),
                "slow sway, turn windows left out": score(W, "sway", keep=lambda f: f["net_turn"] <= TURN_DEG),
                "weave (back-and-forth heading)": score(W, "weave"),
                "net turn (for reference)": score(W, "net_turn")}
        res["slow_band"][src] = {"turn_window_share": {"normal": round(float(turns_n), 3), "stumble": round(float(turns_s), 3)},
                                 "median_net_turn_deg": {"normal": round(float(np.median([w[3]["net_turn"] for w in W if w[2] == "normal"])), 1),
                                                         "stumble": round(float(np.median([w[3]["net_turn"] for w in W if w[2] == "stumble"])), 1)},
                                 "median_weave_deg": {"normal": round(float(np.median([w[3]["weave"] for w in W if w[2] == "normal"])), 1),
                                                      "stumble": round(float(np.median([w[3]["weave"] for w in W if w[2] == "stumble"])), 1)},
                                 "rows": rows}
        print(f"-- {src}: windows with a turn: normal {turns_n:.0%}, stumble {turns_s:.0%}; "
              f"median net turn normal {res['slow_band'][src]['median_net_turn_deg']['normal']} / stumble {res['slow_band'][src]['median_net_turn_deg']['stumble']} deg; "
              f"median weave {res['slow_band'][src]['median_weave_deg']['normal']} / {res['slow_band'][src]['median_weave_deg']['stumble']} deg")
        for k, r in rows.items():
            print(f"   {k:42s} AUC {r['auc_all']:.3f} own {r['auc_own']:.3f} n={r['windows']} | "
                  + " ".join(f"{v:+5.2f}" if v is not None else "  -  " for v in r["missed_z"].values()), flush=True)
        json.dump(res, open(os.path.join(HERE, "upper_slow_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)


if __name__ == "__main__":
    main()
