# Predictive Grid

Predicting which pole-top transformers fail next, then planning which ones crews get to first.

10,000 synthetic transformers sit on real, publicly mapped poles around Port Phillip Bay. A survival model ranks them by 12-month failure risk. Crews log inspections in a small app, and those records go back into the next model. OR-Tools then plans a week of crew routes, weighted by risk × the customers who'd lose power.

It all runs on Databricks and deploys from one Asset Bundle.

![Plan page: three crews' routes around Port Phillip Bay](docs/images/plan.png)

## What's real and what isn't

| Real, public data | Synthetic |
|---|---|
| 33,623 pole locations (OpenStreetMap) | 10,000 transformers on those poles |
| Daily weather grids (SILO) | Feeders, spans and 3 fictional network owners |
| Rooftop solar by postcode (CER) | Ageing, faults, repairs and 14,364 work events, with typos and duplicates left in |
| Bushfire prone areas (DataVic) | A **bad batch**: Voltaris units from 2008–10 with a 4× failure hazard |
| Household load profiles (Ausgrid), postal areas (ABS) | |

The generator writes its answer key (true hazards and their causes) to a `truth` schema. A test fails if the model code ever reads it, so the model has to find the bad batch on its own. Failure rates are deliberately higher than published evidence so the signal shows up in a demo-sized fleet ([ADR 0005](docs/adr/0005-synthetic-signal-tuned-above-evidence.md)).

## How it works

![Deployment architecture](docs/images/architecture.png)

1. **Ingest and generate.** Serverless jobs pull the public data and generate the fleet, its load and its work history into `bronze`.
2. **Clean and serve.** A Lakeflow declarative pipeline builds `silver`, an unfiltered `serving` layer, and `gold` tables with a row filter per network owner.
3. **Predict.** Monthly feature snapshots (load, heat ageing, storms, age, inspection history) train an XGBoost survival model, registered in MLflow with `@champion` and `@challenger` aliases. Scoring writes each transformer's 12-month Risk, its fleet rank and its SHAP drivers.
4. **Serve the app.** Snapshot-synced tables carry `serving` into Lakebase (Postgres), so the app never waits on a SQL warehouse.
5. **Inspect.** A Databricks App (FastAPI) lets a crew find a transformer, see why it's at risk and log what they found. Saves land in Lakebase in seconds as append-only versions, and a job copies them to `bronze` within about 2 minutes.
6. **Learn.** Replayed field records train a Challenger. Both models are scored on the same held-out year, and a person decides whether to promote it.
7. **Plan.** The Plan page picks failed and critical transformers, takes crews per depot and working days, and solves a vehicle routing problem with optional stops in OR-Tools.

| Asset Detail | Log Work | Network Map |
|---|---|---|
| ![Asset Detail](docs/images/asset-detail.png) | ![Log Work](docs/images/log-work.png) | ![Network Map](docs/images/network-map.png) |

## Results

On a held-out year, the first model (Champion v1) scores an AUC of 0.76, and its riskiest 10% hold 32% of the failures. These numbers only show that it finds patterns in data I generated. They say nothing about real networks.

The retrain is the point of the loop. I held 25 recent bad-batch fault records back from the first training run, then replayed them through the app's write path and trained a Challenger (v2). Both models are scored on the same held-out window:

| | Champion v1 | Challenger v2 |
|---|---|---|
| Bad batch risk against its peers | 1.3× | 4.3× |
| Bad batch units in the riskiest 10% | 5 | 116 |
| AUC | 0.715 | 0.726 |

927 of 953 bad-batch units moved up the ranking. Overall AUC barely moved: the new records taught the model the batch, not a better model across the board.

For 3 crews over 5 days, the Plan covers 29% of the outage risk across 201 failed or critical transformers, in 15 stops.

## Limitations

- The network, failures and owners are synthetic, and failure rates are tuned above published evidence.
- Travel times are straight-line distance × 1.3 at 40 km/h. Trips between the Bellarine and the east of the bay go around via the West Gate, but there's no road network.
- The photo defect tagger (Llama 4 Maverick on Model Serving) found 6 of 7 defects in test photos and invented 2 more, so crews confirm tags before saving.
- Turning spoken notes into a filled-in form is on hold, so voice only fills the notes box.

## Repo layout

| Path | What's there |
|---|---|
| `databricks.yml`, `resources/` | The bundle: jobs, pipeline, schemas, Lakebase project and synced tables, the app |
| `src/ingest/` | Public data ingestion (OSM, SILO, CER, DataVic, Ausgrid, ABS) |
| `src/synth/` | Fleet, load, ageing, failure and work history generator |
| `src/pipeline/` | Pipeline SQL (bronze → silver → serving → gold), setup and data checks |
| `src/ml/` | Features, training, scoring, comparison and promotion |
| `src/lakebase/` | Postgres setup, sync, write-back to bronze and replay |
| `app/field_app/` | The FastAPI app, its screens and the OR-Tools planner |
| `tests/` | pytest suite, including API tests against a real Postgres 17 container |
| `docs/` | Design decisions and ADRs |

## Deploy

You need a Databricks workspace with serverless compute and Lakebase, and the Databricks CLI.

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

A full build takes roughly 1.5 to 2 hours of serverless task time.

## Test

```bash
uv run --no-project --python 3.12 --with pytest --with pandas --with openpyxl --with pyshp --with shapely --with requests --with fsspec --with xarray --with h5netcdf --with h5py --with scipy --with pyarrow --with xgboost --with lifelines --with scikit-learn --with mlflow-skinny --with pyspark --with databricks-sdk --with fastapi --with httpx --with python-multipart --with "psycopg[binary]" --with "testcontainers[postgres]" --with ortools pytest tests
```

The field app's API tests start a throwaway Postgres 17 container, so they need Docker running; without it they skip.

## Docs

- [Design decisions](docs/design-decisions.md): every decision, phase results and data licences
- [Architecture decision records](docs/adr/)
- [Glossary](GLOSSARY.md)

## Data and licences

SILO, CER, DataVic and ABS data are CC BY 4.0. OpenStreetMap data is © OpenStreetMap contributors under the ODbL. The Ausgrid solar home data has no explicit licence. This repo contains code only. The data is downloaded when the jobs run.
