"""Fail the job if silver, serving or gold break the rules the demo relies on."""

import argparse

from pyspark.sql import SparkSession

SERVING_TABLES = ("transformer", "work_event", "pole", "line_span", "feeder_summary", "network_owner")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    c = parser.parse_args().catalog
    spark = SparkSession.builder.getOrCreate()
    failures = []

    def scalar(sql: str):
        return spark.sql(sql).first()[0]

    def require(description: str, value, ok: bool) -> None:
        print(f"{description}: {value}")
        if not ok:
            failures.append(f"{description}: {value}")

    def require_zero(description: str, sql: str) -> None:
        count = scalar(sql)
        require(description, f"{count:,}", count == 0)

    # Work events: every bronze event lands in silver, quarantine or both. Silver keeps the latest valid
    # version, so an invalid later edit is quarantined while its earlier valid version stays (ADR 0006).
    bronze_ids = scalar(
        f"SELECT count(DISTINCT event_id) FROM (SELECT event_id FROM {c}.bronze.work_event_history "
        f"UNION ALL SELECT event_id FROM {c}.bronze.app_work_event)"
    )
    landed_ids = scalar(
        f"SELECT count(DISTINCT event_id) FROM (SELECT event_id FROM {c}.silver.work_event "
        f"UNION ALL SELECT event_id FROM {c}.silver.work_event_quarantine)"
    )
    require("Bronze events landed in silver or quarantine", f"{landed_ids:,} of {bronze_ids:,}", landed_ids == bronze_ids)
    require_zero("Duplicate event IDs in silver", f"SELECT count(*) - count(DISTINCT event_id) FROM {c}.silver.work_event")
    quarantined_ids = scalar(f"SELECT count(DISTINCT event_id) FROM {c}.silver.work_event_quarantine")
    print(
        "Events with a valid version in silver and an invalid one in quarantine:",
        scalar(
            f"SELECT count(*) FROM {c}.silver.work_event "
            f"JOIN (SELECT DISTINCT event_id FROM {c}.silver.work_event_quarantine) USING (event_id)"
        ),
    )
    print(
        "Quarantine reasons:",
        spark.sql(f"SELECT problem, count(*) n FROM {c}.silver.work_event_quarantine GROUP BY 1 ORDER BY 2 DESC").collect(),
    )
    require(
        "Planted typos quarantined",
        f"{quarantined_ids:,}",
        quarantined_ids > 0,
    )
    require_zero(
        "Events for unknown transformers",
        f"SELECT count(*) FROM {c}.silver.work_event LEFT ANTI JOIN {c}.silver.transformer USING (transformer_id)",
    )

    # Transformer state: with no app events, derived status must match the generator's register.
    require_zero(
        "Register transformers whose derived status differs from bronze",
        f"""
        SELECT count(*) FROM {c}.silver.transformer t
        JOIN {c}.bronze.transformer_asset a USING (transformer_id)
        WHERE t.status != a.status
          AND NOT EXISTS (SELECT 1 FROM {c}.silver.work_event e WHERE e.transformer_id = t.transformer_id AND e.source != 'history')
        """,
    )
    print(
        "Transformer status:",
        spark.sql(f"SELECT status, origin, count(*) n FROM {c}.silver.transformer GROUP BY 1, 2 ORDER BY 1, 2").collect(),
    )
    require_zero(
        "Poles with more than one current transformer",
        f"SELECT count(*) FROM (SELECT pole_id FROM {c}.silver.transformer WHERE status != 'decommissioned' GROUP BY 1 HAVING count(*) > 1)",
    )
    require_zero(
        "Weather days with min above max",
        f"SELECT count(*) FROM {c}.silver.weather_daily WHERE min_temp > max_temp",
    )

    # Feeder summary agrees with the transformer table.
    summary = spark.sql(
        f"SELECT count(*) AS feeders, sum(transformers_in_service) AS in_service FROM {c}.serving.feeder_summary"
    ).first()
    in_service = scalar(f"SELECT count(*) FROM {c}.silver.transformer WHERE status = 'in_service'")
    require(
        "Feeder summary in-service total against silver",
        f"{summary['in_service']:,} against {in_service:,}",
        summary["in_service"] == in_service,
    )
    require("Feeders", summary["feeders"], summary["feeders"] == scalar(f"SELECT count(*) FROM {c}.silver.feeder"))
    require_zero(
        "Feeders whose average Risk differs from their scored in-service Transformers",
        f"""
        SELECT count(*) FROM {c}.serving.feeder_summary f
        LEFT JOIN (
          SELECT feeder_id, round(avg(p_fail_12m), 4) AS risk FROM {c}.serving.transformer
          WHERE status = 'in_service' GROUP BY 1
        ) t USING (feeder_id)
        WHERE NOT (f.mean_in_service_risk <=> t.risk)
        """,
    )

    # Each meter is counted once, on the Transformer now on its Pole.
    customers = scalar(
        f"SELECT sum(customers) FROM {c}.serving.transformer WHERE status != 'decommissioned' AND NOT customers_estimated"
    )
    meters = scalar(f"SELECT count(*) FROM {c}.silver.customer_meter")
    require("Customers on current Transformers against meters", f"{customers:,} against {meters:,}", customers == meters)
    require_zero(
        "Current Transformers with no customers",
        f"SELECT count(*) FROM {c}.serving.transformer WHERE status != 'decommissioned' AND coalesce(customers, 0) = 0",
    )

    # Gold matches serving when the persona is all, and filters when it isn't.
    persona = scalar(f"SELECT persona FROM {c}.ref.demo_persona")
    print(f"Persona: {persona}")
    for table in SERVING_TABLES:
        serving = scalar(f"SELECT count(*) FROM {c}.serving.{table}")
        gold = scalar(f"SELECT count(*) FROM {c}.gold.{table}")
        expected = serving if persona == "all" else scalar(
            f"SELECT count(*) FROM {c}.serving.{table} WHERE network_owner = '{persona}'"
        )
        require(f"gold.{table} rows (serving {serving:,})", f"{gold:,}", gold == expected)
    masked = scalar(f"SELECT count(*) FROM {c}.gold.work_event WHERE crew_id = 'field crew'")
    require(
        "Crew IDs masked in gold",
        f"{masked:,}",
        (masked == 0) if persona == "all" else masked == scalar(f"SELECT count(*) FROM {c}.gold.work_event"),
    )

    if failures:
        raise RuntimeError("Pipeline checks failed:\n" + "\n".join(failures))


if __name__ == "__main__":
    main()
