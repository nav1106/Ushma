"""
forecast_store.py
-----------------
Reads the weekly file from S3 and publishes the results.

  reads   processed/{region}_weekly.csv
  writes  results/forecast/{region}.json                 (what the API serves)
  writes  one DynamoDB item per region and horizon       (the model score history)
          pk = "{region}#h{weeks_ahead}"   sk = generated_at   (newest = highest sk)
"""

import json
import os
import tempfile
from decimal import Decimal

from hw_data import load_weekly

REGIONS = ("arabian_sea", "bay_of_bengal", "indian_coast")


def read_weekly(s3, bucket: str, region: str):
    if region not in REGIONS:
        raise ValueError(f"Unknown region '{region}'. Expected one of {REGIONS}")
    key = f"processed/{region}_weekly.csv"
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "weekly.csv")
        s3.download_file(bucket, key, path)
        return load_weekly(path)


def write_forecast(s3, bucket: str, payload: dict) -> str:
    key = f"results/forecast/{payload['region']}.json"
    s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(payload, indent=2).encode("utf-8"),
                  ContentType="application/json", CacheControl="no-cache")
    return key


def _clean(value):
    """DynamoDB takes Decimal, not float, and rejects None."""
    if isinstance(value, float):
        return Decimal(repr(round(value, 6)))
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def score_items(payload: dict) -> list:
    items = []
    for h in payload["horizons"]:
        items.append(_clean({
            "pk": f"{payload['region']}#h{h['weeks_ahead']}",
            "sk": payload["generated_at"],
            "region": payload["region"], "horizon_weeks": h["weeks_ahead"],
            "model": payload["model"], "generated_at": payload["generated_at"],
            "based_on_week_ending": h["based_on_week_ending"],
            "target_week_ending": h["target_week_ending"],
            "probability": h["probability"], "cutoff": h["cutoff"],
            "cutoff_calibrated": h["cutoff_calibrated"], "onset_alert": h["onset_alert"],
            "heatwave_now": h["heatwave_now"], "n_train_weeks": h["n_train_weeks"],
            "train_start": h["train_start"],
            "all_window": h["all_window"], "hold_out": h["hold_out"],
        }))
    return items


def write_scores(table, payload: dict) -> int:
    items = score_items(payload)
    for item in items:
        table.put_item(Item=item)
    return len(items)
