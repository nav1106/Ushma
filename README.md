# Ushma: marine heatwave early warning on AWS

Cloud Computing end-sem project. Ushma watches sea-surface temperature around India, finds marine heatwaves,
forecasts whether one will be happening 1, 2 and 4 weeks ahead, emails subscribers, and shows everything on a website.

- Regions: **Arabian Sea**, **Bay of Bengal**, **Indian Coast** (three rectangular boxes we chose)
- Data: **NOAA OISST v2.1**, daily satellite sea-surface temperature, 1981 onward, free in NOAA's public S3 bucket
- Model: **one** model type, a **random forest**
- Account `548185497067`, region `us-east-1`, S3 bucket `mhw-cloud-548185497067`
- Live site: `https://d2mvpoft3ts5xt.cloudfront.net` (while the cluster is up)

The workflow picture is `ushma_aws_workflow_v2.png`. This README explains every part in the order it was built.

---

## 1. The big picture in one minute

1. **Every day** a pipeline downloads the newest NOAA temperatures, averages each region, and detects heatwaves.
2. **Every Thursday** a job trains a random forest per region and predicts whether a heatwave will be happening in 1, 2 and 4 weeks.
3. An **alert job** emails subscribers when a *new* heatwave is expected.
4. A **website** shows current conditions, forecasts, accuracy, alerts, past heatwaves and an SQL "Explore" page.
5. Visitors can **sign up for alerts**; new subscribers get a **welcome email** telling them if a heatwave is on right now.

Everything talks through **S3 files and two DynamoDB tables**. No service calls another service directly.
That is what makes them separate microservices.

### The five containers (microservices)

| Folder | Container / Lambda | Job |
|---|---|---|
| `ingest/` | `mhw-process-month`, `mhw-plan-refresh` | Download NOAA data, average each region, decide which months need work |
| `detect/` | `mhw-merge-detect` | Join months into one series, find heatwaves (Hobday definition) |
| `forecast/` | `mhw-train-forecast` (image `mhw-train`) | Train the random forest, write forecasts and scores |
| `alert/` | `mhw-alert` (image `mhw-alert`) | Decide whether to email, publish through SNS |
| `api/` | `mhw-api` (image `mhw-api`) | The website and its JSON API (FastAPI) |

Ingest, detect and the daily refresh run as **AWS Lambda** containers. Forecast, alert and the API also run on **Kubernetes (EKS)**
using the same images.

---

## 2. How it was built, step by step

### Step 1: Account safety and IAM
- **IAM** controls who may do what. Each Lambda gets its **own execution role** with only the permissions it needs
  (least privilege): e.g. the API can only *read* S3, the training function can read S3 and write one DynamoDB table.
  The `deploy/*.json` files in each service folder are those policies.
- **AWS Budgets** sends an alert if spending passes the limit we set.

### Step 2: S3 bucket `mhw-cloud-548185497067`
The shared storage. Layout:

| Key | Written by | Contents |
|---|---|---|
| `processed/daily_chunks/YYYY-MM.csv` | ingest | one file per month: date, region, sst, anomaly, was_preliminary |
| `processed/daily/{region}.csv` | detect | every day with climatology, threshold and event id |
| `processed/{region}_weekly.csv` | detect | weekly table that training reads |
| `processed/thresholds/{region}.csv` | detect | climatology and threshold for the 366 calendar days |
| `results/heatwave/{region}.json` | detect | current status, all events, events per year |
| `results/forecast/{region}.json` | forecast | latest forecast for 1, 2, 4 weeks |

### Step 3: Ingest (`ingest/`)
NOAA publishes one file per day for the whole world. The Lambda reads it **anonymously** from NOAA's public bucket, masks missing values,
cuts out each region's box and averages the ocean cells into one number per region per day. It writes one CSV per **month**.
The newest days are NOAA's **preliminary** data and get replaced by final data about two weeks later,
so those rows are flagged `provisional`.

### Step 4: Containers and ECR
Each service is packaged as a **Docker image** (`Dockerfile` in each folder) based on AWS's Lambda Python image and stored in **Amazon ECR**
(the container registry). Lambda can run an image directly, and so can Kubernetes.

### Step 5: Backfill with Step Functions (`orchestration/`)
**AWS Step Functions** runs steps in order with retries. The `mhw-backfill` state machine ran `mhw-process-month` for every month
from 1991 to now, many months **in parallel**, to build the history once. A failed month is recorded and does not stop the rest.

### Step 6: Heatwave detection (`detect/`)
Uses the standard scientific definition, **Hobday et al. 2016**:

- For each calendar day, the **90th percentile** of temperature over **1991–2020** (11-day window around the day, smoothed over 31 days) is the threshold.
- A **heatwave** is **at least 5 consecutive days above the threshold**. Two events separated by 2 days or fewer are joined.
- Strength categories 1–4 follow **Hobday et al. 2018**.
- Status is `heatwave` (ongoing), `building` (1–4 days above so far) or `normal`.

The region boxes and gap-filling rules are our own choices; the heatwave rule itself is from the papers.

### Step 7: Daily refresh (`mhw-refresh` + EventBridge Scheduler)
**EventBridge Scheduler** starts the `mhw-refresh` Step Functions state machine every day at **12:00 IST**:
`mhw-plan-refresh` (lists months with no file, plus the newest stored month, the one before and the current month, which may still be provisional)
→ `mhw-process-month` for each (in parallel) → `mhw-merge-detect`. Any failure makes the whole run show as FAILED on purpose, so it is visible.

### Step 8: Forecast model (`forecast/`, experiments in `train/`)
- Question: *will a heatwave be happening h weeks from now?* for h = 1, 2, 4.
- Model: **Random Forest**, trained per region on weekly features, using weeks from 1991.
- Evaluation is **walk-forward**: each test fold is predicted by a model trained only on the past, so there is no peeking.
- The **alert cut-off** (probability needed to raise an alert) is chosen on past predictions to maximise onset F1.
- `train/` holds the model comparison: six models and three baselines, tested walk-forward. The full results and the reasoning for choosing the random forest
  are in **`train/MODEL_COMPARISON.md`** (raw numbers in `train/results_wf/`). In short: it has the best overall ranking and the best-calibrated probabilities,
  it is as good as any model at early warning, and combining it with XGBoost did not beat it under a rule fixed in advance.
- Outputs: `results/forecast/{region}.json` for the website, and scores in DynamoDB table `mhw-model-scores`.

### Step 9: Alerts (`alert/`)
Rule: send an email only when the forecast says a heatwave is **starting** and none is happening now. One email per episode: after sending,
the region is "disarmed" until a heatwave happens or two quiet weeks pass. Tiny state is kept in DynamoDB `mhw-alert-state`.
Mode `ALERT_MODE=log` only logs decisions; `send` really emails through **Amazon SNS** (topic `mhw-heatwave-alerts`).
We switched to `send`.

### Step 10: The API and website (`api/`, `ui/`)
- `api/` is a small **FastAPI** app. It only reads S3/DynamoDB and returns JSON (`/regions/{r}/status`, `/history`, `/heatwaves`, `/forecast`, `/models`, ...). Docs at `/docs`.
- The website is plain HTML, CSS and JavaScript in `ui/site/` (no framework). The API serves it at `/app/`.
  **Important:** the API image contains a *copy* of the site at `api/src/site`. After editing `ui/site`, copy it there and rebuild the image.
- Pages: Overview, Conditions, Forecast, Accuracy, Alerts, Past heatwaves, Explore data, How it works.
- The sidebar shows the data date and a notice if NOAA has not published newer data yet.

### Step 11: CloudFront
**Amazon CloudFront** (a CDN) gives the site a public HTTPS address served from nearby edge locations. It forwards to the load balancer in front of Kubernetes.
Address: `d2mvpoft3ts5xt.cloudfront.net`.

### Step 12: Kubernetes on Amazon EKS (`k8s/`)
Created with `eksctl` from `eksctl-cluster.yaml`: cluster **ushma**, 2 worker nodes (`m7i-flex.large`).

| File | What it creates |
|---|---|
| `00-namespace.yaml` | namespace `ushma`, service account `ushma-app`, ConfigMap `ushma-config` (bucket, table, topic, `ALERT_MODE`...) |
| `10-api.yaml` | Deployment `ushma-api` (2 pods, health probes), Service of type LoadBalancer (creates the AWS load balancer), autoscaler (HPA) |
| `20-forecast-cronjob.yaml` | CronJob `ushma-forecast`, Thursday 19:30 IST, one pod per region running in parallel |
| `30-alert-cronjob.yaml` | CronJob `ushma-alert`, Thursday 19:50 IST |
| `40-welcome-cronjob.yaml` | CronJob `ushma-welcome`, every 5 minutes |
| `iam-policy.json` | permissions pods need (S3, DynamoDB, SNS, Athena, Glue, Bedrock) |

Pods get AWS permissions through **EKS Pod Identity** (the service account is linked to an IAM role), so no keys are stored anywhere.
Kubernetes restarts failed pods, spreads visits over 2 pods, and runs the scheduled jobs. The old weekly Lambda/Step Functions schedule is **disabled**.
`KUBERNETES_GUIDE.md` and `FEATURES_GUIDE.md` have the exact commands.

### Step 13: Email sign-up and welcome email
- On the Alerts page a visitor enters an email. The API calls **SNS** to subscribe it; SNS sends the confirmation email.
- Every subscription has a **filter** (`kind = alert`) so only real alerts reach it, and welcome emails go only to the new person.
- The `ushma-welcome` job runs every 5 minutes, finds newly confirmed subscribers, reads the current heatwave status from S3,
  and emails them whether a heatwave is on and how many days it has lasted.

### Step 14: Explore data with Glue and Athena
`api/tools/setup_athena.py` registers the daily files as a table (database `mhw`) in the **AWS Glue Data Catalog**, plus two views (`daily`, `events`).
**Amazon Athena** runs SQL directly on the S3 files; there is no database server. The Explore page offers ready-made questions
(strongest heatwaves, heatwave days per year, longest, hottest, latest). The API accepts only those ready-made questions, never free-form SQL.
The Athena workgroup `ushma` stops any query that scans more than 100 MB.

### Step 15: AI daily briefing with Amazon Bedrock
The Overview page asks **Amazon Bedrock** (model Nova Lite) to write a short plain-English briefing from the real numbers.
If Bedrock is unavailable the page shows a **plain-text summary** built from the same facts. **Status:** our account is currently blocked by a
Bedrock daily token quota, so the plain-text summary shows. The code switches to the AI version automatically once the quota allows it.

---

## 3. What happens on a normal day and week

| When | What runs | Result |
|---|---|---|
| Every day 12:00 IST | EventBridge → `mhw-refresh` → plan → process months → merge and detect | newest data and heatwave status in S3 |
| Thursday 19:30 IST | CronJob `ushma-forecast` (3 pods) | new forecasts and scores |
| Thursday 19:50 IST | CronJob `ushma-alert` | an email only if a new heatwave is expected |
| Every 5 minutes | CronJob `ushma-welcome` | welcome email for newly confirmed subscribers |
| Any time | CloudFront → load balancer → `ushma-api` pods | the website |

NOAA data often arrives a few days late, so the site may say "NOAA has not published newer data yet". That is expected.

---

## 4. Folders: what to share, what to ignore

**Share all of these (they are the project):**

| Folder or file | Why |
|---|---|
| `README.md` | this file |
| `ushma_aws_workflow_v2.png` / `.pdf` | the architecture picture |
| `ingest/`, `detect/`, `forecast/`, `alert/`, `api/` | the five microservices (code, Dockerfile, tests, policies) |
| `orchestration/` | Step Functions definitions for backfill and daily refresh |
| `k8s/` | Kubernetes and EKS files and guides |
| `ui/site/`, `ui/tools/`, `ui/README.md` | website source and its tests |
| `train/` | the model comparison: `MODEL_COMPARISON.md`, `model_comparison.png`, `results_wf/` (evidence for the report) |

**Safe to ignore (history or generated):**

| Item | Why |
|---|---|
| `api/src/site/` | an automatic copy of `ui/site` for the container |
| `ui/template.yaml` | an early static-site attempt (S3 + CloudFront); not used |
| `api/deploy/cloudfront_in_front_of_lambda.yaml` | the earlier CloudFront setup in front of Lambda; CloudFront now points at Kubernetes |
| `forecast/deploy/train_state_machine.json`, `alert/deploy/train_state_machine_with_alerts.json` | old weekly Step Functions schedule, now disabled |
| `ui/demo_data/`, `ui/tools/make_demo_data.py` | invented data for previewing the site offline |
| `node_modules/`, `__pycache__/`, `.venv/`, `*.zip` | generated files; do not share |

---

## 5. Run it locally (no AWS needed)

```
cd api
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```
To preview the site with invented data, from `api\src`:
```
set DATA_BACKEND=local
set LOCAL_DATA_DIR=..\..\ui\demo_data
python -m uvicorn app:app --port 8000
```
then open `http://localhost:8000/app/`. Each other service has its own tests: `python -m pytest tests -q` inside its folder.

---

## 6. Redeploying a change (Windows cmd)

```
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 548185497067.dkr.ecr.us-east-1.amazonaws.com
docker build -t 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-api:k8s -f api/Dockerfile api
docker push 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-api:k8s
kubectl rollout restart deployment ushma-api -n ushma
```
Point kubectl at the cluster first: `aws eks update-kubeconfig --name ushma --region us-east-1`.
Useful checks: `kubectl get pods -n ushma`, `kubectl get cronjob -n ushma`, `kubectl logs <pod> -n ushma`.

---

## 7. Cost and teardown

The EKS cluster costs about **$0.35 per hour (about $8.40 per day)**: control plane $0.10/h, two nodes about $0.19/h, load balancer about $0.025/h, disks and IPs the rest.
Lambda, S3, DynamoDB, SNS, Glue and Athena cost cents at this size. When the demo and grading are over:

```
kubectl delete svc ushma-api -n ushma
eksctl delete cluster -f eksctl-cluster.yaml
```
(run from the `k8s` folder). Then check the EC2 console for leftover load balancers and CloudFormation for `eksctl-ushma-*` stacks.

---

## 8. Likely questions from the examiner

- **Why microservices?** Five independent containers with their own code, tests, image and IAM role. They share only S3 files and DynamoDB tables.
- **Which models?** We compared six (random forest, XGBoost, LightGBM, SVM, LSTM, GRU) plus three simple baselines, walk-forward. We deployed one: the random forest, per region and horizon. See `train/MODEL_COMPARISON.md`.
- **Where does the heatwave definition come from?** Hobday et al. 2016 (detection) and 2018 (categories). Our own choices: region boxes and gap rules.
- **Why both Lambda and Kubernetes?** Lambda suits the daily burst of work. Kubernetes suits things that run continuously or on a schedule with several parallel pods. The same images run on both.
- **How is it kept honest?** Walk-forward evaluation, a hold-out check of the alert cut-off, and tests that include deliberately broken variants.
- **How does the site stay up to date?** The daily refresh updates S3 and the site reads it; no manual step.
- **Why is the AI briefing a plain summary right now?** Bedrock daily quota on our account; the fallback is designed for this.
- **Security?** Least-privilege IAM roles, Pod Identity instead of stored keys, a private S3 bucket, read-only API, Athena scan cap, SQL limited to ready-made questions.
