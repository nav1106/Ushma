# Which model, and why a random forest

All numbers come from `train/results_wf/` (made by `src/hw_experiment.py`, `hw_plots.py` and `hw_ensemble.py`). Nothing here is hand-picked.

## The question
Will a marine heatwave be happening **1, 2 or 4 weeks from now**, in each of the 3 regions? That gives 9 cases (3 regions x 3 horizons).

## How the models were compared
- **Six learned models:** random forest, XGBoost, LightGBM, SVM, LSTM, GRU. Same features, same data, no hyperparameter tuning for any of them.
- **Three baselines that learn nothing:** *persistence* (next week = this week), *seasonal* (how often a heatwave happens at that time of year) and *always alarm*.
- **Walk-forward test:** test weeks from 2021 on, in 12-month folds. Each fold is predicted by a model trained only on earlier weeks, so no model sees the future. Tests in `train/tests` check this, including deliberately broken variants.
- **Alert cut-off** (how sure the model must be before raising an alert) is chosen on earlier weeks, then judged on later weeks it never saw.

## What the scores mean
- **ROC-AUC:** how well the model ranks weeks that will have a heatwave above weeks that will not. 0.5 is a coin flip, 1.0 is perfect.
- **Onset ROC-AUC:** the same, but only for weeks that are heatwave-free *now*. This is the real early-warning question: can it see a heatwave coming before it starts?
- **Brier score:** how close the predicted probabilities are to what happened. Lower is better.

## Results (mean over all 9 cases)
| Model | Overall ROC-AUC | Early-warning (onset) ROC-AUC | Brier score |
|---|---|---|---|
| Random forest | 0.831 | 0.689 | 0.160 |
| XGBoost | 0.818 | 0.687 | 0.177 |
| LightGBM | 0.812 | 0.675 | 0.181 |
| LSTM | 0.793 | 0.672 | 0.203 |
| GRU | 0.798 | 0.669 | 0.201 |
| SVM | 0.764 | 0.660 | 0.212 |
| Persistence (baseline) | 0.789 | 0.500 | 0.210 |
| Seasonal (baseline) | 0.567 | 0.590 | 0.408 |
| Always alarm (baseline) | 0.500 | 0.500 | 0.462 |

![Model comparison](model_comparison.png)

Overall ROC-AUC by horizon:

| Model | 1 week | 2 weeks | 4 weeks |
|---|---|---|---|
| Random forest | 0.929 | 0.822 | 0.741 |
| XGBoost | 0.924 | 0.810 | 0.720 |
| LightGBM | 0.920 | 0.800 | 0.717 |
| LSTM | 0.908 | 0.796 | 0.674 |
| GRU | 0.917 | 0.802 | 0.677 |
| SVM | 0.853 | 0.747 | 0.693 |
| Persistence (baseline) | 0.871 | 0.785 | 0.710 |
| Seasonal (baseline) | 0.567 | 0.567 | 0.566 |
| Always alarm (baseline) | 0.500 | 0.500 | 0.500 |

Early-warning (onset) ROC-AUC by horizon:

| Model | 1 week | 2 weeks | 4 weeks |
|---|---|---|---|
| Random forest | 0.710 | 0.709 | 0.648 |
| XGBoost | 0.721 | 0.705 | 0.634 |
| LightGBM | 0.706 | 0.699 | 0.620 |
| LSTM | 0.676 | 0.695 | 0.643 |
| GRU | 0.676 | 0.702 | 0.628 |
| SVM | 0.660 | 0.682 | 0.638 |
| Persistence (baseline) | 0.500 | 0.500 | 0.500 |
| Seasonal (baseline) | 0.602 | 0.601 | 0.566 |
| Always alarm (baseline) | 0.500 | 0.500 | 0.500 |

## Alerts on weeks the cut-off never saw (all 9 cases added together)
| Model | Heatwave onsets caught | False alarms |
|---|---|---|
| Random forest | 93 of 123 | 115 |
| XGBoost | 98 of 123 | 116 |
| LightGBM | 101 of 123 | 139 |
| LSTM | 99 of 123 | 98 |
| GRU | 77 of 123 | 79 |
| SVM | 94 of 123 | 114 |
| Persistence (baseline) | 0 of 123 | 0 |
| Seasonal (baseline) | 121 of 123 | 285 |
| Always alarm (baseline) | 123 of 123 | 315 |

Reading this: always-alarm catches everything but raises 315 false alarms. Persistence catches none, because a model that only repeats "this week" cannot see a heatwave that has not started. The learned models sit in between, and all of them beat always-alarm by a wide margin on false alarms.

## Why a random forest
1. **Best overall.** Highest overall ROC-AUC (0.831) and lowest Brier score (0.160) of all six models. It is the best model on both measures in 8 of the 9 cases.
2. **As good as any at early warning.** Its onset ROC-AUC (0.689) is the highest, but XGBoost (0.687), LightGBM and the two neural networks are close. We do not claim it is clearly better here, because there are only 123 onsets in the held-out weeks, so small gaps are within noise.
3. **Better calibrated.** Its probabilities are closest to reality (lowest Brier), which matters because the alert cut-off is a probability.
4. **Combining models did not help.** We tested averaging random forest and XGBoost against a rule fixed *before* looking at the results: only deploy the average if it is better in more than half of the cases and worse in none. It was no different from random forest alone in 8 of 9 cases and worse in 1 (Indian Coast, 4 weeks). The rule was not met, so we kept the simpler single model.
5. **Practical.** It trains in about 12 seconds for all regions and horizons on 2 CPUs, needs no GPU, and runs fine in a small Lambda or Kubernetes pod. The LSTM and GRU are heavier, and their results vary from run to run (single seed).

## Honest limits (say these in the viva)
- Persistence scores high on plain accuracy, because heatwaves last for weeks. That is exactly why we also judge onsets, where it scores zero.
- Differences between the top four models on early warning are small. Random forest won on overall ranking and calibration, not by a large margin on onsets.
- On the held-out alert test, XGBoost and LSTM have a slightly higher F1 than random forest. With so few onsets this is not a reliable difference.
- No hyperparameter tuning was done for any model. Results come from one test period (2021 on).

## Files
- `results_wf/metrics.csv`: every score for every model, region and horizon
- `results_wf/operating_points.csv`: chosen cut-off and held-out alert results
- `results_wf/threshold_sweep.csv`: catch-versus-false-alarm trade-off at every cut-off
- `results_wf/plots/`: ROC curves and `roc_summary.csv`
- `results_wf/ensemble_cases.csv`, `ensemble_alerts.csv`: the random forest + XGBoost test
- `results_wf/predictions/`: each model's weekly predictions
