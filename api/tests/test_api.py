import csv
import datetime as dt
import io
import json
import os
import sys
import types
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))

import app as app_module  # noqa: E402
from storage import LocalStorage, NotFound, S3Storage  # noqa: E402
from make_local_data import convert  # noqa: E402

HEADER = ["date", "region", "sst", "anom", "was_preliminary"]


def write_chunk(root, month, rows):
    folder = os.path.join(root, "processed", "daily_chunks")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{month}.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)


def days(first, last):
    d, end = dt.date.fromisoformat(first), dt.date.fromisoformat(last)
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


@pytest.fixture
def data_dir(tmp_path):
    """Sept + Oct complete for all regions; Nov only has 4 days and NO
    arabian_sea; Oct 15 arabian_sea has a blank anomaly; Oct 21+ preliminary."""
    root = str(tmp_path)
    regions = ["arabian_sea", "bay_of_bengal", "indian_coast"]

    def build(first, last, skip_region=None):
        rows = []
        for d in days(first, last):
            for r in regions:
                if r == skip_region:
                    continue
                anom = "" if (r == "arabian_sea" and d.isoformat() == "2026-10-15") else f"{d.day / 10:.2f}"
                prelim = 1 if d.isoformat() > "2026-10-20" else 0
                rows.append([d.isoformat(), r, "28.5", anom, prelim])
        return rows

    write_chunk(root, "2026-09", build("2026-09-01", "2026-09-30"))
    write_chunk(root, "2026-10", build("2026-10-01", "2026-10-31"))
    write_chunk(root, "2026-11", build("2026-11-01", "2026-11-04", skip_region="arabian_sea"))

    results = os.path.join(root, "results", "heatwave")
    os.makedirs(results)
    with open(os.path.join(results, "bay_of_bengal.json"), "w") as f:
        json.dump({"region": "bay_of_bengal", "current": {"in_heatwave": True}, "extra_field": 1}, f)
    return root


@pytest.fixture
def client(data_dir):
    app_module._storage = LocalStorage(data_dir)
    yield TestClient(app_module.app)
    app_module._storage = None


# ---------- endpoints ----------

def test_health_and_root(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/").json()["docs"] == "/docs"


def test_regions(client):
    body = client.get("/regions").json()["regions"]
    assert [r["id"] for r in body] == ["arabian_sea", "bay_of_bengal", "indian_coast"]
    assert body[0]["bounds"]["lon_min"] == 68.0


def test_status_latest(client):
    s = client.get("/regions/bay_of_bengal/status").json()
    assert s["latest_date"] == "2026-11-04"
    assert s["anom"] == pytest.approx(0.4)
    assert s["provisional"] is True
    assert isinstance(s["data_age_days"], int)


def test_status_falls_back_when_region_missing_from_newest_month(client):
    s = client.get("/regions/arabian_sea/status").json()
    assert s["latest_date"] == "2026-10-31"


def test_history_crosses_month_boundary(client):
    h = client.get("/regions/bay_of_bengal/history?days=10").json()
    assert h["count"] == 10
    assert h["end"] == "2026-11-04"
    assert h["start"] == "2026-10-26"
    assert [p["date"] for p in h["points"]] == sorted(p["date"] for p in h["points"])


def test_history_nan_becomes_null_and_flags(client):
    h = client.get("/regions/arabian_sea/history?days=30").json()
    by_date = {p["date"]: p for p in h["points"]}
    assert by_date["2026-10-15"]["anom"] is None
    assert by_date["2026-10-15"]["provisional"] is False
    assert by_date["2026-10-31"]["provisional"] is True


@pytest.mark.parametrize("days_value", [0, 731, -5])
def test_history_rejects_bad_days(client, days_value):
    assert client.get(f"/regions/bay_of_bengal/history?days={days_value}").status_code == 422


@pytest.mark.parametrize("path", ["status", "history", "heatwaves", "forecast"])
def test_unknown_region_is_404(client, path):
    r = client.get(f"/regions/atlantis/{path}")
    assert r.status_code == 404
    assert "Valid regions" in r.json()["detail"]


def test_heatwaves_pass_through_unchanged(client):
    body = client.get("/regions/bay_of_bengal/heatwaves").json()
    assert body["current"]["in_heatwave"] is True
    assert body["extra_field"] == 1


def test_unpublished_results_are_404_with_message(client):
    assert client.get("/regions/arabian_sea/heatwaves").status_code == 404
    r = client.get("/regions/bay_of_bengal/forecast")
    assert r.status_code == 404
    assert "not" not in r.json()["detail"] or "published" in r.json()["detail"]


def test_no_data_at_all_is_404(tmp_path):
    app_module._storage = LocalStorage(str(tmp_path))
    try:
        c = TestClient(app_module.app)
        assert c.get("/regions/bay_of_bengal/status").status_code == 404
        assert c.get("/regions/bay_of_bengal/history").status_code == 404
    finally:
        app_module._storage = None


# ---------- storage ----------

def make_s3(pages=None, get=None):
    client = MagicMock()
    paginator = MagicMock()
    paginator.paginate.return_value = pages or []
    client.get_paginator.return_value = paginator
    if get is not None:
        client.get_object.side_effect = get
    return client


def test_s3_storage_lists_and_reads():
    pages = [{"Contents": [{"Key": "processed/daily_chunks/2026-10.csv"}]},
             {"Contents": [{"Key": "processed/daily_chunks/2026-09.csv"}]}, {}]
    client = make_s3(pages, get=lambda **kw: {"Body": io.BytesIO(b"hello")})
    with patch("boto3.client", return_value=client):
        s = S3Storage("bucket")
        assert s.list_keys("processed/daily_chunks/") == [
            "processed/daily_chunks/2026-09.csv", "processed/daily_chunks/2026-10.csv"]
        assert s.read_text("k") == "hello"


def test_s3_storage_missing_key_vs_permission_error():
    def missing(**kw):
        raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "x"}}, "GetObject")

    def denied(**kw):
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "GetObject")

    with patch("boto3.client", return_value=make_s3(get=missing)):
        with pytest.raises(NotFound):
            S3Storage("bucket").read_text("k")
    with patch("boto3.client", return_value=make_s3(get=denied)):
        with pytest.raises(ClientError):  # a permissions problem must stay loud
            S3Storage("bucket").read_text("k")


# ---------- Lambda Function URL adapter ----------

def function_url_event(path, query="", method="GET", headers=None):
    h = {"host": "abc123.lambda-url.us-east-1.on.aws", "x-forwarded-proto": "https",
         "x-forwarded-port": "443", "x-forwarded-for": "1.2.3.4", "user-agent": "pytest"}
    h.update(headers or {})
    return {
        "version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": query,
        "headers": h, "isBase64Encoded": False,
        "requestContext": {
            "accountId": "anonymous", "apiId": "abc123", "domainName": h["host"],
            "domainPrefix": "abc123", "requestId": "id", "routeKey": "$default",
            "stage": "$default", "time": "08/Nov/2026:00:00:00 +0000", "timeEpoch": 1794000000000,
            "http": {"method": method, "path": path, "protocol": "HTTP/1.1",
                     "sourceIp": "1.2.3.4", "userAgent": "pytest"},
        },
    }


def test_lambda_function_url_event(client):
    ctx = types.SimpleNamespace()
    resp = app_module.handler(
        function_url_event("/regions/bay_of_bengal/history", "days=3",
                           headers={"origin": "http://localhost:3000"}), ctx)
    assert resp["statusCode"] == 200
    body = json.loads(resp["body"])
    assert body["count"] == 3 and body["end"] == "2026-11-04"
    assert resp["headers"]["access-control-allow-origin"] == "*"


def test_lambda_cors_preflight(client):
    resp = app_module.handler(
        function_url_event("/regions", method="OPTIONS", headers={
            "origin": "http://localhost:3000", "access-control-request-method": "GET"}),
        types.SimpleNamespace())
    assert resp["statusCode"] == 200
    assert resp["headers"]["access-control-allow-origin"] == "*"


# ---------- local-data tool ----------

def test_make_local_data_roundtrip(tmp_path):
    src = tmp_path / "backfill_progress.csv"
    with open(src, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "region", "sst", "anom"])
        w.writerow(["2021-02-01", "bay_of_bengal", "27.1", "0.2"])   # deliberately out of order
        w.writerow(["2021-01-31", "bay_of_bengal", "27.0", "0.1"])
        w.writerow(["2021-01-31", "arabian_sea", "26.0", "-0.3"])
    out = tmp_path / "local"
    summary = convert(str(src), str(out), with_sample_results=True)
    assert summary == {"months": 2, "rows": 3}

    app_module._storage = LocalStorage(str(out))
    try:
        c = TestClient(app_module.app)
        s = c.get("/regions/bay_of_bengal/status").json()
        assert s["latest_date"] == "2021-02-01" and s["provisional"] is None
        assert c.get("/regions/arabian_sea/status").json()["anom"] == pytest.approx(-0.3)
        hw = c.get("/regions/bay_of_bengal/heatwaves").json()
        assert hw["sample"] is True and "WARNING" in hw
        assert c.get("/regions/bay_of_bengal/forecast").json()["sample"] is True
    finally:
        app_module._storage = None


# ---------- /models (scores kept in DynamoDB) ----------

from decimal import Decimal  # noqa: E402
from storage import plain  # noqa: E402


def _score(region, h, auc=0.8):
    return {"pk": f"{region}#h{h}", "sk": "2026-11-20T13:29:36Z", "region": region, "horizon_weeks": h,
            "model": "random_forest", "probability": 0.5, "hold_out": {"onset_roc_auc": auc, "onsets": 4}}


def _put_scores(root, items):
    folder = os.path.join(root, "scores")
    os.makedirs(folder, exist_ok=True)
    for it in items:
        with open(os.path.join(folder, f"{it['region']}_h{it['horizon_weeks']}.json"), "w") as f:
            json.dump(it, f)


def test_models_404_until_scores_exist(client):
    assert client.get("/models").status_code == 404
    assert client.get("/regions/bay_of_bengal/models").status_code == 404


def test_models_lists_every_region_and_horizon(client, data_dir):
    _put_scores(data_dir, [_score(r, h) for r in ("arabian_sea", "bay_of_bengal") for h in (1, 2, 4)])
    body = client.get("/models").json()
    assert body["model"] == "random_forest"
    assert [s["horizon_weeks"] for s in body["regions"]["arabian_sea"]] == [1, 2, 4]
    assert body["regions"]["indian_coast"] == []            # nothing published for it yet: empty, not invented
    one = client.get("/regions/bay_of_bengal/models").json()
    assert one["region"] == "bay_of_bengal" and len(one["scores"]) == 3
    assert one["scores"][0]["hold_out"]["onset_roc_auc"] == 0.8     # passed through unchanged


def test_models_unknown_region_is_404(client):
    assert client.get("/regions/atlantis/models").status_code == 404


def test_plain_turns_decimals_into_json_numbers():
    out = plain({"a": Decimal("3"), "b": Decimal("0.25"), "c": [Decimal("2"), {"d": Decimal("0.5")}], "e": "x", "f": True})
    assert out == {"a": 3, "b": 0.25, "c": [2, {"d": 0.5}], "e": "x", "f": True}
    assert isinstance(out["a"], int) and isinstance(out["b"], float)
    json.dumps(out)


def _s3_storage_with_table(table):
    st = S3Storage.__new__(S3Storage)      # skip the real boto3 client
    st._table = table
    return st


def test_dynamodb_query_asks_for_the_newest_item_of_the_right_key(monkeypatch):
    monkeypatch.setenv("TABLE_NAME", "mhw-model-scores")
    table = MagicMock()
    table.query.return_value = {"Items": [{"pk": "bay_of_bengal#h2", "probability": Decimal("0.5"),
                                            "n_train_weeks": Decimal("1862")}]}
    out = _s3_storage_with_table(table).latest_scores("bay_of_bengal", 2)
    kwargs = table.query.call_args.kwargs
    assert kwargs["ScanIndexForward"] is False and kwargs["Limit"] == 1       # newest first, just one
    assert "bay_of_bengal#h2" in str(kwargs["KeyConditionExpression"].get_expression()["values"])
    assert out == {"pk": "bay_of_bengal#h2", "probability": 0.5, "n_train_weeks": 1862}


def test_dynamodb_empty_result_and_missing_table_name(monkeypatch):
    monkeypatch.setenv("TABLE_NAME", "t")
    table = MagicMock()
    table.query.return_value = {"Items": []}
    assert _s3_storage_with_table(table).latest_scores("arabian_sea", 1) is None
    monkeypatch.delenv("TABLE_NAME")
    assert _s3_storage_with_table(table).latest_scores("arabian_sea", 1) is None
    # a real error from DynamoDB must not be hidden as "no scores"
    monkeypatch.setenv("TABLE_NAME", "t")
    table.query.side_effect = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "x"}}, "Query")
    with pytest.raises(ClientError):
        _s3_storage_with_table(table).latest_scores("arabian_sea", 1)


def _fn_url_event(path):
    return {"version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": "",
            "headers": {"host": "x.lambda-url.us-east-1.on.aws", "x-forwarded-proto": "https"},
            "requestContext": {"http": {"method": "GET", "path": path, "sourceIp": "1.2.3.4", "protocol": "HTTP/1.1"},
                               "stage": "$default"}, "isBase64Encoded": False}


def test_dashboard_is_served_from_app_path():
    client = TestClient(app_module.app)
    for path in ("/app", "/app/"):
        page = client.get(path, follow_redirects=False)  # never a redirect: it can loop behind a Function URL
        assert page.status_code == 200 and "Ushma" in page.text
        assert '<base href="/app/">' in page.text
    assert "apiBase" in client.get("/app/config.js").text
    font = client.get("/app/fonts/bricolage-grotesque-latin-wght-normal.woff2")
    assert font.status_code == 200 and len(font.content) > 1000
    assert client.get("/app/nope.js").status_code == 404
    assert client.get("/app/../app.py").status_code == 404
    assert client.get("/app/%2e%2e/app.py").status_code == 404
    assert client.get("/regions").status_code == 200  # API routes still work


def test_dashboard_through_lambda_function_url():
    """Both /app and /app/ answer 200 with no redirect, and a binary font comes back intact (base64)."""
    import base64
    for path in ("/app", "/app/"):
        res = app_module.handler(_fn_url_event(path), types.SimpleNamespace())
        assert res["statusCode"] == 200 and "location" not in {k.lower() for k in res["headers"]}
    fpath = "/app/fonts/bricolage-grotesque-latin-wght-normal.woff2"
    res = app_module.handler(_fn_url_event(fpath), types.SimpleNamespace())
    raw = os.path.join(HERE, "..", "src", "site", "fonts", "bricolage-grotesque-latin-wght-normal.woff2")
    assert res["statusCode"] == 200 and res["isBase64Encoded"] is True
    assert base64.b64decode(res["body"]) == open(raw, "rb").read()


# ---------- /history/all, /metrics, /alerts, compression ----------

def test_history_all_matches_the_per_region_endpoint(client):
    allr = client.get("/history/all?days=10").json()["regions"]
    assert set(allr) == {"arabian_sea", "bay_of_bengal", "indian_coast"}
    for region, col in allr.items():
        one = client.get(f"/regions/{region}/history?days=10").json()
        assert col["dates"] == [p["date"] for p in one["points"]]
        assert col["anom"] == [p["anom"] for p in one["points"]]
        assert col["sst"] == [p["sst"] for p in one["points"]]
        assert col["provisional"] == [None if p["provisional"] is None else int(p["provisional"]) for p in one["points"]]
        assert (col["start"], col["end"], col["count"]) == (one["start"], one["end"], one["count"])
    # each region is cut back from ITS OWN last day (arabian_sea has no data in November)
    assert allr["arabian_sea"]["end"] == "2026-10-31" and allr["bay_of_bengal"]["end"] == "2026-11-04"


def test_history_all_validates_and_404s_without_data(client, tmp_path):
    assert client.get("/history/all?days=0").status_code == 422
    assert client.get("/history/all?days=731").status_code == 422
    empty = tmp_path / "nothing_here"
    empty.mkdir()
    app_module._storage = LocalStorage(str(empty))
    assert client.get("/history/all?days=5").status_code == 404


def test_month_files_are_cached_for_a_few_minutes(data_dir, monkeypatch):
    st = LocalStorage(data_dir)
    reads = []
    real = st.read_text
    st.read_text = lambda key: (reads.append(key), real(key))[1]
    app_module._storage = st
    try:
        c = TestClient(app_module.app)
        assert c.get("/history/all?days=5").status_code == 200
        first = len(reads)
        assert first >= 1
        c.get("/history/all?days=5")
        assert len(reads) == first                       # served from memory
        monkeypatch.setattr(app_module, "CACHE_SECONDS", -1)
        c.get("/history/all?days=5")
        assert len(reads) == 2 * first                   # expired -> read again
    finally:
        app_module._storage = None


def window(onset_weeks, onsets, caught, false_alarms, **extra):
    return {"weeks": 208, "onset_weeks": onset_weeks, "onsets": onsets, "onsets_caught": caught,
            "onset_false_alarms": false_alarms, "roc_auc": 0.8, "onset_roc_auc": 0.7, "brier": 0.1, "cutoff": 0.3, **extra}


def test_derive_computes_the_classification_numbers():
    m = app_module._derive(window(100, 10, 6, 20))
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (6, 20, 4, 70)
    assert m["accuracy"] == pytest.approx(0.76)
    assert m["precision"] == pytest.approx(6 / 26)
    assert m["recall"] == pytest.approx(0.6)
    assert m["f1"] == pytest.approx(12 / 36)
    b = m["baseline"]  # warn every heatwave-free week: all 10 starts caught, 90 false alarms
    assert (b["recall"], b["precision"], b["accuracy"]) == (1.0, pytest.approx(0.1), pytest.approx(0.1))
    assert b["f1"] == pytest.approx(20 / 110)
    assert (m["roc_auc"], m["onset_roc_auc"], m["brier"], m["cutoff"]) == (0.8, 0.7, 0.1, 0.3)


def test_derive_handles_empty_and_impossible_inputs():
    never_warned = app_module._derive(window(50, 5, 0, 0))
    assert never_warned["precision"] is None and never_warned["recall"] == 0.0 and never_warned["f1"] == 0.0
    no_starts = app_module._derive(window(50, 0, 0, 3))
    assert no_starts["recall"] is None and no_starts["precision"] == 0.0
    assert app_module._derive(window(10, 5, 6, 0)) is None       # caught more than happened
    assert app_module._derive(window(10, 5, 5, 9)) is None       # counts add up to more than the weeks
    assert app_module._derive({"weeks": 5}) is None and app_module._derive(None) is None


def _write_scores(root, region="bay_of_bengal", h=2):
    os.makedirs(os.path.join(root, "scores"), exist_ok=True)
    item = {"pk": f"{region}#h{h}", "region": region, "horizon_weeks": h, "generated_at": "2026-11-19T14:00:00Z",
            "cutoff": 0.2, "cutoff_calibrated": True,
            "all_window": window(100, 10, 6, 20), "hold_out": window(40, 4, 3, 5)}
    with open(os.path.join(root, "scores", f"{region}_h{h}.json"), "w") as f:
        json.dump(item, f)


def test_metrics_endpoint(data_dir):
    _write_scores(data_dir)
    app_module._storage = LocalStorage(data_dir)
    try:
        c = TestClient(app_module.app)
        body = c.get("/metrics").json()
        assert body["model"] == "random_forest" and set(body["windows"]) == {"hold_out", "all_window"}
        row = body["regions"]["bay_of_bengal"][0]
        assert row["horizon_weeks"] == 2 and row["all_window"]["tp"] == 6 and row["hold_out"]["tn"] == 40 - 4 - 5
        assert body["regions"]["arabian_sea"] == []
    finally:
        app_module._storage = None


def test_metrics_404_when_nothing_published(client):
    assert client.get("/metrics").status_code == 404


def test_alerts_endpoint(data_dir):
    root = data_dir
    app_module._storage = LocalStorage(root)
    try:
        c = TestClient(app_module.app)
        empty = c.get("/alerts").json()
        assert empty["entries"] == [] and empty["latest_mode"] is None and "next weekly run" in empty["note"]
        os.makedirs(os.path.join(root, "results", "alerts"))
        with open(os.path.join(root, "results", "alerts", "log.json"), "w") as f:
            json.dump({"entries": [{"at": "a", "mode": "log"}, {"at": "b", "mode": "send"}, {"at": "c", "mode": "send"}]}, f)
        body = c.get("/alerts?limit=2").json()
        assert [e["at"] for e in body["entries"]] == ["c", "b"] and body["latest_mode"] == "send"
    finally:
        app_module._storage = None


def test_large_answers_are_compressed_through_the_function_url(client):
    import base64, gzip
    ev = _fn_url_event("/history/all")
    ev["rawQueryString"] = "days=30"
    ev["queryStringParameters"] = {"days": "30"}
    ev["headers"]["accept-encoding"] = "gzip"
    res = app_module.handler(ev, types.SimpleNamespace())
    assert res["statusCode"] == 200 and res["headers"]["content-encoding"] == "gzip" and res["isBase64Encoded"]
    body = json.loads(gzip.decompress(base64.b64decode(res["body"])))
    assert body["regions"]["bay_of_bengal"]["end"] == "2026-11-04"


def test_bootstrap_returns_everything_and_reports_missing_parts(data_dir):
    _write_scores(data_dir)
    app_module._storage = LocalStorage(data_dir)
    try:
        body = TestClient(app_module.app).get("/bootstrap?days=10").json()
        assert body["history"]["regions"]["bay_of_bengal"]["count"] == 10
        assert body["heatwaves"]["bay_of_bengal"]["current"]["in_heatwave"] is True
        assert body["models"]["regions"]["bay_of_bengal"][0]["horizon_weeks"] == 2
        assert body["metrics"]["regions"]["bay_of_bengal"][0]["hold_out"]["tp"] == 3
        assert body["alerts"]["entries"] == []
        # only bay_of_bengal has a heatwave file in the fixture: the others are reported, not fatal
        assert body["heatwaves"]["arabian_sea"] is None and "heatwaves/arabian_sea" in body["errors"]
        assert "heatwaves/bay_of_bengal" not in body["errors"]
    finally:
        app_module._storage = None


def test_bootstrap_survives_an_unexpected_error_in_one_part(client, monkeypatch):
    def boom():
        raise RuntimeError("table is unreachable")
    monkeypatch.setattr(app_module, "models", boom)
    body = client.get("/bootstrap?days=5").json()
    assert body["models"] is None and "table is unreachable" in body["errors"]["models"]
    assert body["history"]["regions"]["bay_of_bengal"]["count"] == 5
