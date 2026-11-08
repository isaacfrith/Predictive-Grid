-- SILO interpolates min and max separately, so a few cool, wet days have min slightly above max.
CREATE OR REFRESH MATERIALIZED VIEW weather_daily (
  CONSTRAINT has_cell_and_date EXPECT (grid_cell IS NOT NULL AND date IS NOT NULL) ON VIOLATION DROP ROW,
  CONSTRAINT min_not_above_max EXPECT (min_temp <= max_temp) ON VIOLATION FAIL UPDATE
)
COMMENT 'Daily SILO weather per grid cell, with min and max put in order'
AS SELECT
  grid_cell,
  lat,
  lon,
  date,
  greatest(max_temp, min_temp) AS max_temp,
  least(max_temp, min_temp) AS min_temp,
  daily_rain,
  radiation
FROM bronze.silo_daily;
