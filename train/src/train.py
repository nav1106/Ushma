"""
train.py
--------
Entry point for the training container.

Usage:
    python train.py --model xgboost --region bay_of_bengal \
        --input-csv /data/bay_of_bengal.csv \
        --output-dir /data/out

This same script, inside the same Docker image, is what gets launched 18
times (6 models x 3 regions) by the orchestration layer (Step Functions /
AWS Batch) -- each run just gets different --model/--region arguments and
a different input file. Nothing about the code changes between runs.

What it does, in order:
  1. Load that region's weekly anomaly series
  2. Build features (tabular or sequence, depending on the model family)
  3. Time-based train/test split (last N weeks held out)
  4. Train the requested model
  5. Predict on the held-out weeks
  6. Compute error metrics (MAE, MSE, RMSE, R2)
  7. Save: the trained model, the forecast (predicted vs actual), the metrics
"""

import argparse
import json
import os
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

sys.path.insert(0, os.path.dirname(__file__))
from features import (
    load_series, build_tabular_features, build_sequences,
    tabular_train_test_split, sequence_train_test_split,
)
from models import TABULAR_MODELS, SEQUENCE_MODELS, predict_tabular, predict_sequence


def compute_metrics(y_true, y_pred) -> dict:
    mae = mean_absolute_error(y_true, y_pred)
    mse = mean_squared_error(y_true, y_pred)
    rmse = np.sqrt(mse)
    r2 = r2_score(y_true, y_pred)
    return {"mae": float(mae), "mse": float(mse), "rmse": float(rmse), "r2": float(r2)}


def run(model_name: str, region: str, input_csv: str, output_dir: str,
        test_weeks: int = 26, seq_len: int = 12):

    os.makedirs(output_dir, exist_ok=True)
    df = load_series(input_csv)

    if model_name in TABULAR_MODELS:
        feat = build_tabular_features(df)
        Xtr, ytr, Xte, yte, test_dates = tabular_train_test_split(feat, test_weeks)
        bundle = TABULAR_MODELS[model_name](Xtr, ytr)
        preds = predict_tabular(bundle, Xte)
        model_path = os.path.join(output_dir, f"{region}_{model_name}.joblib")
        joblib.dump(bundle, model_path)

    elif model_name in SEQUENCE_MODELS:
        X, y, dates, y_was_interp = build_sequences(df, seq_len)
        Xtr, ytr, Xte, yte, test_dates = sequence_train_test_split(
            X, y, dates, y_was_interp, test_weeks)
        bundle = SEQUENCE_MODELS[model_name](Xtr, ytr, seq_len=seq_len)
        preds = predict_sequence(bundle, Xte)
        model_path = os.path.join(output_dir, f"{region}_{model_name}.keras")
        bundle["model"].save(model_path)

    else:
        raise ValueError(f"Unknown model '{model_name}'. "
                          f"Valid options: {list(TABULAR_MODELS) + list(SEQUENCE_MODELS)}")

    metrics = compute_metrics(yte, preds)
    metrics.update({"model": model_name, "region": region, "test_weeks": test_weeks})

    forecast_df = pd.DataFrame({
        "date": pd.to_datetime(test_dates),
        "actual": np.asarray(yte),
        "predicted": np.asarray(preds),
    })

    forecast_path = os.path.join(output_dir, f"{region}_{model_name}_forecast.csv")
    metrics_path = os.path.join(output_dir, f"{region}_{model_name}_metrics.json")
    forecast_df.to_csv(forecast_path, index=False)
    with open(metrics_path, "w") as f:
        json.dump(metrics, f, indent=2)

    print(f"[{region}/{model_name}] MAE={metrics['mae']:.4f} "
          f"RMSE={metrics['rmse']:.4f} R2={metrics['r2']:.4f}")
    print(f"  model     -> {model_path}")
    print(f"  forecast  -> {forecast_path}")
    print(f"  metrics   -> {metrics_path}")
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True,
                         choices=list(TABULAR_MODELS) + list(SEQUENCE_MODELS))
    parser.add_argument("--region", required=True)
    parser.add_argument("--input-csv", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--test-weeks", type=int, default=26)
    parser.add_argument("--seq-len", type=int, default=12)
    args = parser.parse_args()

    run(
        model_name=args.model,
        region=args.region,
        input_csv=args.input_csv,
        output_dir=args.output_dir,
        test_weeks=args.test_weeks,
        seq_len=args.seq_len,
    )
