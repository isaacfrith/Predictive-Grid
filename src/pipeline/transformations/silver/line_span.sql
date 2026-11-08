CREATE OR REFRESH MATERIALIZED VIEW line_span (
  CONSTRAINT known_status EXPECT (replace_status IN ('ok', 'monitor', 'replace')) ON VIOLATION FAIL UPDATE
)
COMMENT 'Spans inferred between nearby poles in a feeder, with a synthetic, rule-based Replace Status'
AS SELECT
  span_id, feeder_id, network_owner, from_pole_id, to_pole_id, length_m, wkt,
  CAST(install_year AS INT) AS install_year, condition_score, replace_status, status_reason
FROM bronze.line_span;
