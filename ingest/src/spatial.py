"""
spatial.py
----------
Takes ONE day's already-subsetted, already-cleaned grid (the output of
ingest.subset_and_clean -- lat/lon narrowed to the overall study box,
fill values already masked to NaN) and collapses it down to one sst value
and one anom value PER REGION, for that single day.

This is deliberately a pure function with no AWS/file I/O in it, so it can
be tested the same way regardless of whether the data came from a local
file (like in our tests) or was just downloaded inside a Lambda.
"""

import numpy as np
import xarray as xr

from regions import REGIONS


def regional_daily_means(ds: xr.Dataset, date) -> list[dict]:
    """
    Returns one row per region, e.g.:
      [{"date": ..., "region": "arabian_sea",   "sst": 28.1, "anom": 0.6},
       {"date": ..., "region": "bay_of_bengal",  "sst": 29.4, "anom": 1.1},
       {"date": ..., "region": "indian_coast",   "sst": 28.9, "anom": 0.9}]

    Cells that are NaN (masked fill values, e.g. land) are automatically
    ignored by xarray's .mean(skipna=True) default -- they don't pull the
    average toward zero or corrupt it.
    """
    rows = []
    for region_name, box in REGIONS.items():
        region_ds = ds.sel(
            lat=slice(box["lat_min"], box["lat_max"]),
            lon=slice(box["lon_min"], box["lon_max"]),
        )

        sst_mean = float(region_ds["sst"].mean(skipna=True).values)
        anom_mean = float(region_ds["anom"].mean(skipna=True).values)

        if np.isnan(sst_mean) or np.isnan(anom_mean):
            # Every cell in this region was missing for this day (e.g. a
            # fully clouded-out day). Rather than silently writing NaN into
            # the daily record and hoping later code handles it, this is
            # loud on purpose -- a whole-region-missing day is rarer and
            # more worth noticing than a few scattered missing grid cells.
            print(f"WARNING: region '{region_name}' has NO valid data for "
                  f"{date}. Every cell in its box was missing/masked.")

        rows.append({
            "date": date,
            "region": region_name,
            "sst": sst_mean,
            "anom": anom_mean,
        })

    return rows
