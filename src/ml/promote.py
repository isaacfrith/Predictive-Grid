"""Make the Challenger the Champion. The job rescores, refreshes and syncs after this task.

The previous Champion keeps its version and loses only its alias. The new Champion's backtest scores
replace the validation-year history, so actual-against-predicted follows the model in use.
"""

import mlflow
import pandas as pd
from mlflow.tracking import MlflowClient
from pyspark.sql import SparkSession

from compare import aliased_versions
from ml_common import BACKTEST_TAG, CHALLENGER, CHAMPION, load_booster, parse_args
from train import backfill_history


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    mlflow.set_registry_uri("databricks-uc")
    client = MlflowClient(registry_uri="databricks-uc")
    versions = aliased_versions(client, args.model_name)
    if CHALLENGER not in versions:
        raise RuntimeError("No Challenger to promote; run ml_train first")
    challenger = versions[CHALLENGER]
    previous = versions.get(CHAMPION)

    client.set_registered_model_alias(args.model_name, CHAMPION, challenger.version)
    client.delete_registered_model_alias(args.model_name, CHALLENGER)
    print(f"Champion is now version {challenger.version}, previously {previous.version if previous else 'none'}")

    features = spark.sql(
        f"""
        SELECT f.*, t.failure_date, t.decommission_date FROM {args.table("ml.transformer_features_monthly")} f
        JOIN {args.table("silver.transformer")} t USING (transformer_id)
        """
    ).toPandas()
    backfill_history(spark, args, load_booster(challenger.tags[BACKTEST_TAG]), features, str(challenger.version))

    record = pd.DataFrame(
        [{"promoted_at": pd.Timestamp.now(tz="UTC"), "champion_version": str(challenger.version),
          "previous_version": str(previous.version) if previous else None}]
    )
    schema = "promoted_at TIMESTAMP, champion_version STRING, previous_version STRING"
    spark.createDataFrame(record, schema).write.mode("append").saveAsTable(args.table("ml.model_promotion"))


if __name__ == "__main__":
    main()
