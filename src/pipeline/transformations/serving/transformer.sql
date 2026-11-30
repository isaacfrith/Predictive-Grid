-- Unfiltered and admin-only (docs/adr/0002), with the Champion's latest Risk.
-- Customers are counted per Pole, so a Transformer an app Replacement opens supplies its predecessor's customers.
-- A Pole with no meters (a synthetic unit that failed before the meters were drawn) is estimated from its kVA peers.
-- Replace Status (Q33): replace if critical, rated 5 or Failed Awaiting Replacement; monitor if high or rated 4.
CREATE OR REFRESH MATERIALIZED VIEW serving.transformer
COMMENT 'Unfiltered Transformers with Risk and Replace Status, for Lakebase sync and shares. Admin only'
AS SELECT
  t.*,
  f.zone_substation, f.urban_rural, f.voltage_kv,
  coalesce(c.customers, k.customers) AS customers,
  c.customers IS NULL AS customers_estimated,
  p.p_fail_12m, p.risk_rank, p.risk_percentile, p.risk_band, p.drivers, p.model_version, p.score_date,
  CASE
    WHEN t.status = 'decommissioned' THEN NULL
    WHEN t.status = 'failed_awaiting_replacement' OR p.risk_band = 'critical' OR t.latest_condition = 5 THEN 'replace'
    WHEN p.risk_band = 'high' OR t.latest_condition = 4 THEN 'monitor'
    ELSE 'ok'
  END AS replace_status
FROM transformer t
JOIN feeder f USING (feeder_id, network_owner)
LEFT JOIN ml.predictions p USING (transformer_id)
LEFT JOIN (
  SELECT supplying.pole_id, count(*) AS customers
  FROM customer_meter m
  JOIN transformer supplying USING (transformer_id)
  GROUP BY supplying.pole_id
) c ON c.pole_id = t.pole_id
LEFT JOIN (
  SELECT supplying.kva_rating, CAST(median(count(*)) OVER (PARTITION BY supplying.kva_rating) AS BIGINT) AS customers
  FROM customer_meter m
  JOIN transformer supplying USING (transformer_id)
  GROUP BY supplying.kva_rating, supplying.transformer_id
  QUALIFY row_number() OVER (PARTITION BY supplying.kva_rating ORDER BY supplying.transformer_id) = 1
) k ON k.kva_rating = t.kva_rating;
