import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import alert_handler as ah  # noqa: E402
import alert_rules as ar  # noqa: E402


def fc(gen, alert_h=(), now=False, region="bay_of_bengal"):
    """A forecast file with the horizons in alert_h alerting."""
    return {
        "region": region, "generated_at": gen, "model": "random_forest", "based_on_week_ending": gen[:10],
        "horizons": [{
            "weeks_ahead": h, "target_week_ending": f"2027-01-{h:02d}", "heatwave_now": now,
            "probability": 0.7, "cutoff": 0.3, "above_cutoff": h in alert_h and not now,
            "onset_alert": (h in alert_h) and not now,
            "all_window": {"onsets": 14, "onsets_caught": 11, "onset_false_alarms": 35, "onset_roc_auc": 0.7},
        } for h in (1, 2, 4)],
    }


def run(forecasts):
    """Feed forecasts through decide() in order; returns the list of reasons and the sends."""
    state, reasons, sends = None, [], []
    for f in forecasts:
        send, hs, state, why = ar.decide(f, state)
        reasons.append(why)
        sends.append(send)
    return reasons, sends, state


# ---------- the rule ----------

def test_first_alert_is_sent_then_the_same_episode_stays_quiet():
    reasons, sends, _ = run([fc("w1", [1, 2]), fc("w2", [1, 2]), fc("w3", [2])])
    assert sends == [True, False, False]
    assert reasons == ["alert", "suppressed_same_episode", "suppressed_same_episode"]


def test_a_single_quiet_week_does_not_rearm():
    """Probability flickering around the cut-off must not cause a second email for the same event."""
    reasons, sends, _ = run([fc("w1", [2]), fc("w2", []), fc("w3", [2])])
    assert sends == [True, False, False]
    assert reasons[2] == "suppressed_same_episode"


def test_two_quiet_weeks_rearm_and_a_new_alert_is_sent():
    _, sends, state = run([fc("w1", [2]), fc("w2", []), fc("w3", []), fc("w4", [1])])
    assert sends == [True, False, False, True]


def test_heatwave_starting_rearms_immediately():
    """The warned-about heatwave began; the next onset warning must be able to fire."""
    _, sends, _ = run([fc("w1", [2]), fc("w2", [], now=True), fc("w3", [1])])
    assert sends == [True, False, True]


def test_no_alert_while_a_heatwave_is_on_even_if_probability_is_high():
    reasons, sends, state = run([fc("w1", [1, 2, 4], now=True)])
    assert sends == [False] and reasons == ["no_alert"] and state["armed"] is True


def test_same_forecast_processed_twice_sends_once():
    f = fc("w1", [2])
    send1, _, st, _ = ar.decide(f, None)
    send2, _, _, why = ar.decide(f, st)
    assert send1 is True and send2 is False and why == "already_processed"


def test_state_is_not_modified_in_place():
    st = {"armed": True, "clear_runs": 0}
    ar.decide(fc("w1", [2]), st)
    assert st == {"armed": True, "clear_runs": 0}


def test_message_is_honest_and_complete():
    f = fc("2026-11-20T13:29:36Z", [1, 2])
    subject, body = ar.format_message(f, ar.alerting_horizons(f))
    assert "Bay of Bengal" in subject and len(subject) < 100 and subject.isascii()
    assert "1 week(s) ahead" in body and "2 week(s) ahead" in body and "4 week(s)" not in body
    assert "caught 11 of 14" in body and "35 false alarms" in body and "model score 0.70" in body and "alert level 0.30" in body and "%" not in body.split("Based on")[0].split("caught")[0]
    assert "not a percentage chance" in body and "not a certainty" in body and "week ending 2026-11-20" in body


# ---------- the Lambda ----------

class FakeS3:
    def __init__(self, forecasts):
        self.f = forecasts

    def get_object(self, Bucket, Key):
        region = Key.split("/")[-1].replace(".json", "")
        return {"Body": io.BytesIO(json.dumps(self.f[region]).encode())}


class FakeTable:
    def __init__(self):
        self.items, self.puts = {}, 0

    def get_item(self, Key):
        item = self.items.get(Key["pk"])
        return {"Item": item} if item else {}

    def put_item(self, Item):
        self.items[Item["pk"]] = Item
        self.puts += 1


class FakeSns:
    def __init__(self, fail=False):
        self.published, self.fail = [], fail

    def publish(self, **kw):
        if self.fail:
            raise RuntimeError("SNS is down")
        self.published.append(kw)


def world(**forecasts):
    return FakeS3(forecasts), FakeTable(), FakeSns()


def test_log_mode_publishes_nothing_and_saves_nothing():
    s3, table, sns = world(bay_of_bengal=fc("w1", [1, 2]))
    logs = []
    out = ah.process(["bay_of_bengal"], s3, table, sns, "b", "arn:topic", "log", log=logs.append)
    assert sns.published == [] and table.puts == 0
    assert out["regions"][0]["reason"] == "alert" and out["regions"][0]["sent"] is False
    assert any("WOULD SEND" in line for line in logs)
    # log mode can be re-run forever: it keeps saying "would send", never silently arms/disarms
    out2 = ah.process(["bay_of_bengal"], s3, table, sns, "b", "arn:topic", "log", log=logs.append)
    assert out2["regions"][0]["reason"] == "alert"


def test_send_mode_publishes_once_then_stays_quiet():
    s3, table, sns = world(bay_of_bengal=fc("w1", [1, 2]))
    ah.process(["bay_of_bengal"], s3, table, sns, "b", "arn:topic", "send", log=lambda *_: None)
    assert len(sns.published) == 1 and sns.published[0]["TopicArn"] == "arn:topic"
    assert "Bay of Bengal" in sns.published[0]["Subject"]
    assert sns.published[0]["MessageAttributes"] == {"kind": {"DataType": "String", "StringValue": "alert"}}
    s3.f["bay_of_bengal"] = fc("w2", [1, 2])                       # next week, same episode
    out = ah.process(["bay_of_bengal"], s3, table, sns, "b", "arn:topic", "send", log=lambda *_: None)
    assert len(sns.published) == 1 and out["regions"][0]["reason"] == "suppressed_same_episode"
    # a retry of the same week must not send again either
    out = ah.process(["bay_of_bengal"], s3, table, sns, "b", "arn:topic", "send", log=lambda *_: None)
    assert len(sns.published) == 1 and out["regions"][0]["reason"] == "already_processed"


def test_if_sns_fails_the_state_is_not_saved_so_the_retry_sends():
    s3, table, _ = world(bay_of_bengal=fc("w1", [2]))
    with pytest.raises(RuntimeError):
        ah.process(["bay_of_bengal"], s3, table, FakeSns(fail=True), "b", "t", "send", log=lambda *_: None)
    assert table.puts == 0
    sns = FakeSns()
    ah.process(["bay_of_bengal"], s3, table, sns, "b", "t", "send", log=lambda *_: None)
    assert len(sns.published) == 1


def test_regions_are_independent():
    s3, table, sns = world(arabian_sea=fc("w1", [2], region="arabian_sea"),
                           bay_of_bengal=fc("w1", [], region="bay_of_bengal"),
                           indian_coast=fc("w1", [1], region="indian_coast"))
    out = ah.process(list(ah.REGIONS), s3, table, sns, "b", "t", "send", log=lambda *_: None)
    assert [r["sent"] for r in out["regions"]] == [True, False, True]
    assert {s["Subject"] for s in sns.published} == {"Marine heatwave watch: Arabian Sea",
                                                      "Marine heatwave watch: Indian Coast"}


def test_decimal_state_from_dynamodb_is_understood():
    from decimal import Decimal
    s3, table, sns = world(bay_of_bengal=fc("w2", []))
    table.items["bay_of_bengal"] = {"pk": "bay_of_bengal", "armed": False, "clear_runs": Decimal("1"),
                                    "last_generated_at": "w1"}
    ah.process(["bay_of_bengal"], s3, table, sns, "b", "t", "send", log=lambda *_: None)
    assert table.items["bay_of_bengal"]["armed"] is True and table.items["bay_of_bengal"]["clear_runs"] == 2


def test_bad_inputs_fail_loudly():
    s3, table, sns = world(bay_of_bengal=fc("w1", []))
    with pytest.raises(ValueError, match="ALERT_MODE"):
        ah.process(["bay_of_bengal"], s3, table, sns, "b", "t", "maybe")
    with pytest.raises(ValueError, match="Unknown region"):
        ah.process(["atlantis"], s3, table, sns, "b", "t", "log")


# ---------- alert log for the dashboard ----------

class LogS3(FakeS3):
    """FakeS3 that also stores the log object."""
    def __init__(self, f, existing=None, put_fails=False, get_error=None):
        super().__init__(f)
        self.log_body, self.put_fails, self.get_error = existing, put_fails, get_error

    def get_object(self, Bucket, Key):
        if Key == ah.LOG_KEY:
            if self.get_error:
                raise self.get_error
            if self.log_body is None:
                raise type("NoSuchKey", (Exception,), {})()
            return {"Body": io.BytesIO(self.log_body)}
        return super().get_object(Bucket, Key)

    def put_object(self, Bucket, Key, Body, ContentType=None):
        if self.put_fails:
            raise RuntimeError("S3 down")
        assert Key == ah.LOG_KEY and ContentType == "application/json"
        self.log_body = Body


def _results(s3, mode="log"):
    out = ah.process(["bay_of_bengal"], s3, FakeTable(), FakeSns(), "b", "arn:topic", mode, log=lambda *_: None)
    return out["regions"], {r["region"]: r["_forecast"] for r in out["regions"]}


def test_record_runs_writes_one_entry_per_region_and_creates_the_log():
    s3 = LogS3({"bay_of_bengal": fc("2026-11-19T14:00:00Z", [1, 2])})
    results, forecasts = _results(s3)
    ah.record_runs(s3, "b", results, forecasts)
    entries = json.loads(s3.log_body)["entries"]
    assert len(entries) == 1
    e = entries[0]
    assert (e["region"], e["mode"], e["outcome"], e["alerting_horizons"], e["sent"]) == ("bay_of_bengal", "log", "alert", [1, 2], False)
    assert e["forecast_generated_at"] == "2026-11-19T14:00:00Z" and e["heatwave_now"] is False


def test_record_runs_appends_trims_and_skips_retried_runs():
    s3 = LogS3({"bay_of_bengal": fc("w2", [])}, existing=json.dumps({"entries": [{"n": i} for i in range(ah.LOG_KEEP)]}).encode())
    results, forecasts = _results(s3)
    ah.record_runs(s3, "b", results, forecasts)
    entries = json.loads(s3.log_body)["entries"]
    assert len(entries) == ah.LOG_KEEP and entries[-1]["outcome"] == "no_alert" and entries[0] == {"n": 1}
    # a retried workflow reports already_processed: nothing new is logged
    before = s3.log_body
    ah.record_runs(s3, "b", [{"region": "bay_of_bengal", "reason": "already_processed", "mode": "log",
                              "alerting_horizons": [], "sent": False}], forecasts)
    assert s3.log_body == before


def test_record_runs_never_raises_and_never_overwrites_an_unreadable_log():
    results, forecasts = _results(LogS3({"bay_of_bengal": fc("w3", [1])}))
    logs = []
    ah.record_runs(LogS3({}, put_fails=True), "b", results, forecasts, log=logs.append)   # S3 down
    assert any("could not update the alert log" in m for m in logs)
    denied = type("AccessDenied", (Exception,), {})("no")
    denied.response = {"Error": {"Code": "AccessDenied"}}
    s3 = LogS3({}, existing=b'{"entries":[{"n":1}]}', get_error=denied)
    ah.record_runs(s3, "b", results, forecasts, log=logs.append)
    assert s3.log_body == b'{"entries":[{"n":1}]}'  # untouched


def test_log_records_a_sent_alert_in_send_mode():
    s3 = LogS3({"bay_of_bengal": fc("w4", [2])})
    results, forecasts = _results(s3, "send")
    ah.record_runs(s3, "b", results, forecasts)
    e = json.loads(s3.log_body)["entries"][0]
    assert e["mode"] == "send" and e["sent"] is True
