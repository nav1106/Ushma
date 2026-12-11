"""
app.py
------
Read-only HTTP API for the marine heatwave project. This is its own
service: it shares no code with ingestion or training and only READS
what those services leave in S3. Its IAM role is read-only.

Endpoints (interactive docs are served at /docs):
  GET /health
  GET /regions
  GET /regions/{region}/status      latest observed anomaly + data freshness
  GET /regions/{region}/history     recent daily series  (?days=1..730)
  GET /regions/{region}/heatwaves   heatwave status + events      (published by the detection service)
  GET /regions/{region}/forecast    latest model forecasts        (published by the training service)
  GET /models                       latest score of the deployed model, every region and horizon
  GET /regions/{region}/models      the same for one region       (scores kept by the training service)

Where the data comes from (keys in the bucket):
  processed/daily_chunks/YYYY-MM.csv   written by the month-processing Lambda
  results/heatwave/{region}.json       NOT BUILT YET -- agreed contract, see README
  results/forecast/{region}.json       written by the training service (mhw-train-forecast)
  DynamoDB table (TABLE_NAME)          one item per region and horizon, newest per partition key
The heatwave and forecast files are returned exactly as stored, so those services can add
fields without this API changing. Until they exist, the endpoints answer
404 with a clear message rather than inventing anything.

Environment variables:
  DATA_BACKEND   "s3" (default) or "local"
  BUCKET_NAME    required when DATA_BACKEND=s3
  LOCAL_DATA_DIR folder laid out like the bucket, when DATA_BACKEND=local
  TABLE_NAME     DynamoDB table with the model scores (for /models; without it /models answers 404)
  CORS_ORIGINS   comma-separated allowed origins for the browser UI (default "*")
"""

import csv
import datetime as dt
import io
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from mangum import Mangum

from storage import NotFound, make_storage

# These boxes must match preprocess/src/regions.py (our own assumption: the
# paper gives no coordinates). Duplicated on purpose so this service does not
# import from another one.
REGIONS = {
    "arabian_sea": {
        "name": "Arabian Sea",
        "bounds": {"lon_min": 68.0, "lon_max": 77.0, "lat_min": 8.0, "lat_max": 25.0},
    },
    "bay_of_bengal": {
        "name": "Bay of Bengal",
        "bounds": {"lon_min": 80.0, "lon_max": 95.0, "lat_min": 5.0, "lat_max": 22.0},
    },
    "indian_coast": {
        "name": "Indian Coast",
        "bounds": {"lon_min": 72.0, "lon_max": 88.0, "lat_min": 6.0, "lat_max": 20.0},
    },
}

CHUNK_PREFIX = "processed/daily_chunks/"
PRELIMINARY_NOTE = (
    "Values marked provisional come from NOAA's preliminary files and can "
    "change slightly when the final data is published about two weeks later."
)

app = FastAPI(
    title="Marine Heatwave API",
    version="0.1.0",
    description="Read-only access to daily SST anomalies, heatwave status and "
    "forecasts for the Arabian Sea, Bay of Bengal and Indian Coast.",
)

_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware, allow_origins=_origins, allow_methods=["GET", "POST"], allow_headers=["*"]
)

# JSON for a year of three regions is a few hundred kB; compressed it is about a fifth of that.
app.add_middleware(GZipMiddleware, minimum_size=1000)

_storage = None


def storage():
    """Created on first use, so importing this module needs no configuration."""
    global _storage
    if _storage is None:
        _storage = make_storage()
    return _storage


# ---------- helpers ----------

def _check_region(region: str) -> None:
    if region not in REGIONS:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown region '{region}'. Valid regions: {sorted(REGIONS)}",
        )


def _num(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return None if x != x else x  # NaN -> None


def _flag(value):
    x = _num(value)
    return None if x is None else bool(x)


def _chunk_keys() -> list[str]:
    """Month files, oldest to newest (YYYY-MM names sort chronologically)."""
    keys = [k for k in storage().list_keys(CHUNK_PREFIX) if k.endswith(".csv")]
    if not keys:
        raise HTTPException(status_code=404, detail="No daily data has been published yet.")
    return keys


def _parse_rows(text: str, only_region: str | None = None) -> dict[str, list[dict]]:
    """One month file -> {region: [day rows, oldest first]}."""
    out: dict[str, list[dict]] = {}
    for row in csv.DictReader(io.StringIO(text)):
        region = row.get("region")
        if only_region is not None and region != only_region:
            continue
        out.setdefault(region, []).append(
            {
                "date": row["date"][:10],
                "sst": _num(row.get("sst")),
                "anom": _num(row.get("anom")),
                "provisional": _flag(row.get("was_preliminary")),
            }
        )
    for rows in out.values():
        rows.sort(key=lambda r: r["date"])
    return out


def _read_chunk(key: str, region: str) -> list[dict]:
    return _parse_rows(storage().read_text(key), region).get(region, [])


CACHE_SECONDS = 300  # a warm Lambda keeps month files this long; new data shows within 5 minutes


def _cached_text(key: str) -> str:
    st = storage()
    cache = st.__dict__.setdefault("_text_cache", {})
    hit = cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    text = st.read_text(key)
    cache[key] = (time.time(), text)
    return text


def _artifact(kind: str, region: str) -> dict:
    try:
        text = storage().read_text(f"results/{kind}/{region}.json")
    except NotFound:
        raise HTTPException(
            status_code=404,
            detail=f"No {kind} results have been published yet for '{region}'.",
        )
    return json.loads(text)


# ---------- endpoints ----------

@app.get("/")
def root():
    return {"service": "Marine Heatwave API", "docs": "/docs", "regions": "/regions", "dashboard": "/app/"}


@app.get("/health")
def health():
    return {"status": "ok", "backend": os.environ.get("DATA_BACKEND", "s3")}


@app.get("/regions")
def regions():
    return {"regions": [{"id": rid, **info} for rid, info in REGIONS.items()]}


@app.get("/regions/{region}/status")
def status(region: str):
    _check_region(region)
    for key in reversed(_chunk_keys()):  # newest month first
        rows = _read_chunk(key, region)
        if rows:
            last = rows[-1]
            today = dt.datetime.now(dt.timezone.utc).date()
            age = (today - dt.date.fromisoformat(last["date"])).days
            return {
                "region": region,
                "latest_date": last["date"],
                "sst": last["sst"],
                "anom": last["anom"],
                "provisional": last["provisional"],
                "data_age_days": age,
                "note": PRELIMINARY_NOTE,
            }
    raise HTTPException(status_code=404, detail=f"No data found for '{region}'.")


@app.get("/regions/{region}/history")
def history(region: str, days: int = Query(365, ge=1, le=730)):
    _check_region(region)
    keys = _chunk_keys()
    # A month holds >= 28 days; read a little more than enough months.
    rows = []
    for key in keys[-(days // 28 + 2):]:
        rows.extend(_read_chunk(key, region))
    if not rows:
        raise HTTPException(status_code=404, detail=f"No data found for '{region}'.")

    end = rows[-1]["date"]
    cutoff = (dt.date.fromisoformat(end) - dt.timedelta(days=days - 1)).isoformat()
    points = [r for r in rows if r["date"] >= cutoff]
    return {
        "region": region,
        "requested_days": days,
        "start": points[0]["date"],
        "end": end,
        "count": len(points),
        "note": PRELIMINARY_NOTE,
        "points": points,
    }


@app.get("/history/all")
def history_all(days: int = Query(365, ge=1, le=730)):
    """Every region's daily series in one call (columns, not rows, to keep it small).

    Month files are read in parallel and cached, so this is far faster than three /history calls."""
    keys = _chunk_keys()[-(days // 28 + 2):]
    with ThreadPoolExecutor(max_workers=8) as pool:
        texts = list(pool.map(_cached_text, keys))
    by_region: dict[str, list[dict]] = {}
    for text in texts:
        for region, rows in _parse_rows(text).items():
            if region in REGIONS:
                by_region.setdefault(region, []).extend(rows)
    if not by_region:
        raise HTTPException(status_code=404, detail="No daily data has been published yet.")
    regions = {}
    for region, rows in by_region.items():
        rows.sort(key=lambda r: r["date"])
        end = rows[-1]["date"]
        cutoff = (dt.date.fromisoformat(end) - dt.timedelta(days=days - 1)).isoformat()
        rows = [r for r in rows if r["date"] >= cutoff]
        regions[region] = {
            "start": rows[0]["date"], "end": end, "count": len(rows),
            "dates": [r["date"] for r in rows], "sst": [r["sst"] for r in rows],
            "anom": [r["anom"] for r in rows],
            "provisional": [None if r["provisional"] is None else int(r["provisional"]) for r in rows],
        }
    return {"requested_days": days, "note": PRELIMINARY_NOTE, "regions": regions}


@app.get("/regions/{region}/heatwaves")
def heatwaves(region: str):
    _check_region(region)
    return _artifact("heatwave", region)


@app.get("/regions/{region}/forecast")
def forecast(region: str):
    _check_region(region)
    return _artifact("forecast", region)


SCORE_HORIZONS = (1, 2, 4)      # weeks ahead the training service publishes


def _scores_for(region: str) -> list:
    out = []
    for h in SCORE_HORIZONS:
        item = storage().latest_scores(region, h)
        if item:
            out.append(item)
    return out


@app.get("/regions/{region}/models")
def region_models(region: str):
    _check_region(region)
    scores = _scores_for(region)
    if not scores:
        raise HTTPException(status_code=404, detail=f"No model scores for '{region}' yet.")
    return {"region": region, "scores": scores}


@app.get("/models")
def models():
    result = {r: _scores_for(r) for r in REGIONS}
    if not any(result.values()):
        raise HTTPException(status_code=404, detail="No model scores published yet.")
    return {"model": "random_forest", "regions": result}


WINDOW_LABELS = {"hold_out": "Last 12 months", "all_window": "Last 4 years"}


def _derive(w) -> dict | None:
    """Turn one stored scoring window into the usual classification numbers.

    The unit is a "heatwave-free week": a week that is not in a heatwave now, so a heatwave
    that follows is a NEW one (the thing an early-warning must catch). Per such week the
    model either warned or not, and a heatwave either followed or not:
        warned and followed -> hit (tp)       warned, none followed -> false alarm (fp)
        not warned, followed -> miss (fn)      not warned, none followed -> quiet week (tn)
    The baseline is a model that warns every such week."""
    try:
        n, pos = int(w["onset_weeks"]), int(w["onsets"])
        tp, fp = int(w["onsets_caught"]), int(w["onset_false_alarms"])
    except (TypeError, KeyError, ValueError):
        return None
    fn, tn = pos - tp, n - pos - fp
    if min(tp, fp, fn, tn) < 0 or n <= 0:
        return None

    def ratio(a, b):
        return None if b == 0 else a / b

    def f1(tp_, fp_, fn_):
        return ratio(2 * tp_, 2 * tp_ + fp_ + fn_)

    return {
        "weeks": w.get("weeks"), "eligible_weeks": n, "heatwave_starts": pos,
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "accuracy": ratio(tp + tn, n), "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, pos), "f1": f1(tp, fp, fn),
        "roc_auc": _num(w.get("roc_auc")), "onset_roc_auc": _num(w.get("onset_roc_auc")),
        "brier": _num(w.get("brier")), "cutoff": _num(w.get("cutoff")),
        "baseline": {"accuracy": ratio(pos, n), "precision": ratio(pos, n),
                     "recall": ratio(pos, pos), "f1": f1(pos, n - pos, 0)},
    }


@app.get("/metrics")
def metrics():
    """Accuracy, precision, recall, F1 and ROC AUC for each region and look-ahead."""
    regions = {}
    for r in REGIONS:
        rows = []
        for item in _scores_for(r):
            rows.append({
                "horizon_weeks": item.get("horizon_weeks"), "generated_at": item.get("generated_at"),
                "cutoff": _num(item.get("cutoff")), "cutoff_calibrated": item.get("cutoff_calibrated"),
                **{k: _derive(item.get(k)) for k in WINDOW_LABELS},
            })
        regions[r] = rows
    if not any(regions.values()):
        raise HTTPException(status_code=404, detail="No model scores published yet.")
    return {"model": "random_forest", "windows": WINDOW_LABELS, "regions": regions}


@app.get("/alerts")
def alerts(limit: int = Query(100, ge=1, le=300)):
    """The alert log written by the alert service after each weekly run (newest first)."""
    try:
        entries = json.loads(storage().read_text("results/alerts/log.json")).get("entries", [])
    except NotFound:
        return {"entries": [], "latest_mode": None,
                "note": "No alert runs have been recorded yet. The log starts with the next weekly run."}
    entries = entries[-limit:][::-1]
    return {"entries": entries, "latest_mode": entries[0].get("mode") if entries else None, "note": None}


@app.get("/bootstrap")
def bootstrap(days: int = Query(730, ge=1, le=730)):
    """Everything the dashboard needs in ONE call (one cold start instead of several).

    A part that fails is reported under "errors" and left null, so one missing file does
    not blank the whole site."""
    out, errors = {}, {}

    def part(name, fn):
        try:
            out[name] = fn()
        except HTTPException as e:
            out[name], errors[name] = None, e.detail
        except Exception as e:  # noqa: BLE001  (e.g. a permissions problem: say so, keep going)
            out[name], errors[name] = None, f"{type(e).__name__}: {e}"

    part("history", lambda: history_all(days))
    out_hw = {}
    for r in REGIONS:
        try:
            out_hw[r] = heatwaves(r)
        except HTTPException as e:
            out_hw[r], errors[f"heatwaves/{r}"] = None, e.detail
        except Exception as e:  # noqa: BLE001
            out_hw[r], errors[f"heatwaves/{r}"] = None, f"{type(e).__name__}: {e}"
    out["heatwaves"] = out_hw
    part("models", models)
    part("metrics", metrics)
    part("alerts", lambda: alerts(100))
    out["errors"] = errors
    return out


# Extra features: email sign-up (SNS), daily briefing (Bedrock), SQL explorer (Athena).
import extras  # noqa: E402

extras.configure(storage, _artifact, REGIONS)
app.include_router(extras.router)


# The dashboard (static files copied to src/site at build time) is served from /app/,
# so the website and the data share one address and need no CloudFront.
# Explicit routes, no redirects: behind a Lambda Function URL a redirect from /app to /app/
# can loop, so /app and /app/ both return the page itself.
SITE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site")


@app.get("/app", include_in_schema=False)
@app.get("/app/", include_in_schema=False)
def dashboard():
    index = os.path.join(SITE_DIR, "index.html")
    if not os.path.isfile(index):
        raise HTTPException(status_code=404, detail="The dashboard files are not part of this build.")
    with open(index, encoding="utf-8") as f:
        html = f.read()
    # the page lives at /app or /app/, and its files are relative, so pin the base
    return HTMLResponse(html.replace("<head>", '<head>\n<base href="/app/">', 1))


@app.get("/app/{rel_path:path}", include_in_schema=False)
def dashboard_file(rel_path: str):
    path = os.path.normpath(os.path.join(SITE_DIR, rel_path))
    if not path.startswith(SITE_DIR + os.sep) or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(path)


# AWS Lambda entry point (Function URL events)
handler = Mangum(app, lifespan="off")
