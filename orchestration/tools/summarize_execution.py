"""
summarize_execution.py
----------------------
Reads one Step Functions execution of the backfill state machine and prints:
status, how long it took, the concurrency it REALLY ran with (read from the
execution's own input, not from its name), how many months ended up
written / skipped / failed, and the list of any failed months.

    python tools\\summarize_execution.py --execution-arn <arn> [--csv timings.csv]

--csv appends one row per call, so repeated experiments (concurrency 1, 5, 10 ...)
build the comparison table for the report.

Uses your normal AWS credentials (the same ones "aws configure" saved).
"""

import argparse
import csv
import datetime as dt
import json
import os
from collections import Counter


def summarize(desc: dict) -> dict:
    start, stop = desc["startDate"], desc.get("stopDate")
    inp = json.loads(desc.get("input") or "{}")
    items = inp.get("items", [])
    # Only trust Step Functions' own timestamps. A running execution has no stopDate, and
    # comparing with this PC's clock can be minutes off, so no elapsed time is reported then.
    elapsed = (stop - start).total_seconds() if stop else None

    info = {
        "name": desc["name"],
        "status": desc["status"],
        "finished": stop is not None,
        "concurrency": inp.get("max_concurrency"),
        "months_requested": len(items),
        "months_forced": sum(1 for i in items if i.get("force")),
        "duration_s": round(elapsed, 1) if elapsed is not None else None,
    }
    if desc["status"] == "SUCCEEDED" and desc.get("output"):
        out = json.loads(desc["output"])
        # the backfill returns a list of months; the daily refresh returns an object
        # with the processed months under "results" and the detection summary under "merge"
        results = out["results"] if isinstance(out, dict) else out
        if isinstance(out, dict):
            # the daily refresh is started with {}: its plan (months, concurrency) is in the output
            plan_items = out.get("items", [])
            if not items:
                info["months_requested"] = len(plan_items)
                info["months_forced"] = sum(1 for i in plan_items if i.get("force"))
            if info["concurrency"] is None:
                info["concurrency"] = out.get("max_concurrency")
        info["merge"] = out.get("merge") if isinstance(out, dict) else None
        if not info["months_requested"]:
            info["months_requested"] = len(results)
        info["months_requested"] = info["months_requested"] or len(results)
        counts = Counter(r["status"] for r in results)
        info["written"] = counts.get("written", 0)
        info["skipped"] = sum(v for k, v in counts.items() if k.startswith("skipped"))
        info["failed"] = counts.get("failed", 0)
        info["failed_months"] = [
            {"month": r["month"], "error": r.get("error")}
            for r in results if r["status"] == "failed"
        ]
        info["months_per_second"] = round(len(results) / elapsed, 2) if elapsed else None
    return info


CSV_FIELDS = ["name", "status", "concurrency", "months_requested", "months_forced",
              "written", "skipped", "failed", "duration_s", "months_per_second"]


def append_csv(path: str, info: dict) -> None:
    new_file = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        if new_file:
            writer.writeheader()
        writer.writerow(info)


def format_report(info: dict) -> str:
    lines = [f"Execution:   {info['name']}", f"Status:      {info['status']}"]
    if not info["finished"]:
        lines.append("Still running. Run this again in a minute.")
        return "\n".join(lines)
    lines += [
        f"Concurrency: {info['concurrency'] if info['concurrency'] is not None else 'not recorded'}",
        f"Months:      {info['months_requested']} requested, {info['months_forced']} forced",
        f"Duration:    {info['duration_s']} s ({info['duration_s'] / 60:.1f} min)",
    ]
    if "written" in info:
        lines.append(f"Results:     {info['written']} written, {info['skipped']} skipped, {info['failed']} failed")
        lines.append(f"Throughput:  {info['months_per_second']} months/second")
        for f in info["failed_months"]:
            lines.append(f"  FAILED {f['month']}: {f['error']}")
    merge = info.get("merge")
    if merge:
        lines.append(f"Detection:   read {merge['chunks_read']} monthly files")
        for region, r in sorted(merge["regions"].items()):
            lines.append(f"  {region}: {r['status']} as of {r['as_of']}, {r['events']} events, "
                         f"{r['missing_days']} missing days")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-arn", required=True)
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--csv", default=None, help="append a row to this CSV")
    args = parser.parse_args()

    import boto3

    desc = boto3.client("stepfunctions", region_name=args.region).describe_execution(
        executionArn=args.execution_arn)
    info = summarize(desc)
    print(format_report(info))
    if args.csv and info["finished"]:
        append_csv(args.csv, info)
        print(f"Row added to {args.csv}")
