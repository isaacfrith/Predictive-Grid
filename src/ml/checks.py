"""Fail the job if the model or its scores break the rules the demo relies on.

The Bad Batch is identified here only by its public description (Voltaris, installed 2008 to 2010),
never from the ground truth schema.
"""

from pyspark.sql import SparkSession

from ml_common import BAND_CUTS, BATCH_MANUFACTURER, BATCH_YEARS, PEER_YEARS, parse_args

MIN_AUC = 0.65
BAND_TOLERANCE = 0.01
MIN_COHORT_TRANSFORMERS = 50
BATCH_COHORT_TOP = 3
MIN_BATCH_LIFT = 2.5
BATCH_DRIVER, BATCH_DRIVER_TOP = "install_year", 3


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    c = args.catalog
    failures = []

    def scalar(sql: str):
        return spark.sql(sql).first()[0]

    def require(description: str, value, ok: bool) -> None:
        print(f"{description}: {value}")
        if not ok:
            failures.append(f"{description}: {value}")

    in_service = scalar(f"SELECT count(*) FROM {c}.silver.transformer WHERE status = 'in_service'")
    scored = scalar(f"SELECT count(*) FROM {c}.ml.predictions")
    require("Scored against in-service transformers", f"{scored:,} against {in_service:,}", scored == in_service)

    shares = {row["risk_band"]: row["share"] for row in spark.sql(
        f"SELECT risk_band, count(*) / sum(count(*)) OVER () AS share FROM {c}.ml.predictions GROUP BY 1"
    ).collect()}
    expected = {"critical": 1 - BAND_CUTS[0][0], "high": BAND_CUTS[0][0] - BAND_CUTS[1][0],
                "medium": BAND_CUTS[1][0] - BAND_CUTS[2][0], "low": BAND_CUTS[2][0]}
    for band, share in expected.items():
        actual = float(shares.get(band, 0))
        require(f"Share in {band} (target {share:.0%})", round(actual, 4), abs(actual - share) <= BAND_TOLERANCE)

    evaluation = spark.sql(
        f"""
        SELECT model, auc, top_10pct_capture, brier, expected_failures, actual_failures
        FROM {c}.ml.model_evaluation
        WHERE model_version = (SELECT max_by(model_version, trained_at) FROM {c}.ml.model_evaluation)
        """
    ).toPandas().set_index("model")
    print(f"Validation year from {args.split_date}:\n{evaluation}")
    require("Backtest AUC", round(evaluation.loc["xgboost", "auc"], 3), evaluation.loc["xgboost", "auc"] >= MIN_AUC)
    print(f"XGBoost against Cox AUC: {evaluation.loc['xgboost', 'auc'] - evaluation.loc['cox', 'auc']:+.3f}")

    # Q4 holds only for a Champion trained after the held-back faults were replayed (ADR 0004). Before that
    # the Bad Batch's recent failures are invisible, so the first model just records the lift for the
    # retrain to beat.
    replayed = scalar(
        f"""
        SELECT coalesce(max(e.replayed_records), 0) FROM {c}.ml.model_evaluation e
        WHERE e.model_version IN (SELECT DISTINCT model_version FROM {c}.ml.predictions)
        """
    ) > 0

    def require_after_replay(description: str, value, ok: bool) -> None:
        if replayed:
            require(description, value, ok)
        else:
            print(f"{description}: {value} (recorded only)")

    print(f"Champion trained after the replay: {replayed}")

    batch = f"t.manufacturer = '{BATCH_MANUFACTURER}' AND year(t.install_date) BETWEEN {BATCH_YEARS[0]} AND {BATCH_YEARS[1]}"
    lift = scalar(
        f"""
        SELECT avg(CASE WHEN {batch} THEN p.p_fail_12m END)
               / avg(CASE WHEN NOT ({batch}) THEN p.p_fail_12m END)
        FROM {c}.ml.predictions p JOIN {c}.silver.transformer t USING (transformer_id)
        WHERE year(t.install_date) BETWEEN {PEER_YEARS[0]} AND {PEER_YEARS[1]}
        """
    )
    require_after_replay(f"Bad Batch lift against same-era peers (min {MIN_BATCH_LIFT}x)", round(lift, 2), lift >= MIN_BATCH_LIFT)

    # Among Transformers under 25, a Bad Batch year is one of the highest-lift cohorts...
    cohorts = spark.sql(
        f"""
        WITH young AS (
          SELECT t.manufacturer, year(t.install_date) AS install_year, p.p_fail_12m
          FROM {c}.ml.predictions p JOIN {c}.silver.transformer t USING (transformer_id)
          WHERE datediff(current_date(), t.install_date) / 365.25 < 25
        )
        SELECT manufacturer, install_year, count(*) AS transformers,
               avg(p_fail_12m) / (SELECT avg(p_fail_12m) FROM young) AS lift
        FROM young GROUP BY 1, 2 HAVING count(*) >= {MIN_COHORT_TRANSFORMERS}
        ORDER BY lift DESC LIMIT {BATCH_COHORT_TOP}
        """
    ).toPandas()
    print(f"Top cohorts by lift among Transformers under 25:\n{cohorts}")
    is_batch = (cohorts["manufacturer"] == BATCH_MANUFACTURER) & cohorts["install_year"].between(*BATCH_YEARS)
    require_after_replay(f"Bad Batch cohorts in the top {BATCH_COHORT_TOP} under 25", int(is_batch.sum()), bool(is_batch.any()))

    # ...and install_year is among the top drivers within that group.
    drivers = spark.sql(
        f"SELECT feature, mean_abs_shap, rank FROM {c}.ml.driver_importance "
        "WHERE segment = 'under_25_years' ORDER BY rank LIMIT 6"
    ).toPandas()
    print(f"Top drivers among Transformers under 25:\n{drivers}")
    rank = drivers.set_index("feature")["rank"].get(BATCH_DRIVER)
    require_after_replay(f"Rank of {BATCH_DRIVER} among drivers under 25", rank, rank is not None and rank <= BATCH_DRIVER_TOP)

    if failures:
        raise RuntimeError("Model checks failed:\n" + "\n".join(failures))


if __name__ == "__main__":
    main()
