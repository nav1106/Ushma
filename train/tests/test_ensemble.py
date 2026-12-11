import os
import sys

import numpy as np
import pandas as pd
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import hw_ensemble as he  # noqa: E402
import hw_experiment as hx  # noqa: E402
from test_hw import synthetic_weekly_files  # noqa: E402

MEMBERS = ["random_forest", "xgboost"]


def write_predictions(results_dir, regions=("ra", "rb"), horizons=(1, 2), identical=False, seed=0):
    """Predictions with a little signal, in the experiment's file layout."""
    pred_dir = os.path.join(results_dir, "predictions")
    os.makedirs(pred_dir, exist_ok=True)
    weeks = pd.date_range("2021-01-03", periods=260, freq="W-SUN")
    for r, region in enumerate(regions):
        for h in horizons:
            rng = np.random.default_rng(seed + 10 * r + h)
            truth = (rng.random(260) < 0.5).astype(int)
            cur = (rng.random(260) < 0.5).astype(int)
            base = np.clip(0.35 * truth + rng.random(260) * 0.65, 0, 1)
            for m in MEMBERS:
                prob = base if identical else np.clip(0.30 * truth + rng.random(260) * 0.70, 0, 1)
                pd.DataFrame({"target_week": weeks, "truth": truth, "probability": prob, "fold": 0,
                              "heatwave_now": cur}).to_csv(os.path.join(pred_dir, f"{region}_h{h}_{m}.csv"), index=False)


@pytest.fixture
def results(tmp_path):
    write_predictions(str(tmp_path / "res"))
    return str(tmp_path / "res")


# ---------- alignment and the average ----------

def test_wide_keeps_only_weeks_both_members_predicted_and_averages_them(tmp_path):
    weeks = pd.date_range("2021-01-03", periods=10, freq="W-SUN")
    rows = []
    for m, shift, drop in (("random_forest", 0.0, []), ("xgboost", 0.2, [3, 4])):
        keep = [i for i in range(10) if i not in drop]
        rows.append(pd.DataFrame({"target_week": weeks[keep], "truth": 1, "probability": 0.4 + shift,
                                  "heatwave_now": 0, "region": "ra", "horizon": 1, "model": m}))
    w = he.wide(pd.concat(rows), "ra", 1, MEMBERS)
    assert len(w) == 8 and not w["target_week"].isin(weeks[[3, 4]]).any()
    assert np.allclose(w[MEMBERS].mean(axis=1), 0.5)
    with pytest.raises(ValueError, match="No saved predictions"):
        he.wide(pd.concat(rows), "ra", 1, ["random_forest", "lstm"])


def test_analyse_uses_the_mean_of_the_members_not_something_else(tmp_path):
    """Members that always say 0.2 and 0.6: the average must behave like a constant 0.4."""
    pred_dir = tmp_path / "res" / "predictions"
    pred_dir.mkdir(parents=True)
    weeks = pd.date_range("2021-01-03", periods=260, freq="W-SUN")
    rng = np.random.default_rng(4)
    truth, cur = (rng.random(260) < 0.5).astype(int), (rng.random(260) < 0.5).astype(int)
    for m, level in (("random_forest", 0.2), ("xgboost", 0.6)):
        pd.DataFrame({"target_week": weeks, "truth": truth, "probability": level, "fold": 0,
                      "heatwave_now": cur}).to_csv(pred_dir / f"ra_h1_{m}.csv", index=False)
    cases, _ = he.analyse(str(tmp_path / "res"), members=MEMBERS, resamples=10)
    expected = float(np.mean((0.4 - truth) ** 2))
    assert cases["brier_average"].iloc[0] == pytest.approx(expected)
    assert cases["brier_random_forest"].iloc[0] == pytest.approx(float(np.mean((0.2 - truth) ** 2)))


# ---------- the bootstrap ----------

def test_bootstrap_is_zero_for_identical_models_and_positive_for_a_better_one():
    rng = np.random.default_rng(1)
    y, cur = rng.integers(0, 2, 300), np.zeros(300, dtype=int)
    p = rng.random(300)
    mean, lo, hi = he.block_bootstrap_diff(y, cur, p, p, resamples=100)
    assert (mean, lo, hi) == (0.0, 0.0, 0.0) and he.verdict(lo, hi) == "same"

    good = np.clip(0.8 * y + rng.random(300) * 0.4, 0, 1)
    mean, lo, hi = he.block_bootstrap_diff(y, cur, good, rng.random(300), resamples=100)
    assert lo > 0 and he.verdict(lo, hi) == "better"
    mean, lo, hi = he.block_bootstrap_diff(y, cur, rng.random(300), good, resamples=100)
    assert hi < 0 and he.verdict(lo, hi) == "worse"


def test_bootstrap_is_repeatable_and_ignores_weeks_already_in_a_heatwave():
    rng = np.random.default_rng(2)
    y, cur = rng.integers(0, 2, 200), rng.integers(0, 2, 200)
    a, b = rng.random(200), rng.random(200)
    assert he.block_bootstrap_diff(y, cur, a, b, resamples=50) == he.block_bootstrap_diff(y, cur, a, b, resamples=50)
    a2 = a.copy()
    a2[cur == 1] = 1 - a2[cur == 1]                      # wreck predictions only where a heatwave is under way
    assert he.block_bootstrap_diff(y, cur, a, b, resamples=50) == he.block_bootstrap_diff(y, cur, a2, b, resamples=50)


# ---------- the variants ----------

def test_and_rule_can_never_catch_more_than_a_member_and_or_rule_never_fewer(results):
    cases, alerts = he.analyse(results, members=MEMBERS, resamples=20)
    for (region, h), g in alerts.groupby(["region", "horizon_weeks"]):
        v = g.set_index("variant")
        for col in ("caught", "false_alarms"):
            low = min(v.loc["random_forest", col], v.loc["xgboost", col])
            high = max(v.loc["random_forest", col], v.loc["xgboost", col])
            assert v.loc["and", col] <= low and v.loc["or", col] >= high, (region, h, col)
        # "alarm every week" catches every onset
        assert v.loc["always_alarm", "caught"] == v.loc["always_alarm", "onsets"]
    assert set(alerts["variant"]) == {"random_forest", "xgboost", "average", "and", "or", "always_alarm"}
    assert len(cases) == 4


def test_identical_members_make_the_ensemble_identical_to_either(tmp_path):
    write_predictions(str(tmp_path / "r"), identical=True)
    cases, alerts = he.analyse(str(tmp_path / "r"), members=MEMBERS, resamples=20)
    assert (cases["verdict_vs_random_forest"] == "same").all()
    assert np.allclose(cases["onset_auc_average"], cases["onset_auc_random_forest"])
    for _, g in alerts.groupby(["region", "horizon_weeks"]):
        v = g.set_index("variant")
        for var in ("average", "and", "or"):
            assert (v.loc[var, "caught"], v.loc[var, "false_alarms"]) == \
                   (v.loc["random_forest", "caught"], v.loc["random_forest", "false_alarms"])


def test_cutoffs_use_only_the_calibration_weeks(tmp_path):
    write_predictions(str(tmp_path / "a"))
    write_predictions(str(tmp_path / "b"))
    # wreck every prediction after the calibration date in run b
    for f in os.listdir(tmp_path / "b" / "predictions"):
        p = tmp_path / "b" / "predictions" / f
        df = pd.read_csv(p, parse_dates=["target_week"])
        late = df["target_week"] > "2023-12-31"
        df.loc[late, "probability"] = 1 - df.loc[late, "probability"]
        df.loc[late, "truth"] = 1 - df.loc[late, "truth"]
        df.to_csv(p, index=False)
    _, a = he.analyse(str(tmp_path / "a"), members=MEMBERS, resamples=10)
    _, b = he.analyse(str(tmp_path / "b"), members=MEMBERS, resamples=10)
    assert a["cutoff"].tolist() == b["cutoff"].tolist()                     # the cut-offs did not move
    assert a[["caught", "false_alarms"]].values.tolist() != b[["caught", "false_alarms"]].values.tolist()


# ---------- the decision rule and the report ----------

def test_decision_rule_needs_more_than_half_wins_and_no_losses():
    def cases(better, same, worse):
        return pd.DataFrame({"verdict_vs_random_forest": ["better"] * better + ["same"] * same + ["worse"] * worse})
    assert he.decision(cases(5, 4, 0))["deploy_average"] is True
    assert he.decision(cases(9, 0, 0))["deploy_average"] is True
    assert he.decision(cases(4, 5, 0))["deploy_average"] is False
    assert he.decision(cases(6, 2, 1))["deploy_average"] is False
    # fewer cases (e.g. only one horizon is run): still "more than half, and none worse"
    assert he.decision(cases(2, 1, 0))["deploy_average"] is True
    assert he.decision(cases(1, 2, 0))["deploy_average"] is False
    assert he.decision(cases(3, 0, 0))["deploy_average"] is True


def test_full_report_on_a_real_experiment_run(tmp_path):
    regions = synthetic_weekly_files(tmp_path, ("r1", "r2"))
    out = tmp_path / "res"
    for r in regions:
        hx.run_region(r, str(tmp_path / f"{r}_weekly.csv"), [1, 4], MEMBERS, "2021-01-01", 0.5, 2,
                      str(out), retrain_months=0)
    cases, alerts = he.analyse(str(out), members=MEMBERS, resamples=30)
    assert len(alerts) == 2 * 2 * 6 and len(cases) == 4
    text = he.format_report(cases, alerts, MEMBERS)
    assert "DECISION RULE" in text and "average" in text and "ALERT LEVEL" in text
    assert pooled_ok(he.pooled(alerts))


def pooled_ok(p):
    return {"horizon_weeks", "variant", "onsets", "caught", "false_alarms", "precision"} <= set(p.columns) \
        and (p["caught"] <= p["onsets"]).all()
