import os, sys
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import hw_features as F
from hw_data import build_tabular, load_weekly


def make_df(seed, n=400):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2015-01-04", periods=n, freq="W-SUN")
    anom = np.cumsum(rng.normal(0, .15, n)) * .3 + np.sin(np.arange(n) / 8)
    hw = np.clip(np.round((anom - .3) * 4 + rng.normal(0, 1, n)), 0, 7)
    return pd.DataFrame({"anomaly": anom, "heatwave_days": hw, "above_days": np.clip(hw + 1, 0, 7),
                         "sst": 28 + anom, "n_days": 7}, index=idx).rename_axis("date")


def dfs():
    return {"arabian_sea": make_df(1), "bay_of_bengal": make_df(2), "indian_coast": make_df(3)}


def climate_series():
    m = pd.date_range("2014-01-01", "2021-12-01", freq="MS")
    return {"nino34": pd.Series(np.sin(np.arange(len(m)) / 5), index=m),
            "dmi": pd.Series(np.cos(np.arange(len(m)) / 7), index=m)}


def test_no_feature_uses_the_future():
    """Change everything AFTER week t; features at t and before must not move."""
    d, t = dfs(), 300
    a = F.extra_features("arabian_sea", d, "climate", climate_series())
    d2 = {k: v.copy() for k, v in d.items()}
    for v in d2.values():
        v.iloc[t + 1:, :] = v.iloc[t + 1:, :] + 5.0
    cl = climate_series()
    cutoff = d["arabian_sea"].index[t]
    for k in cl:   # also corrupt climate months from the month of t onwards
        cl[k] = cl[k].where(cl[k].index < cutoff.to_period("M").to_timestamp(), 99.0)
    b = F.extra_features("arabian_sea", d2, "climate", cl)
    pd.testing.assert_frame_equal(a.iloc[: t + 1], b.iloc[: t + 1])


def _stable_up_to(fn, df, t):
    """True when features up to week t do not change if every later week is altered."""
    d2 = df.copy()
    d2.iloc[t + 1:, :] = d2.iloc[t + 1:, :] + 5.0
    return fn(df).iloc[: t + 1].equals(fn(d2).iloc[: t + 1])


def test_leak_check_is_able_to_fail():
    """The same check must catch a feature that looks one week forward."""
    d = dfs()["arabian_sea"]
    assert _stable_up_to(F.own_features, d, 300)
    leaky = lambda x: F.own_features(x).assign(leak=x["anomaly"].shift(-1))
    assert not _stable_up_to(leaky, d, 300)


def test_climate_uses_a_lagged_month():
    d = dfs()["arabian_sea"]
    cl = climate_series()
    f = F.climate_features(d.index, cl, lag_months=2)
    week = d.index[200]
    ref = week.to_period("M") - 2
    assert f["dmi_l2"].iloc[200] == pytest.approx(cl["dmi"][ref.to_timestamp()])
    assert f["dmi_chg3"].iloc[200] == pytest.approx(cl["dmi"][ref.to_timestamp()] - cl["dmi"][(ref - 3).to_timestamp()])


def test_base_adds_nothing_and_groups_add_columns():
    d = dfs()
    assert F.extra_features("arabian_sea", d, "base") is None
    plus = F.extra_features("arabian_sea", d, "plus")
    clim = F.extra_features("arabian_sea", d, "climate", climate_series())
    assert set(plus.columns) < set(clim.columns)
    assert {"nino34_l2", "dmi_l2", "bay_of_bengal_anom", "indian_coast_anom", "anom_mean52"} <= set(clim.columns)
    assert "arabian_sea_anom" not in clim.columns          # no copy of itself
    with pytest.raises(ValueError):
        F.extra_features("arabian_sea", d, "climate")       # needs the indices


def test_build_tabular_with_extra_keeps_alignment_and_rows_are_valid():
    d = dfs()
    X0, y0, c0, t0 = build_tabular(d["arabian_sea"], 2)
    ex = F.extra_features("arabian_sea", d, "plus")
    X1, y1, c1, t1 = build_tabular(d["arabian_sea"], 2, ex)
    assert X1.shape[1] > X0.shape[1] and not X1.isna().any().any()
    assert len(X1) < len(X0)                                # long lags cost the first year
    # a row that exists in both has identical label, state and target week
    common = X0.index.intersection(X1.index)
    assert (y0.loc[common] == y1.loc[common]).all() and (c0.loc[common] == c1.loc[common]).all()
    assert (X0.loc[common].values == X1.loc[common, X0.columns].values).all()


def test_parse_psl_standard_format(tmp_path):
    p = tmp_path / "x.data"
    p.write_text("  2019 2021\n 2019  0.1 0.2 0.3 0.4 0.5 0.6 0.7 0.8 0.9 1.0 1.1 1.2\n"
                 " 2020 -1.0 -1.1 -1.2 -1.3 -1.4 -1.5 -1.6 -1.7 -1.8 -1.9 -2.0 -2.1\n"
                 " 2021  0.5 0.6 -99.99 -99.99 -99.99 -99.99 -99.99 -99.99 -99.99 -99.99 -99.99 -99.99\n"
                 "  -99.99\n some footer text here\n")
    s = F.parse_psl(str(p))
    assert len(s) == 26 and s[pd.Timestamp("2020-03-01")] == pytest.approx(-1.2)
    assert s.index.max() == pd.Timestamp("2021-02-01")      # missing months dropped
    with pytest.raises(ValueError):
        q = tmp_path / "bad.data"; q.write_text("<html>nothing</html>"); F.parse_psl(str(q))


def test_load_climate_names_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        F.load_climate(str(tmp_path))


# ---------- end to end: the experiment with extra features, then the comparison ----------

sys.path.insert(0, os.path.dirname(__file__))
from test_hw import synthetic_weekly_files  # noqa: E402
import hw_experiment as hx  # noqa: E402
import hw_compare as hc  # noqa: E402


def _run(tmp_path, group, out, climate=None):
    regions = synthetic_weekly_files(tmp_path, ("region_a", "region_b", "region_c"))
    all_dfs = {r: load_weekly(str(tmp_path / f"{r}_weekly.csv")) for r in regions}
    for r in regions:
        hx.run_region(r, str(tmp_path / f"{r}_weekly.csv"), [1, 2], ["random_forest"], "2021-01-01",
                      0.5, 5, str(out), 12, "2023-12-31", group, all_dfs, climate)
    return regions


def test_experiment_runs_with_extra_features_and_compare_reads_both(tmp_path):
    cl = {k: v.reindex(pd.date_range("1985-01-01", "2026-12-01", freq="MS")).interpolate().bfill().ffill()
          for k, v in climate_series().items()}
    old, new = tmp_path / "old", tmp_path / "new"
    _run(tmp_path, "base", old)
    _run(tmp_path, "climate", new, cl)
    cases = hc.compare(str(old), str(new), str(tmp_path), models=("random_forest",), resamples=50)
    assert len(cases) == 6 and (cases["n_weeks"] > 100).all()
    assert cases["onset_auc_old"].between(0, 1).all() and cases["onset_auc_new"].between(0, 1).all()
    # same test weeks in both runs
    p_old = pd.read_csv(old / "predictions" / "region_a_h1_random_forest.csv")
    p_new = pd.read_csv(new / "predictions" / "region_a_h1_random_forest.csv")
    assert (p_old["target_week"] == p_new["target_week"]).all() and (p_old["truth"] == p_new["truth"]).all()
    text = hc.format_report(cases)
    assert "DECISION RULE" in text and ("PASS" in text or "do NOT pass" in text)


def test_decision_rule_logic():
    def mk(vs):
        return pd.DataFrame({"model": "random_forest", "verdict": vs})
    assert hc.decision(mk(["better"] * 5 + ["same"] * 4))["adopt"]
    assert not hc.decision(mk(["better"] * 4 + ["same"] * 5))["adopt"]           # not more than half
    assert not hc.decision(mk(["better"] * 8 + ["worse"]))["adopt"]               # one worse case blocks it
    assert not hc.decision(pd.DataFrame({"model": [], "verdict": []}))["adopt"]
