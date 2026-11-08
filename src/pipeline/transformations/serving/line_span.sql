CREATE OR REFRESH MATERIALIZED VIEW serving.line_span
COMMENT 'Unfiltered Spans. Admin only'
AS SELECT * FROM line_span;
