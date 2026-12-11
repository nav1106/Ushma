"""
alert_rules.py
--------------
WHEN to send an alert. Pure logic, no AWS: the Lambda and the offline replay tool both use this
same file, so what is replayed on history is exactly what runs in the cloud.

Input per region per weekly run: the forecast file (results/forecast/{region}.json) and the
region's saved state. Output: send or not, which horizons, and the new state.

ONE ALERT PER EPISODE
  * A horizon is "alerting" when the forecast says onset_alert (probability at or above the cut-off
    AND no heatwave happening now).
  * An alert is sent only when the region is ARMED. Sending disarms it, so the following weeks, when
    the same coming heatwave is still being forecast, stay quiet.
  * It re-arms when
      - a heatwave is happening (the warned-about event has begun), or
      - CLEAR_RUNS_TO_REARM weekly runs in a row had no alerting horizon (the signal has gone away;
        one quiet week alone does not count, so a probability flickering around the cut-off does
        not produce a second email for the same event).
  * A forecast file that was already processed (same generated_at) is skipped, so a retried
    workflow cannot send twice.
"""

CLEAR_RUNS_TO_REARM = 2

NAMES = {"arabian_sea": "Arabian Sea", "bay_of_bengal": "Bay of Bengal", "indian_coast": "Indian Coast"}


def new_state() -> dict:
    return {"armed": True, "clear_runs": 0, "last_generated_at": None,
            "last_alert_at": None, "last_alert_target": None}


def alerting_horizons(forecast: dict) -> list:
    return [h for h in forecast["horizons"] if h.get("onset_alert")]


def decide(forecast: dict, state: dict | None):
    """Returns (send, horizons, new_state, reason)."""
    state = {**new_state(), **(state or {})}
    generated = forecast["generated_at"]
    if state["last_generated_at"] == generated:
        return False, [], state, "already_processed"

    new = dict(state)
    new["last_generated_at"] = generated
    horizons = alerting_horizons(forecast)
    heatwave_now = any(h.get("heatwave_now") for h in forecast["horizons"])

    if horizons:
        new["clear_runs"] = 0
        if state["armed"]:
            new["armed"] = False
            new["last_alert_at"] = generated
            new["last_alert_target"] = min(h["target_week_ending"] for h in horizons)
            return True, horizons, new, "alert"
        return False, horizons, new, "suppressed_same_episode"

    new["clear_runs"] = state["clear_runs"] + 1
    if heatwave_now or new["clear_runs"] >= CLEAR_RUNS_TO_REARM:
        new["armed"] = True
    return False, [], new, "no_alert"


def format_message(forecast: dict, horizons: list):
    """(subject, body) of the email. Plain, and honest about how good the warning is."""
    region = forecast["region"]
    name = NAMES.get(region, region)
    subject = f"Marine heatwave watch: {name}"
    lines = [f"A marine heatwave may start in the {name} in the coming weeks.", ""]
    for h in sorted(horizons, key=lambda x: x["weeks_ahead"]):
        w = h["all_window"]
        lines.append(
            f"  {h['weeks_ahead']} week(s) ahead (week ending {h['target_week_ending']}): "
            f"model score {h['probability']:.2f}, alert level {h['cutoff']:.2f}")
        lines.append(
            f"      In past testing at this level, such alerts caught {w['onsets_caught']} of "
            f"{w['onsets']} heatwave starts and gave {w['onset_false_alarms']} false alarms.")
    lines += [
        "",
        f"Based on data to the week ending {forecast['based_on_week_ending']}.",
        "The score ranks how likely a heatwave is; it is not a percentage chance. This is an "
        "early-warning model with modest skill, not a certainty. It is sent once per expected "
        "heatwave, not every week.",
        "",
        f"Model: {forecast['model']}  |  generated {forecast['generated_at']}",
    ]
    return subject, "\n".join(lines)
