CREATE OR REFRESH MATERIALIZED VIEW network_owner
COMMENT 'Fictional Network Owners and their regions'
AS SELECT network_owner, display_name, region_polygon_wkt
FROM bronze.network_owner;
