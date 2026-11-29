#!/usr/bin/env bash
# Default Storage catalogs can't be created by the bundle's catalog resource, only through SQL.
# A metastore without a storage root needs a managed location instead, passed as the second argument.
set -euo pipefail

catalog="$1"
location="${2:-}"
managed_location=""
if [[ -n "$location" ]]; then
  managed_location="MANAGED LOCATION '${location}'"
fi
databricks experimental aitools tools query \
  "CREATE CATALOG IF NOT EXISTS \`${catalog}\` ${managed_location} COMMENT 'Predictive Grid demo. All operational data is synthetic.'"
