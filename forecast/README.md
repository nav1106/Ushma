# forecast service (Lambda `mhw-train-forecast`)

A separate microservice. It shares data with the others only through S3 and DynamoDB.

    reads   processed/{region}_weekly.csv                       (written by mhw-merge-detect)
    writes  results/forecast/{region}.json                      (served by mhw-api at /regions/{r}/forecast)
    writes  DynamoDB table mhw-model-scores                     (model score history, one item per region and horizon)

Model: Random Forest, original features, weeks from 1991 onward. These choices come from the
experiments (see the report): the ensemble, extra features/climate indices and the 1981-1990 history
were each tested against a rule fixed in advance and none passed.

## What one run does (per region, per horizon 1, 2 and 4 weeks)

1. Walk-forward predictions for the last 4 years of target weeks (12-month folds, each trained only on
   weeks whose target lies before the fold).
2. Alert cut-off = best onset F1 on those predictions. `hold_out` re-does this using only the weeks before
   the newest 52, then scores those newest 52 weeks: an honest check of the procedure.
3. Final model fitted on all labelled weeks, applied to the latest complete week.
4. `onset_alert` is true only when probability >= cut-off AND no heatwave is happening now.

Typical run time: about 12 s on 2 CPUs for all three horizons.

## Tests

    pip install -r requirements.txt pytest
    python -m pytest tests -q

The tests include deliberately broken variants of the code (a fold that trains on its own period, an
alert that ignores "heatwave now", a cut-off that peeks at the hold-out, ignoring the 1991 start).

## Deploy (Windows, one command per line)

### 1. DynamoDB table (provisioned 1/1 so it stays inside the always-free allowance)

    aws dynamodb create-table --table-name mhw-model-scores --attribute-definitions AttributeName=pk,AttributeType=S AttributeName=sk,AttributeType=S --key-schema AttributeName=pk,KeyType=HASH AttributeName=sk,KeyType=RANGE --provisioned-throughput ReadCapacityUnits=1,WriteCapacityUnits=1 --region us-east-1

### 2. Image (Docker Desktop: "Use containerd for pulling and storing images" must be OFF)

    aws ecr create-repository --repository-name mhw-train --region us-east-1
    aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 548185497067.dkr.ecr.us-east-1.amazonaws.com
    docker build -t mhw-train .
    docker tag mhw-train:latest 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-train:latest
    docker push 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-train:latest

### 3. Lambda function (console)

Lambda > Create function > Container image. Name `mhw-train-forecast`, browse to the `mhw-train` image,
architecture x86_64. Then Configuration:
  * General: memory 2048 MB, timeout 2 min
  * Environment variables: BUCKET_NAME = mhw-cloud-548185497067, TABLE_NAME = mhw-model-scores
  * Permissions: take the role name, then attach `deploy/lambda_role_policy.json` as an INLINE policy on that role:

        aws iam put-role-policy --role-name <ROLE NAME> --policy-name mhw-train-access --policy-document file://deploy/lambda_role_policy.json

### 4. Weekly workflow

Step Functions > Create state machine > paste `deploy/train_state_machine.json`, name `mhw-train-weekly`,
Standard. Start it with `deploy/train_input.json` (3 regions, concurrency 3).

### 5. Weekly schedule

EventBridge Scheduler > Create schedule `mhw-train-weekly`, cron `0 14 ? * THU *` (UTC; Thursday 19:30 IST,
after the week's data has been published), flexible window Off, target Step Functions StartExecution on
`mhw-train-weekly` with the contents of `deploy/train_input.json` as the input.
