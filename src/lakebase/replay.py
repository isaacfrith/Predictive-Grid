"""Replay the held-back Bad Batch faults through the app's write path (ADR 0004).

Each one is saved to Lakebase as the app would save it, entered now, with source `replay`, so it reaches
bronze, silver and the next retrain the same way a field event does. Faults already replayed are skipped.
"""

import datetime as dt

from pyspark.sql import SparkSession

from lakebase_common import APP_TABLE, EVENT_COLUMNS, connect, parse_args


def utc(value):
    """Spark returns naive UTC datetimes; Postgres would read them in its own time zone."""
    return value.replace(tzinfo=dt.timezone.utc) if isinstance(value, dt.datetime) else value


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    held = spark.sql(
        f"""
        SELECT h.event_id, h.transformer_id, t.pole_id, h.network_owner, h.event_ts, h.event_type, h.crew_id,
               h.oil_leak, h.bushing_condition, h.tank_corrosion, h.arrestor_condition, h.overall_condition,
               h.failure_mode, h.replaced_with_transformer_id, h.notes
        FROM {args.table("bronze.held_back_work_event")} h
        LEFT JOIN {args.table("silver.transformer")} t USING (transformer_id)
        """
    ).collect()

    columns = [column for column in EVENT_COLUMNS if column not in ("entered_at", "updated_at", "new_manufacturer", "source")]
    with connect(args.project) as connection:
        done = {str(row[0]) for row in connection.execute(f"SELECT DISTINCT event_id FROM {APP_TABLE} WHERE source = 'replay'")}
        pending = [row for row in held if row["event_id"] not in done]
        with connection.cursor() as cursor:
            cursor.executemany(
                f"INSERT INTO {APP_TABLE} ({', '.join(columns)}, entered_at, updated_at, source) "
                f"VALUES ({', '.join(['%s'] * len(columns))}, now(), now(), 'replay')",
                [tuple(utc(row[column]) for column in columns) for row in pending],
            )
    print(f"Replayed {len(pending)} of {len(held)} held-back faults ({len(held) - len(pending)} already replayed)")


if __name__ == "__main__":
    main()
