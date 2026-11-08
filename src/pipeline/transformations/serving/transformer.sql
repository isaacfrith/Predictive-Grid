-- Unfiltered and admin-only (docs/adr/0002). Risk scores join on in phase 4.
CREATE OR REFRESH MATERIALIZED VIEW serving.transformer
COMMENT 'Unfiltered Transformers for Lakebase sync and shares. Admin only'
AS SELECT t.*, f.zone_substation, f.urban_rural, f.voltage_kv
FROM transformer t
JOIN feeder f USING (feeder_id, network_owner);
