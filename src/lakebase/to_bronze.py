"""Copy new app event versions from Lakebase into bronze.app_work_event (Q22, Q26).

Native Lakebase CDF isn't available on Default Storage catalogs (ADR 0006), so this is a watermark copy.
It re-reads an hour before the newest version already in bronze, so a save that commits late isn't
missed, and skips versions bronze already has. Bronze stays append-only.
"""

import datetime as dt

import pandas as pd
from pyspark.sql import SparkSession

from lakebase_common import APP_TABLE, EVENT_COLUMNS, connect, parse_args

OVERLAP = "1 hour"


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    bronze = args.table("bronze.app_work_event")
    watermark = spark.sql(f"SELECT max(updated_at) FROM {bronze}").first()[0]
    # Spark returns naive UTC; Postgres would read a naive value in its own time zone.
    watermark = watermark.replace(tzinfo=dt.timezone.utc) if watermark else None

    with connect(args.project) as connection:
        cursor = connection.execute(
            f"SELECT {', '.join(EVENT_COLUMNS)} FROM {APP_TABLE} "
            f"WHERE %s::timestamptz IS NULL OR updated_at > %s::timestamptz - interval '{OVERLAP}' ORDER BY version_id",
            (watermark, watermark),
        )
        versions = pd.DataFrame(cursor.fetchall(), columns=EVENT_COLUMNS)
    if versions.empty:
        print(f"No app event versions after {watermark}")
        return

    versions["event_id"] = versions["event_id"].astype(str)
    for column in ("event_ts", "entered_at", "updated_at"):
        versions[column] = pd.to_datetime(versions[column], utc=True).dt.tz_localize(None)
    schema = spark.table(bronze).schema
    incoming = spark.createDataFrame(versions.astype(object).where(versions.notna(), None), schema)
    new = incoming.join(spark.table(bronze).select("event_id", "updated_at"), ["event_id", "updated_at"], "left_anti")
    count = new.count()
    new.write.mode("append").saveAsTable(bronze)
    print(f"Appended {count:,} of {len(versions):,} versions read since {watermark}")


if __name__ == "__main__":
    main()
