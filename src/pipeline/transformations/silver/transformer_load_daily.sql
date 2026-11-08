-- A view rather than a copy, as the table has about 19M rows and needs no cleaning.
CREATE VIEW transformer_load_daily
COMMENT 'Daily load per transformer, derived from half-hourly load that is never stored'
AS SELECT
  transformer_id, date,
  CAST(peak_kva AS DOUBLE) AS peak_kva,
  CAST(avg_kva AS DOUBLE) AS avg_kva,
  hours_over_nameplate,
  reverse_flow_hours,
  CAST(peak_load_factor AS DOUBLE) AS peak_load_factor
FROM bronze.transformer_load_daily;
