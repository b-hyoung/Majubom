"""Export the real s02 data used by explainer.html (normal walk trial 5 + unsteady trial 2) to data.js."""
import json, os, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
import raw_points_doppler as R, compare_pi_models as C
S = "TEST_20261211_134050"
ex = R.extract(S)
lab = {t["trial"]: t for t in C.trials([S])}
out = {}
# normal walk
rows = ex[5]; F = R.per_frame(rows, 2.7); t = F["t"]
ok = ~np.isnan(F["pc"][:, 0])
sw_tr = R.smooth_sway(t, F["track"][:, :2]); sw_pt = np.full(len(t), np.nan); sw_pt[ok] = R.smooth_sway(t[ok], F["pc"][ok, :2])
frames = []
for i, (ti, tr, own) in enumerate(rows):
    if not (8 <= ti <= 28):
        continue
    frames.append({"t": round(ti, 3), "tr": [round(v, 3) for v in tr[:3]],
                   "pc": None if not ok[i] else [round(float(v), 3) for v in F["pc"][i]],
                   "p": [[round(q[0], 3), round(q[1], 3), round(q[2], 2), round(q[3], 2)] for q in own]})
m = (t >= 8) & ok
jump_tr = np.linalg.norm(np.diff(F["track"][m, :2], axis=0), axis=1)
jump_pc = np.linalg.norm(np.diff(F["pc"][m, :2], axis=0), axis=1)
out["walk"] = {"frames": frames,
               "series": {"t": [round(v, 3) for v in t[m]], "sw_tr": [round(float(v) * 100, 2) for v in sw_tr[m]], "sw_pt": [round(float(v) * 100, 2) for v in sw_pt[m]]},
               "stats": {"sway_tr": round(float(np.std(sw_tr[t >= 8])) * 100, 1), "sway_pt": round(float(np.nanstd(sw_pt[t >= 8])) * 100, 1),
                         "jump_tr": round(float(np.median(jump_tr)) * 100, 1), "jump_pc": round(float(np.median(jump_pc)) * 100, 1),
                         "jump_tr_all": [round(float(v) * 100, 1) for v in jump_tr], "jump_pc_all": [round(float(v) * 100, 1) for v in jump_pc],
                         "pts_med": float(np.median(F["n"][t >= 8]))}}
# unsteady trial for segment explanation
tr = lab[2]; rows = ex[2]
out["unsteady"] = {"warn": round(tr["warn"], 2), "drop": round(tr["drop"], 2), "end": round(rows[-1][0], 2),
                   "speed": [[round(r[0], 2), round(float(np.hypot(r[1][3], r[1][4])), 3)] for r in rows[::2]],
                   "z": [[round(r[0], 2), round(r[1][2], 3)] for r in rows[::2]]}
out["counts"] = {"stumble": 403, "normal": 1182}
open(os.path.join(HERE, "data.js"), "w", encoding="utf-8").write("window.DATA=" + json.dumps(out, ensure_ascii=False) + ";")
print(len(frames), out["walk"]["stats"]["sway_tr"], out["walk"]["stats"]["sway_pt"], out["walk"]["stats"]["jump_tr"], out["walk"]["stats"]["jump_pc"], out["unsteady"]["warn"], out["unsteady"]["drop"], out["unsteady"]["end"])
print("kb", os.path.getsize(os.path.join(HERE, "data.js")) // 1024)
