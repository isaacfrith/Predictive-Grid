-- Unfiltered and admin-only (docs/adr/0002), with the Champion's latest Risk.
-- Replace Status (Q33): replace if critical, rated 5 or Failed Awaiting Replacement; monitor if high or rated 4.
CREATE OR REFRESH MATERIALIZED VIEW serving.transformer
COMMENT 'Unfiltered Transformers with Risk and Replace Status, for Lakebase sync and shares. Admin only'
AS SELECT
  t.*,
  f.zone_substation, f.urban_rural, f.voltage_kv,
  p.p_fail_12m, p.risk_rank, p.risk_percentile, p.risk_band, p.drivers, p.model_version, p.score_date,
  CASE
    WHEN t.status = 'decommissioned' THEN NULL
    WHEN t.status = 'failed_awaiting_replacement' OR p.risk_band = 'critical' OR t.latest_condition = 5 THEN 'replace'
    WHEN p.risk_band = 'high' OR t.latest_condition = 4 THEN 'monitor'
    ELSE 'ok'
  END AS replace_status
FROM transformer t
JOIN feeder f USING (feeder_id, network_owner)
LEFT JOIN ml.predictions p USING (transformer_id);
