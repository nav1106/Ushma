"""
make_demo_data.py
-----------------
Writes INVENTED data, in exactly the shapes the real API returns, so the dashboard can be
built and screenshotted on a laptop without AWS. Never upload the output to S3.

    python tools/make_demo_data.py --out demo_data
Then run the real API against it (from the api/src folder):
    DATA_BACKEND=local LOCAL_DATA_DIR=<path to demo_data> uvicorn app:app --port 8000
"""
import argparse, csv, datetime as dt, json, math, os, random

REGIONS = {"arabian_sea": (28.0, 2.0, 0.9), "bay_of_bengal": (28.6, 1.6, 0.8), "indian_coast": (28.9, 1.4, 0.7)}
CATS = ["Moderate", "Strong", "Severe", "Extreme"]
THRESH = {"arabian_sea": 0.82, "bay_of_bengal": 0.71, "indian_coast": 0.66}
END = dt.date(2026, 11, 18)
START = dt.date(2024, 11, 1)


def series(region, seed):
    rnd = random.Random(seed)
    mean, amp, _ = REGIONS[region]
    days, x, rows = (END - START).days + 1, 0.0, []
    for i in range(days):
        d = START + dt.timedelta(days=i)
        x = 0.97 * x + rnd.gauss(0, 0.11)
        slow = 0.55 * math.sin(i / 58.0 + seed) + 0.25 * math.sin(i / 17.0)
        anom = x + slow + (0.35 if i > days - 80 else 0)
        if region == 'bay_of_bengal' and i > days - 13:
            anom += 1.3
        clim = mean + amp * math.sin(2 * math.pi * (d.timetuple().tm_yday - 100) / 365.25)
        rows.append((d, round(clim + anom, 2), round(anom, 2)))
    return rows


def events(rows, thr):
    out, run = [], []
    for d, sst, a in rows + [(END + dt.timedelta(days=1), 0, -9)]:
        if a >= thr:
            run.append((d, a))
        else:
            if len(run) >= 5:
                peak = max(run, key=lambda r: r[1])
                ratio = (peak[1]) / thr
                cat = 0 if ratio < 2 else 1 if ratio < 3 else 2 if ratio < 4 else 3
                out.append({"id": f"e{len(out)+1}", "start": run[0][0].isoformat(), "end": run[-1][0].isoformat(),
                            "duration_days": len(run), "peak_date": peak[0].isoformat(), "peak_anom": round(peak[1], 2),
                            "mean_anom": round(sum(a for _, a in run) / len(run), 2), "category": cat + 1,
                            "category_name": CATS[cat], "ongoing": run[-1][0] == END,
                            "includes_provisional_days": run[-1][0] > END - dt.timedelta(days=3)})
            run = []
    return out


def score(region, h, p, cutoff, onsets, caught, fa, auc, now):
    base = END - dt.timedelta(days=END.weekday() + 1) if False else dt.date(2026, 11, 15)
    def win(w):
        k = 1 if w <= 52 else 3
        o, c, f = onsets * k, caught * k, fa * k
        return {"weeks": w, "onset_weeks": o + f + 22 * k, "onsets": o, "onsets_caught": c, "onset_false_alarms": f,
                "always_alarm_false_alarms": f + 22 * k, "roc_auc": min(0.99, auc + 0.05), "onset_roc_auc": auc, "brier": 0.11, "cutoff": cutoff}
    return {"pk": f"{region}#h{h}", "sk": "2026-11-19T14:00:03Z", "region": region, "horizon_weeks": h, "model": "random_forest",
            "generated_at": "2026-11-19T14:00:03Z", "based_on_week_ending": base.isoformat(),
            "target_week_ending": (base + dt.timedelta(weeks=h)).isoformat(), "probability": p, "cutoff": cutoff,
            "cutoff_calibrated": True, "onset_alert": (p >= cutoff) and not now, "heatwave_now": now,
            "n_train_weeks": 1880, "train_start": "1991-01-01", "all_window": win(208),
            "hold_out": {**win(52), "cutoff_calibrated": True, "start": "2025-11-16", "end": "2026-11-15"}}


def main(out):
    chunks, res = {}, os.path.join(out, "results")
    os.makedirs(os.path.join(res, "heatwave"), exist_ok=True)
    os.makedirs(os.path.join(out, "scores"), exist_ok=True)
    demo = {"arabian_sea": [(0.52, .30, 4, 3, 5, .86), (0.41, .30, 4, 3, 6, .78), (0.35, .30, 4, 2, 8, .71)],
            "bay_of_bengal": [(0.12, .20, 7, 4, 6, .76), (0.14, .20, 7, 4, 8, .70), (0.22, .20, 7, 3, 9, .55)],
            "indian_coast": [(0.09, .25, 3, 1, 4, .77), (0.15, .25, 3, 1, 6, .70), (0.31, .25, 3, 1, 7, .66)]}
    for n, region in enumerate(REGIONS):
        rows = series(region, n + 2)
        for d, sst, a in rows:
            chunks.setdefault(d.strftime("%Y-%m"), []).append([d.isoformat(), region, sst, a, 1 if d > END - dt.timedelta(days=3) else 0])
        ev = events(rows, THRESH[region])
        rnd = random.Random(100 + n)          # older, INVENTED events so the timeline has history
        old = []
        for yr in range(1991, 2024):
            for _ in range(1 + int((yr - 1991) / 7) + rnd.choice([0, 0, 1])):
                st = dt.date(yr, 1, 1) + dt.timedelta(days=rnd.randint(0, 340))
                dur = rnd.choice([5, 6, 8, 9, 12, 15, 21, 30, 44])
                pk = round(THRESH[region] * rnd.uniform(1.05, 3.8), 2)
                c = 0 if pk / THRESH[region] < 2 else 1 if pk / THRESH[region] < 3 else 2 if pk / THRESH[region] < 4 else 3
                old.append({"start": st.isoformat(), "end": (st + dt.timedelta(days=dur - 1)).isoformat(), "duration_days": dur,
                            "peak_date": (st + dt.timedelta(days=dur // 2)).isoformat(), "peak_anom": pk,
                            "mean_anom": round(pk * 0.7, 2), "category": c + 1, "category_name": CATS[c], "ongoing": False,
                            "includes_provisional_days": False})
        ev = sorted(old, key=lambda e: e["start"]) + ev
        for i, e in enumerate(ev): e["id"] = f"e{i+1}"
        last = rows[-1]
        run = 0
        for _, _, a in reversed(rows):
            if a >= THRESH[region]: run += 1
            else: break
        now = run >= 5
        hw = {"region": region, "as_of": END.isoformat(), "generated_at": "2026-11-19T06:30:11Z",
              "definition": "SST anomaly above the 90th percentile of the 1991-2020 baseline for at least 5 consecutive days (demo data)",
              "baseline": {"start": 1991, "end": 2020}, "data_quality": {"missing_days": 0},
              "current": {"status": "heatwave" if now else "normal", "in_heatwave": now, "date": END.isoformat(), "sst": last[1],
                          "anom": last[2], "threshold": THRESH[region], "threshold_sst": round(last[1] - last[2] + THRESH[region], 2),
                          "days_above_threshold": run, "provisional": True, "provisional_days_in_run": min(run, 3)},
              "events": ev, "events_per_year": {str(y): sum(1 for e in ev if e["start"].startswith(str(y))) for y in range(1991, 2027)}}
        json.dump(hw, open(os.path.join(res, "heatwave", f"{region}.json"), "w"), indent=1)
        for h, args in zip((1, 2, 4), demo[region]):
            json.dump(score(region, h, *args[:1], args[1], args[2], args[3], args[4], args[5], now),
                      open(os.path.join(out, "scores", f"{region}_h{h}.json"), "w"), indent=1)
    # an invented alert log: weekly runs, test ("log") mode, one run that would have alerted
    alog, runs = [], ["2026-10-01", "2026-10-08", "2026-10-15", "2026-10-22", "2026-10-29", "2026-11-05", "2026-11-12", "2026-11-19"]
    for i, day in enumerate(runs):
        for r in REGIONS:
            hot = (r == "arabian_sea" and i >= 6) or (r == "indian_coast" and i == 4)
            alog.append({"at": day + "T14:00:09Z", "region": r, "mode": "log", "outcome": "alert" if hot else "no_alert",
                         "alerting_horizons": [1, 2] if (hot and r == "arabian_sea") else [4] if hot else [], "sent": False,
                         "forecast_generated_at": day + "T14:00:03Z", "based_on_week_ending": day,
                         "heatwave_now": r == "bay_of_bengal" and i == 7})
    os.makedirs(os.path.join(res, "alerts"), exist_ok=True)
    json.dump({"entries": alog}, open(os.path.join(res, "alerts", "log.json"), "w"), indent=1)
    d = os.path.join(out, "processed", "daily_chunks"); os.makedirs(d, exist_ok=True)
    for m, rows in chunks.items():
        with open(os.path.join(d, f"{m}.csv"), "w", newline="") as f:
            w = csv.writer(f); w.writerow(["date", "region", "sst", "anom", "was_preliminary"]); w.writerows(rows)
    for r in REGIONS:
        json.dump({"DEMO": "invented values"}, open(os.path.join(res, "heatwave", "_README_demo.json"), "w"))
    print("wrote demo data to", out)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default="demo_data"); main(ap.parse_args().out)
