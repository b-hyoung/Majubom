"""Why do the algorithms score differently? Diagnostics for the 'fixed+weave' setup (2026-12-18, analysis only).

For each algorithm, each person left out in turn (same data and weights as prefall_weave_seeds.py):
  fit      : how well the model fits its own training data (window AUC on mock rows and on real rows it trained on)
  left_out : window AUC on the left-out person (fall windows = after warning cue and before the mat cue,
             other = all non-fall windows), median probability of each group
  perm     : permutation importance on the left-out people: AUC drop when one input is shuffled
  weave    : AUC drop when weave alone is shuffled, and the mock-vs-real split (how often weave is missing)
Capacity check (is LightGBM better because of bigger trees?): XGBoost with deeper / leaf-wise trees, LightGBM limited
to depth 4, scored with the same falls-caught sweep on seeds 0-2.
Usage: python prefall_algo_why.py → prefall_algo_why_result.json
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prefall_cross_person as X  # noqa: E402
import prefall_lead as L  # noqa: E402
import prefall_popbase as B  # noqa: E402
import prefall_weave as PW  # noqa: E402
import prefall_weave_seeds as WS  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402


def auc(pos, neg):
    pos, neg = np.asarray(pos, float), np.asarray(neg, float)
    return float(roc_auc_score(np.r_[np.ones(len(pos)), np.zeros(len(neg))], np.r_[pos, neg]))

NAMES = ["speed_ratio", "speed_cv_ratio", "sway_ratio", "freeze_diff", "stride_cv_ratio", "straightness", "speed",
         "d_speed_1.5s", "d_speed_cv_1.5s", "d_sway_1.5s", "d_freeze_1.5s", "d_speed_3s", "d_speed_cv_3s", "d_sway_3s",
         "d_freeze_3s", "weave"]
TARGET = ("w",)


def extra_models():
    from xgboost import XGBClassifier
    import lightgbm
    return {
        "XGBoost depth 6": lambda: XGBClassifier(n_estimators=250, learning_rate=0.05, max_depth=6, subsample=0.9,
                                                 colsample_bytree=0.9, eval_metric="logloss", n_jobs=8),
        "XGBoost leaf-wise 31": lambda: XGBClassifier(n_estimators=300, learning_rate=0.05, max_depth=0, max_leaves=31,
                                                      grow_policy="lossguide", tree_method="hist", subsample=0.9,
                                                      colsample_bytree=0.9, eval_metric="logloss", n_jobs=8),
        "LightGBM depth 4": lambda: lightgbm.LGBMClassifier(n_estimators=300, learning_rate=0.05, num_leaves=15, max_depth=4,
                                                            subsample=0.9, subsample_freq=1, colsample_bytree=0.9,
                                                            verbose=-1, n_jobs=8),
    }


def pos_neg(e):
    """Fall windows after the warning cue and before the mat cue → 1, non-fall windows → 0, the rest → -1."""
    y = np.full(len(e["ends"]), -1)
    y[L.nonfall_mask(e)] = 0
    if e["drop"] is not None:
        end = e["mat"] if e.get("mat") is not None else e["drop"]
        y[(e["ends"] >= e["warn"]) & (e["ends"] < end)] = 1
    return y


def main():
    ss = X.scenario_sessions()
    order = ["lee", "kim", "vic", "park"] + sorted(p for p in ss if p.startswith("s"))
    ss = {p: ss[p] for p in order if p in ss}
    makers = {**WS.models(), **extra_models()}
    out_path = os.path.join(HERE, "prefall_algo_why_result.json")
    result = json.load(open(out_path, encoding="utf-8")) if os.path.exists(out_path) else {"diag": {}, "capacity": {}}
    base = {}
    for p in ss:
        refp = B.reference(exclude=p)
        base[p] = {"refp": refp, "other": PW.clean(PW.with_weave(PW.real_eps([s for q in ss if q != p for s in ss[q]], refp), True)),
                   "own": PW.with_weave(PW.real_eps(ss[p], refp), True), "walk": PW.walk_eps(refp, p)}
    rng = np.random.default_rng(0)

    for k in (0, 1, 2):
        mocks = {p: PW.with_weave([{**e, "weave": np.full(len(e["ends"]), np.nan)} for e in WS.A.sub(WS.old_mock_seed(p, d["refp"], k))], True)
                 for p, d in base.items()}
        for algo in makers:
            diag_needed = k == 0 and algo not in result["diag"]
            cap_key = f"{algo} | seed {k}"
            cap_needed = algo in extra_models() and cap_key not in result["capacity"]
            if not diag_needed and not cap_needed:
                continue
            eps, probs, who = [], [], []
            fit_m, fit_r, ys, ps, perm = [], [], [], [], {n: [] for n in NAMES}
            for p, d in base.items():
                mock, real = mocks[p], d["other"]
                m = WS.train(mock, real, d["walk"], TARGET, algo, makers)
                for e in d["own"]:
                    eps.append(e); probs.append(m.predict_proba(WS.fill(e["X"], algo))[:, 1]); who.append(p)
                if not diag_needed:
                    continue
                Xm = np.vstack([e["X"] for e in mock]); ym = np.concatenate([L.labels(e, TARGET) for e in mock])
                idx = rng.choice(len(ym), min(30000, len(ym)), replace=False)
                fit_m.append((ym[idx], m.predict_proba(WS.fill(Xm[idx], algo))[:, 1]))
                Xr = np.vstack([e["X"] for e in real]); yr = np.concatenate([L.labels(e, TARGET) for e in real])
                fit_r.append((yr, m.predict_proba(WS.fill(Xr, algo))[:, 1]))
                Xo = np.vstack([e["X"] for e in d["own"]]); yo = np.concatenate([pos_neg(e) for e in d["own"]])
                keep = yo >= 0
                Xo, yo = Xo[keep], yo[keep]
                ys.append(yo); ps.append(m.predict_proba(WS.fill(Xo, algo))[:, 1])
                for j, n in enumerate(NAMES):
                    Xp = Xo.copy(); Xp[:, j] = rng.permutation(Xp[:, j])
                    perm[n].append(m.predict_proba(WS.fill(Xp, algo))[:, 1])
            if diag_needed:
                def pooled(pairs):
                    y = np.concatenate([a for a, _ in pairs]); q = np.concatenate([b for _, b in pairs])
                    return round(auc(q[y == 1], q[y == 0]), 3)
                y = np.concatenate(ys); q = np.concatenate(ps)
                a0 = auc(q[y == 1], q[y == 0])
                imp = {n: round(a0 - auc(np.concatenate(v)[y == 1], np.concatenate(v)[y == 0]), 4) for n, v in perm.items()}
                ctrl_max = []   # 95th percentile of the 3-window mean on non-fall windows
                m3 = np.convolve(q, np.ones(3) / 3, "same")
                result["diag"][algo] = {
                    "fit_auc_mock": pooled(fit_m), "fit_auc_real": pooled(fit_r), "left_out_auc": round(a0, 3),
                    "median_prob_fall": round(float(np.median(q[y == 1])), 3), "median_prob_other": round(float(np.median(q[y == 0])), 3),
                    "p95_prob_other": round(float(np.percentile(q[y == 0], 95)), 3),
                    "share_fall_above_p95_other": round(float(np.mean(q[y == 1] > np.percentile(q[y == 0], 95))), 3),
                    "perm_importance": dict(sorted(imp.items(), key=lambda kv: -kv[1])), "n_fall": int((y == 1).sum()), "n_other": int((y == 0).sum())}
                del ctrl_max, m3
                print(algo, json.dumps({kk: v for kk, v in result["diag"][algo].items() if kk != "perm_importance"}),
                      "top:", list(result["diag"][algo]["perm_importance"].items())[:5], flush=True)
            if algo in extra_models():
                res = {mode: PW.sweep(eps, probs, who, mode) for mode in ("to drop", "before mat")}
                result["capacity"][cap_key] = WS.summarize(res)
                print(cap_key, result["capacity"][cap_key], flush=True)
            json.dump(result, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
