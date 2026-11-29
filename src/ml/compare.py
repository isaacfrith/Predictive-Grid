"""Compare the Champion and Challenger on one validation window and on today's Fleet (Q3).

Both backtest models score the split-date snapshot against today's outcomes, so records replayed since
the Champion was trained count against both. Writes ml.model_comparison, one row per alias, and
ml.challenger_scores, each in-service Transformer's Risk and rank under both.
"""

import mlflow
import numpy as np
import pandas as pd
from mlflow.tracking import MlflowClient
from pyspark.sql import SparkSession

from ml_common import (
    BACKTEST_TAG,
    BATCH_MANUFACTURER,
    BATCH_YEARS,
    CHALLENGER,
    CHAMPION,
    PEER_YEARS,
    booster_p_fail,
    failed_within,
    load_booster,
    parse_args,
    risk_bands,
)
from train import TOP_SHARE, evaluate


def aliased_versions(client: MlflowClient, model_name: str) -> dict:
    versions = {}
    for alias in (CHAMPION, CHALLENGER):
        try:
            versions[alias] = client.get_model_version_by_alias(model_name, alias)
        except Exception:
            continue
    return versions


def empty_table_statements(catalog: str) -> list[str]:
    """The tables a comparison overwrites, created empty so the Lakebase sync has a source before any Challenger."""
    rank_columns = ", ".join(
        f"{alias}_version STRING, {alias}_p_fail_12m DOUBLE, {alias}_risk_rank BIGINT" for alias in (CHAMPION, CHALLENGER)
    )
    return [
        f"""CREATE TABLE IF NOT EXISTS {catalog}.ml.model_comparison (
          alias STRING, model_version STRING, split_date DATE, auc DOUBLE, top_10pct_capture DOUBLE, brier DOUBLE,
          expected_failures DOUBLE, actual_failures DOUBLE, batch_lift DOUBLE, batch_units_top_10pct BIGINT,
          compared_at TIMESTAMP
        )""",
        f"""CREATE TABLE IF NOT EXISTS {catalog}.ml.challenger_scores (
          transformer_id STRING, {rank_columns}, rank_change BIGINT, is_bad_batch_description BOOLEAN,
          compared_at TIMESTAMP
        )""",
    ]


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    c = args.catalog
    mlflow.set_registry_uri("databricks-uc")
    client = MlflowClient(registry_uri="databricks-uc")
    versions = aliased_versions(client, args.model_name)
    if CHALLENGER not in versions:
        for statement in empty_table_statements(c):
            spark.sql(statement)
        print("No Challenger to compare")
        return

    validation = spark.sql(
        f"""
        SELECT f.*, t.failure_date FROM {c}.ml.transformer_features_monthly f
        JOIN {c}.silver.transformer t USING (transformer_id)
        WHERE f.snapshot_date = DATE'{args.split_date}'
        """
    ).toPandas()
    outcome = failed_within(validation["snapshot_date"], validation["failure_date"])
    current = spark.table(args.table("ml.transformer_features_current")).toPandas()
    batch = (current["manufacturer"] == BATCH_MANUFACTURER) & current["install_year"].between(*BATCH_YEARS)
    peers = current["install_year"].between(*PEER_YEARS) & ~batch
    top_count = max(1, round(len(current) * TOP_SHARE))

    rows = []
    scores = current[["transformer_id"]].copy()
    for alias, version in versions.items():
        if BACKTEST_TAG not in version.tags:
            raise RuntimeError(f"Version {version.version} has no {BACKTEST_TAG} tag; retrain it to compare")
        stats = evaluate(booster_p_fail(load_booster(version.tags[BACKTEST_TAG]), validation), outcome)
        p = booster_p_fail(load_booster(f"models:/{args.model_name}/{version.version}"), current)
        rank = risk_bands(p)[0]
        rows.append(
            {
                "alias": alias, "model_version": str(version.version), "split_date": args.split_date, **stats,
                "batch_lift": float(p[batch.to_numpy()].mean() / p[peers.to_numpy()].mean()),
                "batch_units_top_10pct": int((batch.to_numpy() & (rank <= top_count)).sum()),
            }
        )
        scores[f"{alias}_version"] = str(version.version)
        scores[f"{alias}_p_fail_12m"] = p
        scores[f"{alias}_risk_rank"] = rank

    compared_at = pd.Timestamp.now(tz="UTC")
    comparison = pd.DataFrame(rows).assign(compared_at=compared_at)
    scores["rank_change"] = scores[f"{CHAMPION}_risk_rank"] - scores[f"{CHALLENGER}_risk_rank"]
    scores["is_bad_batch_description"] = batch.to_numpy()
    for frame, name in ((comparison, "ml.model_comparison"), (scores.assign(compared_at=compared_at), "ml.challenger_scores")):
        spark.createDataFrame(frame).write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(args.table(name))
    with pd.option_context("display.width", 200, "display.max_columns", 20):
        print(comparison.drop(columns="compared_at").set_index("alias").T)
    print(f"Bad Batch Transformers moving up: {int((scores['rank_change'][batch] > 0).sum())} of {int(batch.sum())}")
    print(f"Mean rank change: {np.round(scores['rank_change'][batch].mean())} for the batch, "
          f"{np.round(scores['rank_change'][~batch].mean())} for the rest")


if __name__ == "__main__":
    main()
