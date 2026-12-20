"""Raw radar track of unsteady-fall trials: reference (normal walk, big stumble that was caught) vs students' small stumbles.
Per trial: top view, speed, sideways sway (distance from the smoothed path), body-centre height. Also writes the raw
frames as CSV. Usage: python plot_raw_unsteady.py → raw_unsteady/*.png, *.csv"""
import os, sys
import numpy as np
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import compare_pi_models as C, prefall_cross_person as X
plt.rcParams["font.family"] = "Malgun Gothic"; plt.rcParams["axes.unicode_minus"] = False
OUT = os.path.join(HERE, "raw_unsteady")
PICK = [("lee", 1, "기준: 정상 걷기 (lee)", "walk_normal"), ("lee", 0, "기준: 크게 비틀 → 잡힘 (lee)", "unsteady_fall"),
        ("s01", 0, "s01 작게 비틀 → 놓침", "unsteady_fall"), ("s02", 0, "s02 작게 비틀 → 놓침", "unsteady_fall"),
        ("s03", 0, "s03 비틀 → 잡힘", "unsteady_fall"), ("s04", 0, "s04 작게 비틀 → 놓침", "unsteady_fall")]

def sway(f):
    t, xy = f[:, 0], f[:, 1:3]
    dt = float(np.median(np.diff(t))); k = max(3, int(round(1.5 / dt)))
    pad = np.pad(xy, ((k // 2, k - 1 - k // 2), (0, 0)), mode="edge")
    sm = np.column_stack([np.convolve(pad[:, i], np.ones(k) / k, mode="valid") for i in (0, 1)])
    d = np.gradient(sm, axis=0); d /= np.linalg.norm(d, axis=1, keepdims=True) + 1e-9
    r = xy - sm
    return r[:, 0] * d[:, 1] - r[:, 1] * d[:, 0]

def main():
    ss = X.scenario_sessions()
    rows = []
    for p, idx, title, kind in PICK:
        ts = [t for t in C.trials(ss[p]) if t["kind"] == kind]
        rows.append((p, ts[idx], title))
    fig, ax = plt.subplots(len(rows), 4, figsize=(20, 3.2 * len(rows)), gridspec_kw={"width_ratios": [1, 2.2, 2.2, 2.2]})
    for r, (p, t, title) in enumerate(rows):
        f = t["frames"]; s = sway(f)
        warn, drop = t["warn"], t["drop"]
        a, b = (max(0, warn - 12), drop + 3) if drop else (max(0, f[-1, 0] - 25), f[-1, 0])
        m = (f[:, 0] >= a) & (f[:, 0] <= b); tt = f[m, 0]
        ax[r, 0].plot(f[m, 1], f[m, 2], lw=1, color="0.3"); ax[r, 0].set_aspect("equal"); ax[r, 0].set_title(title, fontsize=10)
        if drop:
            mm = m & (f[:, 0] >= warn) & (f[:, 0] < drop)
            ax[r, 0].plot(f[mm, 1], f[mm, 2], lw=1.6, color="tab:red")
        for c, (y, lab, lim) in enumerate([(f[m, 4], "속도 (m/s)", (0, 2)), (s[m] * 100, "좌우 흔들림 (cm)", (-25, 25)), (f[m, 3], "몸 중심 높이 (m)", (0, 1.6))], 1):
            ax[r, c].plot(tt, y, lw=0.9, color="0.25"); ax[r, c].set_ylim(*lim); ax[r, c].set_ylabel(lab, fontsize=9); ax[r, c].grid(alpha=.3)
            if drop:
                ax[r, c].axvspan(warn, drop, color="tab:red", alpha=.10); ax[r, c].axvline(drop, color="tab:red", lw=1)
        if drop:
            pre, wn = (f[:, 0] >= warn - 8) & (f[:, 0] < warn), (f[:, 0] >= warn) & (f[:, 0] < drop)
            ax[r, 2].set_title(f"흔들림 표준편차: 평소 {np.std(s[pre])*100:.1f} cm → 비틀 구간 {np.std(s[wn])*100:.1f} cm   |   "
                               f"속도 변동: 평소 {np.std(f[pre,4]):.2f} → {np.std(f[wn,4]):.2f} m/s", fontsize=9)
        else:
            ax[r, 2].set_title(f"흔들림 표준편차 {np.std(s[m])*100:.1f} cm  |  속도 변동 {np.std(f[m,4]):.2f} m/s", fontsize=9)
        np.savetxt(os.path.join(OUT, f"{p}_{t['session']}_trial{t['trial']}_{t['kind']}.csv"),
                   np.column_stack([f, s]), delimiter=",", fmt="%.4f",
                   header=f"t_sec,x_m,y_m,z_m,speed_mps,npts,sway_m  warn={warn} drop={drop}", comments="")
    for c in range(1, 4): ax[-1, c].set_xlabel("녹화 시작 후 시간 (초)  — 빨간 구간: 비틀 지시 ~ 주저앉기 시작")
    fig.tight_layout(); fig.savefig(os.path.join(OUT, "raw_unsteady_compare.png"), dpi=110)
    print("saved")

if __name__ == "__main__":
    main()
