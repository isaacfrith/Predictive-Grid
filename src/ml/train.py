"""Train the XGBoost survival model, compare it with a Cox baseline, and register it.

The backtest model sees labels censored at the split date and is scored on the year after it.
The full-history model is fitted on the whole history with the same settings and is the one
registered. Training uses quarterly snapshots of every Transformer plus every monthly snapshot of
Transformers that failed (Q18), weighted so each Transformer-quarter counts the same.
"""

import datetime as dt
import json

import mlflow
import numpy as np
import pandas as pd
import xgboost as xgb
from databricks.sdk import WorkspaceClient
from lifelines import CoxPHFitter
from mlflow.tracking import MlflowClient
from pyspark.sql import SparkSession
from sklearn.metrics import brier_score_loss, roc_auc_score

from ml_common import (
    BACKTEST_TAG,
    CHALLENGER,
    CHAMPION,
    booster_p_fail,
    design_matrix,
    failed_within,
    feature_names,
    p_fail,
    parse_args,
    risk_bands,
    survival_bounds,
)

PARAMS = {
    "objective": "survival:aft",
    "eval_metric": "aft-nloglik",
    # Weibull lives with a rising hazard, the usual shape for insulation wear-out (shape 1 / scale, about 3).
    "aft_loss_distribution": "extreme",
    "aft_loss_distribution_scale": 0.35,
    "learning_rate": 0.05,
    "max_depth": 4,
    "min_child_weight": 5,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
    "tree_method": "hist",
}
ROUNDS = 400
COX_SAMPLE = 20_000
COX_PENALTY = 0.1
TOP_SHARE = 0.10


def training_rows(features: pd.DataFrame, label_end: dt.date) -> pd.DataFrame:
    """Snapshots before label_end: quarter-ends for every Transformer, every month-end for those that failed."""
    rows = features[pd.to_datetime(features["snapshot_date"]) < pd.Timestamp(label_end)]
    failed = (rows["failure_date"].notna() & (pd.to_datetime(rows["failure_date"]) <= pd.Timestamp(label_end))).to_numpy()
    quarter_end = pd.to_datetime(rows["snapshot_date"]).dt.month.isin([3, 6, 9, 12]).to_numpy()
    keep = quarter_end | failed
    rows = rows[keep].copy()
    # Failed Transformers contribute three monthly rows per quarter, so each carries a third of the weight.
    rows["weight"] = np.where(failed[keep], 1 / 3, 1.0)
    rows["lower"], rows["upper"] = survival_bounds(
        rows["snapshot_date"], rows["failure_date"], rows["decommission_date"], label_end
    )
    return rows


def fit(rows: pd.DataFrame, seed: int) -> xgb.Booster:
    matrix = xgb.DMatrix(design_matrix(rows), weight=rows["weight"].to_numpy(), feature_names=feature_names())
    matrix.set_float_info("label_lower_bound", rows["lower"].to_numpy())
    matrix.set_float_info("label_upper_bound", rows["upper"].to_numpy())
    return xgb.train({**PARAMS, "seed": seed}, matrix, num_boost_round=ROUNDS)


def predict(booster: xgb.Booster, features: pd.DataFrame) -> np.ndarray:
    margin = booster.predict(xgb.DMatrix(design_matrix(features), feature_names=feature_names()), output_margin=True)
    return p_fail(margin, PARAMS["aft_loss_distribution"], PARAMS["aft_loss_distribution_scale"])


def fit_cox(rows: pd.DataFrame, seed: int):
    """A proportional hazards baseline on a sample, with simple imputation and scaling."""
    sample = rows.sample(min(COX_SAMPLE, len(rows)), random_state=seed)
    matrix = design_matrix(sample)
    keep = [name for name in matrix.columns if matrix[name].std() > 0]
    medians = matrix[keep].median()
    scale = matrix[keep].fillna(medians).std()

    def prepare(frame: pd.DataFrame) -> pd.DataFrame:
        return ((design_matrix(frame)[keep].fillna(medians) - medians) / scale).astype("float64")

    data = prepare(sample).assign(
        duration=sample["lower"].to_numpy(), event=np.isfinite(sample["upper"].to_numpy()).astype(int),
        weight=sample["weight"].to_numpy(),
    )
    model = CoxPHFitter(penalizer=COX_PENALTY).fit(
        data, duration_col="duration", event_col="event", weights_col="weight", robust=True
    )

    def predict_cox(frame: pd.DataFrame) -> np.ndarray:
        survival = model.predict_survival_function(prepare(frame), times=[1.0])
        return 1 - survival.to_numpy()[0]

    return predict_cox


def evaluate(p: np.ndarray, outcome: np.ndarray) -> dict[str, float]:
    top = risk_bands(p)[0] <= max(1, round(len(p) * TOP_SHARE))
    return {
        "auc": float(roc_auc_score(outcome, p)),
        "top_10pct_capture": float(outcome[top].sum() / max(outcome.sum(), 1)),
        "brier": float(brier_score_loss(outcome, p)),
        "expected_failures": float(p.sum()),
        "actual_failures": float(outcome.sum()),
    }


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    c = args.catalog
    mlflow.set_registry_uri("databricks-uc")
    user = spark.sql("SELECT current_user()").first()[0]
    # set_experiment doesn't create the parent folder.
    WorkspaceClient().workspace.mkdirs(f"/Users/{user}/predictive-grid")
    mlflow.set_experiment(f"/Users/{user}/predictive-grid/transformer_failure")

    features = spark.sql(
        f"""
        SELECT f.*, t.failure_date, t.decommission_date
        FROM {c}.ml.transformer_features_monthly f
        JOIN {c}.silver.transformer t USING (transformer_id)
        """
    ).toPandas()
    replayed = spark.sql(f"SELECT count(*) FROM {c}.silver.work_event WHERE source = 'replay'").first()[0]

    backtest_rows = training_rows(features, args.split_date)
    validation = features[pd.to_datetime(features["snapshot_date"]) == pd.Timestamp(args.split_date)]
    outcome = failed_within(validation["snapshot_date"], validation["failure_date"])
    backtest = fit(backtest_rows, args.seed)
    metrics = {f"val_{key}": value for key, value in evaluate(predict(backtest, validation), outcome).items()}
    cox = fit_cox(backtest_rows, args.seed)
    metrics |= {f"cox_val_{key}": value for key, value in evaluate(cox(validation), outcome).items()}

    full_history_rows = training_rows(features, args.history_end)
    model = fit(full_history_rows, args.seed)

    with mlflow.start_run(run_name=f"train {dt.datetime.now():%Y-%m-%d %H:%M}") as run:
        mlflow.log_params(PARAMS | {"rounds": ROUNDS, "split_date": str(args.split_date), "history_end": str(args.history_end)})
        mlflow.log_metrics(
            metrics
            | {
                "backtest_rows": len(backtest_rows),
                "full_history_rows": len(full_history_rows),
                "validation_units": len(validation),
                "replayed_records": replayed,
            }
        )
        info = mlflow.xgboost.log_model(
            model, name="model", registered_model_name=args.model_name, input_example=design_matrix(validation.head(5))
        )
        backtest_info = mlflow.xgboost.log_model(backtest, name="backtest")
    version = str(info.registered_model_version)

    client = MlflowClient(registry_uri="databricks-uc")
    client.set_model_version_tag(args.model_name, version, BACKTEST_TAG, backtest_info.model_uri)
    try:
        client.get_model_version_by_alias(args.model_name, CHAMPION)
        alias = CHALLENGER
    except Exception:
        alias = CHAMPION
    client.set_registered_model_alias(args.model_name, alias, version)
    print(f"Registered {args.model_name} version {version} as {alias}")
    print(json.dumps(metrics, indent=2))

    evaluation = pd.DataFrame(
        [
            {
                "model_version": version, "run_id": run.info.run_id, "trained_at": pd.Timestamp.now(tz="UTC"),
                "model": name, "split_date": args.split_date, "replayed_records": replayed,
                **{key: metrics[f"{prefix}{key}"] for key in ("auc", "top_10pct_capture", "brier", "expected_failures", "actual_failures")},
            }
            for name, prefix in (("xgboost", "val_"), ("cox", "cox_val_"))
        ]
    )
    spark.createDataFrame(evaluation).write.mode("append").option("mergeSchema", "true").saveAsTable(
        args.table("ml.model_evaluation")
    )

    if alias == CHAMPION:
        backfill_history(spark, args, backtest, features, version)


def backfill_history(spark, args, backtest: xgb.Booster, features: pd.DataFrame, version: str) -> None:
    """Score each month of the validation year with the backtest model, so actual-against-predicted has a history.

    The backtest model never saw outcomes after the split date, so these scores are honest.
    """
    window = features[pd.to_datetime(features["snapshot_date"]) >= pd.Timestamp(args.split_date)]
    frames = []
    for snapshot, group in window.groupby("snapshot_date"):
        p = booster_p_fail(backtest, group)
        rank, percentile, band = risk_bands(p)
        frames.append(
            pd.DataFrame(
                {
                    "score_date": pd.to_datetime(snapshot).date(), "transformer_id": group["transformer_id"].to_numpy(),
                    "model_version": f"backtest-{version}", "p_fail_12m": p, "risk_rank": rank,
                    "risk_percentile": percentile, "risk_band": band,
                }
            )
        )
    history = pd.concat(frames)
    table = args.table("ml.predictions_history")
    if spark.catalog.tableExists(table):
        spark.sql(f"DELETE FROM {table} WHERE model_version LIKE 'backtest-%'")
    spark.createDataFrame(history).write.mode("append").option("mergeSchema", "true").saveAsTable(table)
    print(f"Backfilled {len(history):,} validation-year scores")


if __name__ == "__main__":
    main()
