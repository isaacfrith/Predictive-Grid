#!/usr/bin/env bash
# Fallback for when serverless can't reach Overpass: fetch the snapshot here and upload it for the osm task to parse.
# Usage: scripts/fetch_osm_snapshot.sh <catalog> <south,west,north,east>
set -euo pipefail

catalog="$1"
bbox="$2"
script_dir="$(cd "$(dirname "$0")" && pwd)"
snapshot="$(mktemp)"
trap 'rm -f "$snapshot"' EXIT

sed "s/{bbox}/${bbox}/g" "$script_dir/../src/ingest/osm_query.overpassql" |
  curl -sS --fail -m 240 -A 'predictive-grid-demo/1.0' --data-urlencode 'data@-' \
    https://overpass-api.de/api/interpreter -o "$snapshot"

databricks fs cp --overwrite "$snapshot" "dbfs:/Volumes/${catalog}/bronze/raw_files/osm/overpass.json"
