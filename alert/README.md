# alert service (Lambda `mhw-alert`)

A separate microservice: reads `results/forecast/{region}.json` (written by the training service),
keeps a tiny state per region in DynamoDB, and publishes ONE email per expected heatwave through SNS.

Rule (src/alert_rules.py, fully tested): alert when a horizon says `onset_alert` (probability at or above
the cut-off AND no heatwave now) and the region is armed; sending disarms it; it re-arms when a heatwave
is happening or after 2 quiet weekly runs in a row. A forecast already processed is skipped (retry-safe).

`ALERT_MODE=log` (default): decides and logs what WOULD be sent, publishes nothing, saves nothing.
`ALERT_MODE=send`: publishes and saves state (state is saved only after a successful publish).

## Tests and replay

    python -m pytest tests -q
    python tools\preview_email.py                       # the wording of an email (invented example)
    python tools\replay_alerts.py --results ..\train\results_wf --data-dir <weekly_data> --train-src ..\train\src

The replay runs the real rule over the 2024+ walk-forward predictions: how many emails, how many were
followed by a heatwave, and the base rate they have to beat.

## Deploy (Windows, one command per line)

1. State table (provisioned 1/1, inside the always-free allowance)

       aws dynamodb create-table --table-name mhw-alert-state --attribute-definitions AttributeName=pk,AttributeType=S --key-schema AttributeName=pk,KeyType=HASH --provisioned-throughput ReadCapacityUnits=1,WriteCapacityUnits=1 --region us-east-1

2. SNS topic and your email subscription (SNS email is free for the first 1,000 a month)

       aws sns create-topic --name mhw-heatwave-alerts --region us-east-1
       aws sns subscribe --topic-arn arn:aws:sns:us-east-1:548185497067:mhw-heatwave-alerts --protocol email --notification-endpoint YOUR_EMAIL --region us-east-1

   Open the confirmation email AWS sends and click "Confirm subscription". Test delivery:

       aws sns publish --topic-arn arn:aws:sns:us-east-1:548185497067:mhw-heatwave-alerts --subject "mhw test" --message "Delivery test" --region us-east-1

3. Image (containerd setting OFF)

       aws ecr create-repository --repository-name mhw-alert --region us-east-1
       aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 548185497067.dkr.ecr.us-east-1.amazonaws.com
       docker build -t mhw-alert .
       docker tag mhw-alert:latest 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-alert:latest
       docker push 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-alert:latest

4. Lambda (console): Create function > Container image, name `mhw-alert`, x86_64, memory 256 MB, timeout 30 s.
   Environment variables: BUCKET_NAME=mhw-cloud-548185497067, STATE_TABLE=mhw-alert-state,
   TOPIC_ARN=arn:aws:sns:us-east-1:548185497067:mhw-heatwave-alerts, ALERT_MODE=log.
   Attach `deploy/lambda_role_policy.json` as an inline policy on its role:

       aws iam put-role-policy --role-name <ROLE NAME> --policy-name mhw-alert-access --policy-document file://deploy/lambda_role_policy.json

5. Test in log mode, then read the result file

       aws lambda invoke --function-name mhw-alert --payload "{}" --cli-binary-format raw-in-base64-out --region us-east-1 out.json
       type out.json

6. Add the alert step to the weekly workflow: Step Functions > mhw-train-weekly > Edit, replace the definition
   with `deploy/train_state_machine_with_alerts.json`, save (let it update the role if asked).

7. Go live later: change ALERT_MODE to `send` (Lambda > Configuration > Environment variables).

## Alert log for the dashboard (added)
After each weekly run the handler appends one entry per region to results/alerts/log.json (newest 300 kept),
in both log and send mode. The dashboard's Alerts page reads it through the API (/alerts).
A failure to write the log never stops an alert. The role needs deploy/alert_log_policy.json
(s3:GetObject and s3:PutObject on results/alerts/*).
