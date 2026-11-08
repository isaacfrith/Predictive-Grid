"""Score every in-service Transformer with the Champion and record why each one ranks where it does."""

import json

import mlflow
import numpy as np
import pandas as pd
import xgboost as xgb
from mlflow.tracking import MlflowClient
from pyspark.sql import SparkSession

from ml_common import CHAMPION, design_matrix, feature_names, p_fail, parse_args, risk_bands

DRIVERS = 3
YOUNG_YEARS = 25


def risk_contributions(booster: xgb.Booster, matrix: pd.DataFrame) -> np.ndarray:
    """SHAP values on the margin, sign flipped so positive means more risk (a lower log-time)."""
    contributions = booster.predict(xgb.DMatrix(matrix, feature_names=feature_names()), pred_contribs=True)
    return -contributions[:, :-1]


def top_drivers(contributions: np.ndarray, count: int = DRIVERS) -> list[list[str]]:
    names = np.array(feature_names())
    order = np.argsort(-contributions, axis=1)[:, :count]
    return [
        [str(names[index]) for index in row if contributions[position, index] > 0]
        for position, row in enumerate(order)
    ]


def importance(contributions: np.ndarray, mask: np.ndarray, segment: str) -> pd.DataFrame:
    mean_abs = np.abs(contributions[mask]).mean(axis=0) if mask.any() else np.zeros(contributions.shape[1])
    frame = pd.DataFrame({"segment": segment, "feature": feature_names(), "mean_abs_shap": mean_abs, "units": int(mask.sum())})
    frame["rank"] = frame["mean_abs_shap"].rank(ascending=False, method="first").astype(int)
    return frame


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    mlflow.set_registry_uri("databricks-uc")
    version = MlflowClient(registry_uri="databricks-uc").get_model_version_by_alias(args.model_name, CHAMPION).version
    booster = mlflow.xgboost.load_model(f"models:/{args.model_name}@{CHAMPION}")
    if isinstance(booster, xgb.XGBModel):
        booster = booster.get_booster()
    aft = json.loads(booster.save_config())["learner"]["objective"]["aft_loss_param"]
    distribution, scale = aft["aft_loss_distribution"], float(aft["aft_loss_distribution_scale"])

    features = spark.table(args.table("ml.transformer_features_current")).toPandas()
    matrix = design_matrix(features)
    margin = booster.predict(xgb.DMatrix(matrix, feature_names=feature_names()), output_margin=True)
    p = p_fail(margin, distribution, scale)
    rank, percentile, band = risk_bands(p)
    contributions = risk_contributions(booster, matrix)
    drivers = top_drivers(contributions)

    score_date = pd.Timestamp.now(tz="Australia/Melbourne").date()
    predictions = pd.DataFrame(
        {
            "transformer_id": features["transformer_id"],
            "score_date": score_date,
            "scored_at": pd.Timestamp.now(tz="UTC"),
            "model_version": str(version),
            "p_fail_12m": p,
            "risk_rank": rank,
            "risk_percentile": percentile,
            "risk_band": band,
            "drivers": drivers,
        }
    )
    spark.createDataFrame(predictions).write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(
        args.table("ml.predictions")
    )

    history = args.table("ml.predictions_history")
    if spark.catalog.tableExists(history):
        spark.sql(f"DELETE FROM {history} WHERE score_date = DATE'{score_date}' AND model_version = '{version}'")
    spark.createDataFrame(predictions).write.mode("append").option("mergeSchema", "true").saveAsTable(history)

    young = (features["age_years"] < YOUNG_YEARS).to_numpy()
    drivers_table = pd.concat(
        [importance(contributions, np.ones(len(features), dtype=bool), "fleet"), importance(contributions, young, "under_25_years")]
    ).assign(score_date=score_date, model_version=str(version))
    spark.createDataFrame(drivers_table).write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(
        args.table("ml.driver_importance")
    )
    print(f"Scored {len(predictions):,} transformers with version {version}")
    print(pd.Series(band).value_counts().to_string())


if __name__ == "__main__":
    main()
