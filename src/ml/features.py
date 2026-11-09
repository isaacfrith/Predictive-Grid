"""Build model features as known at each snapshot, for training history and for current scoring.

Load, weather and storms use the trailing 12 months to the snapshot month. Work Events count only
once entered, so a late entry can't leak back. Scoring uses load and weather up to history_end
and app events up to now.
"""

import numpy as np
import pandas as pd
from pyspark.sql import SparkSession
from scipy.spatial import cKDTree

from ml_common import parse_args

KM_PER_DEGREE_LAT = 111.0
KM_PER_DEGREE_LON = 111.0 * np.cos(np.radians(38.2))
HOT_DAY_C = 35.0


def nearest_cells(spark: SparkSession, c: str) -> None:
    cells = spark.sql(f"SELECT DISTINCT grid_cell, lat, lon FROM {c}.silver.weather_daily").toPandas()
    poles = spark.sql(f"SELECT DISTINCT pole_id, lat, lon FROM {c}.silver.transformer").toPandas()

    def km(frame: pd.DataFrame) -> np.ndarray:
        return np.column_stack([frame["lon"] * KM_PER_DEGREE_LON, frame["lat"] * KM_PER_DEGREE_LAT])

    nearest = cKDTree(km(cells)).query(km(poles))[1]
    mapping = pd.DataFrame({"pole_id": poles["pole_id"], "grid_cell": cells["grid_cell"].to_numpy()[nearest]})
    spark.createDataFrame(mapping).createOrReplaceTempView("pole_cell")


def monthly_inputs(spark: SparkSession, c: str) -> None:
    """Trailing 12-month load, weather and storm summaries per month."""
    spark.sql(
        f"""
        CREATE OR REPLACE TEMP VIEW load_monthly AS
        WITH months AS (
          SELECT transformer_id, trunc(date, 'MM') AS month, count(*) AS days,
                 max(peak_load_factor) AS peak_max, sum(peak_load_factor) AS peak_sum,
                 sum(hours_over_nameplate) AS over_hours, sum(reverse_flow_hours) AS reverse_hours
          FROM {c}.silver.transformer_load_daily GROUP BY 1, 2
        ),
        trailing AS (
          SELECT
            transformer_id, month,
            sum(days) OVER w12 AS days_12m,
            max(peak_max) OVER w12 AS peak_load_factor_max_12m,
            sum(peak_sum) OVER w12 AS peak_sum_12m,
            sum(over_hours) OVER w12 AS over_12m,
            sum(reverse_hours) OVER w12 AS reverse_12m,
            sum(peak_sum) OVER wall / sum(days) OVER wall AS peak_load_factor_mean_all
          FROM months
          WINDOW w12 AS (PARTITION BY transformer_id ORDER BY month ROWS BETWEEN 11 PRECEDING AND CURRENT ROW),
                 wall AS (PARTITION BY transformer_id ORDER BY month ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
        )
        SELECT
          transformer_id, month, peak_load_factor_max_12m, peak_load_factor_mean_all,
          peak_sum_12m / days_12m AS peak_load_factor_mean_12m,
          over_12m * 365.25 / days_12m AS hours_over_nameplate_12m,
          reverse_12m * 365.25 / days_12m AS reverse_flow_hours_12m
        FROM trailing
        """
    )
    spark.sql(
        f"""
        CREATE OR REPLACE TEMP VIEW weather_monthly AS
        WITH months AS (
          SELECT grid_cell, trunc(date, 'MM') AS month, count(*) AS days,
                 count_if(max_temp >= {HOT_DAY_C}) AS hot_days, sum(max_temp) AS max_temp_sum, sum(daily_rain) AS rain
          FROM {c}.silver.weather_daily GROUP BY 1, 2
        )
        SELECT
          grid_cell, month,
          sum(hot_days) OVER w12 AS hot_days_12m,
          sum(max_temp_sum) OVER w12 / sum(days) OVER w12 AS mean_max_temp_12m,
          sum(rain) OVER w12 AS rain_mm_12m
        FROM months
        WINDOW w12 AS (PARTITION BY grid_cell ORDER BY month ROWS BETWEEN 11 PRECEDING AND CURRENT ROW)
        """
    )
    spark.sql(
        f"""
        CREATE OR REPLACE TEMP VIEW storm_monthly AS
        WITH months AS (
          SELECT w.grid_cell, w.month, count(s.date) AS storm_days
          FROM (SELECT DISTINCT grid_cell, trunc(date, 'MM') AS month FROM {c}.silver.weather_daily) w
          LEFT JOIN {c}.silver.storm_day s ON s.grid_cell = w.grid_cell AND trunc(s.date, 'MM') = w.month
          GROUP BY 1, 2
        )
        SELECT grid_cell, month,
               sum(storm_days) OVER (PARTITION BY grid_cell ORDER BY month ROWS BETWEEN 11 PRECEDING AND CURRENT ROW)
                 AS storm_days_12m
        FROM months
        """
    )


def build(spark: SparkSession, c: str, snapshots: str) -> "DataFrame":
    """Features for a view of (transformer_id, snapshot_date, age_date, events_as_of)."""
    return spark.sql(
        f"""
        WITH events AS (
          SELECT s.transformer_id, s.snapshot_date,
                 max_by(e.overall_condition, e.event_ts) FILTER (WHERE e.overall_condition IS NOT NULL) AS latest_condition,
                 max_by(e.bushing_condition, e.event_ts) FILTER (WHERE e.bushing_condition IS NOT NULL) AS latest_bushing,
                 max_by(e.tank_corrosion, e.event_ts) FILTER (WHERE e.tank_corrosion IS NOT NULL) AS latest_tank_corrosion,
                 max_by(CAST(e.oil_leak AS INT), e.event_ts) FILTER (WHERE e.oil_leak IS NOT NULL) AS latest_oil_leak,
                 max(e.event_ts) FILTER (WHERE e.event_type = 'inspection') AS last_inspection_ts,
                 count_if(e.overall_condition >= 4 AND e.event_ts > s.events_as_of - INTERVAL 24 MONTHS) AS poor_inspections_24m,
                 count_if(e.event_type = 'repair') AS repairs
          FROM {snapshots} s
          JOIN {c}.silver.work_event e ON e.transformer_id = s.transformer_id AND e.entered_at <= s.events_as_of
          GROUP BY 1, 2
        ),
        meters AS (
          SELECT t.pole_id, m.ev_from_date, m.customer_type, m.solar_kw
          FROM {c}.silver.customer_meter m JOIN {c}.silver.transformer t USING (transformer_id)
        ),
        pole_meters AS (
          SELECT s.transformer_id, s.snapshot_date, count(*) AS meters,
                 count_if(m.customer_type = 'commercial') AS commercial_meters, sum(m.solar_kw) AS solar_kw,
                 count_if(m.ev_from_date <= s.snapshot_date) AS ev_meters
          FROM {snapshots} s
          JOIN {c}.silver.transformer t USING (transformer_id)
          JOIN meters m ON m.pole_id = t.pole_id
          GROUP BY 1, 2
        )
        SELECT
          s.transformer_id, s.snapshot_date, s.age_date, s.events_as_of,
          datediff(s.age_date, t.install_date) / 365.25 AS age_years,
          year(t.install_date) AS install_year,
          t.kva_rating, t.phases, CAST(t.has_surge_arrestor AS INT) AS has_surge_arrestor, t.coastal_distance_km,
          CAST(t.bushfire_zone AS INT) AS bushfire_zone, CAST(f.urban_rural = 'rural' AS INT) AS rural,
          t.manufacturer, t.oil_type,
          l.peak_load_factor_max_12m, l.peak_load_factor_mean_12m, l.peak_load_factor_mean_all,
          l.hours_over_nameplate_12m, l.reverse_flow_hours_12m,
          w.hot_days_12m, w.mean_max_temp_12m, w.rain_mm_12m, st.storm_days_12m,
          coalesce(pm.meters, 0) AS meters, coalesce(pm.commercial_meters, 0) AS commercial_meters,
          coalesce(pm.solar_kw, 0) AS solar_kw, coalesce(pm.ev_meters, 0) AS ev_meters,
          e.latest_condition, e.latest_bushing, e.latest_tank_corrosion, e.latest_oil_leak,
          months_between(s.events_as_of, e.last_inspection_ts) AS months_since_inspection,
          coalesce(e.poor_inspections_24m, 0) AS poor_inspections_24m, coalesce(e.repairs, 0) AS repairs
        FROM {snapshots} s
        JOIN {c}.silver.transformer t USING (transformer_id)
        JOIN {c}.silver.feeder f ON f.feeder_id = t.feeder_id
        JOIN pole_cell pc ON pc.pole_id = t.pole_id
        LEFT JOIN load_monthly l ON l.transformer_id = s.transformer_id AND l.month = trunc(s.snapshot_date, 'MM')
        LEFT JOIN weather_monthly w ON w.grid_cell = pc.grid_cell AND w.month = trunc(s.snapshot_date, 'MM')
        LEFT JOIN storm_monthly st ON st.grid_cell = pc.grid_cell AND st.month = trunc(s.snapshot_date, 'MM')
        LEFT JOIN events e ON e.transformer_id = s.transformer_id AND e.snapshot_date = s.snapshot_date
        LEFT JOIN pole_meters pm ON pm.transformer_id = s.transformer_id AND pm.snapshot_date = s.snapshot_date
        """
    )


def save(frame, table: str) -> None:
    frame.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(table)


def main() -> None:
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    c = args.catalog
    nearest_cells(spark, c)
    monthly_inputs(spark, c)

    # Month-end snapshots of every Transformer in service on that day, as the generator's history allows.
    spark.sql(
        f"""
        CREATE OR REPLACE TEMP VIEW monthly_snapshots AS
        SELECT t.transformer_id, m.snapshot_date, m.snapshot_date AS age_date,
               CAST(m.snapshot_date + INTERVAL 1 DAY AS TIMESTAMP) - INTERVAL 1 SECOND AS events_as_of
        FROM {c}.silver.transformer t
        JOIN (
          SELECT last_day(month) AS snapshot_date
          FROM (SELECT explode(sequence(DATE'2021-07-01', DATE'{args.history_end}', INTERVAL 1 MONTH)) AS month)
        ) m
          ON t.install_date <= m.snapshot_date
         AND coalesce(t.failure_date, t.decommission_date, DATE'9999-12-31') > m.snapshot_date
        """
    )
    save(build(spark, c, "monthly_snapshots"), args.table("ml.transformer_features_monthly"))

    spark.sql(
        f"""
        CREATE OR REPLACE TEMP VIEW current_snapshots AS
        SELECT transformer_id, DATE'{args.history_end}' AS snapshot_date, current_date() AS age_date,
               current_timestamp() AS events_as_of
        FROM {c}.silver.transformer WHERE status = 'in_service'
        """
    )
    save(build(spark, c, "current_snapshots"), args.table("ml.transformer_features_current"))
    for name in ("ml.transformer_features_monthly", "ml.transformer_features_current"):
        print(f"{name}: {spark.table(args.table(name)).count():,} rows")


if __name__ == "__main__":
    main()
