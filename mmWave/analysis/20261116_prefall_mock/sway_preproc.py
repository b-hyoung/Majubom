"""Sideways sway from the person's own radar points, with three preprocessing steps tried alone and in every
combination (2026-12-18, analysis only).

  1 torso   : only points at torso height 0.6-1.3 m make the body centre (arms, legs, head left out)
  2 bandpass: the sideways offset is band-pass filtered to the gait band 0.5-2.0 Hz (4th-order Butterworth, zero
              phase, on a 20 Hz resampled signal) instead of only removing a 1.5 s moving-average path
  3 outlier : points more than 0.30 m (horizontal) from the frame's median point are dropped
Body centre = SNR-weighted mean of the kept points; frames with no kept point are filled from neighbours.
Sideways offset = distance from the 1.5 s moving-average path, perpendicular to the walking direction.
Per 3 s window (step 0.5 s): sway = SD of the offset. Segments as in raw_points_doppler.py:
  stumble = warning cue + 1 s .. drop - 0.3 s of unsteady_fall; normal = walk_normal from 8 s + 8 s before the cue.
Scores per variant:
  noise : in walk_normal trials, median sway (cm) and median frame-to-frame jump of the centre (cm)
  AUC   : stumble vs normal windows, over everyone and with each person's own normal walking as reference
  z     : missed small stumbles (s01#1 s02#2 s02#6 s03#8 s04#1 s04#5), median of stumble windows vs own normal
Usage: python sway_preproc.py   → sway_preproc_result.json (raw frames cached in raw_frames_cache.pkl)
"""
import itertools
import json
import os
import pickle
import sys
from multiprocessing import Pool

import numpy as np
from scipy.signal import butter, filtfilt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import compare_pi_models as C  # noqa: E402
import prefall_cross_person as X  # noqa: E402
import raw_points_doppler as R  # noqa: E402

TORSO = (0.6, 1.3)
BAND = (0.5, 2.0)
OUTLIER_M = 0.30
FS = 20.0
WIN, STEP = 3.0, 0.5
MISSED = [("s01", 1), ("s02", 2), ("s02", 6), ("s03", 8), ("s04", 1), ("s04", 5)]


def _extract(args):
    p, s = args
    ex = R.extract(s)
    labels = {t["trial"]: t for t in C.trials([s])}
    out = {}
    for n, rows in ex.items():
        if n not in labels or len(rows) < 40:
            continue
        t = np.array([r[0] for r in rows])
        tr = np.array([r[1] for r in rows])
        pts = [np.array(r[2]) if r[2] else np.zeros((0, 5)) for r in rows]
        lab = labels[n]
        out[n] = {"kind": lab["kind"], "warn": lab["warn"], "drop": lab["drop"], "t": t, "track": tr, "pts": pts}
    return p, s, out


def load():
    path = os.path.join(HERE, "raw_frames_cache.pkl")
    if os.path.exists(path):
        return pickle.load(open(path, "rb"))
    ss = X.scenario_sessions()
    jobs = [(p, s) for p, v in ss.items() for s in v]
    data = {}
    with Pool(6) as pool:
        for p, s, out in pool.imap_unordered(_extract, jobs):
            data[s] = {"person": p, "trials": out}
            print("cached", p, s, len(out), flush=True)
    pickle.dump(data, open(path, "wb"))
    return data


def centre(pts, torso, outlier):
    c = np.full((len(pts), 2), np.nan)
    for i, P in enumerate(pts):
        if not len(P):
            continue
        if torso:
            P = P[(P[:, 2] >= TORSO[0]) & (P[:, 2] <= TORSO[1])]
        if outlier and len(P):
            med = np.median(P[:, :2], axis=0)
            P = P[np.hypot(P[:, 0] - med[0], P[:, 1] - med[1]) <= OUTLIER_M]
        if len(P):
            c[i] = np.average(P[:, :2], axis=0, weights=np.maximum(P[:, 4], 1e-3))
    return c


def offset(t, xy, bandpass):
    ok = ~np.isnan(xy[:, 0])
    if ok.sum() < 20:
        return None
    xy = np.column_stack([np.interp(t, t[ok], xy[ok, i]) for i in (0, 1)])
    off = R.smooth_sway(t, xy)
    if not bandpass:
        return off
    g = np.arange(t[0], t[-1], 1 / FS)
    v = np.interp(g, t, off)
    b, a = butter(4, [BAND[0] / (FS / 2), BAND[1] / (FS / 2)], btype="band")
    if len(v) < 3 * max(len(a), len(b)) + 1:
        return None
    return np.interp(t, g, filtfilt(b, a, v))


def windows(t, off):
    return [(e, float(np.std(off[(t > e - WIN) & (t <= e)]))) for e in np.arange(t[0] + WIN, t[-1], STEP)
            if ((t > e - WIN) & (t <= e)).sum() >= 20]


def segment(tr, end):
    if tr["kind"] == "walk_normal" and end >= 8.0:
        return "normal"
    if tr["kind"] == "unsteady_fall":
        if tr["warn"] - 8 + WIN <= end <= tr["warn"]:
            return "normal"
        if tr["warn"] + 1 + WIN <= end <= tr["drop"] - 0.3:
            return "stumble"
    return None


def auc(pos, neg):
    pos, neg = np.asarray(pos, float), np.asarray(neg, float)
    r = np.concatenate([pos, neg]).argsort().argsort().astype(float) + 1
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def evaluate(data, source, torso=False, bandpass=False, outlier=False):
    W, noise_sway, noise_jump = [], [], []
    for s, d in data.items():
        for n, tr in d["trials"].items():
            t = tr["t"]
            xy = tr["track"][:, :2].copy() if source == "track" else centre(tr["pts"], torso, outlier)
            off = offset(t, xy, bandpass)
            if off is None:
                continue
            for e, v in windows(t, off):
                seg = segment(tr, e)
                if seg:
                    W.append((d["person"], n, seg, v))
            if tr["kind"] == "walk_normal":
                m = t >= 8
                noise_sway.append(np.std(off[m]))
                ok = m & ~np.isnan(xy[:, 0])
                noise_jump.append(np.median(np.hypot(*np.diff(xy[ok], axis=0).T)))
    people = sorted({w[0] for w in W})
    ref = {p: (np.median([w[3] for w in W if w[0] == p and w[2] == "normal"]),
               np.std([w[3] for w in W if w[0] == p and w[2] == "normal"]) + 1e-9) for p in people}
    z = [(w, (w[3] - ref[w[0]][0]) / ref[w[0]][1]) for w in W]
    per = {}
    for w, v in z:
        if w[2] == "stumble":
            per.setdefault((w[0], w[1]), []).append(v)
    ratio = {p: float(np.median([w[3] for w in W if w[0] == p and w[2] == "stumble"]) / ref[p][0]) for p in people}
    return {"noise_sway_cm": round(float(np.median(noise_sway)) * 100, 2),
            "noise_jump_cm": round(float(np.median(noise_jump)) * 100, 2),
            "auc_all": round(auc([w[3] for w in W if w[2] == "stumble"], [w[3] for w in W if w[2] == "normal"]), 3),
            "auc_own": round(auc([v for w, v in z if w[2] == "stumble"], [v for w, v in z if w[2] == "normal"]), 3),
            "stumble_vs_normal_ratio": {p: round(v, 2) for p, v in ratio.items()},
            "missed_z": {f"{p}#{n}": round(float(np.median(per[(p, n)])), 2) if (p, n) in per else None for p, n in MISSED},
            "windows": {"stumble": sum(w[2] == "stumble" for w in W), "normal": sum(w[2] == "normal" for w in W)}}


def main():
    data = load()
    variants = {"tracker (reference)": ("track", ()), "points, none (base)": ("points", ())}
    for k in (1, 2, 3):
        for combo in itertools.combinations((1, 2, 3), k):
            variants["points, " + "+".join(map(str, combo))] = ("points", combo)
    # bandpass also on the tracker, to see if the filter alone helps there
    variants["tracker + 2"] = ("track", (2,))
    res = {"settings": {"torso_m": TORSO, "band_hz": BAND, "outlier_m": OUTLIER_M, "window_s": WIN, "step_s": STEP}, "variants": {}}
    print(f"{'variant':22s} {'noise sway':>10s} {'jump':>6s} {'AUC all':>8s} {'AUC own':>8s} | missed z: " + " ".join(f"{p}#{n}" for p, n in MISSED))
    for name, (src, combo) in variants.items():
        r = evaluate(data, src, torso=1 in combo, bandpass=2 in combo, outlier=3 in combo)
        res["variants"][name] = r
        print(f"{name:22s} {r['noise_sway_cm']:>9.2f}  {r['noise_jump_cm']:>5.2f} {r['auc_all']:>8.3f} {r['auc_own']:>8.3f} | "
              + " ".join(f"{v:+5.2f}" if v is not None else "  -  " for v in r["missed_z"].values()), flush=True)
        json.dump(res, open(os.path.join(HERE, "sway_preproc_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
