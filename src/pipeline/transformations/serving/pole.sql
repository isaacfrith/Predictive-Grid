CREATE OR REFRESH MATERIALIZED VIEW serving.pole
COMMENT 'Unfiltered Poles, with the Transformer currently on each one if any. Admin only'
AS SELECT p.*, t.transformer_id
FROM pole p
LEFT JOIN transformer t ON t.pole_id = p.pole_id AND t.status != 'decommissioned';
