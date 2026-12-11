# Marine Heatwave API (microservice)

A small, read-only HTTP service. It has one job: serve what the other services
have already produced. It contains no ingestion, detection or training logic,
shares no code with the other services, and its AWS role can only read S3.

Interactive documentation is generated automatically at `/docs`.

## Endpoints

| Endpoint | Returns |
|---|---|
| `GET /health` | `{"status": "ok"}` |
| `GET /regions` | the 3 regions and their bounding boxes (for drawing a map) |
| `GET /regions/{region}/status` | latest observed anomaly, its date, and how old the data is |
| `GET /regions/{region}/history?days=365` | daily series, 1 to 730 days, newest last |
| `GET /regions/{region}/heatwaves` | heatwave status and events (passed through unchanged) |
| `GET /regions/{region}/forecast` | latest forecast for 1, 2 and 4 weeks ahead (passed through unchanged) |
| `GET /models` | newest score of the deployed model for every region and horizon (from DynamoDB) |
| `GET /regions/{region}/models` | the same for one region |

Region ids: `arabian_sea`, `bay_of_bengal`, `indian_coast`.
Unknown region: 404. Data not published yet: 404 with an explanatory message.
Missing values are `null`. `provisional: true` means the value comes from
NOAA's preliminary file and may change slightly about two weeks later.

## Data contract with the other services

The API reads these keys from the bucket. The first exists today; the other two
are proposals that the heatwave-detection and training services should write.
Because those two are passed through unchanged, adding fields never breaks the API.

`processed/daily_chunks/YYYY-MM.csv` (written by the month-processing Lambda)

    date,region,sst,anom,was_preliminary

`results/heatwave/{region}.json` (NOT BUILT YET, proposed shape)

    {
      "region": "bay_of_bengal",
      "as_of": "2026-11-04",
      "definition": "anomaly above the 90th percentile of the 1991-2020 baseline for >= 5 consecutive days",
      "current": {"in_heatwave": false, "anom": 0.84, "threshold": 1.12, "days_above_threshold": 0},
      "events": [{"start": "2026-09-02", "end": "2026-09-19", "duration_days": 18,
                  "peak_anom": 1.9, "mean_anom": 1.5}]
    }

`results/forecast/{region}.json` (written by the training service; real shape, abbreviated)

    {
      "region": "bay_of_bengal", "generated_at": "2026-11-20T13:29:36Z", "model": "random_forest",
      "based_on_week_ending": "2026-11-15", "provisional_days_in_that_week": 7,
      "horizons": [{
        "weeks_ahead": 1, "target_week_ending": "2026-11-22", "heatwave_now": true,
        "probability": 0.99, "cutoff": 0.2, "above_cutoff": true, "onset_alert": false,
        "all_window": {"onsets": 14, "onsets_caught": 11, "onset_false_alarms": 35, "onset_roc_auc": 0.67, "...": "..."},
        "hold_out":   {"onsets": 2,  "onsets_caught": 0,  "onset_false_alarms": 5,  "onset_roc_auc": 0.76, "...": "..."}
      }]
    }

`/models` returns the newest DynamoDB item per region and horizon (table `mhw-model-scores`,
key `pk = "{region}#h{weeks_ahead}"`, `sk = generated_at`). A region with no scores yet gets an empty list.

## Run it on your laptop (no AWS needed)

From the `api` folder:

    pip install -r requirements-dev.txt
    python tools/make_local_data.py --src <path>\backfill_progress.csv --out local_data --with-sample-results

Then, in PowerShell:

    cd src
    $env:DATA_BACKEND="local"
    $env:LOCAL_DATA_DIR="..\local_data"
    python -m uvicorn app:app --reload

Open http://localhost:8000/docs. The history and status endpoints serve your REAL
data. The heatwave and forecast files created by `--with-sample-results` contain
INVENTED values marked `"sample": true`; they exist only so the UI can be built
against the real response shapes. Never upload `local_data` to S3.

## Tests

    python -m pytest tests -q

## Deploy

Container image on Lambda behind a Function URL. Environment variable
`BUCKET_NAME`. Leave the Function URL's own CORS setting off: the app already
sets CORS headers (`CORS_ORIGINS`, default `*`), and configuring both can
produce duplicate headers.

IAM (read-only):

    s3:GetObject on  processed/daily_chunks/*  and  results/*
    s3:ListBucket on the bucket
    dynamodb:Query on  arn:aws:dynamodb:us-east-1:548185497067:table/mhw-model-scores   (for /models)

Environment variables: `BUCKET_NAME` and `TABLE_NAME` (= mhw-model-scores). Without `TABLE_NAME`,
`/models` answers 404 and everything else keeps working.

## Added for the dashboard
GET /bootstrap        everything the site needs in one call (history, heatwaves, scores, metrics, alerts)
GET /history/all      all regions' daily series in one call, parallel + cached + gzip
GET /metrics          accuracy, precision, recall, F1, ROC AUC per region and look-ahead (derived from stored counts)
GET /alerts           the alert log written by the alert service
GET /app/             the dashboard (files in src/site)
If the Alerts page says it cannot read the log, attach deploy/api_alert_log_read_policy.json to the API role.
