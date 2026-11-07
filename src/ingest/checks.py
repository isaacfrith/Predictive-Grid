"""Fail the job unless every public table is complete and valid for the study area."""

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
SILO_START = "2021-01-01"
# SILO interpolates min and max separately, so min can slightly exceed max on cool, wet days.
# Bronze keeps these values and silver corrects them.
SILO_MIN_MAX_TOLERANCE = 0.5

# HMAS Cerberus, a naval base, has no entry in the CER data.
POSTCODES_WITHOUT_SOLAR = ("3920",)
# Rough south, west, north, east boxes, so a partial OSM result can't pass unnoticed.
MIN_POLES_PER_AREA = 1_000
AREAS = {
    "bayside": (-38.20, 144.95, -37.80, 145.20),
    "mornington_peninsula": (-38.55, 144.65, -38.20, 145.35),
    "geelong_bellarine_surf_coast": (-38.50, 144.10, -38.00, 144.75),
}


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    catalog, bbox = args.catalog, args.bbox
    failures = []

    def scalar(sql: str):
        return spark.sql(sql).first()[0]

    def require_zero(description: str, sql: str) -> None:
        count = scalar(sql)
        print(f"{description}: {count:,}")
        if count:
            failures.append(f"{description}: {count:,}")

    present = []
    for table, minimum in MIN_ROWS.items():
        name = f"{catalog}.{table}"
        if not spark.catalog.tableExists(name):
            failures.append(f"{table} is missing")
            continue
        present.append(table)
        count = spark.table(name).count()
        print(f"{table}: {count:,} rows (minimum {minimum:,})")
        if count < minimum:
            failures.append(f"{table} has {count:,} rows, expected at least {minimum:,}")

    if len(present) < len(MIN_ROWS):
        raise RuntimeError("Ingestion checks failed:\n" + "\n".join(failures))

    for table in MIN_ROWS:
        require_zero(
            f"{table} rows missing audit columns",
            f"SELECT count(*) FROM {catalog}.{table} "
            "WHERE _source IS NULL OR _source_url IS NULL OR _ingested_at IS NULL",
        )

    inside = f"lat BETWEEN {bbox.south} AND {bbox.north} AND lon BETWEEN {bbox.west} AND {bbox.east}"
    for table in ("bronze.silo_daily", "ref.osm_power_points"):
        require_zero(f"{table} rows outside the study area", f"SELECT count(*) FROM {catalog}.{table} WHERE NOT ({inside})")

    silo = f"{catalog}.bronze.silo_daily"
    expected_days = f"datediff(DATE'{args.history_end}', DATE'{SILO_START}') + 1"
    require_zero(
        "silo_daily grid cells without every day in the history",
        f"SELECT count(*) FROM (SELECT grid_cell FROM {silo} GROUP BY grid_cell "
        f"HAVING count(DISTINCT date) != {expected_days} OR count(*) != {expected_days})",
    )
    require_zero(
        "silo_daily rows with missing or implausible weather",
        f"SELECT count(*) FROM {silo} WHERE max_temp IS NULL OR min_temp IS NULL OR daily_rain IS NULL "
        "OR radiation IS NULL OR max_temp NOT BETWEEN -10 AND 50 OR min_temp NOT BETWEEN -10 AND 50 "
        f"OR min_temp > max_temp + {SILO_MIN_MAX_TOLERANCE} OR daily_rain < 0 OR radiation < 0",
    )

    for area, (south, west, north, east) in AREAS.items():
        poles = scalar(
            f"SELECT count(*) FROM {catalog}.ref.osm_power_points WHERE power = 'pole' "
            f"AND lat BETWEEN {south} AND {north} AND lon BETWEEN {west} AND {east}"
        )
        print(f"Poles in {area}: {poles:,}")
        if poles < MIN_POLES_PER_AREA:
            failures.append(f"{area} has {poles:,} poles, expected at least {MIN_POLES_PER_AREA:,}")

    require_zero(
        "Victorian postal areas without solar data",
        f"SELECT count(*) FROM {catalog}.ref.postal_area p "
        f"LEFT ANTI JOIN {catalog}.ref.postcode_solar s ON p.postcode = s.postcode "
        f"WHERE p.postcode BETWEEN '3000' AND '3999' AND p.postcode NOT IN ({', '.join(repr(code) for code in POSTCODES_WITHOUT_SOLAR)})",
    )
    latest_solar = scalar(f"SELECT max(month) FROM {catalog}.ref.postcode_solar")
    print(f"postcode_solar latest month: {latest_solar}")
    if latest_solar.year < args.history_end.year:
        failures.append(f"postcode_solar ends {latest_solar}, too old for history end {args.history_end}")

    require_zero(
        "load shape categories without the expected customers",
        f"SELECT 2 - count(*) FROM (SELECT category FROM {catalog}.ref.load_profile_shapes "
        "WHERE category IN ('general_consumption', 'gross_generation') "
        "GROUP BY category HAVING count(DISTINCT customer_id) = 300)",
    )
    require_zero(
        "load shape half-hours outside 0 to 47",
        f"SELECT count(*) FROM {catalog}.ref.load_profile_shapes WHERE half_hour NOT BETWEEN 0 AND 47",
    )
    require_zero(
        "geometry rows with an empty WKT",
        f"SELECT (SELECT count(*) FROM {catalog}.ref.bushfire_prone_area WHERE wkt IS NULL OR wkt = '') "
        f"+ (SELECT count(*) FROM {catalog}.ref.postal_area WHERE wkt IS NULL OR wkt = '') "
        f"+ (SELECT count(*) FROM {catalog}.ref.coastline WHERE wkt IS NULL OR wkt = '')",
    )

    if failures:
        raise RuntimeError("Ingestion checks failed:\n" + "\n".join(failures))


if __name__ == "__main__":
    main()
