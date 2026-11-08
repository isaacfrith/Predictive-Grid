-- Filtered by the demo persona, which simulates an owner's view and secures nothing (docs/adr/0003).
CREATE OR REFRESH MATERIALIZED VIEW gold.transformer
WITH ROW FILTER ${catalog}.ref.owner_visible ON (network_owner)
COMMENT 'Persona-filtered transformers for owner views'
AS SELECT * FROM serving.transformer;
