CREATE OR REFRESH MATERIALIZED VIEW serving.network_owner
COMMENT 'Network Owners. Admin only'
AS SELECT * FROM network_owner;
