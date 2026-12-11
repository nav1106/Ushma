"""
forecast_handler.py   (Lambda: mhw-train-forecast)
-------------------------------------------------
Event:  {"region": "arabian_sea"}                      (optional "horizons": [1, 2, 4])
Reads the region's weekly file, trains the model, publishes the forecast and scores.
Environment: BUCKET_NAME, TABLE_NAME.

Returns {"region", "status", "based_on_week_ending", "alerts": [...]} -- the Step Functions
workflow reads "region" and "status".
"""

import os

from forecast_store import read_weekly, write_forecast, write_scores
from training import HORIZONS, run_region


def process(region: str, s3, table, bucket: str, horizons=HORIZONS, now=None) -> dict:
    df = read_weekly(s3, bucket, region)
    payload = run_region(region, df, horizons, now)
    key = write_forecast(s3, bucket, payload)
    n = write_scores(table, payload)
    return {
        "region": region, "status": "published", "forecast_key": key, "score_items": n,
        "based_on_week_ending": payload["based_on_week_ending"],
        "alerts": [h["weeks_ahead"] for h in payload["horizons"] if h["onset_alert"]],
    }


def handler(event, context):
    import boto3

    bucket, table_name = os.environ["BUCKET_NAME"], os.environ["TABLE_NAME"]
    horizons = tuple(event.get("horizons") or HORIZONS)
    return process(event["region"], boto3.client("s3"),
                   boto3.resource("dynamodb").Table(table_name), bucket, horizons)
