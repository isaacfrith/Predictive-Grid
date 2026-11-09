# Predictive Grid

A Databricks demo that predicts which pole-mounted distribution transformers will fail, using field work records that feed back into the model. All operational data and network owners are fictional.

## Deploy

```bash
export DATABRICKS_CONFIG_PROFILE=<profile>
databricks bundle validate --strict -t demo
databricks bundle deploy -t demo
```

The deploy creates the catalog through SQL first, because Default Storage catalogs can't be created by the bundle's catalog resource.

## Test

```bash
uv run --no-project --python 3.12 --with pytest --with pandas --with openpyxl --with pyshp --with shapely --with requests --with fsspec --with xarray --with h5netcdf --with h5py --with scipy --with pyarrow --with xgboost --with lifelines --with scikit-learn --with mlflow-skinny --with pyspark --with databricks-sdk --with fastapi --with httpx --with python-multipart --with "psycopg[binary]" --with "testcontainers[postgres]" pytest tests
```

The field app's API tests start a throwaway Postgres 17 container, so they need Docker running; without it they skip.

## Docs

- [Design decisions](docs/design-decisions.md)
- [Architecture decision records](docs/adr/)
- [Glossary](GLOSSARY.md)
