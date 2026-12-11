# Merge and heatwave detection service

Reads the monthly files in `processed/daily_chunks/`, and for each region writes:

| File | Contents |
|---|---|
| `processed/daily/{region}.csv` | every day: sst, NOAA anom, climatology, threshold, above, in_event, event_id |
| `processed/{region}_weekly.csv` | weekly table. `date, anomaly` come first (what training reads), then sst, heatwave_days, above_days, n_days, provisional_days |
| `processed/thresholds/{region}.csv` | climatology and threshold for each of the 366 calendar days |
| `results/heatwave/{region}.json` | current status, all events (newest first), events per year, data quality. Served by the API |

## Definition (Hobday et al. 2016)
SST above the 90th percentile of its calendar day for at least 5 consecutive days.
Percentile and climatology come from 1991-2020 (11-day window, 31-day smoothing).
Events separated by 2 days or less are joined. Categories 1-4 follow Hobday et al. 2018.
Detection uses SST against our own 1991-2020 climatology, so NOAA's own anomaly baseline does not matter.
Note: `current.anom` and event intensities are relative to OUR climatology, while the
`anom` column and the API's history endpoint carry NOAA's anomaly. They differ by a constant seasonal offset.

## Status values
`heatwave` an event is ongoing (>= 5 days, or joined) | `building` 1-4 days above the threshold so far | `normal`
Values from the last ~2 weeks may be preliminary and can change when NOAA publishes final data.

## Validation
- `python -m pytest tests -q` (known injected events, joins, gaps, status, Lambda with a fake S3)
- `python tools/crosscheck_reference.py` compares with the reference implementation (needs internet)
