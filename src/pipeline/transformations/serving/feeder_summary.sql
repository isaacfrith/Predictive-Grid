-- Average Risk is over scored in-service Transformers. Setup creates ml.predictions empty, so it's null until the first scoring run.
CREATE OR REFRESH MATERIALIZED VIEW serving.feeder_summary
COMMENT 'Transformer, Pole and Span condition per Feeder. Admin only'
AS
WITH transformers AS (
  SELECT
    feeder_id,
    count(*) FILTER (WHERE status = 'in_service') AS transformers_in_service,
    count(*) FILTER (WHERE status = 'failed_awaiting_replacement') AS failed_awaiting_replacement,
    count(*) FILTER (WHERE failed AND failure_date > add_months(current_date(), -12)) AS failures_last_12_months,
    count(*) FILTER (WHERE status = 'in_service' AND latest_condition >= 4) AS in_service_rated_4_or_5,
    round(avg(datediff(current_date(), install_date) / 365.25) FILTER (WHERE status = 'in_service'), 1)
      AS mean_in_service_age_years,
    round(avg(p.p_fail_12m) FILTER (WHERE status = 'in_service'), 4) AS mean_in_service_risk
  FROM transformer
  LEFT JOIN ml.predictions p USING (transformer_id)
  GROUP BY feeder_id
),
poles AS (
  SELECT
    feeder_id, count(*) AS poles,
    count(*) FILTER (WHERE replace_status = 'replace') AS poles_replace,
    count(*) FILTER (WHERE replace_status = 'monitor') AS poles_monitor
  FROM pole
  GROUP BY feeder_id
),
spans AS (
  SELECT
    feeder_id, count(*) AS spans, round(sum(length_m) / 1000, 1) AS span_km,
    count(*) FILTER (WHERE replace_status = 'replace') AS spans_replace,
    count(*) FILTER (WHERE replace_status = 'monitor') AS spans_monitor
  FROM line_span
  GROUP BY feeder_id
)
SELECT f.feeder_id, f.network_owner, f.zone_substation, f.urban_rural, f.voltage_kv, t.* EXCEPT (feeder_id),
       p.* EXCEPT (feeder_id), s.* EXCEPT (feeder_id)
FROM feeder f
LEFT JOIN transformers t USING (feeder_id)
LEFT JOIN poles p USING (feeder_id)
LEFT JOIN spans s USING (feeder_id);
