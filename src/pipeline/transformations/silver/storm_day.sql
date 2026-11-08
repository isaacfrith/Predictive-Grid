CREATE OR REFRESH MATERIALIZED VIEW storm_day
COMMENT 'Synthetic storm days per weather grid cell. No free lightning source covers the study area'
AS SELECT date, grid_cell, lightning_intensity
FROM bronze.storm_day;
