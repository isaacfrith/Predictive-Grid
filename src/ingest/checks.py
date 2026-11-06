"""Fail the job unless every public table has rows for the study area."""

from pyspark.sql import SparkSession

from common import parse_args

MIN_ROWS = {
    "bronze.silo_daily": 100_000,
    "ref.bushfire_prone_area": 1,
    "ref.postcode_solar": 10_000,
    "ref.osm_power_points": 10_000,
    "ref.osm_power_lines": 100,
    "ref.coastline": 1,
    "ref.load_profile_shapes": 100_000,
    "ref.postal_area": 50,
}


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    catalog, bbox = args.catalog, args.bbox
    failures = []

    for table, minimum in MIN_ROWS.items():
        count = spark.table(f"{catalog}.{table}").count()
        print(f"{table}: {count:,} rows (minimum {minimum:,})")
        if count < minimum:
            failures.append(f"{table} has {count:,} rows, expected at least {minimum:,}")

    inside = f"lat BETWEEN {bbox.south} AND {bbox.north} AND lon BETWEEN {bbox.west} AND {bbox.east}"
    for table in ("bronze.silo_daily", "ref.osm_power_points"):
        outside = spark.table(f"{catalog}.{table}").where(f"NOT ({inside})").count()
        if outside:
            failures.append(f"{table} has {outside:,} rows outside the study area")

    latest = spark.sql(f"SELECT max(date) FROM {catalog}.bronze.silo_daily").first()[0]
    print(f"silo_daily latest date: {latest}, history end: {args.history_end}")
    if latest < args.history_end:
        failures.append(f"silo_daily ends {latest}, before history end {args.history_end}")

    if failures:
        raise RuntimeError("Ingestion checks failed:\n" + "\n".join(failures))


if __name__ == "__main__":
    main()
