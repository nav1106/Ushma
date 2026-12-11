import glob
import os
import sys

import pandas as pd
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import hw_experiment as hx  # noqa: E402
import hw_plots as hp  # noqa: E402
from test_hw import synthetic_weekly_files  # noqa: E402


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("plots")
    regions = synthetic_weekly_files(tmp, ("region_a", "region_b"))
    out = tmp / "results"
    rows = []
    for r in regions:
        res = hx.run_region(r, str(tmp / f"{r}_weekly.csv"), [1, 4], ["random_forest", "lightgbm"],
                            "2021-01-01", 0.5, 2, str(out), retrain_months=0)
        rows += res["metrics"]
    return tmp, out, pd.DataFrame(rows)


def _assert_matches_metrics(summary, metrics):
    keys = ["region", "horizon_weeks", "model"]
    merged = summary.merge(metrics, on=keys, suffixes=("_plot", "_exp"))
    assert len(merged) == len(metrics) == 2 * 2 * 5          # 2 regions x 2 horizons x (3 baselines + 2 models)
    for _, r in merged.iterrows():
        assert r["roc_auc_overall"] == pytest.approx(r["roc_auc"], abs=1e-9)
        assert r["roc_auc_onset"] == pytest.approx(r["onset_roc_auc"], abs=1e-9)
        assert r["onsets_plot"] == r["onsets_exp"]            # same number of onsets
        assert r["positives_plot"] == r["positives_exp"]      # same number of heatwave weeks


def test_new_runs_save_the_heatwave_now_column(run):
    _, out, _ = run
    df = pd.read_csv(glob.glob(str(out / "predictions" / "*.csv"))[0])
    assert "heatwave_now" in df.columns and set(df["heatwave_now"].unique()) <= {0, 1}


def test_plotted_aucs_equal_the_experiments_own_numbers(run, tmp_path):
    tmp, out, metrics = run
    summary, files = hp.make_plots(str(out), out_dir=str(tmp_path / "plots"))
    _assert_matches_metrics(summary, metrics)
    assert sorted(os.path.basename(f) for f in files) == [
        "roc_onset_h1.png", "roc_onset_h4.png", "roc_overall_h1.png", "roc_overall_h4.png"]
    assert all(os.path.getsize(f) > 5000 for f in files)
    assert os.path.exists(tmp_path / "plots" / "roc_summary.csv")


def test_older_predictions_without_the_column_are_rebuilt_from_the_weekly_files(run, tmp_path):
    """This is the path your existing results_wf takes: no heatwave_now column saved."""
    tmp, out, metrics = run
    old = tmp_path / "old_results" / "predictions"
    old.mkdir(parents=True)
    for path in glob.glob(str(out / "predictions" / "*.csv")):
        pd.read_csv(path).drop(columns=["heatwave_now"]).to_csv(old / os.path.basename(path), index=False)

    summary, _ = hp.make_plots(str(tmp_path / "old_results"), data_dir=str(tmp),
                               out_dir=str(tmp_path / "plots_old"))
    _assert_matches_metrics(summary, metrics)              # identical numbers, rebuilt flag

    with pytest.raises(ValueError, match="--data-dir"):
        hp.make_plots(str(tmp_path / "old_results"), data_dir=None, out_dir=str(tmp_path / "x"))
    with pytest.raises(FileNotFoundError):
        hp.make_plots(str(tmp_path / "old_results"), data_dir=str(tmp_path / "nowhere"),
                      out_dir=str(tmp_path / "y"))


def test_persistence_sits_on_the_diagonal_in_the_onset_view(run, tmp_path):
    _, out, _ = run
    summary, _ = hp.make_plots(str(out), out_dir=str(tmp_path / "p"))
    pers = summary[summary["model"] == "persistence"]
    assert pers["roc_auc_onset"].eq(0.5).all()            # it never raises an alarm from a quiet state
