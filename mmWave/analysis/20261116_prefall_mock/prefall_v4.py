"""Pre-fall model v4 candidate (2026-12-18): LightGBM + warning-cue label (mat walk left out) + weave input.

Not deployed. Steps:
  1. weave computed the way the Pi computes it (prefall_predictor.weave: past frames only, 1 s smoothing with padded edges)
  2. leave-one-person-out check with that weave on mock seeds 0-2 (8 people, 58 falls / 64 controls), threshold sweep;
     threshold = median over seeds of the best threshold with <= 11 control trials alarming ('before mat' scoring)
  3. final model: all 8 people + mock seed 0 (mock_lead_train + mock_exit_train), real share 15 %
  4. checks: numpy evaluator (prefall_predictor.LgbTrees) == lightgbm; live replay of every recorded trial through
     PreFallPredictor gives the same window probabilities as the offline features
Writes mmWave/models/prefall_lgb_v4.json + prefall_v4_meta.json (v3 files untouched) and prefall_v4_result.json.
Usage: python prefall_v4.py
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MMW = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, MMW)
import compare_pi_models as C  # noqa: E402
import prefall_cross_person as X  # noqa: E402
import prefall_final as F  # noqa: E402
import prefall_lead as L  # noqa: E402
import prefall_popbase as B  # noqa: E402
import prefall_predictor as P  # noqa: E402
import prefall_weave as PW  # noqa: E402
import prefall_weave_seeds as WS  # noqa: E402

TARGET = ("w",)
ALGO = "LightGBM"
MODELS = os.path.join(MMW, "models")


def live_weave(f, ends):
    t = f[:, 0]
    return np.array([P.weave(f[(t > e - 6.5) & (t <= e)], e) for e in ends])


def real_eps(sessions, ref):
    eps = PW.real_eps(sessions, ref)
    by = {(t["session"], t["trial"]): t["frames"] for t in C.trials(sessions)}
    return [{**e, "weave": live_weave(by[(e["session"], e["trial"])], e["ends"])} for e in eps]


def walk_X(ref, exclude):
    out = []
    for f in B.walking_frames(exclude):
        w = B.windows(f, f[-1, 0], ref)
        if w:
            out.append(np.column_stack([w["X"], live_weave(f, w["ends"])]))
    return np.vstack(out)


def mock_eps(name_pairs, ref, tag):
    eps = []
    for n in name_pairs:
        eps += B.mock(n, ref, tag)
    return PW.with_weave([{**e, "weave": np.full(len(e["ends"]), np.nan)} for e in WS.A.sub(eps)], True)


def main():
    out_path = os.path.join(HERE, "prefall_v4_result.json")
    result = json.load(open(out_path, encoding="utf-8")) if os.path.exists(out_path) else {}
    makers = WS.models()
    ss = X.scenario_sessions()
    order = ["lee", "kim", "vic", "park"] + sorted(p for p in ss if p.startswith("s"))
    ss = {p: ss[p] for p in order if p in ss}

    # 1-2. leave-one-person-out with the Pi's weave
    if "left_out" not in result:
        base = {}
        for p in ss:
            refp = B.reference(exclude=p)
            base[p] = {"refp": refp, "other": PW.clean(PW.with_weave(real_eps([s for q in ss if q != p for s in ss[q]], refp), True)),
                       "own": PW.with_weave(real_eps(ss[p], refp), True), "walk": walk_X(refp, p)}
        print("real data ready (live weave)", flush=True)
        result["left_out"] = {}
        for k in (0, 1, 2):
            eps, probs, who = [], [], []
            for p, d in base.items():
                mock = PW.with_weave([{**e, "weave": np.full(len(e["ends"]), np.nan)} for e in WS.A.sub(WS.old_mock_seed(p, d["refp"], k))], True)
                m = WS.train(mock, d["other"], d["walk"], TARGET, ALGO, makers)
                for e in d["own"]:
                    eps.append(e); probs.append(m.predict_proba(e["X"])[:, 1]); who.append(p)
            res = {mode: PW.sweep(eps, probs, who, mode) for mode in ("to drop", "before mat")}
            b = res["before mat"]["best"]["ctrl_le_11"]
            result["left_out"][f"seed {k}"] = {"summary": WS.summarize(res), "threshold_ctrl11": b["threshold"],
                                               "by_person_ctrl11": b["by_person"], "rows_before_mat": res["before mat"]["rows"],
                                               "rows_to_drop": res["to drop"]["rows"]}
            print(f"seed {k}", WS.summarize(res), "thr", b["threshold"], flush=True)
            json.dump(result, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    thr = float(np.median([v["threshold_ctrl11"] for v in result["left_out"].values()]))
    # score every seed at that single threshold
    at = {}
    for k, v in result["left_out"].items():
        rm = next(r for r in v["rows_before_mat"] if abs(r["threshold"] - thr) < 1e-9)
        rd = next(r for r in v["rows_to_drop"] if abs(r["threshold"] - thr) < 1e-9)
        at[k] = {"before_mat_caught": rm["caught"], "to_drop_caught": rd["caught"], "control_alarm": rm["control_alarm"],
                 "mean_lead_to_drop": rd["mean_lead"], "by_person_before_mat": rm["by_person"]}
    result["at_threshold"] = {"threshold": thr, "seeds": at}
    print("threshold", thr, json.dumps({k: {kk: v[kk] for kk in ("before_mat_caught", "to_drop_caught", "control_alarm", "mean_lead_to_drop")} for k, v in at.items()}), flush=True)

    # 3. final model on everyone
    every = [s for v in ss.values() for s in v]
    ref = B.reference()
    real_all = PW.clean(PW.with_weave(real_eps(every, ref), True))
    mock = mock_eps(["mock_lead_train.pkl", "mock_exit_train.pkl"], ref, "all")
    W = walk_X(ref, None)
    model = WS.train(mock, real_all, W, TARGET, ALGO, makers)
    dump = model.booster_.dump_model()
    model_file = "prefall_lgb_v4.json"
    json.dump(dump, open(os.path.join(MODELS, model_file), "w", encoding="utf-8"))
    v3 = json.load(open(os.path.join(MODELS, "prefall_xgb_meta.json"), encoding="utf-8"))
    meta = {"created": "2026-12-18", "version": 4, "status": "candidate, not deployed",
            "model_file": model_file, "model_type": "lightgbm",
            "scenarios": ["unsteady_fall", "freeze_collapse"], "baseline": "reference",
            "reference": {k: ref[k] for k in B.KEYS}, "reference_walk_z": ref["walk_z"],
            "start_sec": 3.0, "walking_gate": False, "window_sec": 3, "step_sec": 0.5,
            "label": "window ends after the warning cue (fall trials); windows after the mat cue left out of training",
            "trend_lags_sec": [1.5, 3.0],
            "rule": "mean of last 3 windows >= threshold and upright (body centre >= 80% of reference walking height)",
            "threshold": thr, "upright_ratio": 0.8,
            "features": v3["features"] + ["weave"],
            "weave": "prefall_predictor.weave: last 5 s, total minus net heading change (deg), 1 s smoothed path, < 0.15 m/s ignored",
            "algorithm": "LightGBM 300 trees, learning rate 0.05, 31 leaves (leaf-wise), subsample 0.9, colsample 0.9",
            "training": {"mock": ["mock_lead_train.pkl", "mock_exit_train.pkl"], "real_sessions": every, "real_share": F.REAL_SHARE,
                         "people": list(ss)},
            "results": {"left_out_at_threshold": at,
                        "note": "leave-one-person-out, 58 falls / 64 controls; 'before mat' = alarm before the walk to the mat"},
            "previous_version": "v3: XGBoost depth 4, 15 inputs, label = drop within 8 s (prefall_xgb.json)"}
    json.dump(meta, open(os.path.join(MODELS, "prefall_v4_meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", model_file, "threshold", thr, flush=True)

    # 4a. numpy evaluator == lightgbm
    Xr = np.vstack([e["X"] for e in real_all])
    Xm = np.vstack([e["X"] for e in mock])[:3000]
    ev = P.LgbTrees(os.path.join(MODELS, model_file))
    diff = max(np.abs(ev.predict_proba(Xr)[:, 1] - model.predict_proba(Xr)[:, 1]).max(),
               np.abs(ev.predict_proba(Xm)[:, 1] - model.predict_proba(Xm)[:, 1]).max())
    print("numpy evaluator max |diff|", diff, flush=True)

    # 4b. live replay through PreFallPredictor
    pred = P.PreFallPredictor(meta_path=os.path.join(MODELS, "prefall_v4_meta.json"))
    gaps, rows = [], []
    by_off = {(e["session"], e["trial"]): e for e in PW.with_weave(real_eps(every, ref), True)}
    for t in C.trials(every):
        e = by_off.get((t["session"], t["trial"]))
        pred.reset(start=0.0)   # same window grid as the offline features
        f = t["frames"]
        live, first_alarm = {}, None
        for fr in f:
            r = pred.update(fr[0], fr[1], fr[2], fr[3], fr[4])
            if r:
                live[round(r["t"], 2)] = r["prob"]
                if r["alarm"] and first_alarm is None:
                    first_alarm = r["t"]
        if e is not None:
            off = dict(zip(np.round(e["ends"], 2), model.predict_proba(e["X"])[:, 1]))
            common = [k for k in off if k in live]
            if common:
                gaps.append(max(abs(off[k] - live[k]) for k in common))
        rows.append({"session": t["session"], "trial": t["trial"], "kind": t["kind"], "first_alarm": first_alarm,
                     "warn": t["warn"], "drop": t["drop"]})
    result["final"] = {"threshold": thr, "evaluator_max_diff": float(diff),
                       "live_vs_offline_max_prob_gap": {"median": float(np.median(gaps)), "max": float(np.max(gaps)), "trials": len(gaps)},
                       "replay_in_sample": rows}
    print("live vs offline prob gap: median", np.median(gaps), "max", np.max(gaps), "over", len(gaps), "trials", flush=True)
    json.dump(result, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
