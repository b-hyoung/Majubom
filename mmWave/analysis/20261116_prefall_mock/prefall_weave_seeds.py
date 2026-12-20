"""Repeat the label / weave comparison with 3 mock-data seeds, and compare learning algorithms on the real people
(2026-12-18, analysis only, Pi not changed).

Why seeds: XGBoost here is deterministic; what changes run to run is the mock data (virtual people drawn at random).
Seed 0 = the existing mock files; seeds 1 and 2 = the same generator settings with other random seeds
(mock_{lead,exit}_train_sd{k}.pkl, mock_{lead,exit}_not_{lee,kim}_sd{k}.pkl).
Setups, each person left out in turn (8 people), v3 alarm rule, threshold sweep:
  current      : 15 inputs, label = drop within 8 s, mat walk kept           (deployed recipe)
  fixed        : 15 inputs, label = after the warning cue, mat walk left out
  fixed+weave  : 16 inputs (weave missing in mock), same labels
  real+weave   : fixed+weave without mock (seed-independent, run once)
Algorithms on 'fixed+weave' and 'fixed': XGBoost, LightGBM, CatBoost, random forest, logistic regression.
Scores: falls caught (of 58) at <= 8 / 11 / 16 control trials with an alarm (of 64), 'to drop' and 'before mat'.
Usage: python prefall_weave_seeds.py → prefall_weave_seeds_result.json
"""
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prefall_cross_person as X  # noqa: E402
import prefall_final as F  # noqa: E402
import prefall_lead as L  # noqa: E402
import prefall_popbase as B  # noqa: E402
import prefall_real_aug as A  # noqa: E402
import prefall_weave as PW  # noqa: E402

SEEDS = (0, 1, 2)


def gen_seed(k, ss):
    if k == 0:
        return
    jobs = [(f"mock_lead_train_sd{k}.pkl", [], 7100 + 100 * k, False), (f"mock_exit_train_sd{k}.pkl", [], 7150 + 100 * k, True)]
    for i, p in enumerate(("kim", "lee")):
        jobs += [(f"mock_lead_not_{p}_sd{k}.pkl", ss[p], 7400 + 100 * k + i, False), (f"mock_exit_not_{p}_sd{k}.pkl", ss[p], 7600 + 100 * k + i, True)]
    run = []
    for pkl, excl, seed, ex in jobs:
        if os.path.exists(os.path.join(HERE, pkl)):
            continue
        cmd = [sys.executable, os.path.join(HERE, "mock_generator.py"), "--people", "40", "--per-kind", "4", "--seed", str(seed),
               "--profile", os.path.join(HERE, "real_scenario_profiles.json"), "--out", pkl, "--mix", "--skip-kind", F.SKIP]
        if ex:
            cmd += ["--lead-walk", "0", "3", "--start-stand"]
        for s in excl:
            cmd += ["--exclude-session", s]
        run.append(subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.DEVNULL))
        if len(run) >= 4:
            run.pop(0).wait()
    for r in run:
        r.wait()


def models():
    from xgboost import XGBClassifier
    import lightgbm
    import catboost
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return {
        "XGBoost": lambda: XGBClassifier(n_estimators=250, learning_rate=0.05, max_depth=4, subsample=0.9, colsample_bytree=0.9,
                                         eval_metric="logloss", n_jobs=8),
        "LightGBM": lambda: lightgbm.LGBMClassifier(n_estimators=300, learning_rate=0.05, num_leaves=31, subsample=0.9, subsample_freq=1,
                                                    colsample_bytree=0.9, verbose=-1, n_jobs=8),
        "CatBoost": lambda: catboost.CatBoostClassifier(iterations=400, learning_rate=0.05, depth=6, verbose=0, thread_count=8,
                                                        allow_writing_files=False),
        "Random forest": lambda: RandomForestClassifier(n_estimators=300, min_samples_leaf=20, n_jobs=8, random_state=0),
        "Logistic": lambda: make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000)),
    }


def fill(Xa, algo):
    """Logistic / random forest: weave missing → 0 plus a 'missing' column."""
    if algo not in ("Logistic", "Random forest") or Xa.shape[1] < 16:
        return Xa
    miss = np.isnan(Xa[:, 15]).astype(float)
    Y = Xa.copy()
    Y[:, 15] = np.nan_to_num(Y[:, 15])
    return np.column_stack([Y, miss])


def train(mock, real, W, target, algo, makers):
    yr = np.concatenate([L.labels(e, target) for e in real] + [np.zeros(len(W), int)])
    Xr = np.vstack([e["X"] for e in real] + [W])
    if not mock:
        return makers[algo]().fit(fill(Xr, algo), yr)
    Xm = np.vstack([e["X"] for e in mock]); ym = np.concatenate([L.labels(e, target) for e in mock])
    wr = F.REAL_SHARE / (1 - F.REAL_SHARE) * len(ym) / len(yr)
    Xa, ya = np.vstack([Xm, Xr]), np.concatenate([ym, yr])
    w = np.concatenate([np.ones(len(ym)), np.full(len(yr), wr)])
    m = makers[algo]()
    if algo == "Logistic":
        return m.fit(fill(Xa, algo), ya, logisticregression__sample_weight=w)
    return m.fit(fill(Xa, algo), ya, sample_weight=w)


def old_mock_seed(p, refp, k):
    sfx = "" if k == 0 else f"_sd{k}"
    if p in ("lee", "kim"):
        return B.mock(f"mock_lead_not_{p}{sfx}.pkl", refp, f"not{p}") + B.mock(f"mock_exit_not_{p}{sfx}.pkl", refp, f"not{p}")
    return B.mock(f"mock_lead_train{sfx}.pkl", refp, f"not{p}") + B.mock(f"mock_exit_train{sfx}.pkl", refp, f"not{p}")


def summarize(res):
    out = {}
    for mode in ("to drop", "before mat"):
        out[mode] = [res[mode]["best"][f"ctrl_le_{lim}"]["caught"] if res[mode]["best"][f"ctrl_le_{lim}"] else None for lim in PW.LIMITS]
    return out


def main():
    ss = X.scenario_sessions()
    order = ["lee", "kim", "vic", "park"] + sorted(p for p in ss if p.startswith("s"))
    ss = {p: ss[p] for p in order if p in ss}
    makers = models()
    out_path = os.path.join(HERE, "prefall_weave_seeds_result.json")
    result = json.load(open(out_path, encoding="utf-8")) if os.path.exists(out_path) else {"runs": {}}
    base = {}
    for p in ss:
        refp = B.reference(exclude=p)
        base[p] = {"refp": refp, "other": PW.real_eps([s for q in ss if q != p for s in ss[q]], refp),
                   "own": PW.real_eps(ss[p], refp), "walk": PW.walk_eps(refp, p)}
    print("real data ready", flush=True)

    def run(label, k, use_mock, use_w, target, clean_, algo):
        key = f"{label} | {algo} | seed {k}"
        if key in result["runs"]:
            print(f"{key:48s} (cached) {result['runs'][key]['summary']}", flush=True)
            return
        eps, probs, who = [], [], []
        for p, d in base.items():
            real = PW.with_weave(d["other"], use_w)
            real = PW.clean(real) if clean_ else real
            W = d["walk"] if use_w else d["walk"][:, :-1]
            mock = []
            if use_mock:
                mock = [{**e, "weave": np.full(len(e["ends"]), np.nan)} for e in A.sub(old_mock_seed(p, d["refp"], k))]
                mock = PW.with_weave(mock, use_w)
            m = train(mock, real, W, target, algo, makers)
            for e in PW.with_weave(d["own"], use_w):
                eps.append(e); probs.append(m.predict_proba(fill(e["X"], algo))[:, 1]); who.append(p)
        res = {mode: PW.sweep(eps, probs, who, mode) for mode in ("to drop", "before mat")}
        s = summarize(res)
        b = res["before mat"]["best"]["ctrl_le_11"]
        students = sum(b["by_person"][q][0] for q in b["by_person"] if q.startswith("s")) if b else None
        result["runs"][key] = {"summary": s, "students_before_mat_ctrl11": students,
                               "by_person_before_mat_ctrl11": b["by_person"] if b else None, "detail": res}
        print(f"{key:48s} to drop {s['to drop']}  before mat {s['before mat']}  students(before mat, <=11) {students}/15", flush=True)
        json.dump(result, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    for k in SEEDS:
        gen_seed(k, ss)
        print(f"-- mock seed {k} ready", flush=True)
        run("current", k, True, False, ("h", 8.0), False, "XGBoost")
        for algo in makers:
            run("fixed", k, True, False, ("w",), True, algo)
            run("fixed+weave", k, True, True, ("w",), True, algo)
    for algo in makers:
        run("real+weave", 0, False, True, ("w",), True, algo)


if __name__ == "__main__":
    main()
