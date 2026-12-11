"""
extras.py
---------
Three extra features, kept out of app.py so the read-only core stays small. Each one uses a
different AWS service and fails on its own: a missing permission or an unconfigured service
returns a clear message for that feature only and never affects the rest of the site.

  POST /subscribe, GET /subscribe/stats   email sign-up           Amazon SNS
  GET  /briefing                          plain-language summary  Amazon Bedrock (with a template fallback)
  GET  /sql/presets, POST /sql            read-only SQL explorer  AWS Glue Data Catalog + Amazon Athena

Environment (all optional; a feature without its settings reports "not set up"):
  TOPIC_ARN           SNS topic people are subscribed to
  BEDROCK_MODEL_ID    default amazon.nova-lite-v1:0        BEDROCK_REGION  default AWS_DEFAULT_REGION
  ATHENA_WORKGROUP    default ushma                        ATHENA_DATABASE default mhw
"""

import datetime as dt
import hashlib
import json
import os
import re
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from storage import NotFound

router = APIRouter()

# app.py hands over what it already has (storage, how to read a results file, the region list).
_deps = {"storage": None, "artifact": None, "regions": {}}


def configure(storage, artifact, regions):
    _deps.update(storage=storage, artifact=artifact, regions=regions)


# ---------- small shared helpers ----------

_hits: dict = {}


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")


def _rate_limit(request: Request, bucket: str, limit: int, window_s: int) -> None:
    """Per-address limit kept in memory (each pod counts for itself, which is enough to stop a loop)."""
    now = time.time()
    key = (bucket, _client_ip(request))
    recent = [t for t in _hits.get(key, []) if now - t < window_s]
    if len(recent) >= limit:
        raise HTTPException(status_code=429, detail="Too many requests from your address. Try again in a few minutes.")
    recent.append(now)
    _hits[key] = recent


def _aws(name: str, region: str | None = None):
    import boto3
    return boto3.client(name, region_name=region or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1")


def _problem(feature: str, e: Exception) -> HTTPException:
    """A permissions or setup problem: say what and where, without leaking more than the AWS message."""
    code = getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__
    msg = getattr(e, "response", {}).get("Error", {}).get("Message") or str(e)
    return HTTPException(status_code=502, detail=f"{feature} is not available right now ({code}): {msg[:300]}")


# =====================================================================================
# 1. Email sign-up (Amazon SNS)
# =====================================================================================

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")


class SubscribeIn(BaseModel):
    email: str
    website: str = ""        # a field real people never see; bots fill it in


@router.post("/subscribe")
def subscribe(body: SubscribeIn, request: Request):
    """Ask SNS to send a confirmation email. Nobody receives alerts until they click its link."""
    if body.website:                                     # a bot: pretend it worked
        return {"status": "pending_confirmation", "message": "Check your inbox."}
    email = body.email.strip()
    if len(email) > 254 or not EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="That does not look like an email address.")
    topic = os.environ.get("TOPIC_ARN")
    if not topic:
        raise HTTPException(status_code=503, detail="Email sign-up is not set up on this server (TOPIC_ARN is missing).")
    _rate_limit(request, "subscribe", 5, 3600)
    try:
        _aws("sns", topic.split(":")[3]).subscribe(
            TopicArn=topic, Protocol="email", Endpoint=email, ReturnSubscriptionArn=True,
            Attributes={"FilterPolicy": json.dumps(new_subscriber_policy(email)), "FilterPolicyScope": "MessageAttributes"})
    except Exception as e:  # noqa: BLE001
        if "already exists" in str(e).lower():
            return {"status": "already_subscribed", "message": "This address is already subscribed."}
        raise _problem("Email sign-up", e)
    return {"status": "pending_confirmation",
            "message": "Almost done. We sent a confirmation email: open it and click Confirm subscription. "
                       "Within about five minutes of confirming, you will get a first email with today's conditions. "
                       "After that you only get an email when a new heatwave is expected."}


@router.get("/subscribe/stats")
def subscribe_stats():
    topic = os.environ.get("TOPIC_ARN")
    if not topic:
        return {"enabled": False, "confirmed": None, "pending": None}
    try:
        a = _aws("sns", topic.split(":")[3]).get_topic_attributes(TopicArn=topic)["Attributes"]
    except Exception as e:  # noqa: BLE001
        raise _problem("Subscriber count", e)
    return {"enabled": True, "confirmed": int(a.get("SubscriptionsConfirmed", 0)),
            "pending": int(a.get("SubscriptionsPending", 0))}


# Every subscription carries a filter policy so one person can be sent a welcome email without
# everyone else getting it: alerts are published with kind=alert, a welcome with welcome_for=<address>.
ALERT_POLICY = {"kind": ["alert"]}


def new_subscriber_policy(email: str) -> dict:
    return {"$or": [{"kind": ["alert"]}, {"welcome_for": [email]}]}


def _short_date(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b %Y')}"


def build_welcome(facts: dict) -> tuple[str, str]:
    """(subject, body) for a new subscriber: how the sea looks right now, and how long a heatwave has lasted."""
    lines = []
    dates = []
    for item in facts["regions"].values():
        now, ev = item.get("now"), item.get("event")
        if not now:
            lines.append(f"- {item['name']}: no current data.")
            continue
        if now.get("date"):
            dates.append(now["date"])
        a = now.get("above_normal_c")
        above = "" if a is None else f"{a:+.1f} °C against its usual for the date"
        if now["state"] == "heatwave":
            if ev:
                lines.append(f"- {item['name']}: in a marine heatwave since {_short_date(ev['start'])}, {ev['duration_days']} days so far "
                             f"({str(ev.get('category_name', '')).lower()} category). Today it is {above}; the peak so far is "
                             f"{ev['peak_anom']:+.1f} °C.")
            else:
                lines.append(f"- {item['name']}: in a marine heatwave. Today it is {above}.")
        elif now["state"] == "building":
            lines.append(f"- {item['name']}: warmer than usual but not yet in a heatwave ({above}).")
        else:
            lines.append(f"- {item['name']}: at normal temperatures ({above}).")
    when = f" (readings for {_short_date(max(dates))})" if dates else ""
    body = ("Thanks for subscribing to Ushma, the marine heatwave watch for the Arabian Sea, the Bay of Bengal and the Indian coast.\n\n"
            f"How the sea looks right now{when}:\n" + "\n".join(lines) + "\n\n"
            + _outlook(facts) + "\n\n"
            "From now on you get an email only when Ushma expects a new heatwave to start, not every week. "
            "Use the unsubscribe link below at any time.\n\n"
            "Ushma is a course project and a study, not a safety or fishing advisory.")
    return "Ushma: you are subscribed. Here is how the sea looks today", body


def send_welcomes() -> dict:
    """Run every few minutes by a Kubernetes CronJob. Finds newly confirmed subscribers, sends each one the
    welcome email, then drops the welcome part of their filter so they only receive alerts from then on."""
    topic = os.environ.get("TOPIC_ARN")
    if not topic:
        return {"status": "skipped", "reason": "TOPIC_ARN is not set"}
    sns = _aws("sns", topic.split(":")[3])
    subs = []
    for page in sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=topic):
        subs += [s for s in page["Subscriptions"] if s["Protocol"] == "email" and s["SubscriptionArn"].startswith("arn:")]

    def policy_of(arn):
        raw = sns.get_subscription_attributes(SubscriptionArn=arn)["Attributes"].get("FilterPolicy")
        return json.loads(raw) if raw else None

    migrated, welcomed, facts = 0, 0, None
    pending = []
    for s in subs:                                   # first: older subscriptions without a filter get the alert filter
        pol = policy_of(s["SubscriptionArn"])
        if pol is None:
            sns.set_subscription_attributes(SubscriptionArn=s["SubscriptionArn"], AttributeName="FilterPolicyScope", AttributeValue="MessageAttributes")
            sns.set_subscription_attributes(SubscriptionArn=s["SubscriptionArn"], AttributeName="FilterPolicy", AttributeValue=json.dumps(ALERT_POLICY))
            migrated += 1
        elif "welcome_for" in json.dumps(pol):
            pending.append(s)
    for s in pending:
        facts = facts or gather_facts()
        subject, body = build_welcome(facts)
        sns.publish(TopicArn=topic, Subject=subject, Message=body,
                    MessageAttributes={"welcome_for": {"DataType": "String", "StringValue": s["Endpoint"]}})
        sns.set_subscription_attributes(SubscriptionArn=s["SubscriptionArn"], AttributeName="FilterPolicy", AttributeValue=json.dumps(ALERT_POLICY))
        welcomed += 1
    return {"status": "ok", "confirmed_subscribers": len(subs), "welcomed": welcomed, "migrated": migrated}


# =====================================================================================
# 2. Daily briefing (Amazon Bedrock)
# =====================================================================================

BRIEFING_KEY = "results/briefing/latest.json"
BRIEFING_MAX_AGE_S = 24 * 3600
_FAIL_RETRY_S = 600
_mem = {"fp": None, "at": 0.0, "payload": None, "failed_at": 0.0}
WHEN = {1: "next week", 2: "in two weeks", 4: "in four weeks"}


def gather_facts() -> dict:
    """Only numbers the pipeline has already computed. The model is told to use nothing else."""
    regions = {}
    for rid, info in _deps["regions"].items():
        item = {"name": info["name"]}
        try:
            cur = _deps["artifact"]("heatwave", rid)["current"]
            item["now"] = {"date": cur.get("date"), "state": cur.get("status"),
                           "sst_c": None if cur.get("sst") is None else round(cur["sst"], 2),
                           "above_normal_c": None if cur.get("anom") is None else round(cur["anom"], 2),
                           "days_above_threshold": cur.get("days_above_threshold")}
        except Exception:  # noqa: BLE001
            item["now"] = None
        try:
            evs = _deps["artifact"]("heatwave", rid).get("events") or []
            ev = evs[-1] if evs and evs[-1].get("ongoing") else None
            item["event"] = None if not ev else {"start": ev["start"], "duration_days": ev["duration_days"],
                                                  "category_name": ev.get("category_name"), "peak_anom": ev.get("peak_anom")}
        except Exception:  # noqa: BLE001
            item["event"] = None
        try:
            fc = _deps["artifact"]("forecast", rid)
            item["forecast_generated_at"] = fc.get("generated_at")
            item["outlook"] = [{"when": WHEN.get(h["weeks_ahead"], f"{h['weeks_ahead']} weeks"),
                                "risk_score": round(h["probability"], 2),
                                "alert_level": round(h["cutoff"], 2),
                                "early_warning": bool(h.get("onset_alert")),
                                "already_in_heatwave": bool(h.get("heatwave_now"))}
                               for h in fc.get("horizons", [])]
        except Exception:  # noqa: BLE001
            item["outlook"] = None
        regions[rid] = item
    return {"regions": regions}


NUMBER_WORDS = {2: "two", 3: "three", 4: "four"}


def _fmt_date(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b')}"


def _join(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _when_list(whens: list) -> str:
    return _join(whens)


def _outlook(facts: dict) -> str:
    regions = list(facts["regions"].values())
    warned = []
    for r in regions:
        whens = [o["when"] for o in (r.get("outlook") or []) if o.get("early_warning")]
        if whens:
            warned.append(f"{r['name']} ({_when_list(whens)})")
    if warned:
        p2 = f"Early warning: a new heatwave is expected in {_join(warned)}."
    elif any(r.get("outlook") for r in regions):
        p2 = "No early warning is active for any region."
    else:
        p2 = "No forecast is available yet."
    if any((r.get("now") or {}).get("state") == "heatwave" for r in regions):
        p2 += " New-heatwave warnings are only raised for regions that are not already in one."
    return p2


def template_briefing(facts: dict, today: dt.date | None = None) -> str:
    """The same facts as plain sentences, with no AI model. Used when Bedrock is off or fails.
    Regions in the same state are grouped, the most severe state comes first, and the newest date is stated."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    regions = list(facts["regions"].values())
    have = [r for r in regions if r.get("now")]
    missing = [r["name"] for r in regions if not r.get("now")]

    # ---- paragraph 1: where the sea is now
    phrase = {"heatwave": ("is in a marine heatwave", "are in a marine heatwave"),
              "building": ("is warmer than usual but not yet in a heatwave", "are warmer than usual but not yet in a heatwave"),
              "usual": ("is at normal temperatures", "are at normal temperatures")}
    groups: dict = {}
    for r in have:
        st = r["now"]["state"] if r["now"]["state"] in phrase else "usual"
        groups.setdefault(st, []).append(r)
    now_parts = []
    for st in ("heatwave", "building", "usual"):
        rs = sorted(groups.get(st, []), key=lambda r: -(r["now"]["above_normal_c"] or 0))
        if not rs:
            continue
        labels = [f"{r['name']} ({r['now']['above_normal_c']:+.1f} °C)" if r["now"]["above_normal_c"] is not None else r["name"]
                  for r in rs]
        one, many = phrase[st]
        if len(rs) == len(regions) and len(rs) > 1:
            now_parts.append(f"All {NUMBER_WORDS.get(len(rs), len(rs))} regions {many}: {_join(labels)}.")
        else:
            now_parts.append(f"{_join(labels)} {one if len(rs) == 1 else many}.")
    p1 = " ".join(now_parts)
    if missing:
        p1 += f" There is no current data for {_join(missing)}."
    dates = [r["now"]["date"] for r in have if r["now"].get("date")]
    if dates:
        try:
            first, last = min(dates), max(dates)
            year = dt.date.fromisoformat(last).year
            span = f"for {_fmt_date(last)} {year}" if first == last else f"dated between {_fmt_date(first)} and {_fmt_date(last)} {year}"
            p1 += f" Temperatures are {span}, shown against each region's usual for that date."
            if (today - dt.date.fromisoformat(last)).days > 4:
                p1 += " NOAA has not published newer data yet."
        except ValueError:
            pass

    p2 = _outlook(facts)

    p3 = "A risk score ranks how likely a new heatwave is compared with other weeks. It is not a percentage."
    return "\n\n".join(p for p in (p1, p2, p3) if p)


PROMPT = (
    "You write the short daily briefing on Ushma, a marine heatwave watch for the Arabian Sea, "
    "the Bay of Bengal and the Indian coast. Use ONLY the facts in the JSON below. Do not add numbers, "
    "causes, places or advice that are not in it. Write about 90 words of plain English for a general reader, "
    "one short paragraph per region that matters, with the most important region first. "
    "State early warnings clearly, say when no warning is active, and say a risk score ranks risk and is not a "
    "percentage. Do not give safety or fishing advice. No headings, no bullet points.\n\nFACTS:\n"
)


def _bedrock_text(facts: dict) -> tuple[str, str]:
    model = os.environ.get("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")
    client = _aws("bedrock-runtime", os.environ.get("BEDROCK_REGION"))
    resp = client.converse(modelId=model,
                           messages=[{"role": "user", "content": [{"text": PROMPT + json.dumps(facts)}]}],
                           inferenceConfig={"maxTokens": 400, "temperature": 0.2})
    text = "".join(b.get("text", "") for b in resp["output"]["message"]["content"]).strip()
    if not text:
        raise RuntimeError("the model returned no text")
    return text, model


def build_briefing(facts: dict) -> dict:
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    try:
        text, model = _bedrock_text(facts)
        return {"text": text, "source": "bedrock", "model": model, "generated_at": now, "facts": facts}
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__
        return {"text": template_briefing(facts), "source": "template", "model": None, "generated_at": now,
                "facts": facts, "note": f"Bedrock was not available ({code}), so this is a plain summary."}


@router.get("/briefing")
def briefing():
    facts = gather_facts()
    fp = hashlib.sha1(json.dumps(facts, sort_keys=True).encode()).hexdigest()
    now = time.time()

    if _mem["fp"] == fp and _mem["payload"] and now - _mem["at"] < BRIEFING_MAX_AGE_S:
        return _mem["payload"]
    if _mem["fp"] == fp and _mem["payload"] and _mem["payload"]["source"] == "template" \
            and now - _mem["failed_at"] < _FAIL_RETRY_S:
        return _mem["payload"]

    st = _deps["storage"]()
    try:                                                  # another pod may have written it already
        saved = json.loads(st.read_text(BRIEFING_KEY))
        age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(saved["generated_at"])).total_seconds()
        if saved.get("fingerprint") == fp and age < BRIEFING_MAX_AGE_S and saved.get("source") == "bedrock":
            _mem.update(fp=fp, at=now, payload=saved)
            return saved
    except (NotFound, KeyError, ValueError):
        pass
    except Exception:  # noqa: BLE001  (unreadable cache is not fatal)
        pass

    payload = build_briefing(facts)
    payload["fingerprint"] = fp
    _mem.update(fp=fp, at=now, payload=payload, failed_at=now if payload["source"] == "template" else 0.0)
    if payload["source"] == "bedrock":
        try:
            st.write_text(BRIEFING_KEY, json.dumps(payload))
        except Exception:  # noqa: BLE001  (no write permission: still serve it)
            pass
    return payload


# =====================================================================================
# 3. SQL explorer (AWS Glue Data Catalog + Amazon Athena)
# =====================================================================================

PRESETS = {
    "strongest": {
        "title": "The ten strongest heatwaves",
        "about": "Every heatwave found in the data, ranked by how far its peak was above normal.",
        "sql": "SELECT region, start_date, end_date, days, round(peak_anomaly, 2) AS peak_above_normal_c\n"
               "FROM events\nORDER BY peak_anomaly DESC\nLIMIT 10"},
    "per_year": {
        "title": "Heatwave days per year",
        "about": "How many days each region spent in a heatwave, year by year.",
        "sql": "SELECT year(day) AS year, region, sum(in_event) AS heatwave_days\n"
               "FROM daily\nGROUP BY year(day), region\nORDER BY year DESC, region"},
    "length": {
        "title": "How long heatwaves last",
        "about": "Number of heatwaves, average length and longest one, for each region.",
        "sql": "SELECT region, count(*) AS heatwaves, round(avg(days), 1) AS average_days, max(days) AS longest_days\n"
               "FROM events\nGROUP BY region\nORDER BY region"},
    "hottest": {
        "title": "The ten hottest days",
        "about": "The highest sea-surface temperatures on record in the data.",
        "sql": "SELECT region, day, round(sst, 2) AS sea_temp_c\nFROM daily\nORDER BY sst DESC\nLIMIT 10"},
    "latest": {
        "title": "The last two weeks",
        "about": "Daily temperature and how far above normal it is, for the newest 14 days.",
        "sql": "SELECT region, day, round(sst, 2) AS sea_temp_c, round(anom_clim, 2) AS above_normal_c, in_event\n"
               "FROM daily\nWHERE day > date_add('day', -14, (SELECT max(day) FROM daily))\nORDER BY region, day"},
}

MAX_ROWS = 200
MAX_SQL_CHARS = 2000
_FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|create|alter|truncate|merge|unload|grant|revoke|msck|call|"
                        r"set|use|prepare|execute|describe|show)\b", re.I)


class SqlIn(BaseModel):
    preset: str | None = None
    sql: str | None = None


def check_sql(sql: str) -> str:
    """Only one read-only SELECT. The database permissions enforce this too; this gives a clear message."""
    s = sql.strip().rstrip(";").strip()
    if not s:
        raise HTTPException(status_code=422, detail="Type a query first.")
    if len(s) > MAX_SQL_CHARS:
        raise HTTPException(status_code=422, detail=f"Keep the query under {MAX_SQL_CHARS} characters.")
    if ";" in s or "--" in s or "/*" in s:
        raise HTTPException(status_code=422, detail="Use a single statement without comments.")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise HTTPException(status_code=422, detail="Only SELECT queries are allowed.")
    bad = _FORBIDDEN.search(s)
    if bad:
        raise HTTPException(status_code=422, detail=f"'{bad.group(1)}' is not allowed. This explorer is read-only.")
    return s


@router.get("/sql/presets")
def sql_presets():
    return {"presets": [{"id": k, **v} for k, v in PRESETS.items()],
            "tables": {
                "daily": "One row per region per day: region, day, sst, anom, provisional, clim, thresh, anom_clim, above, in_event, event_id",
                "events": "One row per heatwave: region, event_id, start_date, end_date, days, peak_anomaly, mean_anomaly"},
            "limits": f"Read-only. Up to {MAX_ROWS} rows. Each query may scan at most 100 MB."}


@router.post("/sql")
def run_sql(body: SqlIn, request: Request):
    if body.preset:
        if body.preset not in PRESETS:
            raise HTTPException(status_code=404, detail="Unknown example query.")
        sql = PRESETS[body.preset]["sql"]
    else:
        sql = check_sql(body.sql or "")
    _rate_limit(request, "sql", 20, 600)

    wg, db = os.environ.get("ATHENA_WORKGROUP", "ushma"), os.environ.get("ATHENA_DATABASE", "mhw")
    athena = _aws("athena")
    try:
        qid = athena.start_query_execution(QueryString=sql, WorkGroup=wg,
                                           QueryExecutionContext={"Database": db})["QueryExecutionId"]
        deadline, state, info = time.time() + 25, "RUNNING", None
        while time.time() < deadline:
            info = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
            state = info["Status"]["State"]
            if state in ("SUCCEEDED", "FAILED", "CANCELLED"):
                break
            time.sleep(0.4)
        if state in ("QUEUED", "RUNNING"):
            athena.stop_query_execution(QueryExecutionId=qid)
            raise HTTPException(status_code=504, detail="The query took too long and was stopped. Try a smaller one.")
        if state != "SUCCEEDED":
            reason = (info["Status"].get("StateChangeReason") or "The query failed.")[:300]
            raise HTTPException(status_code=400, detail=reason)
        res = athena.get_query_results(QueryExecutionId=qid, MaxResults=MAX_ROWS + 1)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise _problem("The SQL explorer", e)

    cols = [c["Label"] for c in res["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]]
    rows = [[f.get("VarCharValue") for f in r["Data"]] for r in res["ResultSet"]["Rows"][1:]]
    stats = info.get("Statistics", {})
    return {"columns": cols, "rows": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS, "sql": sql,
            "scanned_bytes": stats.get("DataScannedInBytes"), "engine_ms": stats.get("EngineExecutionTimeInMillis")}
