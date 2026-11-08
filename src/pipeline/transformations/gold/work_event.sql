-- Filtered by the demo persona, which simulates an owner's view and secures nothing (docs/adr/0003).
CREATE OR REFRESH MATERIALIZED VIEW gold.work_event (
  event_id STRING,
  transformer_id STRING,
  network_owner STRING,
  pole_id STRING,
  event_ts TIMESTAMP,
  entered_at TIMESTAMP,
  updated_at TIMESTAMP,
  event_type STRING,
  crew_id STRING MASK ${catalog}.ref.mask_crew,
  oil_leak BOOLEAN,
  bushing_condition BIGINT,
  tank_corrosion BIGINT,
  arrestor_condition BIGINT,
  overall_condition BIGINT,
  failure_mode STRING,
  replaced_with_transformer_id STRING,
  notes STRING,
  source STRING
)
WITH ROW FILTER ${catalog}.ref.owner_visible ON (network_owner)
COMMENT 'Persona-filtered Work Events for owner views, with crews masked'
AS SELECT * FROM serving.work_event;
