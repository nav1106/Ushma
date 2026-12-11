"""
detection.py
------------
Marine heatwave detection following Hobday et al. (2016), applied to the
daily region-average SST.

  1. CLIMATOLOGY and THRESHOLD for each calendar day, from the baseline years
     (1991-2020): pool the SST values of that day +/- 5 days (an 11-day
     window) across all baseline years; the climatology is their mean and the
     threshold their 90th percentile; both are then smoothed with a 31-day
     circular moving average.
  2. A day is "above" when SST is greater than that day's threshold.
  3. An EVENT is a run of at least 5 consecutive "above" days. Two events
     separated by a gap of 2 days or less are joined into one event.
  4. Intensity is SST minus the climatology. Category (Hobday et al. 2018):
     1 moderate, 2 strong, 3 severe, 4 extreme = how many times the peak
     exceeds the (threshold - climatology) distance.

The calendar uses 366 days: every date is mapped onto a leap year, so 1 March
is always the same index and 29 February has its own.

Pure functions only (no AWS), so everything here can be tested directly.
"""

import datetime as dt

import numpy as np
import pandas as pd

BASELINE = (1991, 2020)
WINDOW_HALF = 5        # 11-day window
SMOOTH = 31            # days
PCTILE = 90
MIN_DAYS = 5
MAX_GAP = 2
MAX_PAD = 3            # interpolate missing-data gaps up to this many days
MIN_BASELINE_COVERAGE = 0.8

CATEGORY_NAMES = {1: "Moderate", 2: "Strong", 3: "Severe", 4: "Extreme"}
DEFINITION = (
    "SST above the 90th percentile of its calendar day (1991-2020 baseline, "
    "11-day window, 31-day smoothing) for at least 5 consecutive days; events "
    "separated by 2 days or less are joined (Hobday et al. 2016)"
)

_CUM_DAYS = np.cumsum([0, 31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])


def doy_index(dates) -> np.ndarray:
    """0..365 index of each date in a 366-day (leap-year) calendar."""
    d = pd.DatetimeIndex(dates)
    return _CUM_DAYS[d.month.values - 1] + d.day.values - 1


def _circular_mean(x: np.ndarray, width: int) -> np.ndarray:
    half = width // 2
    ext = np.concatenate([x[-half:], x, x[:half]])
    return np.convolve(ext, np.ones(width) / width, mode="valid")


def baseline_stats(dates, sst, baseline=BASELINE):
    """Return (climatology[366], threshold[366]) in SST units."""
    dates = pd.DatetimeIndex(dates)
    sst = np.asarray(sst, dtype=float)
    in_base = (dates.year >= baseline[0]) & (dates.year <= baseline[1])
    n_years = baseline[1] - baseline[0] + 1
    expected = n_years * 365.25
    present = np.count_nonzero(in_base & ~np.isnan(sst))
    if present < MIN_BASELINE_COVERAGE * expected:
        raise ValueError(
            f"Baseline {baseline[0]}-{baseline[1]} has only {present} valid days "
            f"(need at least {int(MIN_BASELINE_COVERAGE * expected)}). "
            f"Is the full history loaded?"
        )

    grid = np.full((n_years, 366), np.nan)
    grid[dates[in_base].year - baseline[0], doy_index(dates[in_base])] = sst[in_base]

    clim = np.empty(366)
    thresh = np.empty(366)
    for d in range(366):
        cols = [(d + k) % 366 for k in range(-WINDOW_HALF, WINDOW_HALF + 1)]
        pool = grid[:, cols].ravel()
        clim[d] = np.nanmean(pool)
        thresh[d] = np.nanpercentile(pool, PCTILE)
    return _circular_mean(clim, SMOOTH), _circular_mean(thresh, SMOOTH)


def fill_short_gaps(series: pd.Series, max_pad: int = MAX_PAD) -> pd.Series:
    """Linearly interpolate runs of missing values no longer than max_pad.
    Longer gaps are left missing (they are never invented)."""
    isna = series.isna()
    group = (isna != isna.shift()).cumsum()
    run_len = isna.groupby(group).transform("sum")
    fillable = isna & (run_len <= max_pad)
    return series.where(~fillable, series.interpolate(limit_area="inside"))


def _runs(mask: np.ndarray):
    padded = np.concatenate([[0], mask.astype(int), [0]])
    diff = np.diff(padded)
    return list(zip(np.where(diff == 1)[0], np.where(diff == -1)[0] - 1))


def find_events(above: np.ndarray, min_days=MIN_DAYS, max_gap=MAX_GAP):
    """(start, end) index pairs, inclusive, of events in a boolean array."""
    candidates = [(s, e) for s, e in _runs(above) if e - s + 1 >= min_days]
    joined = []
    for s, e in candidates:
        if joined and s - joined[-1][1] - 1 <= max_gap:
            joined[-1] = (joined[-1][0], e)
        else:
            joined.append((s, e))
    return joined


def _num(x, digits=3):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), digits)


def process_region(df: pd.DataFrame, generated_at: str | None = None):
    """
    df: columns date, sst, anom, was_preliminary (one row per day, one region).
    Returns (daily, weekly, thresholds, artifact):
      daily       one row per calendar day with clim, thresh, above, in_event, event_id
      weekly      one row per week (ending Sunday); `anomaly` is NOAA's anom, as before
      thresholds  clim and thresh for each of the 366 calendar days
      artifact    the JSON served by the API at /regions/{region}/heatwaves
    """
    df = df.drop_duplicates("date", keep="last").copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    full = pd.date_range(df.index.min(), df.index.max(), freq="D")
    df = df.reindex(full)
    df.index.name = "date"

    missing_days = int(df["sst"].isna().sum())
    df["sst"] = fill_short_gaps(df["sst"])
    interpolated_days = missing_days - int(df["sst"].isna().sum())
    df["was_preliminary"] = df["was_preliminary"].fillna(0).astype(int)

    clim, thresh = baseline_stats(df.index, df["sst"].values)
    idx = doy_index(df.index)
    df["clim"] = clim[idx]
    df["thresh"] = thresh[idx]
    df["anom_clim"] = df["sst"] - df["clim"]
    above = (df["sst"] > df["thresh"]).fillna(False).values
    df["above"] = above.astype(int)

    events = find_events(above)
    df["in_event"] = 0
    df["event_id"] = 0
    for n, (s, e) in enumerate(events, start=1):
        df.iloc[s:e + 1, df.columns.get_loc("in_event")] = 1
        df.iloc[s:e + 1, df.columns.get_loc("event_id")] = n

    event_rows = []
    for n, (s, e) in enumerate(events, start=1):
        seg = df.iloc[s:e + 1]
        peak = seg["anom_clim"].idxmax()
        gap = seg.loc[peak, "thresh"] - seg.loc[peak, "clim"]
        category = int(min(4, max(1, np.floor(seg.loc[peak, "anom_clim"] / gap)))) if gap > 0 else 1
        event_rows.append({
            "id": n,
            "start": seg.index[0].date().isoformat(),
            "end": seg.index[-1].date().isoformat(),
            "duration_days": len(seg),
            "peak_date": peak.date().isoformat(),
            "peak_anom": _num(seg["anom_clim"].max()),
            "mean_anom": _num(seg["anom_clim"].mean()),
            "category": category,
            "category_name": CATEGORY_NAMES[category],
            "ongoing": bool(e == len(df) - 1),
            "includes_provisional_days": bool(seg["was_preliminary"].sum() > 0),
        })

    # --- current status ---
    last = df.iloc[-1]
    run = 0
    for flag in above[::-1]:
        if not flag:
            break
        run += 1
    in_event = bool(events and events[-1][1] == len(df) - 1)
    status = "heatwave" if in_event else ("building" if run > 0 else "normal")
    current = {
        "status": status,
        "in_heatwave": in_event,
        "date": df.index[-1].date().isoformat(),
        "sst": _num(last["sst"]),
        "anom": _num(last["anom_clim"]),
        "threshold": _num(last["thresh"] - last["clim"]),
        "threshold_sst": _num(last["thresh"]),
        "days_above_threshold": run,
        "provisional": bool(last["was_preliminary"]),
        "provisional_days_in_run": int(df["was_preliminary"].values[len(df) - run:].sum()) if run else 0,
    }

    per_year = {}
    for ev in event_rows:
        year = ev["start"][:4]
        per_year[year] = per_year.get(year, 0) + 1

    artifact = {
        "region": None,  # filled in by the caller
        "as_of": df.index[-1].date().isoformat(),
        "generated_at": generated_at or dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "baseline": f"{BASELINE[0]}-{BASELINE[1]}",
        "definition": DEFINITION,
        "current": current,
        "events": event_rows[::-1],  # newest first
        "events_per_year": per_year,
        "data_quality": {
            "first_date": df.index[0].date().isoformat(),
            "last_date": df.index[-1].date().isoformat(),
            "missing_days": missing_days,
            "interpolated_days": interpolated_days,
        },
    }

    daily = df.reset_index()[["date", "sst", "anom", "was_preliminary", "clim", "thresh",
                              "anom_clim", "above", "in_event", "event_id"]]

    week = df.resample("W")
    weekly = pd.DataFrame({
        "anomaly": week["anom"].mean(),
        "sst": week["sst"].mean(),
        "heatwave_days": week["in_event"].sum(),
        "above_days": week["above"].sum(),
        "n_days": week["sst"].count(),
        "provisional_days": week["was_preliminary"].sum(),
    }).reset_index()

    thresholds = pd.DataFrame({"doy_index": np.arange(366), "clim": clim, "thresh": thresh})
    return daily, weekly, thresholds, artifact
