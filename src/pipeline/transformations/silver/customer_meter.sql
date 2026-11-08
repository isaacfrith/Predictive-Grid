CREATE OR REFRESH MATERIALIZED VIEW customer_meter
COMMENT 'Customer meters on each in-service transformer, with solar and EV adoption'
AS SELECT meter_id, transformer_id, customer_type, solar_kw, ev_flag, CAST(ev_from_date AS DATE) AS ev_from_date
FROM bronze.customer_meter;
