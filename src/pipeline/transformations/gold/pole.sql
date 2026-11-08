-- Filtered by the demo persona, which simulates an owner's view and secures nothing (docs/adr/0003).
CREATE OR REFRESH MATERIALIZED VIEW gold.pole
WITH ROW FILTER ${catalog}.ref.owner_visible ON (network_owner)
COMMENT 'Persona-filtered poles for owner views'
AS SELECT * FROM serving.pole;
