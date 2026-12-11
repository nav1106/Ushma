"""
hw_features.py
--------------
Extra features for the heatwave classifiers, in switchable groups so that the
experiment can show which group actually helps.

    base     the original features in hw_data.py (nothing added)
    plus     + a longer memory of the region itself (trend, cumulative heat, how
               often it has been in heatwave lately, last year's value)
             + the other two regions' current state (heat moves between basins)
    climate  plus + two large-scale climate indices that are known to drive Indian
               Ocean heatwaves: Nino 3.4 (ENSO) and the Dipole Mode Index (IOD)

EVERY feature for week t uses only information from weeks <= t. The climate indices
are monthly and published after the month ends, so for a week in month M only the
value for month M - CLIMATE_LAG_MONTHS (default 2) is used: what the deployed system
could really have known on that day.
"""

import numpy as np
import pandas as pd

GROUPS = ("base", "plus", "climate")
CLIMATE_LAG_MONTHS = 2
CLIMATE_FILES = {"nino34": "nina34.anom.data", "dmi": "dmi.had.long.data"}


def parse_psl(path: str) -> pd.Series:
    """NOAA PSL 'standard format': a first line 'start_year end_year', then one line per
    year, 'YYYY v1 ... v12', then a few text lines. Missing values are -99 or lower."""
    rows = {}
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) != 13:
                continue
            try:
                year = int(parts[0])
                vals = [float(v) for v in parts[1:]]
            except ValueError:
                continue
            if not 1800 < year < 2200:
                continue
            for m, v in enumerate(vals, start=1):
                rows[pd.Timestamp(year=year, month=m, day=1)] = np.nan if v <= -90 else v
    if not rows:
        raise ValueError(f"No monthly data found in {path}; is it a PSL standard-format file?")
    return pd.Series(rows).sort_index().dropna()


def load_climate(climate_dir: str) -> dict:
    import os
    out = {}
    for name, fname in CLIMATE_FILES.items():
        path = os.path.join(climate_dir, fname)
        if not os.path.exists(path):
            raise FileNotFoundError(f"Missing {path} (download it first, see the instructions)")
        out[name] = parse_psl(path)
    return out


def _flag(df):
    return (df["heatwave_days"] >= 1).astype(float).where(df["heatwave_days"].notna())


def own_features(df: pd.DataFrame) -> pd.DataFrame:
    a, hw, ab = df["anomaly"], df["heatwave_days"], df["above_days"]
    flag = _flag(df)
    f = pd.DataFrame(index=df.index)
    f["anom_mean2"] = a.rolling(2).mean()
    f["anom_mean13"] = a.rolling(13).mean()
    f["anom_mean26"] = a.rolling(26).mean()
    f["anom_mean52"] = a.rolling(52).mean()          # the slow warming drift
    f["anom_max4"] = a.rolling(4).max()
    f["anom_max8"] = a.rolling(8).max()
    f["anom_min8"] = a.rolling(8).min()
    f["anom_slope4"] = (a - a.shift(4)) / 4
    f["anom_slope8"] = (a - a.shift(8)) / 8
    f["anom_accel"] = (a - a.shift(2)) - (a.shift(2) - a.shift(4))
    f["anom_l12"] = a.shift(12)
    f["anom_l26"] = a.shift(26)
    f["anom_l52"] = a.shift(52)                       # the same time last year
    f["anom_vs_year"] = a - f["anom_mean52"]
    f["warm_weeks8"] = (a > 0).astype(float).rolling(8).sum()
    f["above_sum4"] = ab.rolling(4).sum()
    f["above_sum8"] = ab.rolling(8).sum()
    f["hwdays_sum4"] = hw.rolling(4).sum()
    f["hwdays_sum8"] = hw.rolling(8).sum()
    f["hwdays_sum13"] = hw.rolling(13).sum()
    f["hw_share13"] = flag.rolling(13).mean()
    f["hw_share26"] = flag.rolling(26).mean()
    f["hw_share52"] = flag.rolling(52).mean()
    return f


def neighbour_features(region: str, dfs: dict) -> pd.DataFrame:
    idx = dfs[region].index
    f = pd.DataFrame(index=idx)
    others = [r for r in sorted(dfs) if r != region]
    for r in others:
        d = dfs[r].reindex(idx)
        f[f"{r}_anom"] = d["anomaly"]
        f[f"{r}_anom_mean4"] = d["anomaly"].rolling(4).mean()
        f[f"{r}_hwdays"] = d["heatwave_days"]
        f[f"{r}_hw_share13"] = _flag(d).rolling(13).mean()
    if others:
        f["others_anom_mean"] = pd.concat([dfs[r].reindex(idx)["anomaly"] for r in others], axis=1).mean(axis=1)
        f["anom_minus_others"] = dfs[region]["anomaly"] - f["others_anom_mean"]
    return f


def climate_features(index: pd.DatetimeIndex, series: dict, lag_months: int = CLIMATE_LAG_MONTHS) -> pd.DataFrame:
    f = pd.DataFrame(index=index)
    month = index.to_period("M")
    for name, s in series.items():
        s = s.copy()
        s.index = s.index.to_period("M")
        ref = month - lag_months
        cur = s.reindex(ref).values
        f[f"{name}_l{lag_months}"] = cur
        f[f"{name}_chg3"] = cur - s.reindex(ref - 3).values
        f[f"{name}_mean3"] = pd.concat([s.reindex(ref - k).reset_index(drop=True) for k in range(3)], axis=1).mean(axis=1).values
    return f


def extra_features(region: str, dfs: dict, group: str = "base", climate: dict | None = None):
    """The extra columns for one region (None for 'base')."""
    if group not in GROUPS:
        raise ValueError(f"group must be one of {GROUPS}")
    if group == "base":
        return None
    parts = [own_features(dfs[region]), neighbour_features(region, dfs)]
    if group == "climate":
        if not climate:
            raise ValueError("group 'climate' needs the climate indices (--climate-dir)")
        parts.append(climate_features(dfs[region].index, climate))
    return pd.concat(parts, axis=1)
