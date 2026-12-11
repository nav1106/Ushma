"""
ingest.py
---------
Downloads ONE day's OISST file from NOAA's public S3 bucket and reduces it
to just what the rest of the pipeline needs: sst and anom, cut down to our
study region, with missing cells properly marked as NaN (not left as the
raw -9.96921e+36 fill value).

Confirmed directly against the real bucket (not assumed):
  bucket: noaa-cdr-sea-surface-temp-optimum-interpolation-pds
  key pattern: data/v2.1/avhrr/{YYYYMM}/oisst-avhrr-v02r01.{YYYYMMDD}.nc
  key pattern (preliminary): ..._preliminary.nc

A day's final file usually appears ~2 weeks after a preliminary version of
the same day. BOTH can exist in the bucket at once -- the final does not
overwrite/replace the preliminary in the listing. So for any given date we
must check for the final file first and only fall back to the preliminary
one if it isn't there yet.

IMPORTANT: OISST's longitude grid runs 0-360 degrees East, NOT the more
common -180/180 convention. Our study region (68-97E, 6-37N) happens to
sit entirely in positive-longitude territory, so no conversion is needed
here -- but this would NOT be true for a region straddling 180 degrees,
so don't copy this code for a different part of the world without checking.
"""

import os
import numpy as np
import xarray as xr

BUCKET = "noaa-cdr-sea-surface-temp-optimum-interpolation-pds"
KEY_PREFIX = "data/v2.1/avhrr"

# The overall study box from the paper. Splitting this into the 3 named
# sub-regions (Bay of Bengal / Arabian Sea / Indian Coast) happens later,
# in preprocessing -- ingest's job is just to shrink the global grid down
# to this one box so we're not hauling the whole planet's data around.
STUDY_LON_MIN, STUDY_LON_MAX = 68.0, 97.0
STUDY_LAT_MIN, STUDY_LAT_MAX = 6.0, 37.0


def build_candidate_keys(date) -> list[str]:
    """
    Returns the S3 key(s) to try for a given date, in priority order:
    final file first, preliminary file as fallback.
    """
    yyyymm = date.strftime("%Y%m")
    yyyymmdd = date.strftime("%Y%m%d")
    final_key = f"{KEY_PREFIX}/{yyyymm}/oisst-avhrr-v02r01.{yyyymmdd}.nc"
    prelim_key = f"{KEY_PREFIX}/{yyyymm}/oisst-avhrr-v02r01.{yyyymmdd}_preliminary.nc"
    return [final_key, prelim_key]


def download_day(date, s3_client, local_dir: str) -> tuple[str, bool]:
    """
    Tries the final file first, falls back to preliminary.
    Returns (local_path, was_preliminary).
    Raises FileNotFoundError if neither exists (e.g. date too far in the
    future, or a genuine gap in the record).
    """
    os.makedirs(local_dir, exist_ok=True)
    keys = build_candidate_keys(date)

    for i, key in enumerate(keys):
        local_path = os.path.join(local_dir, os.path.basename(key))
        try:
            s3_client.download_file(BUCKET, key, local_path)
            return local_path, (i == 1)  # i==1 means we used the preliminary fallback
        except Exception:
            continue

    raise FileNotFoundError(f"No final or preliminary file found for {date:%Y-%m-%d}")


def subset_and_clean(nc_path: str) -> xr.Dataset:
    """
    Opens a downloaded OISST file and reduces it to what we need:
      - only the sst and anom variables (drop err, ice -- unused here)
      - missing cells properly as NaN (xarray does this automatically via
        each variable's _FillValue attribute, but we verify it rather than
        assume it, since a silent masking failure would corrupt every
        average computed downstream)
      - cut down to the study region box
      - the singleton time/zlev dimensions squeezed away, since every file
        is exactly one day at the surface anyway
    """
    ds = xr.open_dataset(nc_path)  # decode_cf defaults to True -> fill value becomes NaN

    ds = ds[["sst", "anom"]]

    # Sanity check: the raw fill value should NOT appear anywhere after
    # xarray's automatic decoding. If it does, something is wrong with how
    # the file declares its _FillValue and we want to know immediately,
    # not after it's quietly poisoned a regional average.
    raw_fill = np.float32(-9.96921e36)
    for var in ["sst", "anom"]:
        if (ds[var].values == raw_fill).any():
            raise ValueError(
                f"Raw fill value still present in '{var}' after decoding -- "
                f"xarray's automatic masking did not work as expected."
            )

    ds = ds.sel(
        lat=slice(STUDY_LAT_MIN, STUDY_LAT_MAX),
        lon=slice(STUDY_LON_MIN, STUDY_LON_MAX),
    )

    ds = ds.squeeze(["time", "zlev"], drop=False)
    return ds


def make_anonymous_s3_client():
    """
    Same idea as the --no-sign-request flag you used with the AWS CLI:
    this bucket is public, so we tell boto3 not to look for (or require)
    any AWS credentials.
    """
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config

    return boto3.client("s3", config=Config(signature_version=UNSIGNED))


if __name__ == "__main__":
    import argparse
    import pandas as pd

    parser = argparse.ArgumentParser(
        description="Download and subset one day of OISST data (for local testing)."
    )
    parser.add_argument("--date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--local-dir", default="./downloaded")
    args = parser.parse_args()

    date = pd.to_datetime(args.date)
    s3 = make_anonymous_s3_client()

    print(f"Downloading OISST data for {date:%Y-%m-%d} ...")
    nc_path, was_preliminary = download_day(date, s3, args.local_dir)
    print(f"  saved to: {nc_path}")
    print(f"  preliminary file used: {was_preliminary}")

    ds = subset_and_clean(nc_path)
    print()
    print("Subsetted + cleaned dataset:")
    print(ds)
    print()
    print(f"Mean SST over the study region: {float(ds['sst'].mean(skipna=True)):.3f} C")
    print(f"Mean anomaly over the study region: {float(ds['anom'].mean(skipna=True)):.3f} C")
