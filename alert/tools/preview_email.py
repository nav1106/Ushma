"""Prints what an alert email looks like. The scenario is INVENTED (clearly an example), so you can
see the wording before any real alert exists."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import alert_rules as ar

example = {
    "region": "bay_of_bengal", "model": "random_forest", "generated_at": "EXAMPLE-2027-03-04T13:30:00Z",
    "based_on_week_ending": "2027-03-01",
    "horizons": [
        {"weeks_ahead": 1, "target_week_ending": "2027-03-08", "probability": 0.52, "cutoff": 0.20,
         "all_window": {"onsets": 14, "onsets_caught": 11, "onset_false_alarms": 35}},
        {"weeks_ahead": 2, "target_week_ending": "2027-03-15", "probability": 0.61, "cutoff": 0.20,
         "all_window": {"onsets": 22, "onsets_caught": 22, "onset_false_alarms": 44}},
    ],
}
subject, body = ar.format_message(example, example["horizons"])
print("EXAMPLE ONLY (invented numbers)\nSubject:", subject, "\n\n" + body)
