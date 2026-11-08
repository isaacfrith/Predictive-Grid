CREATE OR REFRESH MATERIALIZED VIEW pole (
  CONSTRAINT known_status EXPECT (replace_status IN ('ok', 'monitor', 'replace')) ON VIOLATION FAIL UPDATE
)
COMMENT 'Real OSM pole locations with a synthetic, rule-based Replace Status'
AS SELECT
  pole_id, osm_id, lat, lon, network_owner, feeder_id, postcode, coastal_distance_km, bushfire_zone,
  CAST(install_year AS INT) AS install_year, condition_score, replace_status, status_reason
FROM bronze.pole;
