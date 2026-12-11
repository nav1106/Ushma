# Backfill orchestration

`backfill_state_machine.json` is an AWS Step Functions (Standard) state machine.
It takes a list of months and runs the `mhw-process-month` Lambda for each one,
`max_concurrency` at a time. A month that fails after its retries is recorded as
`failed` in the output; it does not stop the other months.

`tools/make_backfill_input.py` writes the input file.

## Typical runs

    # small test, 3 months
    python tools\make_backfill_input.py --start 2021-02 --end 2021-04 --concurrency 3 --out test_input.json

    # the real backfill (1991 to now). Safe to re-run: existing months are skipped.
    python tools\make_backfill_input.py --concurrency 10 --out full_input.json

    # timing experiment: same 36 months, recomputed every time
    python tools\make_backfill_input.py --start 2021-01 --end 2023-12 --force-all --concurrency 1  --out t1.json
    python tools\make_backfill_input.py --start 2021-01 --end 2023-12 --force-all --concurrency 10 --out t10.json

Start an execution (give each one a unique name):

    aws stepfunctions start-execution --state-machine-arn arn:aws:states:us-east-1:548185497067:stateMachine:mhw-backfill --name test-3-months --input file://test_input.json --region us-east-1

Timing of a finished execution:

    aws stepfunctions describe-execution --execution-arn <executionArn> --query "[status,startDate,stopDate]" --region us-east-1

Summarize a finished execution (status, duration, real concurrency, written/skipped/failed,
failed months) and add a row to a timing table for the report:

    python tools\summarize_execution.py --execution-arn <executionArn> --csv timings.csv

The concurrency it prints comes from the execution's own input, not from its name.

## Daily refresh (`refresh_state_machine.json`)
Runs once a day from EventBridge Scheduler: plan -> process months -> merge and detect.
- `mhw-plan-refresh` lists the monthly files in S3 and picks (a) every month with no file, so a gap of any
  size fills itself, and (b) the newest stored month, the one before it and the current month, which are
  recomputed because their newest days are preliminary and are later replaced by final values.
- There is deliberately no error catching: a failed month makes the execution FAILED so it is noticed.
- Start one by hand: `aws stepfunctions start-execution --state-machine-arn arn:aws:states:us-east-1:548185497067:stateMachine:mhw-refresh --name refresh-1 --input "{}" --region us-east-1`

## Notes
- Each execution of the full backfill uses roughly 450 state transitions
  (Standard workflows have a monthly free allowance; check it before running
  many experiments in the same month).
- Retries after throttling also count as transitions.
- Tests: `python -m pytest tests -q`
