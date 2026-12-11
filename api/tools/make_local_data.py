"""
make_local_data.py
------------------
For building the user interface on your laptop without touching AWS.

Takes your local backfill_progress.csv (columns: date, region, sst, anom) and
writes it as the same monthly files the cloud month-processing Lambda writes,
inside a folder laid out exactly like the S3 bucket:

    local_data/processed/daily_chunks/2021-01.csv
    local_data/processed/daily_chunks/2021-02.csv ...

Then run the API against it:
    set DATA_BACKEND=local            (PowerShell: $env:DATA_BACKEND="local")
    set LOCAL_DATA_DIR=local_data
    uvicorn app:app --reload          (from the api/src folder)

The old local file has no preliminary/final information, so was_preliminary is
left blank (the API reports it as null).

With --with-sample-results it also writes heatwave and forecast files so the
UI can be built against the real response shapes. Those files are clearly
marked "sample": true with a WARNING field. They are INVENTED values, not
results. Never upload them to S3.

Do not upload local_data/processed to S3 if you want the cloud backfill to be
the real source of the data.
"""

import argparse
import csv
import datetime as dt
import json
import os
from collections import defaultdict

REGIONS = ["arabian_sea", "bay_of_bengal", "indian_coast"]
MODELS = ["random_forest", "xgboost", "lightgbm", "svr", "lstm", "gru"]
HEADER = ["date", "region", "sst", "anom", "was_preliminary"]


def convert(src_csv: str, out_root: str, with_sample_results: bool = False) -> dict:
    by_month = defaultdict(list)
    latest = {}  # region -> (date, anom)

    with open(src_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            date = row["date"][:10]
            by_month[date[:7]].append([date, row["region"], row["sst"], row["anom"], ""])
            if row["region"] not in latest or date > latest[row["region"]][0]:
                latest[row["region"]] = (date, row["anom"])

    chunk_dir = os.path.join(out_root, "processed", "daily_chunks")
    os.makedirs(chunk_dir, exist_ok=True)
    for month, rows in by_month.items():
        rows.sort(key=lambda r: (r[0], r[1]))
        with open(os.path.join(chunk_dir, f"{month}.csv"), "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(HEADER)
            writer.writerows(rows)

    if with_sample_results:
        _write_sample_results(out_root, latest)

    return {"months": len(by_month), "rows": sum(len(r) for r in by_month.values())}


def _write_sample_results(out_root: str, latest: dict) -> None:
    warning = "SAMPLE DATA for building the UI. These are invented values, not real results."
    for region, (latest_date, latest_anom) in latest.items():
        last = dt.date.fromisoformat(latest_date)
        start = last - dt.timedelta(days=40)

        heatwave = {
            "sample": True,
            "WARNING": warning,
            "region": region,
            "as_of": latest_date,
            "definition": "SST anomaly above the 90th percentile of the 1991-2020 "
            "baseline for at least 5 consecutive days",
            "current": {
                "in_heatwave": False,
                "anom": float(latest_anom) if latest_anom not in ("", "nan") else None,
                "threshold": 1.1,
                "days_above_threshold": 0,
            },
            "events": [
                {
                    "start": start.isoformat(),
                    "end": (start + dt.timedelta(days=8)).isoformat(),
                    "duration_days": 9,
                    "peak_anom": 1.8,
                    "mean_anom": 1.4,
                }
            ],
        }
        forecast = {
            "sample": True,
            "WARNING": warning,
            "region": region,
            "generated_at": f"{latest_date}T03:00:00Z",
            "target_week_ending": (last + dt.timedelta(days=7)).isoformat(),
            "horizon_weeks": 1,
            "best_model": "lightgbm",
            "models": [
                {"model": m, "predicted_anom": 0.5, "heatwave_predicted": False}
                for m in MODELS
            ],
        }
        for kind, payload in (("heatwave", heatwave), ("forecast", forecast)):
            folder = os.path.join(out_root, "results", kind)
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"{region}.json"), "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", required=True, help="path to backfill_progress.csv")
    parser.add_argument("--out", default="local_data")
    parser.add_argument("--with-sample-results", action="store_true")
    args = parser.parse_args()
    summary = convert(args.src, args.out, args.with_sample_results)
    print(f"Wrote {summary['months']} monthly files ({summary['rows']} rows) to {args.out}")
    if args.with_sample_results:
        print("Also wrote SAMPLE heatwave/forecast files (invented values, marked sample=true).")
