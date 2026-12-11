"""
alert_handler.py   (Lambda: mhw-alert)
--------------------------------------
Runs after the weekly training. For each region: read the forecast the training service
published, apply alert_rules, and (only in send mode) publish one SNS email per new episode.

Event (all optional): {"regions": ["arabian_sea", ...]}
Environment:
  BUCKET_NAME   bucket with results/forecast/{region}.json
  STATE_TABLE   DynamoDB table (key: pk = region) with each region's alert state
  TOPIC_ARN     SNS topic that emails the subscribers
  ALERT_MODE    "log" (default): decide and log what WOULD be sent; nothing is published and no state
                is written, so it can be run any number of times safely.
                "send": publish and save the state.
In send mode the state is saved only AFTER a successful publish: if SNS fails the run fails and the
retry sends again (at least once, never silently lost).
"""

import datetime as dt
import json
import os
from decimal import Decimal

from alert_rules import NAMES, decide, format_message

REGIONS = tuple(NAMES)


def _plain(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


def _read_forecast(s3, bucket, region):
    obj = s3.get_object(Bucket=bucket, Key=f"results/forecast/{region}.json")
    return json.loads(obj["Body"].read().decode("utf-8"))


def process(regions, s3, table, sns, bucket, topic_arn, mode="log", log=print):
    if mode not in ("log", "send"):
        raise ValueError(f"ALERT_MODE must be 'log' or 'send', not '{mode}'")
    results = []
    for region in regions:
        if region not in REGIONS:
            raise ValueError(f"Unknown region '{region}'")
        forecast = _read_forecast(s3, bucket, region)
        item = table.get_item(Key={"pk": region}).get("Item")
        state = _plain(item) if item else None
        send, horizons, new_state, reason = decide(forecast, state)

        record = {"region": region, "reason": reason, "mode": mode,
                  "alerting_horizons": [h["weeks_ahead"] for h in horizons], "sent": False}
        if send:
            subject, body = format_message(forecast, horizons)
            if mode == "send":
                # kind=alert: every subscription filters on it, so welcome emails (sent to one person) never reach everybody
                sns.publish(TopicArn=topic_arn, Subject=subject, Message=body,
                            MessageAttributes={"kind": {"DataType": "String", "StringValue": "alert"}})
                record["sent"] = True
            else:
                log(f"[log mode] WOULD SEND to {topic_arn or 'the topic'}: {subject}\n{body}")
        if mode == "send":
            table.put_item(Item={"pk": region, **{k: v for k, v in new_state.items() if v is not None}})
        log(f"[alert] {region}: {reason}, horizons {record['alerting_horizons']}, sent={record['sent']}")
        record["_forecast"] = forecast
        results.append(record)
    return {"status": "ok", "mode": mode, "regions": results}


LOG_KEY = "results/alerts/log.json"
LOG_KEEP = 300  # newest entries kept


def record_runs(s3, bucket, results, forecasts, now=None, log=print):
    """Append one entry per region to the alert log the dashboard reads (results/alerts/log.json).

    Never raises: a problem with the log must not stop an alert from going out. Runs with
    reason "already_processed" are not logged (a retried workflow would show duplicates)."""
    try:
        now = (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            body = s3.get_object(Bucket=bucket, Key=LOG_KEY)["Body"].read().decode("utf-8")
            entries = json.loads(body).get("entries", [])
        except Exception as e:
            code = getattr(e, "response", {}).get("Error", {}).get("Code")
            if type(e).__name__ != "NoSuchKey" and code not in ("NoSuchKey", "404"):
                raise  # e.g. AccessDenied: do NOT start a fresh log over an unreadable one
            entries = []  # first run: no log yet
        for r in results:
            if r["reason"] == "already_processed":
                continue
            f = forecasts.get(r["region"], {})
            entries.append({
                "at": now, "region": r["region"], "mode": r["mode"], "outcome": r["reason"],
                "alerting_horizons": r["alerting_horizons"], "sent": r["sent"],
                "forecast_generated_at": f.get("generated_at"),
                "based_on_week_ending": f.get("based_on_week_ending"),
                "heatwave_now": any(h.get("heatwave_now") for h in f.get("horizons", [])),
            })
        entries = entries[-LOG_KEEP:]
        s3.put_object(Bucket=bucket, Key=LOG_KEY, ContentType="application/json",
                      Body=json.dumps({"entries": entries}).encode("utf-8"))
    except Exception as e:  # noqa: BLE001
        log(f"[alert] could not update the alert log: {e}")


def handler(event, context):
    import boto3

    mode = os.environ.get("ALERT_MODE", "log")
    s3, bucket = boto3.client("s3"), os.environ["BUCKET_NAME"]
    out = process(tuple((event or {}).get("regions") or REGIONS), s3,
                  boto3.resource("dynamodb").Table(os.environ["STATE_TABLE"]), boto3.client("sns"),
                  bucket, os.environ.get("TOPIC_ARN", ""), mode)
    forecasts = {r["region"]: r.pop("_forecast") for r in out["regions"]}
    record_runs(s3, bucket, out["regions"], forecasts)
    return out
