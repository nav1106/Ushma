"""
crosscheck_reference.py
-----------------------
Compares detection.py with the reference implementation of the Hobday et al.
(2016) definition (ecjoliver/marineHeatWaves on GitHub) on synthetic 35-year
series with different persistence, noise and warming trend.

The reference was written for NumPy 1.x. This script downloads it and applies
a few pure renames that NumPy 2 requires (np.NaN -> np.nan, np.int -> int, ...
and indexing a one-element array). It does not change the reference's logic.

Needs internet access. Not part of the Lambda; run it on your laptop:
    python tools\\crosscheck_reference.py [--seeds 12]
"""

import argparse
import datetime as dt
import os
import re
import sys
import tempfile
import urllib.request
import warnings

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from detection import baseline_stats, doy_index, find_events  # noqa: E402

URL = "https://raw.githubusercontent.com/ecjoliver/marineHeatWaves/master/marineHeatWaves.py"


def load_reference():
    path = os.path.join(tempfile.gettempdir(), "marineHeatWaves_numpy2.py")
    if not os.path.exists(path):
        src = urllib.request.urlopen(URL, timeout=30).read().decode("utf-8")
        src = re.sub(r"np\.(NaN|NAN)\b", "np.nan", src)
        src = re.sub(r"\bnp\.(int|float|bool)\b", r"\1", src)
        src = re.sub(
            r"(doy_leapYear\[\(month_leapYear == \w+\[\w+\]\) \* \(day_leapYear == \w+\[\w+\]\)\])",
            r"\1[0]", src)
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
    sys.path.insert(0, os.path.dirname(path))
    import importlib
    return importlib.import_module("marineHeatWaves_numpy2")


def synthetic(seed, dates):
    rng = np.random.default_rng(seed)
    phi = [0.7, 0.8, 0.9, 0.95][seed % 4]
    sigma = [0.1, 0.18, 0.3][seed % 3]
    amp = [1.0, 2.0, 3.0][seed % 3]
    trend = [0.0, 0.02, 0.05][seed % 3]
    t = np.arange(len(dates))
    ar = np.zeros(len(dates))
    for i in range(1, len(dates)):
        ar[i] = phi * ar[i - 1] + rng.normal(0, sigma)
    seasonal = 28 + amp * np.cos(2 * np.pi * (dates.dayofyear.values - 130) / 365.25)
    return seasonal + ar + trend / 365.25 * t


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=12)
    args = parser.parse_args()
    warnings.filterwarnings("ignore")

    mhw = load_reference()
    dates = pd.date_range("1991-01-01", "2025-12-31", freq="D")
    ordinals = np.array([d.toordinal() for d in dates.date])
    idx = doy_index(dates)

    total_ref = total_mine = events_differing = 0
    worst = 0.0
    for seed in range(1, args.seeds + 1):
        sst = synthetic(seed, dates)
        events, clim_ref = mhw.detect(
            ordinals, sst.copy(), climatologyPeriod=[1991, 2020], pctile=90, windowHalfWidth=5,
            smoothPercentile=True, smoothPercentileWidth=31, minDuration=5,
            joinAcrossGaps=True, maxGap=2)
        ref = {(int(a), int(b)) for a, b in zip(events["time_start"], events["time_end"])}
        _, thresh = baseline_stats(dates, sst)
        mine = {(dates[s].date().toordinal(), dates[e].date().toordinal())
                for s, e in find_events(sst > thresh[idx])}
        total_ref += len(ref)
        total_mine += len(mine)
        events_differing += len(ref ^ mine)
        worst = max(worst, float(np.max(np.abs(clim_ref["thresh"] - thresh[idx]))))
        print(f"seed {seed:2d}: reference {len(ref):3d} events, this code {len(mine):3d}, "
              f"differing {len(ref ^ mine)}")

    print(f"\nTotal: reference {total_ref}, this code {total_mine}; "
          f"{events_differing} event entries differ (a shifted edge counts as 2); "
          f"largest threshold difference {worst:.4f} C")
