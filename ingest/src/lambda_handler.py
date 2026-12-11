"""
lambda_handler.py
------------------
The AWS Lambda entry point. Reuses everything already built and tested in
ingest.py -- this file only adds the two things a Lambda needs that a local
script doesn't:
  1. Deciding WHICH date to pull when nobody tells it one (for daily
     scheduled runs via EventBridge)
  2. Uploading the result into OUR OWN S3 bucket, instead of saving to a
     local folder on a laptop

Lambda's only writable disk is /tmp, so that's used as the working directory
instead of ./downloaded.

Environment variables expected (set when the Lambda function is created):
  BUCKET_NAME   -- your own S3 bucket, e.g. mhw-cloud-548185497067

Event input (optional): {"date": "2026-10-01"}
  If no date is given, defaults to 3 days ago -- a deliberate buffer, since
  we confirmed earlier that a day's file can take a couple of days to even
  appear as "preliminary", let alone "final".
"""

import os
import sys
import datetime

import boto3
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from ingest import download_day, subset_and_clean, make_anonymous_s3_client

DEFAULT_LAG_DAYS = 3


def handler(event, context):
    event = event or {}

    if "date" in event:
        date = pd.to_datetime(event["date"])
    else:
        date = pd.Timestamp.now("UTC").normalize() - pd.Timedelta(days=DEFAULT_LAG_DAYS)

    bucket_name = os.environ["BUCKET_NAME"]

    # Step 1: pull the day's file from NOAA's public bucket (anonymous read)
    anon_s3 = make_anonymous_s3_client()
    local_raw_path, was_preliminary = download_day(date, anon_s3, local_dir="/tmp")

    # Step 2: mask fill values, cut down to our study region
    ds = subset_and_clean(local_raw_path)

    # Step 3: save the small, cleaned result and upload it to OUR bucket
    # (not NOAA's -- this uses Lambda's own execution role credentials,
    # automatically, with no access key needed in code)
    out_filename = f"{date:%Y%m%d}.nc"
    out_local_path = f"/tmp/{out_filename}"
    ds.to_netcdf(out_local_path)

    own_s3 = boto3.client("s3")
    s3_key = f"raw/{out_filename}"
    own_s3.upload_file(out_local_path, bucket_name, s3_key)

    result = {
        "date": date.strftime("%Y-%m-%d"),
        "was_preliminary": was_preliminary,
        "uploaded_to": f"s3://{bucket_name}/{s3_key}",
    }
    print(result)
    return result
