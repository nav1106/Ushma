"""
setup_athena.py
---------------
One-time setup for the SQL explorer. Creates, in your AWS account:
  * an Athena workgroup "ushma" (results go to s3://BUCKET/athena-results/, each query may scan at most 100 MB)
  * a Glue Data Catalog database "mhw"
  * a table  mhw.daily_raw  over the daily files the detect step writes (processed/daily/*.csv)
  * two views the website queries:  mhw.daily  (one row per region per day)  and  mhw.events  (one row per heatwave)
Safe to run again: everything is "create if missing" or "create or replace".

    python api\\tools\\setup_athena.py
"""
import sys
import time

import boto3

BUCKET = "mhw-cloud-548185497067"
REGION = "us-east-1"
WORKGROUP, DB = "ushma", "mhw"

athena = boto3.client("athena", region_name=REGION)

STATEMENTS = [
    ("database", f"CREATE DATABASE IF NOT EXISTS {DB}"),
    ("table daily_raw", f"""
CREATE EXTERNAL TABLE IF NOT EXISTS {DB}.daily_raw (
  `date` string, sst double, anom double, was_preliminary int,
  clim double, thresh double, anom_clim double, above int, in_event int, event_id int)
ROW FORMAT DELIMITED FIELDS TERMINATED BY ','
STORED AS TEXTFILE
LOCATION 's3://{BUCKET}/processed/daily/'
TBLPROPERTIES ('skip.header.line.number'='1')"""),
    ("view daily", f"""
CREATE OR REPLACE VIEW {DB}.daily AS
SELECT regexp_extract("$path", '([a-z_]+)\\.csv$', 1) AS region,
       TRY_CAST("date" AS date) AS day, sst, anom, was_preliminary AS provisional,
       clim, thresh, anom_clim, above, in_event, event_id
FROM {DB}.daily_raw
WHERE TRY_CAST("date" AS date) IS NOT NULL"""),   # also drops any header line Athena did not skip
    ("view events", f"""
CREATE OR REPLACE VIEW {DB}.events AS
SELECT region, event_id, min(day) AS start_date, max(day) AS end_date, count(*) AS days,
       max(anom_clim) AS peak_anomaly, avg(anom_clim) AS mean_anomaly
FROM {DB}.daily
WHERE event_id > 0
GROUP BY region, event_id"""),
]


def run(sql):
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=WORKGROUP)["QueryExecutionId"]
    while True:
        q = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = q["Status"]["State"]
        if state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            if state != "SUCCEEDED":
                sys.exit(f"FAILED: {q['Status'].get('StateChangeReason')}")
            return qid
        time.sleep(1)


def main():
    try:
        athena.get_work_group(WorkGroup=WORKGROUP)
        print(f"workgroup {WORKGROUP}: already exists")
    except athena.exceptions.InvalidRequestException:
        athena.create_work_group(
            Name=WORKGROUP, Description="Ushma SQL explorer",
            Configuration={
                "ResultConfiguration": {"OutputLocation": f"s3://{BUCKET}/athena-results/"},
                "EnforceWorkGroupConfiguration": True,
                "BytesScannedCutoffPerQuery": 100 * 1024 * 1024,
                "PublishCloudWatchMetricsEnabled": True,
            })
        print(f"workgroup {WORKGROUP}: created")
    for name, sql in STATEMENTS:
        run(sql)
        print(f"{name}: ok")
    qid = run(f"SELECT region, count(*) AS days, min(day) AS first_day, max(day) AS last_day FROM {DB}.daily GROUP BY region ORDER BY region")
    rows = athena.get_query_results(QueryExecutionId=qid)["ResultSet"]["Rows"]
    print("\ncheck: " + " | ".join(c.get("VarCharValue", "") for c in rows[0]["Data"]))
    for r in rows[1:]:
        print("       " + " | ".join(c.get("VarCharValue", "") for c in r["Data"]))


if __name__ == "__main__":
    main()
