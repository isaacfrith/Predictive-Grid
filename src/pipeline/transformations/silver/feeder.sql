CREATE OR REFRESH MATERIALIZED VIEW feeder (
  CONSTRAINT has_owner EXPECT (network_owner IS NOT NULL) ON VIOLATION FAIL UPDATE
)
COMMENT 'Synthetic feeders'
AS SELECT feeder_id, network_owner, zone_substation, urban_rural, CAST(voltage_kv AS INT) AS voltage_kv
FROM bronze.feeder;
