#!/usr/bin/env bash
# Default Storage catalogs can't be created by the bundle's catalog resource, only through SQL.
set -euo pipefail

catalog="$1"
databricks experimental aitools tools query \
  "CREATE CATALOG IF NOT EXISTS \`${catalog}\` COMMENT 'Predictive Grid demo. All operational data is synthetic.'"
