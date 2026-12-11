# Heatwave prediction experiment

Question: will a marine heatwave be happening h weeks from now? (A heatwave week = at least 1 day inside a detected event.)

## Run it (from this folder, with the virtual environment active)

    .venv\Scripts\activate.bat
    python src\hw_experiment.py --data-dir C:\Users\NavnitaK\sem5\ICC_project\mhw-cloud\weekly_data --out results_wf --horizons 1,2,4

First time only: `python -m venv .venv`, activate it, then `pip install -r requirements.txt`.

Options: `--retrain-months 0` trains once (the earlier single-split behaviour, for comparison),
`--models random_forest,lightgbm`, `--test-start 2021-01-01`, `--calibration-end 2023-12-31`.

## What it does
- WALK-FORWARD: from the test start, each 12-month fold is predicted by models retrained on every earlier week.
  No fold ever trains on its own period or on anything later (tested).
- ALERT CUT-OFF: chosen on weeks up to `--calibration-end`, judged on the weeks after (tested: the held-out weeks
  cannot change the chosen cut-off).
- BASELINES: `persistence` (next = now), `seasonal` (time-of-year frequency), `always_alarm` (alert every week).

## How to read the output
1. "scores over all test weeks": pooled out-of-sample results at cut-off 0.5. Persistence often scores well here
   because heatwaves last for weeks. Look at `onsets_caught` (caught/total) and `onset_false_alarms`.
2. "alert cut-off chosen on ... results on later weeks": the honest operating-point table.
   A model only counts as useful if, at a similar number of caught onsets, it raises FEWER false alarms than
   `always_alarm`. Matching always_alarm means the model has no skill at that cut-off.
3. `threshold_sweep.csv` has the full hit-versus-false-alarm trade-off at every cut-off for every model.

## ROC curves (no retraining)
    python src\hw_plots.py --results results_wf --data-dir C:\Users\NavnitaK\sem5\ICC_project\mhw-cloud\weekly_data
Writes `results_wf\plots\roc_overall_h<H>.png`, `roc_onset_h<H>.png` and `roc_summary.csv`.
The onset view uses only weeks that are heatwave-free now, which is the early-warning question.
Needs matplotlib (`python -m pip install matplotlib`).

## Limits
- "Onset" = heatwave-free now, heatwave h weeks later. For h > 1 the heatwave may have begun in between.
- Only a few dozen onsets per region in total, fewer in each of the calibration and held-out periods:
  the chosen cut-offs are noisy and small differences between models are within noise.
- No hyperparameter tuning. Neural networks are single-seed runs and can vary from run to run.

## Files
- `src/hw_data.py` features and labels | `src/hw_models.py` six models + baselines | `src/hw_metrics.py` scores
- `src/hw_threshold.py` cut-off sweep and selection | `src/hw_experiment.py` the runner
- `src/features.py`, `models.py`, `train.py`  the earlier anomaly-regression code (kept, not used here)

## Tests
    python -m pytest tests -q
