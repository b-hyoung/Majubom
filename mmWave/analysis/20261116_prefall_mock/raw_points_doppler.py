"""Can small stumbles be told apart from normal walking using the raw radar points and Doppler instead of the
tracker's smoothed body centre? (2026-12-17, analysis only.)

Source: raw.bin of each acted scenario session (exact UART bytes). Per frame: target list (1010), compressed point cloud
(1020: range, azimuth, elevation, Doppler, SNR) and target index (1011, owner of each point of the PREVIOUS frame).
For the walker's track in each trial we keep its own points and compute, per 3 s window (step 0.5 s):
  track_*   : as now, from the tracker's filtered position (reference)
  pt_*      : body centre computed from the person's own points (SNR-weighted), its sideways sway, point spread
  dop_*     : Doppler of the person's points: spread across points (limbs vs trunk), residual after removing the
              trunk's own motion (track velocity projected on each point's line of sight), its change over time
  rhythm_*  : step rhythm regularity: autocorrelation peak at a step period (0.35-1.2 s) of track speed and of the
              per-frame mean Doppler residual; a regular gait gives a high peak
Segments compared: stumble = warning cue + 1 s .. drop - 0.3 s of unsteady_fall trials;
normal = walk_normal trials (from 5 s) and the 8 s of walking before the warning cue in fall trials.
Score per feature: AUC of stumble vs normal windows (0.5 = no difference), over everyone and per person
(each person's own normal walking as the reference), with the students' missed trials shown separately.
Usage: python raw_points_doppler.py   → raw_points_doppler_result.json, raw_points_cache.pkl
"""
import datetime as dt
import json
import math
import os
import pickle
import struct
import sys
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import compare_pi_models as C  # noqa: E402
import prefall_cross_person as X  # noqa: E402

TS = 112
WIN, STEP = 3.0, 0.5


def to_world(x, y, z, vx, vy, vz, height):
    # ceiling mount, tilt 90, upside down (as in send_mmw.track_to_world)
    x, z, vx, vz = -x, -z, -vx, -vz
    return (x, z, height - y, vx, vz, -vy)


def parse(frame, height):
    hdr = struct.unpack_from("<8I", frame, 8)
    off, tl = 40, {}
    for _ in range(hdr[6]):
        if off + 8 > len(frame):
            return None
        k, n = struct.unpack_from("<2I", frame, off)
        if off + 8 + n > len(frame):
            return None
        tl[k] = frame[off + 8:off + 8 + n]
        off += 8 + n
    pts = []
    p = tl.get(1020, b"")
    if len(p) >= 20:
        eu, au, du, ru, su = struct.unpack_from("<5f", p, 0)
        for i in range((len(p) - 20) // 8):
            el, az, dop, rng, snr = struct.unpack_from("<bbhHH", p, 20 + i * 8)
            r, el, az = rng * ru, el * eu, az * au
            w = to_world(r * math.cos(el) * math.sin(az), r * math.cos(el) * math.cos(az), r * math.sin(el), 0, 0, 0, height)
            pts.append((w[0], w[1], w[2], dop * du, snr * su))
    tr = {}
    q = tl.get(1010, b"")
    for i in range(len(q) // TS):
        v = struct.unpack_from("<I27f", q, i * TS)
        if all(math.isfinite(a) for a in v[1:7]):
            tr[v[0]] = to_world(*v[1:7], height)
    return pts, tr, tl.get(1011, b"")


def session_trials(ses_name):
    """Same trial windows and walker choice as real_check.load_trials, plus the absolute start and track id."""
    ses = os.path.join(C.SES, ses_name)
    S = json.load(open(os.path.join(ses, "session.json"), encoding="utf-8"))
    M = json.load(open(os.path.join(ses, "marks.json"), encoding="utf-8-sig"))
    day = dt.datetime.fromtimestamp(S["started_at"]).date()
    ts = lambda h: dt.datetime.combine(day, dt.datetime.strptime(h, "%H:%M:%S.%f").time()).timestamp()
    marks = [(m["trial"], m["kind"], m["label"], ts(m["time"])) for m in M["marks"]]
    frames = [json.loads(l) for l in open(os.path.join(ses, "frames.jsonl"), encoding="utf-8")]
    out = {}
    for n in sorted({m[0] for m in marks if m[0] is not None}):
        cues = [m for m in marks if m[0] == n]
        a = cues[0][3]
        b = next((m[3] for m in marks if m[3] > cues[-1][3]), cues[-1][3] + 10)
        per = defaultdict(list)
        for f in frames:
            if a <= f["t"] < b:
                for t in f.get("tracks") or []:
                    per[t["tid"]].append(t["world"][:2])
        if per:
            tid = max(per, key=lambda k: np.linalg.norm(np.diff(np.array(per[k]), axis=0), axis=1).sum() if len(per[k]) > 1 else 0)
            out[int(n)] = (a, b, tid)
    return S.get("height_m", 2.7), frames, out


def extract(ses_name):
    height, frames, trials = session_trials(ses_name)
    raw = open(os.path.join(C.SES, ses_name, "raw.bin"), "rb").read()
    res = {n: [] for n in trials}
    prev = None
    for f in frames:
        if not any(a - 1 <= f["t"] < b + 1 for a, b, _ in trials.values()):
            prev = None
            continue
        p = parse(raw[f["offset"]:f["offset"] + f["length"]], height)
        if p is None:
            prev = None
            continue
        pts, tr, idx = p
        for n, (a, b, tid) in trials.items():
            if a <= f["t"] < b and tid in tr:
                own = [q for o, q in zip(idx, prev)] if prev is not None and len(idx) == len(prev) else None
                own = [q for o, q in zip(idx, prev) if o == tid] if own is not None else []
                res[n].append((f["t"] - a, tr[tid], own))
        prev = pts
    return res


def smooth_sway(t, xy):
    if len(t) < 8:
        return np.zeros(len(t))
    dt_ = float(np.median(np.diff(t)))
    k = max(3, int(round(1.5 / dt_)))
    pad = np.pad(xy, ((k // 2, k - 1 - k // 2), (0, 0)), mode="edge")
    sm = np.column_stack([np.convolve(pad[:, i], np.ones(k) / k, mode="valid") for i in (0, 1)])
    d = np.gradient(sm, axis=0)
    d /= np.linalg.norm(d, axis=1, keepdims=True) + 1e-9
    r = xy - sm
    return r[:, 0] * d[:, 1] - r[:, 1] * d[:, 0]


def rhythm(t, s):
    """Autocorrelation peak at a step period (0.35-1.2 s) of a signal resampled to 20 Hz."""
    if len(t) < 10:
        return np.nan
    g = np.arange(t[0], t[-1], 0.05)
    v = np.interp(g, t, s)
    v = v - v.mean()
    if v.std() < 1e-6 or len(v) < 30:
        return np.nan
    ac = np.correlate(v, v, "full")[len(v) - 1:] / (v.var() * np.arange(len(v), 0, -1))
    return float(np.nanmax(ac[7:25]))


def per_frame(rows, height):
    """Arrays per frame for one trial."""
    T, track, pc, spread, dsd, dres, dabs, n = [], [], [], [], [], [], [], []
    for t, tr, own in rows:
        T.append(t)
        track.append(tr)
        n.append(len(own))
        if own:
            P = np.array(own)
            w = np.maximum(P[:, 4], 1e-3)
            pc.append(np.average(P[:, :3], axis=0, weights=w))
            spread.append([P[:, 0].std(), P[:, 1].std(), P[:, 2].std()])
            los = P[:, :3] - np.array([0.0, 0.0, height])
            los /= np.linalg.norm(los, axis=1, keepdims=True) + 1e-9
            exp = los @ np.array(tr[3:6])
            res = P[:, 3] - exp
            dsd.append(P[:, 3].std())
            dres.append(res.mean())
            dabs.append(np.abs(res).mean())
        else:
            pc.append([np.nan] * 3); spread.append([np.nan] * 3); dsd.append(np.nan); dres.append(np.nan); dabs.append(np.nan)
    return {"t": np.array(T), "track": np.array(track), "pc": np.array(pc), "spread": np.array(spread),
            "dsd": np.array(dsd), "dres": np.array(dres), "dabs": np.array(dabs), "n": np.array(n)}


def window_feats(F):
    t = F["t"]
    tr = F["track"]
    speed = np.linalg.norm(tr[:, 3:5], axis=1)
    sw_track = smooth_sway(t, tr[:, :2])
    ok = ~np.isnan(F["pc"][:, 0])
    pc_xy = F["pc"][:, :2].copy()
    for i in (0, 1):  # fill frames without own points from neighbours
        pc_xy[~ok, i] = np.interp(t[~ok], t[ok], pc_xy[ok, i]) if ok.sum() > 2 else np.nan
    sw_pt = smooth_sway(t, pc_xy) if ok.sum() > 2 else np.full(len(t), np.nan)
    dres_f = F["dres"].copy()
    if ok.sum() > 2:
        dres_f[~ok] = np.interp(t[~ok], t[ok], dres_f[ok])
    out = []
    for end in np.arange(t[0] + WIN, t[-1], STEP):
        m = (t > end - WIN) & (t <= end)
        mo = m & ok
        if m.sum() < 20 or mo.sum() < 10:
            out.append((end, None)); continue
        out.append((end, {
            "track_sway_sd": float(np.std(sw_track[m])),
            "track_speed_cv": float(np.std(speed[m]) / (np.mean(speed[m]) + 0.05)),
            "track_vz_sd": float(np.std(tr[m, 5])),
            "pt_sway_sd": float(np.std(sw_pt[m])),
            "pt_z_sd": float(np.nanstd(F["pc"][mo, 2])),
            "pt_spread_xy": float(np.nanmean(np.hypot(F["spread"][mo, 0], F["spread"][mo, 1]))),
            "pt_spread_z": float(np.nanmean(F["spread"][mo, 2])),
            "pt_npts": float(np.mean(F["n"][m])),
            "dop_spread": float(np.nanmean(F["dsd"][mo])),
            "dop_res_abs": float(np.nanmean(F["dabs"][mo])),
            "dop_res_sd": float(np.nanstd(F["dres"][mo])),
            "dop_res_jerk": float(np.nanmean(np.abs(np.diff(dres_f[m])))),
            "rhythm_speed": rhythm(t[m], speed[m]),
            "rhythm_dop": rhythm(t[m], dres_f[m]),
        }))
    return out


def auc(pos, neg):
    pos, neg = np.asarray(pos, float), np.asarray(neg, float)
    pos, neg = pos[~np.isnan(pos)], neg[~np.isnan(neg)]
    if not len(pos) or not len(neg):
        return None
    allv = np.concatenate([pos, neg])
    r = allv.argsort().argsort().astype(float) + 1
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def main():
    ss = X.scenario_sessions()
    cache = os.path.join(HERE, "raw_points_cache.pkl")
    data = pickle.load(open(cache, "rb")) if os.path.exists(cache) else {}
    for p, sess in ss.items():
        for s in sess:
            if s in data:
                continue
            labels = {t["trial"]: t for t in C.trials([s])}
            height = json.load(open(os.path.join(C.SES, s, "session.json"), encoding="utf-8")).get("height_m", 2.7)
            ex = extract(s)
            data[s] = {"person": p, "trials": {}}
            for n, rows in ex.items():
                if n not in labels or len(rows) < 40:
                    continue
                t = labels[n]
                data[s]["trials"][n] = {"kind": t["kind"], "warn": t["warn"], "drop": t["drop"], "win": window_feats(per_frame(rows, height))}
            print(p, s, "trials", len(data[s]["trials"]), flush=True)
            pickle.dump(data, open(cache, "wb"))

    # collect windows
    W = []   # (person, session, trial, kind, segment, feats)
    for s, d in data.items():
        for n, tr in d["trials"].items():
            for end, g in tr["win"]:
                if g is None:
                    continue
                seg = None
                if tr["kind"] == "walk_normal" and end >= 8.0:
                    seg = "normal"
                elif tr["kind"] == "unsteady_fall":
                    if tr["warn"] - 8 + WIN <= end <= tr["warn"]:
                        seg = "normal"
                    elif tr["warn"] + 1 + WIN <= end <= tr["drop"] - 0.3:
                        seg = "stumble"
                if seg:
                    W.append((d["person"], s, n, tr["kind"], seg, g))
    feats = list(W[0][5].keys())
    missed = {("s01", 1), ("s02", 2), ("s02", 6), ("s03", 8), ("s04", 1), ("s04", 5)}
    sess_of = {d["person"]: [] for d in data.values()}
    for s, d in data.items():
        sess_of[d["person"]].append(s)
    result = {"features": feats, "auc_all": {}, "auc_within_person": {}, "per_trial_z": {}}
    people = sorted({w[0] for w in W})

    def zscore_person(f):
        z = []
        for p in people:
            ref = np.array([w[5][f] for w in W if w[0] == p and w[4] == "normal"], float)
            mu, sd = np.nanmedian(ref), np.nanstd(ref) + 1e-9
            z += [(w, (w[5][f] - mu) / sd) for w in W if w[0] == p]
        return z

    print(f"\n{'feature':16s} {'AUC all':>8s} {'AUC own-normal':>15s} | z of stumble windows vs own normal walking: missed small stumbles (s01 s02 s02 s03 s04 s04)")
    for f in feats:
        a_all = auc([w[5][f] for w in W if w[4] == "stumble"], [w[5][f] for w in W if w[4] == "normal"])
        z = zscore_person(f)
        a_own = auc([v for w, v in z if w[4] == "stumble"], [v for w, v in z if w[4] == "normal"])
        per = {}
        for w, v in z:
            if w[4] == "stumble":
                per.setdefault(f"{w[0]}#{w[2]}", []).append(v)
        per = {k: round(float(np.nanmedian(v)), 2) for k, v in per.items()}
        result["auc_all"][f] = None if a_all is None else round(a_all, 3)
        result["auc_within_person"][f] = None if a_own is None else round(a_own, 3)
        result["per_trial_z"][f] = per
        miss = " ".join(f"{per.get(f'{p}#{n}', float('nan')):+5.2f}" for p, n in sorted(missed))
        print(f"{f:16s} {a_all if a_all is None else round(a_all,3):>8} {a_own if a_own is None else round(a_own,3):>15} | {miss}", flush=True)
    result["counts"] = {"stumble_windows": sum(w[4] == "stumble" for w in W), "normal_windows": sum(w[4] == "normal" for w in W)}
    json.dump(result, open(os.path.join(HERE, "raw_points_doppler_result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
