import json
import os
import sys
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import app as app_module  # noqa: E402
import extras  # noqa: E402
from storage import LocalStorage  # noqa: E402

TOPIC = "arn:aws:sns:us-east-1:111111111111:topic"


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = tmp_path
    for rid in ("arabian_sea", "bay_of_bengal", "indian_coast"):
        (root / "results" / "heatwave").mkdir(parents=True, exist_ok=True)
        (root / "results" / "forecast").mkdir(parents=True, exist_ok=True)
        (root / "results" / "heatwave" / f"{rid}.json").write_text(json.dumps(
            {"current": {"date": "2026-11-16", "status": "heatwave", "sst": 29.8, "anom": 1.4,
                         "days_above_threshold": 30}}))
        (root / "results" / "forecast" / f"{rid}.json").write_text(json.dumps(
            {"generated_at": "2026-11-29T11:00:00+00:00", "horizons": [
                {"weeks_ahead": 1, "probability": 0.31, "cutoff": 0.4, "onset_alert": False, "heatwave_now": True},
                {"weeks_ahead": 4, "probability": 0.55, "cutoff": 0.5, "onset_alert": True, "heatwave_now": False}]}))
    monkeypatch.setattr(app_module, "_storage", LocalStorage(str(root)))
    extras._hits.clear()
    extras._mem.update(fp=None, at=0.0, payload=None, failed_at=0.0)
    for k in ("TOPIC_ARN", "BEDROCK_MODEL_ID"):
        monkeypatch.delenv(k, raising=False)
    return TestClient(app_module.app)


def fake_aws(monkeypatch, **clients):
    monkeypatch.setattr(extras, "_aws", lambda name, region=None: clients[name])


# ---------- sign-up ----------

def test_subscribe_validates_and_calls_sns(client, monkeypatch):
    monkeypatch.setenv("TOPIC_ARN", TOPIC)
    sns = MagicMock()
    fake_aws(monkeypatch, sns=sns)
    r = client.post("/subscribe", json={"email": " a.b@example.com "})
    assert r.status_code == 200 and r.json()["status"] == "pending_confirmation"
    kw = sns.subscribe.call_args.kwargs
    assert (kw["TopicArn"], kw["Protocol"], kw["Endpoint"]) == (TOPIC, "email", "a.b@example.com")
    sns.subscribe.assert_called_once()
    assert client.post("/subscribe", json={"email": "not-an-email"}).status_code == 422


def test_subscribe_honeypot_and_missing_topic(client, monkeypatch):
    sns = MagicMock()
    fake_aws(monkeypatch, sns=sns)
    assert client.post("/subscribe", json={"email": "a@b.co", "website": "spam"}).status_code == 200
    sns.subscribe.assert_not_called()
    assert client.post("/subscribe", json={"email": "a@b.co"}).status_code == 503


def test_subscribe_rate_limit_and_aws_error(client, monkeypatch):
    monkeypatch.setenv("TOPIC_ARN", TOPIC)
    sns = MagicMock()
    fake_aws(monkeypatch, sns=sns)
    for _ in range(5):
        assert client.post("/subscribe", json={"email": "a@b.co"}).status_code == 200
    assert client.post("/subscribe", json={"email": "a@b.co"}).status_code == 429
    extras._hits.clear()
    from botocore.exceptions import ClientError
    sns.subscribe.side_effect = ClientError({"Error": {"Code": "AuthorizationError", "Message": "no"}}, "Subscribe")
    r = client.post("/subscribe", json={"email": "a@b.co"})
    assert r.status_code == 502 and "AuthorizationError" in r.json()["detail"]


def test_subscribe_stats(client, monkeypatch):
    assert client.get("/subscribe/stats").json()["enabled"] is False
    monkeypatch.setenv("TOPIC_ARN", TOPIC)
    sns = MagicMock()
    sns.get_topic_attributes.return_value = {"Attributes": {"SubscriptionsConfirmed": "3", "SubscriptionsPending": "1"}}
    fake_aws(monkeypatch, sns=sns)
    assert client.get("/subscribe/stats").json() == {"enabled": True, "confirmed": 3, "pending": 1}


# ---------- briefing ----------

def bedrock_returning(text):
    br = MagicMock()
    br.converse.return_value = {"output": {"message": {"content": [{"text": text}]}}}
    return br


def test_briefing_uses_bedrock_and_caches(client, monkeypatch):
    br = bedrock_returning("All three regions are in a heatwave.")
    fake_aws(monkeypatch, **{"bedrock-runtime": br})
    a = client.get("/briefing").json()
    assert a["source"] == "bedrock" and a["text"].startswith("All three")
    prompt = br.converse.call_args.kwargs["messages"][0]["content"][0]["text"]
    assert "ONLY the facts" in prompt and "arabian_sea" in prompt and "0.55" in prompt
    b = client.get("/briefing").json()
    assert b["text"] == a["text"] and br.converse.call_count == 1
    extras._mem.update(fp=None, payload=None)            # a new pod: reads the saved copy
    assert client.get("/briefing").json()["text"] == a["text"] and br.converse.call_count == 1


def test_briefing_falls_back_to_template(client, monkeypatch):
    br = MagicMock()
    from botocore.exceptions import ClientError
    br.converse.side_effect = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "x"}}, "Converse")
    fake_aws(monkeypatch, **{"bedrock-runtime": br})
    a = client.get("/briefing").json()
    assert a["source"] == "template" and "All three regions are in a marine heatwave" in a["text"]
    assert "AccessDeniedException" in a["note"] and "four weeks" in a["text"]
    client.get("/briefing")
    assert br.converse.call_count == 1                   # does not hammer Bedrock after a failure


# ---------- SQL ----------

@pytest.mark.parametrize("sql", ["DROP TABLE daily", "select 1; select 2", "select * from daily -- x",
                                 "delete from daily", "with a as (select 1) insert into x select * from a", ""])
def test_sql_rejects_unsafe(client, monkeypatch, sql):
    fake_aws(monkeypatch, athena=MagicMock())
    assert client.post("/sql", json={"sql": sql}).status_code == 422


def athena_ok():
    a = MagicMock()
    a.start_query_execution.return_value = {"QueryExecutionId": "q1"}
    a.get_query_execution.return_value = {"QueryExecution": {"Status": {"State": "SUCCEEDED"},
                                                              "Statistics": {"DataScannedInBytes": 1234, "EngineExecutionTimeInMillis": 55}}}
    a.get_query_results.return_value = {"ResultSet": {
        "ResultSetMetadata": {"ColumnInfo": [{"Label": "region"}, {"Label": "n"}]},
        "Rows": [{"Data": [{"VarCharValue": "region"}, {"VarCharValue": "n"}]},
                 {"Data": [{"VarCharValue": "arabian_sea"}, {"VarCharValue": "4"}]}]}}
    return a


def test_sql_runs_query_and_preset(client, monkeypatch):
    a = athena_ok()
    fake_aws(monkeypatch, athena=a)
    r = client.post("/sql", json={"sql": "SELECT region, count(*) n FROM daily GROUP BY region;"}).json()
    assert r["columns"] == ["region", "n"] and r["rows"] == [["arabian_sea", "4"]] and r["scanned_bytes"] == 1234
    kw = a.start_query_execution.call_args.kwargs
    assert kw["WorkGroup"] == "ushma" and kw["QueryExecutionContext"] == {"Database": "mhw"}
    assert not kw["QueryString"].endswith(";")
    assert client.post("/sql", json={"preset": "strongest"}).status_code == 200
    assert client.post("/sql", json={"preset": "nope"}).status_code == 404
    assert len(client.get("/sql/presets").json()["presets"]) == len(extras.PRESETS)


def test_sql_failure_and_timeout(client, monkeypatch):
    a = athena_ok()
    a.get_query_execution.return_value = {"QueryExecution": {"Status": {"State": "FAILED", "StateChangeReason": "COLUMN_NOT_FOUND: x"}}}
    fake_aws(monkeypatch, athena=a)
    r = client.post("/sql", json={"sql": "select x from daily"})
    assert r.status_code == 400 and "COLUMN_NOT_FOUND" in r.json()["detail"]
    a.get_query_execution.return_value = {"QueryExecution": {"Status": {"State": "RUNNING"}}}
    monkeypatch.setattr(extras.time, "sleep", lambda s: None)
    t = iter([0, 0, 100, 100, 100])
    monkeypatch.setattr(extras.time, "time", lambda: next(t, 100))
    assert client.post("/sql", json={"sql": "select 1"}).status_code == 504
    a.stop_query_execution.assert_called_once()


# ---------- the fallback wording ----------

import datetime as _dt  # noqa: E402


def _r(name, state, anom, date="2026-11-27", warn=()):
    return {"name": name, "now": {"date": date, "state": state, "above_normal_c": anom},
            "outlook": [{"when": w, "risk_score": .5, "alert_level": .4, "early_warning": True} for w in warn]
                       + [{"when": "next week", "risk_score": .1, "alert_level": .4, "early_warning": False}]}


TODAY = _dt.date(2026, 11, 29)


def test_template_groups_and_orders_regions():
    f = {"regions": {"a": _r("Arabian Sea", "heatwave", 1.2), "b": _r("Bay of Bengal", "heatwave", 0.7),
                     "c": _r("Indian Coast", "heatwave", 0.9)}}
    t = extras.template_briefing(f, TODAY)
    assert t.startswith("All three regions are in a marine heatwave: Arabian Sea (+1.2 °C), Indian Coast (+0.9 °C) and Bay of Bengal (+0.7 °C).")
    assert "No early warning is active for any region." in t and "not a percentage" in t
    assert "NOAA has not published" not in t


def test_template_mixed_states_warnings_and_late_data():
    f = {"regions": {"a": _r("Arabian Sea", "building", 0.9, warn=["next week", "in four weeks"]),
                     "b": _r("Bay of Bengal", "heatwave", 1.9, date="2026-11-18"),
                     "c": _r("Indian Coast", "usual", 0.3, warn=["in four weeks"])}}
    t = extras.template_briefing(f, TODAY)
    assert t.index("Bay of Bengal (+1.9 °C) is in a marine heatwave") < t.index("Arabian Sea (+0.9 °C) is warmer than usual")
    assert "Indian Coast (+0.3 °C) is at normal temperatures" in t
    assert "dated between 18 Nov and 27 Nov 2026" in t
    assert "Arabian Sea (next week and in four weeks) and Indian Coast (in four weeks)" in t
    assert "only raised for regions that are not already in one" in t


def test_template_old_data_missing_region_and_no_forecast():
    f = {"regions": {"a": {"name": "Arabian Sea", "now": None, "outlook": None},
                     "b": {"name": "Bay of Bengal", "now": {"date": "2026-11-16", "state": "usual", "above_normal_c": -0.2}, "outlook": None}}}
    t = extras.template_briefing(f, TODAY)
    assert "Bay of Bengal (-0.2 °C) is at normal temperatures." in t
    assert "no current data for Arabian Sea" in t and "NOAA has not published newer data yet." in t
    assert "No forecast is available yet." in t


# ---------- welcome email for new subscribers ----------

def test_subscribe_sets_filter_policy_and_handles_duplicates(client, monkeypatch):
    monkeypatch.setenv("TOPIC_ARN", TOPIC)
    sns = MagicMock()
    fake_aws(monkeypatch, sns=sns)
    r = client.post("/subscribe", json={"email": "new@example.com"})
    assert r.status_code == 200 and "first email with today's conditions" in r.json()["message"]
    attrs = sns.subscribe.call_args.kwargs["Attributes"]
    assert json.loads(attrs["FilterPolicy"]) == {"$or": [{"kind": ["alert"]}, {"welcome_for": ["new@example.com"]}]}
    assert attrs["FilterPolicyScope"] == "MessageAttributes"
    from botocore.exceptions import ClientError
    sns.subscribe.side_effect = ClientError({"Error": {"Code": "InvalidParameter",
                                                       "Message": "Subscription already exists with different attributes"}}, "Subscribe")
    assert client.post("/subscribe", json={"email": "old@example.com"}).json()["status"] == "already_subscribed"


def facts_with_event():
    f = {"regions": {"a": _r("Arabian Sea", "heatwave", 1.2), "b": _r("Bay of Bengal", "building", 0.6),
                     "c": _r("Indian Coast", "usual", 0.1)}}
    f["regions"]["a"]["event"] = {"start": "2026-04-14", "duration_days": 228, "category_name": "Moderate", "peak_anom": 1.64}
    return f


def test_welcome_text_says_how_long_the_heatwave_has_lasted():
    subject, body = extras.build_welcome(facts_with_event())
    assert subject.isascii() and len(subject) <= 100
    assert "Arabian Sea: in a marine heatwave since 14 Apr 2026, 228 days so far (moderate category)" in body
    assert "the peak so far is +1.6 °C" in body
    assert "Bay of Bengal: warmer than usual but not yet in a heatwave (+0.6 °C" in body
    assert "Indian Coast: at normal temperatures" in body and "unsubscribe" in body and "readings for 27 Nov 2026" in body


class FakeSns:
    def __init__(self, subs):
        self.subs = subs            # arn -> {"Endpoint", "policy"}
        self.published, self.sets = [], []

    def get_paginator(self, name):
        outer = self

        class P:
            def paginate(self, **kw):
                yield {"Subscriptions": [{"SubscriptionArn": a, "Protocol": "email", "Endpoint": v["Endpoint"]}
                                         for a, v in outer.subs.items()]}
        return P()

    def get_subscription_attributes(self, SubscriptionArn):
        p = self.subs[SubscriptionArn]["policy"]
        return {"Attributes": {} if p is None else {"FilterPolicy": json.dumps(p)}}

    def set_subscription_attributes(self, SubscriptionArn, AttributeName, AttributeValue):
        self.sets.append((SubscriptionArn, AttributeName, AttributeValue))
        if AttributeName == "FilterPolicy":
            self.subs[SubscriptionArn]["policy"] = json.loads(AttributeValue)

    def publish(self, **kw):
        self.published.append(kw)


def test_send_welcomes_only_to_new_confirmed_subscribers(client, monkeypatch):
    monkeypatch.setenv("TOPIC_ARN", TOPIC)
    sns = FakeSns({
        "arn:sns:new": {"Endpoint": "new@example.com", "policy": {"$or": [{"kind": ["alert"]}, {"welcome_for": ["new@example.com"]}]}},
        "arn:sns:old": {"Endpoint": "old@example.com", "policy": None},                    # subscribed before filters existed
        "arn:sns:done": {"Endpoint": "done@example.com", "policy": {"kind": ["alert"]}},   # already welcomed
        "PendingConfirmation": {"Endpoint": "wait@example.com", "policy": {"$or": [{"welcome_for": ["wait@example.com"]}]}},
    })
    fake_aws(monkeypatch, sns=sns)
    out = extras.send_welcomes()
    assert out == {"status": "ok", "confirmed_subscribers": 3, "welcomed": 1, "migrated": 1}
    assert len(sns.published) == 1
    m = sns.published[0]
    assert m["MessageAttributes"] == {"welcome_for": {"DataType": "String", "StringValue": "new@example.com"}}
    assert "kind" not in m["MessageAttributes"] and m["TopicArn"] == TOPIC
    assert sns.subs["arn:sns:new"]["policy"] == {"kind": ["alert"]}           # next run will not send again
    assert sns.subs["arn:sns:old"]["policy"] == {"kind": ["alert"]}           # migrated: still gets alerts, never welcomes
    assert sns.subs["PendingConfirmation"]["policy"]["$or"]                    # untouched until confirmed
    again = extras.send_welcomes()
    assert again["welcomed"] == 0 and len(sns.published) == 1


def test_send_welcomes_without_topic(client):
    assert extras.send_welcomes()["status"] == "skipped"
