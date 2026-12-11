# Adding the three features (SNS sign-up, Bedrock briefing, Athena SQL explorer)

Run in cmd from the `mhw-cloud` folder after extracting the features zip into it.

## 1. Give the pods the new permissions
```
aws iam create-policy-version --policy-arn arn:aws:iam::548185497067:policy/mhw-k8s-policy --policy-document file://k8s/iam-policy.json --set-as-default
```

## 2. Create the Athena workgroup, Glue database, table and views (once)
```
pip install boto3
python api\tools\setup_athena.py
```
Expected: lines ending in `ok`, then a small table with the three regions, their number of days, first and last day.

## 3. Rebuild and push the API image, apply the settings, restart the pods
```
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 548185497067.dkr.ecr.us-east-1.amazonaws.com
cd api
docker build --platform linux/amd64 --provenance=false -t 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-api:k8s .
docker push 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-api:k8s
cd ..\k8s
kubectl apply -f 00-namespace.yaml -f 10-api.yaml
kubectl rollout restart deployment ushma-api -n ushma
kubectl rollout status deployment ushma-api -n ushma
```

## 4. CloudFront must allow POST
Console > CloudFront > your distribution > Behaviors > Default > Edit > Allowed HTTP methods: choose
**GET, HEAD, OPTIONS, PUT, POST, PATCH, DELETE**. Save and wait for Deployed.
(With GET and HEAD only, the sign-up button and the SQL Run button return an error.)

## 5. Test each feature (replace the address with yours; use your CloudFront address if you like)
```
curl http://LOAD-BALANCER-ADDRESS/briefing
curl -X POST http://LOAD-BALANCER-ADDRESS/sql -H "Content-Type: application/json" -d "{\"preset\":\"strongest\"}"
curl http://LOAD-BALANCER-ADDRESS/subscribe/stats
```
- briefing: `"source":"bedrock"` means the model wrote it. `"source":"template"` means Bedrock was not reachable; the `note` field names the error.
- sql: should return columns and rows of the strongest heatwaves.
- sign-up: open the website, Alerts page, enter your email, click the link in the confirmation email.

## 6. Send a test alert email to subscribers
```
aws sns publish --topic-arn arn:aws:sns:us-east-1:548185497067:mhw-heatwave-alerts --subject "Ushma test alert" --message "This is a test of the Ushma alert emails."
```
To make the weekly job really send emails, change `ALERT_MODE: log` to `ALERT_MODE: send` in `k8s\00-namespace.yaml`, then `kubectl apply -f 00-namespace.yaml`.

## Cost of the new services (us-east-1, approximate list prices)
| Service | What is charged | Per hour idle | Typical use here |
|---|---|---|---|
| Amazon Bedrock (Nova Lite) | about 0.06 USD per million input tokens, 0.24 per million output tokens | 0 | one briefing is about 1,500 tokens: under 0.001 USD, generated only when the data changes (about once a day) |
| Amazon Athena | 5 USD per TB scanned, 10 MB minimum per query | 0 | your data is a few MB, so about 0.00005 USD per query; the workgroup stops any query above 100 MB |
| AWS Glue Data Catalog | free for the first million objects | 0 | 3 objects |
| Amazon SNS email | first 1,000 emails a month free, then 2 USD per 100,000 | 0 | a handful of emails |
| S3 (query results, briefing cache) | storage and requests | 0 | cents per month |
None of the three has an hourly charge. The cluster remains the only meaningful cost (about 0.35 USD per hour).

## Turning them off
Nothing to turn off for cost. To remove: `aws athena delete-work-group --work-group ushma --recursive-delete-option`, then drop the `mhw` database in the Athena console.

---

# Welcome email for new subscribers (add-on)

When someone confirms their subscription, within about 5 minutes they get one email with the current
conditions: for each region whether it is in a heatwave, since when, how many days so far, the category
and the peak, plus any early warning. After that they only get an email when a new heatwave is expected.

How it works: every subscription carries an SNS filter policy. Alerts are published with `kind=alert`;
a welcome is published with `welcome_for=<that address>`, so only that person receives it. A Kubernetes
CronJob (`ushma-welcome`, every 5 minutes) finds newly confirmed subscribers, sends the welcome, then
removes the welcome part of their filter. Subscribers from before this change are given the alert filter
automatically on the job's first run.

Order matters: update the alert image FIRST (alerts must carry `kind=alert`), then the rest.

## A. Rebuild the alert image and update the Lambda copy
```
cd C:\Users\NavnitaK\sem5\ICC_project\mhw-cloud
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 548185497067.dkr.ecr.us-east-1.amazonaws.com
cd alert
docker build --platform linux/amd64 --provenance=false -t 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-alert:latest .
docker push 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-alert:latest
aws lambda update-function-code --function-name mhw-alert --image-uri 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-alert:latest
cd ..
```
## B. New permissions
```
aws iam create-policy-version --policy-arn arn:aws:iam::548185497067:policy/mhw-k8s-policy --policy-document file://k8s/iam-policy.json --set-as-default
```
(If it says LimitExceeded, delete the oldest non-default version first: `aws iam list-policy-versions ...`, `aws iam delete-policy-version ... --version-id vN`.)
## C. Rebuild the API image, apply, restart
```
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 548185497067.dkr.ecr.us-east-1.amazonaws.com
cd api
docker build --platform linux/amd64 --provenance=false -t 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-api:k8s .
docker push 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-api:k8s
cd ..\k8s
kubectl apply -f 00-namespace.yaml -f 10-api.yaml -f 40-welcome-cronjob.yaml
kubectl rollout restart deployment ushma-api -n ushma
kubectl rollout status deployment ushma-api -n ushma
cd ..
```
## D. Run the welcome job once by hand
```
kubectl create job welcome-test --from=cronjob/ushma-welcome -n ushma
kubectl logs -n ushma -l job-name=welcome-test
```
Expected: `{'status': 'ok', 'confirmed_subscribers': 1, 'welcomed': 0, 'migrated': 1}` (your existing subscriber is migrated, not welcomed).
## E. Try it with a second email address
Website, Alerts page, enter another address you own, click Subscribe, confirm in the AWS email. Then either wait up to 5 minutes or run
`kubectl create job welcome-test2 --from=cronjob/ushma-welcome -n ushma` and read its logs (`'welcomed': 1`).
## F. Check that a normal alert still reaches everyone
```
aws sns publish --topic-arn arn:aws:sns:us-east-1:548185497067:mhw-heatwave-alerts --subject "Ushma test alert" --message "This is a test of the Ushma alert emails." --message-attributes "{\"kind\":{\"DataType\":\"String\",\"StringValue\":\"alert\"}}"
```
Note: a plain publish WITHOUT `--message-attributes` reaches nobody now, because every subscription filters on `kind=alert`.
