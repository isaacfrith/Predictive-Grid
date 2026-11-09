"""Objects the pipeline needs before it runs. Every statement is safe to repeat."""

import argparse

PERSONAS = ("all", "baycoast", "peninsula", "bellarine")
EVENT_TYPES = ("inspection", "repair", "fault", "replacement")
FAILURE_MODES = (
    "winding_insulation",
    "bushing",
    "oil_leak_moisture",
    "lightning_surge",
    "overload_thermal",
    "corrosion",
    "animal_contact",
    "connection",
    "unknown",
)


def quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def statements(catalog: str) -> list[str]:
    c = catalog
    personas = quoted(PERSONAS)
    return [
        # One row choosing whose view the demo shows. Not a security boundary (see docs/adr/0003).
        f"""
        CREATE TABLE IF NOT EXISTS {c}.ref.demo_persona (persona STRING NOT NULL)
        COMMENT 'Network Owner the demo is viewed as, or all. Read by gold row filters and masks'
        """,
        f"ALTER TABLE {c}.ref.demo_persona DROP CONSTRAINT IF EXISTS persona_known",
        f"ALTER TABLE {c}.ref.demo_persona ADD CONSTRAINT persona_known CHECK (persona IN ({personas}))",
        f"""
        INSERT INTO {c}.ref.demo_persona
        SELECT 'all' WHERE NOT EXISTS (SELECT 1 FROM {c}.ref.demo_persona)
        """,
        f"""
        CREATE OR REPLACE FUNCTION {c}.ref.owner_visible(network_owner STRING)
        RETURNS BOOLEAN
        COMMENT 'Row filter: true when the demo persona is all or this owner'
        RETURN EXISTS (
          SELECT 1 FROM {c}.ref.demo_persona p WHERE p.persona IN ('all', network_owner)
        )
        """,
        f"""
        CREATE OR REPLACE FUNCTION {c}.ref.mask_crew(crew_id STRING)
        RETURNS STRING
        COMMENT 'Column mask: owners see that a crew did the work, not which crew'
        RETURN IF(EXISTS (SELECT 1 FROM {c}.ref.demo_persona p WHERE p.persona = 'all'), crew_id, 'field crew')
        """,
        # One set of rules for history and app events. Silver quarantines any event this names a problem for.
        f"""
        CREATE OR REPLACE FUNCTION {c}.ref.work_event_problem(
          transformer_id STRING, event_ts TIMESTAMP, entered_at TIMESTAMP, event_type STRING,
          overall_condition BIGINT, bushing_condition BIGINT, tank_corrosion BIGINT, arrestor_condition BIGINT,
          failure_mode STRING, replaced_with_transformer_id STRING
        )
        RETURNS STRING
        COMMENT 'Why a typed work event is invalid, or NULL if it is valid'
        RETURN CASE
          WHEN transformer_id IS NULL THEN 'missing transformer'
          WHEN event_ts IS NULL THEN 'missing event time'
          WHEN event_type IS NULL OR event_type NOT IN ({quoted(EVENT_TYPES)}) THEN 'unknown event type'
          WHEN entered_at < event_ts THEN 'entered before it happened'
          WHEN NOT (coalesce(overall_condition, 1) BETWEEN 1 AND 5 AND coalesce(bushing_condition, 1) BETWEEN 1 AND 5
                    AND coalesce(tank_corrosion, 1) BETWEEN 1 AND 5 AND coalesce(arrestor_condition, 1) BETWEEN 1 AND 5)
            THEN 'rating outside 1 to 5'
          WHEN failure_mode IS NOT NULL AND failure_mode NOT IN ({quoted(FAILURE_MODES)}) THEN 'unknown failure mode'
          WHEN event_type = 'fault' AND failure_mode IS NULL THEN 'fault without failure mode'
          WHEN event_type = 'replacement' AND replaced_with_transformer_id IS NULL THEN 'replacement without new transformer'
          WHEN event_type IN ('inspection', 'repair') AND failure_mode IS NOT NULL THEN 'failure mode on a non-failure event'
        END
        """,
        # Scoring overwrites this; it exists from the start so the pipeline can join it before the first model.
        f"""
        CREATE TABLE IF NOT EXISTS {c}.ml.predictions (
          transformer_id STRING,
          score_date DATE,
          scored_at TIMESTAMP,
          model_version STRING,
          p_fail_12m DOUBLE,
          risk_rank BIGINT,
          risk_percentile DOUBLE,
          risk_band STRING,
          drivers ARRAY<STRING>
        ) COMMENT 'Latest Champion Risk per in-service Transformer'
        """,
        # Append-only, one row per saved version of an app event (see docs/adr/0006).
        # The phase 5 write-back job fills it; the pipeline streams from it now.
        f"""
        CREATE TABLE IF NOT EXISTS {c}.bronze.app_work_event (
          event_id STRING NOT NULL,
          transformer_id STRING NOT NULL,
          pole_id STRING,
          network_owner STRING,
          event_ts TIMESTAMP NOT NULL,
          entered_at TIMESTAMP NOT NULL,
          updated_at TIMESTAMP NOT NULL,
          event_type STRING NOT NULL,
          crew_id STRING,
          oil_leak BOOLEAN,
          bushing_condition BIGINT,
          tank_corrosion BIGINT,
          arrestor_condition BIGINT,
          overall_condition BIGINT,
          failure_mode STRING,
          replaced_with_transformer_id STRING,
          new_manufacturer STRING,
          notes STRING,
          source STRING NOT NULL COMMENT 'form, voice or replay'
        ) COMMENT 'Work events saved in the field app, one row per version'
        """,
        # Append-only, one row per photo. Kept apart from app_work_event so the pipeline's stream isn't disturbed.
        f"""
        CREATE TABLE IF NOT EXISTS {c}.bronze.app_work_event_photo (
          photo_id STRING NOT NULL,
          event_id STRING NOT NULL,
          volume_path STRING NOT NULL,
          tags ARRAY<STRING> NOT NULL COMMENT 'Defect tags the Crew Member kept',
          created_at TIMESTAMP NOT NULL
        ) COMMENT 'Photos attached to Work Events in the field app, in the bronze photos volume'
        """,
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    catalog = parser.parse_args().catalog
    from pyspark.sql import SparkSession

    spark = SparkSession.builder.getOrCreate()
    for statement in statements(catalog):
        spark.sql(statement)
    print(f"Persona: {spark.table(f'{catalog}.ref.demo_persona').first()['persona']}")


if __name__ == "__main__":
    main()
