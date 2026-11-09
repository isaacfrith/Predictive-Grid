-- Every Transformer, current or past, with its state worked out from its Work Events.
--
-- A Replacement logged in the app opens a new Transformer on the same Pole with the same kVA and phases (Q37).
-- A Fault or a Replacement with a failure mode is a Failure, withdrawn if a later Repair returns the Transformer
-- to service (Q19, Q36). A Failure with no Replacement leaves the Transformer Failed Awaiting Replacement.
CREATE OR REFRESH MATERIALIZED VIEW transformer (
  CONSTRAINT one_row_per_transformer EXPECT (transformer_id IS NOT NULL) ON VIOLATION FAIL UPDATE,
  CONSTRAINT located EXPECT (pole_id IS NOT NULL AND network_owner IS NOT NULL) ON VIOLATION FAIL UPDATE
)
COMMENT 'Transformers with their current status, Failure and latest Condition Rating'
AS
WITH register AS (
  SELECT
    transformer_id, network_owner, feeder_id, pole_id, lat, lon, postcode,
    CAST(kva_rating AS INT) AS kva_rating, CAST(phases AS INT) AS phases, manufacturer, install_date, oil_type,
    has_surge_arrestor, coastal_distance_km, bushfire_zone, 'register' AS origin
  FROM bronze.transformer_asset
),
-- Attributes that belong to the Pole position, so they carry over to a new Transformer.
position AS (
  SELECT
    pole_id, any_value(network_owner) AS network_owner, any_value(feeder_id) AS feeder_id, any_value(lat) AS lat,
    any_value(lon) AS lon, any_value(postcode) AS postcode, any_value(kva_rating) AS kva_rating,
    any_value(phases) AS phases, any_value(coastal_distance_km) AS coastal_distance_km,
    any_value(bushfire_zone) AS bushfire_zone
  FROM register
  GROUP BY pole_id
),
app_installed AS (
  SELECT
    e.replaced_with_transformer_id AS transformer_id, p.network_owner, p.feeder_id, p.pole_id, p.lat, p.lon,
    p.postcode, p.kva_rating, p.phases, coalesce(e.new_manufacturer, 'Unknown') AS manufacturer,
    to_date(e.event_ts) AS install_date, 'unknown' AS oil_type, true AS has_surge_arrestor,
    p.coastal_distance_km, p.bushfire_zone, 'app' AS origin
  FROM work_event e
  -- The old Transformer's Pole from the register; the event's Pole only for one the app itself installed.
  LEFT JOIN register replaced ON replaced.transformer_id = e.transformer_id
  JOIN position p ON p.pole_id = coalesce(replaced.pole_id, e.pole_id)
  LEFT ANTI JOIN register r ON r.transformer_id = e.replaced_with_transformer_id
  WHERE e.event_type = 'replacement' AND e.source != 'history'
),
units AS (
  SELECT * FROM register
  UNION ALL
  SELECT * FROM app_installed
),
events AS (
  SELECT
    *,
    event_type = 'fault' OR (event_type = 'replacement' AND failure_mode IS NOT NULL) AS is_failure,
    max(IF(event_type = 'repair', event_ts, NULL)) OVER (PARTITION BY transformer_id) AS last_repair_ts
  FROM work_event
),
history AS (
  SELECT
    transformer_id,
    max_by(replaced_with_transformer_id, event_ts) FILTER (WHERE event_type = 'replacement') AS replaced_by_transformer_id,
    max(event_ts) FILTER (WHERE event_type = 'replacement') AS replaced_ts,
    min(event_ts) FILTER (WHERE is_failure AND (last_repair_ts IS NULL OR event_ts > last_repair_ts)) AS failure_ts,
    min_by(failure_mode, event_ts) FILTER (WHERE is_failure AND (last_repair_ts IS NULL OR event_ts > last_repair_ts)) AS failure_mode,
    max_by(overall_condition, event_ts) FILTER (WHERE overall_condition IS NOT NULL) AS latest_condition,
    max(event_ts) FILTER (WHERE overall_condition IS NOT NULL) AS latest_condition_ts,
    max(event_ts) FILTER (WHERE event_type = 'inspection') AS last_inspection_ts,
    count(*) FILTER (WHERE event_type = 'repair') AS repair_count
  FROM events
  GROUP BY transformer_id
)
SELECT
  u.*,
  CASE
    WHEN h.replaced_ts IS NOT NULL THEN 'decommissioned'
    WHEN h.failure_ts IS NOT NULL THEN 'failed_awaiting_replacement'
    ELSE 'in_service'
  END AS status,
  to_date(h.replaced_ts) AS decommission_date,
  h.replaced_by_transformer_id,
  h.failure_ts IS NOT NULL AS failed,
  to_date(h.failure_ts) AS failure_date,
  h.failure_mode,
  CAST(h.latest_condition AS INT) AS latest_condition,
  to_date(h.latest_condition_ts) AS latest_condition_date,
  to_date(h.last_inspection_ts) AS last_inspection_date,
  coalesce(h.repair_count, 0) AS repair_count
FROM units u
LEFT JOIN history h USING (transformer_id);
