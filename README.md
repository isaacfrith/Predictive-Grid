# Predictive Grid

A Databricks demo that predicts which pole-mounted distribution transformers will fail, using field work records that feed back into the model. All operational data and network owners are fictional.

## Deploy

```bash
export DATABRICKS_CONFIG_PROFILE=<profile>
databricks bundle validate --strict -t demo
databricks bundle deploy -t demo
```

The deploy creates the catalog through SQL first, because Default Storage catalogs can't be created by the bundle's catalog resource.
If the metastore has no storage root, set `catalog_location` to a path under an external location, for example in `.databricks/bundle/demo/variable-overrides.json`.

### First build in a new workspace

The Lakebase synced tables copy tables that only exist after the pipeline and training have run, so the first build deploys in two stages:

1. Deploy with `postgres_synced_tables` removed from `resources/lakebase.yml` (a local edit, not committed).
2. Upload the OSM snapshot with `scripts/fetch_osm_snapshot.sh`, because serverless often can't reach Overpass. Create `/Volumes/<catalog>/bronze/raw_files/osm` first.
3. Run `ingest_public`, then `synth_generate`.
4. Run `refresh` with only `setup`, `pipeline` and `checks`, then `ml_train` without `sync`.
5. Restore `resources/lakebase.yml`, deploy again, and run `refresh` with only `pg_setup` and `sync`.
6. Start the app with `databricks bundle run field_app`.

## Test

```bash
uv run --no-project --python 3.12 --with pytest --with pandas --with openpyxl --with pyshp --with shapely --with requests --with fsspec --with xarray --with h5netcdf --with h5py --with scipy --with pyarrow --with xgboost --with lifelines --with scikit-learn --with mlflow-skinny --with pyspark --with databricks-sdk --with fastapi --with httpx --with python-multipart --with "psycopg[binary]" --with "testcontainers[postgres]" --with ortools pytest tests
```

The field app's API tests start a throwaway Postgres 17 container, so they need Docker running; without it they skip.

## Docs

- [Design decisions](docs/design-decisions.md)
- [Architecture decision records](docs/adr/)
- [Glossary](GLOSSARY.md)
