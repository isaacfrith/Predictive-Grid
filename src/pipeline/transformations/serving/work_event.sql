CREATE OR REFRESH MATERIALIZED VIEW serving.work_event
COMMENT 'Unfiltered Work Events for Lakebase sync and shares. Admin only'
AS SELECT
  e.event_id, e.transformer_id, t.network_owner, t.pole_id, e.event_ts, e.entered_at, e.updated_at, e.event_type,
  e.crew_id, e.oil_leak, e.bushing_condition, e.tank_corrosion, e.arrestor_condition, e.overall_condition,
  e.failure_mode, e.replaced_with_transformer_id, e.notes, e.source
FROM work_event e
JOIN transformer t USING (transformer_id);
