"""Copy new app event versions and photos from Lakebase into bronze (Q22, Q26).

Native Lakebase CDF isn't available on Default Storage catalogs (ADR 0006), so this is a watermark copy.
It re-reads an hour before the newest row already in bronze, so a save that commits late isn't
missed, and skips rows bronze already has. Bronze stays append-only.
"""

import datetime as dt

import pandas as pd
from pyspark.sql import SparkSession

from lakebase_common import APP_TABLE, EVENT_COLUMNS, PHOTO_COLUMNS, PHOTO_TABLE, connect, parse_args

OVERLAP = "1 hour"


def copy_new_rows(spark, connection, source: str, bronze: str, columns: tuple, written_at: str, key: list[str]):
    watermark = spark.sql(f"SELECT max({written_at}) FROM {bronze}").first()[0]
    # Spark returns naive UTC; Postgres would read a naive value in its own time zone.
    watermark = watermark.replace(tzinfo=dt.timezone.utc) if watermark else None
    cursor = connection.execute(
        f"SELECT {', '.join(columns)} FROM {source} WHERE %s::timestamptz IS NULL "
        f"OR {written_at} > %s::timestamptz - interval '{OVERLAP}' ORDER BY {written_at}",
        (watermark, watermark),
    )
    rows = pd.DataFrame(cursor.fetchall(), columns=columns)
    if rows.empty:
        print(f"No rows in {source} after {watermark}")
        return

    for column in ("event_id", "photo_id"):
        if column in rows:
            rows[column] = rows[column].astype(str)
    for column in rows.select_dtypes(include=["datetimetz", "datetime"]).columns:
        rows[column] = pd.to_datetime(rows[column], utc=True).dt.tz_localize(None)
    schema = spark.table(bronze).schema
    incoming = spark.createDataFrame(rows.astype(object).where(rows.notna(), None), schema)
    new = incoming.join(spark.table(bronze).select(*key), key, "left_anti")
    count = new.count()
    new.write.mode("append").saveAsTable(bronze)
    print(f"Appended {count:,} of {len(rows):,} rows read from {source} since {watermark}")


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    with connect(args.project) as connection:
        copy_new_rows(spark, connection, APP_TABLE, args.table("bronze.app_work_event"), EVENT_COLUMNS,
                      "updated_at", ["event_id", "updated_at"])
        # After the versions, so a photo never reaches bronze before its event.
        copy_new_rows(spark, connection, PHOTO_TABLE, args.table("bronze.app_work_event_photo"), PHOTO_COLUMNS,
                      "created_at", ["photo_id"])


if __name__ == "__main__":
    main()
