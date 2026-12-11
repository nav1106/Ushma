"""
run_timing.py
-------------
Runs the backfill timing experiment ONE SETTING AT A TIME (never in parallel, or the
timings would be meaningless): for each concurrency it writes the input, starts the
Step Functions execution, waits for it to finish, then appends a row to timings.csv
using summarize_execution.py.

Run it from the orchestration folder:

    python tools\\run_timing.py                         # concurrency 1,3,5,8, run label r1
    python tools\\run_timing.py --run r2                # a second round (names must be unique)
    python tools\\run_timing.py --concurrency 8         # just one setting

If you press Ctrl+C while waiting, the execution keeps running on AWS; the script prints its ARN so
you can still summarize it later with summarize_execution.py.
"""
import argparse
import os
import subprocess
import sys
import time

import boto3

STATE_MACHINE = "arn:aws:states:us-east-1:548185497067:stateMachine:mhw-backfill"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--concurrency", default="1,3,5,8", help="comma-separated list")
    ap.add_argument("--run", default="r1", help="label added to the execution name; use a new one for each round")
    ap.add_argument("--start", default="2021-01")
    ap.add_argument("--end", default="2023-12")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--csv", default="timings.csv")
    ap.add_argument("--poll", type=int, default=15, help="seconds between status checks")
    a = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    sf = boto3.client("stepfunctions", region_name=a.region)
    levels = [int(x) for x in a.concurrency.split(",") if x.strip()]

    for c in levels:
        infile = "t%d.json" % c
        subprocess.run([sys.executable, os.path.join(here, "make_backfill_input.py"), "--start", a.start, "--end", a.end,
                        "--force-all", "--concurrency", str(c), "--out", infile], check=True)
        with open(infile) as f:
            body = f.read()
        name = "timing-c%d-%s" % (c, a.run)
        arn = sf.start_execution(stateMachineArn=STATE_MACHINE, name=name, input=body)["executionArn"]
        print("\n[%s] started concurrency %d: %s" % (time.strftime("%H:%M:%S"), c, arn), flush=True)
        t0 = time.time()
        try:
            while True:
                time.sleep(a.poll)
                status = sf.describe_execution(executionArn=arn)["status"]
                print("   %s  %3.0f s" % (status, time.time() - t0), flush=True)
                if status != "RUNNING":
                    break
        except KeyboardInterrupt:
            print("\nStopped waiting. The execution is still running: %s" % arn)
            sys.exit(1)
        subprocess.run([sys.executable, os.path.join(here, "summarize_execution.py"), "--execution-arn", arn,
                        "--csv", a.csv, "--region", a.region])
    print("\nDone. Results are in %s" % a.csv)


if __name__ == "__main__":
    main()
