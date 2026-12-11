"""
make_backfill_input.py
----------------------
Writes the input file for the backfill state machine:

    {"max_concurrency": 10,
     "items": [{"month": "1991-01", "force": false}, ...]}

Each item is passed straight to the month-processing Lambda.

  force=false  the Lambda skips a month whose file already exists in S3, so
               re-running the backfill only fills in what is missing.
  force=true   recompute the month. Applied automatically to the current and
               previous month, whose recent days are preliminary and become
               final about two weeks later.

--force-all   forces EVERY month. Use it for timing experiments: otherwise a
              second run would find every file already there and finish
              instantly, which tells you nothing about speed.

Written as plain UTF-8 with --out. (Windows PowerShell's ">" redirect writes
UTF-16, which the AWS CLI cannot read as input.)
"""

import argparse
import datetime as dt
import json
import re

NOAA_FIRST_MONTH = "1981-09"      # OISST starts 1981-09-01
MAX_INLINE_CONCURRENCY = 40       # Step Functions limit for an Inline Map
_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _parse(month: str) -> tuple[int, int]:
    m = _MONTH.match(month)
    if not m:
        raise ValueError(f"'{month}' is not a month in YYYY-MM form")
    return int(m.group(1)), int(m.group(2))


def months_between(start: str, end: str) -> list[str]:
    s, e = _parse(start), _parse(end)
    if s > e:
        raise ValueError(f"start {start} is after end {end}")
    months, (y, m) = [], s
    while (y, m) <= e:
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def build_input(start="1991-01", end=None, concurrency=10, force_all=False, today=None) -> dict:
    today = today or dt.datetime.now(dt.timezone.utc).date()
    current = f"{today.year:04d}-{today.month:02d}"
    py, pm = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    previous = f"{py:04d}-{pm:02d}"

    if _parse(start) < _parse(NOAA_FIRST_MONTH):
        raise ValueError(f"OISST starts in {NOAA_FIRST_MONTH}; start must not be earlier")
    if not 1 <= concurrency <= MAX_INLINE_CONCURRENCY:
        raise ValueError(f"concurrency must be between 1 and {MAX_INLINE_CONCURRENCY}")

    recent = {current, previous}
    items = [
        {"month": m, "force": bool(force_all or m in recent)}
        for m in months_between(start, end or current)
    ]
    return {"max_concurrency": concurrency, "items": items}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="1991-01", help="first month, YYYY-MM")
    parser.add_argument("--end", default=None, help="last month, YYYY-MM (default: current month)")
    parser.add_argument("--concurrency", type=int, default=10, help="1-40 months at a time")
    parser.add_argument("--force-all", action="store_true", help="recompute every month")
    parser.add_argument("--out", required=True, help="output file, e.g. full_input.json")
    args = parser.parse_args()

    payload = build_input(args.start, args.end, args.concurrency, args.force_all)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f)

    items = payload["items"]
    forced = sum(i["force"] for i in items)
    print(f"Wrote {args.out}: {len(items)} months ({items[0]['month']} to {items[-1]['month']}), "
          f"{forced} forced, concurrency {payload['max_concurrency']}")
