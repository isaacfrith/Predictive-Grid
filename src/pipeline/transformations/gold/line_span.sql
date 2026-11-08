-- Filtered by the demo persona, which simulates an owner's view and secures nothing (docs/adr/0003).
CREATE OR REFRESH MATERIALIZED VIEW gold.line_span
WITH ROW FILTER ${catalog}.ref.owner_visible ON (network_owner)
COMMENT 'Persona-filtered line spans for owner views'
AS SELECT * FROM serving.line_span;
