# Design decisions

Record of the design grilling held on 2026-11-06 against the Transformer Predictive Maintenance POC build spec (dated 6 Nov 2026). Where this differs from that spec, this record wins.

**Status: confirmed by Isaac on 2026-11-06.**

Vocabulary is in [GLOSSARY.md](../GLOSSARY.md). The harder-to-reverse decisions are in [docs/adr/](./adr/).

## Interpreted answers

These two answers needed interpreting, and the readings were confirmed along with the design:

- **Q21, answered "admin only":** read as accepting the recommendation, with `serving` readable only by admins.
- **Q35, answered "just make it work on the laptop":** read as the Network Map being laptop-only, with the field screens staying mobile-first because voice capture runs on an iPhone.

## Decisions

"Rec" means the recommendation was accepted as asked.

### Platform and process

| # | Topic | Decision | Answer |
|---|---|---|---|
| Q1 | Workspace | Use the `DEFAULT` profile, `https://dbc-29206da5-d734.cloud.databricks.com`. | Rec |
| Q2 | Demo format | Live, presented by Isaac, on an iPhone, with a recorded backup of the retrain and voice steps. No fixed date. | Rec, iPhone instead of Android |
| Q10 | Build process | Use the installed plugin skills rather than installing the AI Dev Kit. The repo root is the bundle root. Stop for review after each phase, with commits on a feature branch. | Rec |
| Q11, Q15 | Naming | Predictive Grid in the UI. `predictive-grid` for the bundle, app and Lakebase project; `predictive_grid` for the catalog. | "call it predictive grid", then Rec |
| Q12 | Audience and terms | Build here for self-learning, keep it portable through bundle variables, and redeploy to a paid workspace before showing it to Zinfra or a network owner. | Rec |
| Q14 | Environments | Keep `dev` and `demo` targets but deploy only `demo`. All schedules paused, with the runbook triggering jobs. | Rec |
| Q17 | Delta Sharing | Build everything in this one workspace. Try the shares and an open recipient; if blocked, keep the SQL and mark the check unmet. | "just build it all in one workspace" |
| Q24 | Bundle scope | `engine: direct` with Beta `postgres_*` resources. Idempotent setup tasks for groups (if any), row filter functions, Postgres DDL, shares and native CDF. | Rec |

### Scope and geography

| # | Topic | Decision | Answer |
|---|---|---|---|
| Q7 | Timeline | `history_end` variable, set to the last month-end before the final bootstrap (2026-10-31 as of this record). The validation year moves with it. | Rec |
| Q27 | Study area | One bay-coast area of Melbourne instead of all Victoria. Still add ABS postal areas and a coastline source. Natural Earth was replaced by the OSM coastline in phase 1 because it was too coarse. Licences to be verified and added to the About page. | Changed by Isaac |
| Q30 | Area and owners | The whole rim of Port Phillip Bay, split into three fictional owners: `baycoast` (Port Melbourne to Frankston), `peninsula` (Mornington Peninsula), `bellarine` (Geelong, the Bellarine, the Surf Coast). These replace `northgrid` and `ranges_power`. | Rec |
| Q31 | Fleet size | 10,000 transformers, each on a real OSM pole, tested at 3,000 first. Replaces the 30,000 target and Q13's scale-up rule. The spec's "top up along lines" step is removed. | Rec |
| Q13 | Test-first and meter data | Test small and measure compute before scaling. About 20M stored meter reads (2 feeders, about 50 days). Checks scale with `fleet_size` at ±1%. | Rec, target replaced by Q31 |

### Data generation

| # | Topic | Decision | Answer |
|---|---|---|---|
| Q5 | Thermal ageing | Hazard uses `exp(β · z(aged_years given age))`, with β set so +1σ is about ×1.6. Pre-2021 ageing is backfilled from each unit's 2021–26 rate, plus noise. | Rec |
| Q6 | Failure rules | A replacement with a `failure_mode` is a failure; without one it's censored. Each replacement closes the old asset and opens a new `transformer_id` on the same pole. The fleet count means in-service units at the end of the history. Ratings run 1 (best) to 5 (worst). | Rec, plus manual entry |
| Q8 | Weather | Drop Open-Meteo. SILO gridded NetCDF from AWS is the only weather source, and `silo_api_email` is removed. | Rec |
| Q9 | Load | Compute fleet load per transformer from shared load shapes, without storing half-hourly data. Store meter-level reads for sample feeders only. | Rec, volumes reduced by Q13 |
| Q19 | Manual failure entry | The form supports `fault` directly, with `failure_mode` required (`unknown` allowed). A fault with no replacement marks the unit `failed_awaiting_replacement`, closes its lifetime as failed and removes it from scoring. A later replacement opens the new asset without counting a second failure. Voice and form follow the same rules. | Rec |
| Q36 | Repair after a Fault | The Transformer returns to service, the Failure is withdrawn, and the Fault counts as a prior repair. Only affects app events, since synthetic Faults are always followed by a Replacement. | Rec |
| Q37 | New Transformer after a Replacement | Same kVA, phases and Pole as the old one, installed on the event date, with an optional manufacturer on the form that defaults to `Unknown`. | Rec |
| Q20 | Failure rate | Failures 0.6–1.0% a year; all replacements no more than 1.5%. Disclosed on the About page and in the runbook as above the published evidence. | Rec |
| Q28 | Storms | Regional events covering nearby cells, averaging about 10–20 storm days per cell per year, favouring hot, wet days. | Rec |
| Q32 | Bad batch | About 1,000 Voltaris 2008–2010 units (10% of the fleet) at ×4. Revisit with the user if the shift is too faint. Replaces the sizes in Q3 and Q4. | Rec |

### Model

| # | Topic | Decision | Answer |
|---|---|---|---|
| Q4 | Batch reveal | `install_year` replaces `install_decade`, with no purpose-built batch flag. Test: the batch is the top-lift cohort among units under 25 years old and in the top three SHAP drivers within that group. Numbers to be confirmed on generated data. | Rec |
| Q18 | Model | XGBoost `survival:aft`, with `age_years` and a time-from-snapshot label, and a Cox baseline on a sample. Monthly feature table; training uses quarterly snapshots plus every snapshot from units that failed. | Rec |
| Q29 | Bands and summer | Fleet-wide percentile bands: low below 70, medium 70–90, high 90–98, critical top 2%. The retrain story shows `p_fail_12m` and rank. Genie answers "at risk this summer" as units currently high or critical, and says this is 12-month risk. | Rec |

### Serving, governance and write-back

| # | Topic | Decision | Answer |
|---|---|---|---|
| Q16 | Access | Isaac is the only user and can access everything: no invited logins and no `pg_*` groups. | "just let me access everything" |
| Q21 | Serving layer | Unfiltered, admin-only `serving` schema as the base for Lakebase sync and shares. Row filters and masks are declared in the pipeline. Snapshot sync. The "CDF on all gold tables" rule is dropped. | "admin only" (see above) |
| Q25 | Owner view | Filters and masks read one-row `ref.demo_persona` (`all` or an owner). Jobs read unfiltered tables. Not a security boundary. | Rec |
| Q22 | Write-back | Native Lakebase CDF if available, otherwise a watermark job. Append-only bronze with one row per event version. `silver.work_event` keeps the latest with `AUTO CDC`. Row filters stay downstream. | Rec |
| Q26 | Write-back trigger | If native CDF isn't available, saving an event starts `lakebase_to_bronze`, with concurrent saves queued into one run. Pipeline refresh stays a runbook step. | Rec |

### App and demo

| # | Topic | Decision | Answer |
|---|---|---|---|
| Q3 | Retrain story | Hold back recent batch fault records, replay them through the app's write path alongside the live event, and say so out loud. Start the retrain, then switch to a run finished beforehand. Compare both models on the same validation window. About 25 records, per Q32. | Rec |
| Q23 | Voice | iPhone Safari only, tap-to-start and tap-to-stop, editable transcript, typed notes through the same extraction. Device test first in phase 6. `bronze.audio` removed. | Rec |
| Q33 | Pole and line status | Add synthetic pole and span records with rule-based `ok`, `monitor` or `replace`, driven by age, coastal exposure and noise. Transformers remain the only modelled and logged assets. A transformer is "replace" if critical, rated 5 or `failed_awaiting_replacement`. | Rec (option B) |
| Q34 | Drawing lines | Spans connect nearby real poles within each feeder (minimum spanning tree with a maximum span length). Mapped lines at 66 kV and above are excluded. Banner: "Real public pole locations (OSM). Network, status and risk are synthetic." | Rec |
| Q35 | Network Map | New screen with clusters coloured by worst status when zoomed out, poles and transformers then spans as you zoom in, filters for owner, status and asset type, tap cards linking to Asset Detail and Log Work. Visible-area loading from Lakebase under 2 seconds. Laptop only. The owner filter is a convenience, not governance. | "just make it work on the laptop" (see above) |

## Spec fixes

Applied unless the user objects. None was objected to.

- **Training labels:** Censored at the split date, to avoid leaking validation-year outcomes.
- **`gold.feeder_summary`:** Average risk moves out of the pipeline, since it depends on scores that don't exist on the first run.
- **Dashboard:** `embed_credentials: false`, so row filters apply per viewer.
- **Work event volume:** Expected count is about 40–45k at the original 30,000-unit fleet, not 200k; it scales down with the fleet. No events are invented to reach a target.
- **Quarantine:** Bad rows are split out explicitly, since expectations don't route them to a table.
- **Phases:** All nine (0–8) are built; the spec says eight.
- **`ml.predictions_history`:** Backfilled by scoring the validation year during bootstrap, so the actual vs predicted chart isn't empty.
- **Scoring date:** Uses the latest load and weather snapshot up to `history_end`, plus app events up to now. `score_date` is the real run date.
- **Lineage:** Shown at table and column level from `bronze.app_work_event` onward. Unity Catalog doesn't trace an individual record, and the Lakebase hop may not appear.
- **"Within seconds":** Refers to the structured record in Lakebase. Reaching bronze keeps the 2-minute target.
- **`truth` isolation:** A test fails if `src/ml` references `truth.*`, because grants can't enforce it for a single admin user.
- **Secrets:** No secret scope unless something needs one.

## Changes to the acceptance list

- Fleet check becomes 10,000 ±1%.
- Public sources: SILO, DataVic, CER, OSM (including coastline), Ausgrid and ABS postal areas.
- The owner check runs through the persona. "Owners can't read `truth.*`" is removed.
- External Delta Sharing is best effort.
- The batch test is as in Q4.
- Network Map is added.

## Findings

From checks run on 2026-11-06.

**Workspace**

- Almost certainly Free Edition. This is inferred from its limits and what's installed; no API confirmed it.
- One 2X-Small warehouse. One `battery-box` app already counts toward the limit of 3.
- No Lakebase projects yet. The API responds, but creating one is the real test.
- Metastore Delta Sharing scope is `INTERNAL`. Workspace admins hold `CREATE_RECIPIENT` and `CREATE_SHARE`.
- Chat endpoints include `databricks-llama-4-maverick` and `databricks-gpt-oss-120b`. There's no Claude or GPT vision endpoint.

**[Free Edition limits](https://docs.databricks.com/aws/en/getting-started/free-edition-limitations)** (page updated 2026-10-18)

- No commercial use.
- Fair-use compute quota with no published number. Going over shuts compute down for the day, or in extreme cases the month.
- One warehouse, 5 concurrent job tasks, one active pipeline per type, one Lakebase project, up to 3 apps.
- Apps stop after 24 hours. No account console or SCIM.

**Internet access from serverless**

- SILO S3, SILO API, DataVic, CER, Open-Meteo and PyPI responded.
- Overpass timed out, though it worked from a laptop, so an OSM snapshot in the volume is the likely route.
- Ausgrid returned 404 on a guessed URL, so the correct URL still needs finding.

**OSM in the bay bounding box** (lat −38.55 to −37.85, lon 144.30 to 145.30, not clipped to the shore)

- 33,702 poles and about 140 transformers.
- `minor_line`: 669 km across 1,746 ways.
- `line`: 1,917 km, many of them 66–500 kV.

**Platform docs** (read 2026-11-06)

- Tables and materialized views with their own row filter can't be shared. Views can be shared, including to open recipients.
- Behaviour of row-filtered sources in synced tables is undocumented. Synced materialized views are effectively snapshot-only, which is inferred from community threads.
- Lakebase Change Data Feed is Public Preview with about a 15-second flush. It writes an append-only `lb_<table>_history` table, its destination catalog can't be on default storage, and it has no bundle resource.
- Published dashboards with embedded credentials query as the publisher. Non-embedded dashboards evaluate filters per viewer.
- Web Speech on iOS Safari is partial. It needs Siri enabled, may not work from a Home Screen app, and has reports of early stops and duplicated text. iOS Chrome is unverified.

**Failure rates**

Evidence is indirect: the Category Analysis RIN data itself wasn't retrieved. Rates calculated from AER business case documents:

| Source | Basis | Annual % |
|---|---|---|
| JEN | About 11 pole-type failures of 4,238 | 0.26 |
| Ergon | About 200 failures of 102,742 | 0.19 |
| Energex | 171 defects of 53,707 | 0.32 |
| Powercor | Forecast replacement | About 1 |
| United Energy | Forecast replacement | About 1.4 |

## Phase 0 results

From the deploy on 2026-11-06.

- **Catalog:** The bundle's catalog resource fails on Default Storage, but SQL works, so a `predeploy` script creates it. This uses an experimental bundle hook.
- **Native CDF:** Not available. The API returns "Lakebase CDF is not supported for catalogs using Default Storage". Write-back uses the watermark job and app trigger (Q22, Q26).
- **Lakebase:** Project `predictive-grid` deploys from the bundle on Postgres 17, with a `production` branch and a fixed 1 CU compute.
- **Lakebase suspend:** Reports 86,400 seconds. Changing it returns "cannot be modified for this workspace tier", so its effect on the quota needs watching.
- **Deferred to phase 5:** The `fieldapp` database. The spec's `dev` branch is left out while only `demo` is deployed.

## Phase 1 results

From the clean rebuild on 2026-11-07, which passed from empty tables and an empty raw volume with no retries. Study area bounding box: `-38.55,144.10,-37.80,145.35`.

| Table | Rows | Note |
|---|---|---|
| `bronze.silo_daily` | 626,220 | 2021-01-01 to 2026-10-31 |
| `ref.bushfire_prone_area` | 22 | By local government area |
| `ref.postcode_solar` | 135,280 | Postcodes 3000–3999, data as at 2026-09-30 |
| `ref.osm_power_points` | 42,585 | Live data, up from 42,313 the day before |
| `ref.osm_power_lines` | 3,448 | Includes transmission voltages, to be filtered in phase 2 |
| `ref.coastline` | 136 | OSM ways |
| `ref.load_profile_shapes` | 848,064 | Mean half-hour by customer, category, month and day type |
| `ref.postal_area` | 192 | ABS 2021 |

- **Coastline:** Natural Earth 1:10m put known beaches up to 2.0 km from the shore, too coarse for the 2 km coastal rule. The OSM coastline puts them 0.03–0.33 km away.
- **SILO:** Range reads clip each 400 MB annual file to the study area, and the volume keeps the clip rather than the full file. A read from nothing takes about 37 minutes, and about 6 when finished years are reused.
- **Ausgrid:** The dataset is no longer on Ausgrid's site, so it comes from the Internet Archive's copy.
- **Overpass:** Worked from serverless this time, unlike the earlier check. If it fails, the task reuses the saved snapshot, and `scripts/fetch_osm_snapshot.sh` can upload one from a laptop.
- **Replacing tables:** Each run overwrites its table, and the raw volume keeps the replayable copy.
- **SILO min above max:** 19 rows have a minimum 0.1–0.2 °C above the maximum, because SILO interpolates them separately. Bronze keeps them and silver must correct them.
- **Postcode 3920:** HMAS Cerberus has no entry in the CER data, so it's a named exception in the checks.
- **Pole coverage:** Uneven, with 18,960 poles around Geelong, the Bellarine and the Surf Coast, 8,471 bayside and 3,462 on the Mornington Peninsula. These are rough boxes that don't cover every pole. Phase 2 needs to set each owner's share explicitly.
- **OSM changes between runs:** Each run re-downloads a live snapshot, so the fleet can change even with a fixed seed. Phase 2 needs to pin it.

**Licences**

| Source | Licence | Verified from |
|---|---|---|
| ABS postal areas | CC BY 4.0 | ABS boundary file metadata and copyright page |
| CER postcode data | CC BY 4.0 | CER site-wide copyright page; the data files weren't checked for different terms |
| SILO | CC BY 4.0 | SILO access page |
| DataVic Bushfire Prone Areas | CC BY 4.0 | DataVic catalogue record |
| OpenStreetMap | ODbL, with share-alike if derived data is distributed | OSM copyright page |
| Ausgrid solar home data | No explicit licence found | Archived page and data notes share it with "other interested parties" and accept no liability |

The spec's "CC BY" for Ausgrid couldn't be confirmed. That needs revisiting before any use beyond this personal project.

## Phase 2 results

From the `synth_generate` run on 2026-11-07 at the full 10,000 units, seed 42 and `history_end` 2026-10-31. All checks passed. The job takes about 10 minutes, the longest steps being fleet (4.2) and load (2.1), and seven runs in one evening didn't hit the compute quota.

| Table | Rows | Note |
|---|---|---|
| `bronze.network_owner` | 3 | |
| `bronze.feeder` | 100 | 1,471 units rural and 8,529 urban |
| `bronze.pole` | 33,623 | 2,092 `replace` and 5,332 `monitor` |
| `bronze.line_span` | 33,358 | Longest 299 m; 2,085 `replace` and 5,371 `monitor` |
| `bronze.transformer_asset` | 10,606 | 9,999 in service, 606 decommissioned, 1 failed awaiting replacement |
| `bronze.customer_meter` | 565,473 | |
| `bronze.transformer_load_daily` | 19,106,109 | Per transformer, split from the per-pole table at each replacement |
| `bronze.meter_reading_30min_sample` | 19,528,896 | 2 feeders, the last 50 days |
| `bronze.work_event_history` | 14,386 | Including the planted mess |
| `bronze.held_back_work_event` | 25 | |
| `bronze.storm_day` | 24,820 | 16 storm days per cell per year |
| `truth.unit_lifecycle` | 10,606 | |
| `truth.transformer_hazard` | 627,358 | Monthly, per transformer |

- **Owners:** Shares are set explicitly at 45% `baycoast`, 25% `peninsula` and 30% `bellarine`, which replaces the uneven pole coverage noted in phase 1.
- **OSM pinning:** Once a snapshot is saved in the raw volume, ingestion reuses it, so live OSM edits no longer change the fleet for a given seed. Deleting the snapshot fetches a new one.
- **Failure rates:** 364 failures, 0.68% a year, inside the 0.6–1.0% band. All replacements are 1.18% a year, under the 1.5% cap.
- **Bad Batch:** 1,000 units, with 44 failures against 7 among the 1,291 other units installed 2005–2013, an 8.1× lift on a planted ×4. Whether the model finds it is tested in phases 3 and 4.
- **Ageing:** Failed units' ageing driver averages 1.32× the fleet's.
- **Load:** Median daily peak at 0.60 of nameplate, with 2.0% of transformer-days over nameplate. The top 1% of peaks is only slightly higher in summer than in winter (1.104 against 1.092). It passes the check, but the summer signal is weak.
- **Planted mess:** 154 duplicates, 279 upper-case event types, 18 `inspecton` typos, 627 inspections without a rating and 426 late entries, for silver to clean in phase 3.
- **Held-back records:** The 25 most recent Bad Batch failures are absent from the history and their transformers show as in service until the demo replays them.

## Phase 3 results

From the `refresh` run on 2026-11-08. The spec wasn't available for this phase, so the table layout below was designed from this record, the glossary and the ADRs, and needs review. All checks passed. A run takes about 13 minutes: setup 2.5, pipeline 8.2 and checks 2.8.

**Layout**

| Layer | Tables | Notes |
|---|---|---|
| `ref` | `demo_persona`, `owner_visible`, `mask_crew`, `work_event_problem` | Created by the job's setup task, since a pipeline can't define the functions its own filters use |
| `bronze` | `app_work_event` | Created empty by setup so the pipeline can stream from it. Phase 5's write-back job appends to it, one row per saved version, with `pole_id`, `updated_at`, `new_manufacturer` and `source` (`form`, `voice` or `replay`) |
| `silver` | `work_event`, `work_event_quarantine`, `transformer`, `weather_daily`, `feeder`, `pole`, `line_span`, `customer_meter`, `storm_day`, `network_owner`, and a `transformer_load_daily` view | One pipeline, `predictive-grid`, in SQL |
| `serving` | `transformer`, `work_event`, `pole`, `line_span`, `feeder_summary`, `network_owner` | Unfiltered and admin-only (ADR 0002) |
| `gold` | The same six as `serving` | Row filter `ref.owner_visible(network_owner)` on each, and `crew_id` masked on `work_event` |

**Rules**

- **Validation:** `ref.work_event_problem` holds one set of rules for history and app events: a known event type and failure mode, ratings from 1 to 5, a failure mode on every Fault and only on Faults and Replacements, a new transformer on every Replacement, and entry no earlier than the event. Event types and failure modes are lower-cased first. Invalid events go to `work_event_quarantine` with the reason.
- **Latest version:** `silver.work_event` keeps the latest version of each event with `AUTO CDC`, keyed on `event_id` and ordered by `updated_at`, with one flow from history and one from the app. History uses `entered_at` as `updated_at`, which also removes the planted duplicates.
- **Transformer state:** `silver.transformer` combines the asset register with Transformers that app Replacements open. A new unit takes its Pole's location, kVA and phases, the event date as its install date and the form's manufacturer or `Unknown` (Q37). Its oil type is `unknown`, and it is assumed to have a surge arrestor, as the generator assumes for every replacement unit. A Failure is the first Fault or Replacement with a failure mode after the last Repair, so a later Repair withdraws it (Q19, Q36). Status is `decommissioned` after a Replacement, otherwise `failed_awaiting_replacement` after a Failure, otherwise `in_service`.
- **Load:** `silver.transformer_load_daily` is a view rather than a copy, since its 19M rows need no cleaning.
- **Feeder summary:** Counts per Feeder of Transformers by status, Failures in the last 12 months, in-service units rated 4 or 5, mean in-service age, and Poles and Spans by Replace Status. There's no average Risk (see the spec fixes).
- **Transformer Replace Status:** Left to phase 4, since it depends on the Risk Band.

**Results**

| Check | Result |
|---|---|
| Bronze events against silver plus quarantine | 14,232 against 14,214 + 18 |
| Quarantined | The 18 planted `inspecton` typos, and nothing else |
| Derived status against the generator's | All 10,606 match: 9,999 in service, 606 decommissioned, 1 failed awaiting replacement |
| Weather days with min above max | 0, from 19 in bronze |
| Gold against serving, persona `all` | Every table matches, with no crews masked |
| Gold with persona `peninsula` | 2,695 Transformers, 3,462 Poles and 4,400 Work Events, all `peninsula`, with every crew masked. The persona was then reset to `all` |

- **Re-running the generator:** `synth_generate` overwrites `bronze.work_event_history`, which the pipeline reads as a stream. After a new generation, the pipeline needs a full refresh. That's safe, because the append-only `bronze.app_work_event` still holds every app event.
- **Setup fix:** This workspace rejects a CHECK constraint inside `CREATE TABLE`, so the persona's allowed values are added with `ALTER TABLE`.

## Phase 4 results

From the `ml_train` run on 2026-11-08, which registered version 3 of `predictive_grid.ml.transformer_failure` as Champion. The spec wasn't available for this phase either, so the layout below was designed from this record and needs review. All checks passed. A run takes about 16 minutes: features 4.2, train 2.0, score 0.7, checks 0.4 and the pipeline 8.7. `ml_score` runs the same tasks without training.

**Layout**

| Table | Grain | Notes |
|---|---|---|
| `ml.transformer_features_monthly` | Transformer and month-end, from 2021-07 to `history_end`, while in service | Load, weather and storms over the trailing 12 months. Work Events count only once `entered_at` has passed, so late entries can't leak back |
| `ml.transformer_features_current` | In-service Transformer | Snapshot at `history_end`, age as of today, and Work Events up to now, including app and replayed ones |
| `ml.predictions` | In-service Transformer | `p_fail_12m`, `risk_rank`, `risk_percentile`, `risk_band`, the top 3 `drivers` and `model_version`. Overwritten on each scoring run, and joined into `serving.transformer` |
| `ml.predictions_history` | Transformer, score date and model version | Every scoring run is appended. A new Champion also adds `backtest-{version}` rows: the backtest model's scores for each month of the validation year, for actual-against-predicted |
| `ml.model_evaluation` | Model version and model | AUC, top 10% capture, Brier score, and expected and actual Failures over the validation year, for XGBoost and the Cox baseline |
| `ml.driver_importance` | Segment and feature | Mean absolute SHAP for the `fleet` and `under_25_years` segments, with a rank |

**Model**

- **Labels:** The backtest model's labels are censored at the split date, `history_end` minus 12 months, and it's validated on the next year from the split-date snapshot. The production model is fitted on the whole history with the same settings.
- **Distribution:** The AFT model uses the extreme value distribution with scale 0.35, so lives are Weibull with shape about 3, a rising hazard. Scoring reads the distribution and scale from the registered booster, so the two can't drift apart.
- **Features:** The trailing 12-month weather and storm windows stay in the feature table but are left out of the model. Every unit sees nearly the same values in a given month, so the trees used them as a calendar. With them, the backtest expected 343 Failures against 54 and AUC was 0.76. Without them, it expected 66 and AUC rose to 0.81. Weather relative to the fleet mean for each month was tried and was unstable (702 expected in one month). Location still comes through coastal distance and the bushfire zone.
- **Champion:** A new version becomes Champion if none exists, otherwise Challenger. Promotion is left to Phase 5.
- **Replace Status:** Every Transformer gets one in `serving.transformer`. It's `replace` if failed awaiting replacement, critical, or rated 5; `monitor` if high or rated 4; `ok` otherwise; and empty once decommissioned.

**Q4 check, changed with the user's agreement**

Before the replay, the Bad Batch has 19 visible Failures, and only one falls in the last 3 years, since the recent ones are the 25 held back (ADR 0004). A strict "top cohort" test also lost to cohorts of 20 units. So the check now applies only once replayed records exist, and the first model records the result without failing. It requires all three of:

- a lift of at least 2.5x against units installed 2005–2013;
- a Bad Batch year among the top 3 cohorts under 25, counting only cohorts of at least 50 units;
- `install_year` among the top 3 SHAP drivers under 25.

A probe on the earlier model, with the held-back faults added in memory, raised the lift from 1.7x to 3.8x and put 135 batch units in the top 10% (19 before).

**Results**

| Check | Result |
|---|---|
| Scored against in service | 9,999 against 9,999 |
| Risk Band shares | 2%, 8%, 20% and 70%, exactly on target |
| Backtest AUC | XGBoost 0.807 against Cox 0.819 |
| Top 10% capture | XGBoost 44% against Cox 37% |
| Expected against actual Failures in the validation year | XGBoost 66 and Cox 74, against 54 |
| Bad Batch lift against same-era peers, before replay | 2.95x (recorded only) |
| Top cohorts under 25, before replay | Voltaris 2008 (3.2x), Voltaris 2009 (2.3x), Northbank 2009 (2.1x) |
| `install_year` rank among drivers under 25 | 1 |
| Replace Status, in service | 1,005 `replace`, 1,301 `monitor`, 7,693 `ok` |

- **Cox:** Cox still edges XGBoost on AUC, but XGBoost catches more Failures in its top 10%, which is what the replacement list uses. Neither result fails a check.
- **Earlier attempts:** Versions 1 and 2 (normal distribution, then Weibull with the weather windows) stay in the registry, unaliased. Their rows were removed from `ml.predictions_history` and `ml.model_evaluation`.

## Phase 5 results

From runs on 2026-11-09, which rehearsed the retrain story end to end: replay, refresh, retrain, compare and promote. The layout was designed from this record and needs review. All checks passed, including the Q4 Bad Batch check, which now applies because the new Champion was trained after the replay.

**Layout**

| Where | Objects | Notes |
|---|---|---|
| Lakebase `fieldapp` database | Bundle resource `postgres_databases.fieldapp`, owned by the deploying user | On the `production` branch of project `predictive-grid` |
| Postgres schema `lakebase` | Snapshot synced copies of the six `serving` tables | Bundle resources `postgres_synced_tables`, each with a UC entry in `predictive_grid.lakebase`. Read-only: writing to a synced table breaks its sync |
| Postgres schema `app` | `work_event_version`, one row per saved version with an identity `version_id` and `UNIQUE (event_id, updated_at)`. View `work_event_latest` | Created by the `pg_setup` task in `refresh`. `source` is `form`, `voice` or `replay`. The app reads the view so a save shows at once, before the sync catches up |
| `ml.model_comparison` | One row per alias | Both backtest models scored on the split-date snapshot against today's outcomes, plus each production model's Bad Batch lift and batch units in the top 10% today |
| `ml.challenger_scores` | In-service Transformer | Risk and rank under the Champion and the Challenger, and the rank change, for the retrain screen |
| `ml.model_promotion` | One row per promotion | New and previous Champion versions |

**Jobs**

| Job | Tasks | Notes |
|---|---|---|
| `refresh` | `pg_setup` and `setup`, then the pipeline, checks and `sync` | `sync` refreshes the six synced tables in turn: Free Edition runs one pipeline of a type at once |
| `lakebase_to_bronze` | `to_bronze` | Watermark copy (ADR 0006). Re-reads an hour before the newest version in bronze and skips versions already there, so a late commit isn't missed and a re-run appends nothing. `PERFORMANCE_OPTIMIZED`, queued, one run at a time. The app starts it on each save (Phase 6) |
| `replay_held_back` | `replay`, then `lakebase_to_bronze` | Writes the held-back faults into `app.work_event_version` as the app would, entered now, with `source = 'replay'`. Already-replayed faults are skipped. It calls the queued job rather than copying itself, so two copies never append at once |
| `ml_train` | Adds `compare` after the checks, and `sync` at the end | Training now also logs the backtest model and tags the registered version with its URI |
| `ml_score` | Adds `sync` at the end | |
| `ml_promote` | `promote`, score, checks, pipeline, `sync` | Moves `champion` to the Challenger, drops the `challenger` alias, and replaces the validation-year history with the new Champion's backtest scores |

- **Q4 gate:** The check now applies when the Champion was trained after the replay (its `replayed_records` is above 0), rather than whenever replayed records exist. Otherwise `ml_train` after a replay would fail on the old Champion before the Challenger could be compared.
- **Postgres driver:** `psycopg[binary]` aborts on import on serverless. Plain `psycopg` on the image's libpq works. `pg8000` also works, but only with `scramp` pinned above the image's version.

**Results**

| Check | Result |
|---|---|
| Synced tables against `serving` | All six match, from 3 to 33,623 rows |
| Replay | 25 of 25 faults saved to Lakebase, original event times kept |
| `lakebase_to_bronze` | 25 versions in 33 seconds, inside the 2-minute target. A re-run appended 0 |
| Silver after refresh | 26 failed awaiting replacement: the 25 replayed and 1 from before |
| Lakebase after promotion | 9,974 in service, all scored by version 5 |
| Run times | `refresh` 17 min, `ml_train` 18 to 24 min, `ml_promote` 21 min. `sync` takes 4 to 7 minutes of each |

**Champion against Challenger, same validation window** (65 actual Failures, 11 of them replayed)

| | Champion v4 | Challenger v5 |
|---|---|---|
| Backtest AUC | 0.746 | 0.753 |
| Top 10% capture | 37% | 28% |
| Expected Failures | 66 | 79 |
| Bad Batch lift against same-era peers | 2.94x | 4.05x |
| Bad Batch units in today's top 10% | 29 | 136 |

- **Shift:** 897 of 951 Bad Batch units move up, by 2,068 places on average; other units move down by 218 on average.
- **After promotion:** Voltaris 2009 and 2010 are in the top 3 cohorts under 25, at 4.1x and 3.0x, with Northbank 2009 between them at 3.8x. `install_year` is still the top driver.
- **Honest caveat:** The Challenger is no more accurate overall on the window. It's better on the Bad Batch and slightly worse on top 10% capture. The story is that field records moved the model, not that it improved overall.
- **State left behind:** The workspace is now after the replay, with version 5 as Champion. Before a live demo, the replay has to be undone: remove the replayed rows from Lakebase and bronze, run a full pipeline refresh, and make version 4 Champion again. That reset belongs in the Phase 8 runbook.

## Review of Phases 0–5

A two-axis review (standards and spec) of everything built through Phase 5, on 2026-11-09.

**Fixed**

- **Stale version in silver:** an invalid later edit is quarantined while silver keeps the earlier valid version. That's the intended behaviour (ADR 0006), but the checks treated an event in both tables as an error. They now require every bronze event to land in silver or quarantine, and report the overlap.
- **New Transformer's Pole:** a Replacement's new Transformer now takes the replaced Transformer's Pole from the register (Q37), and uses the event's Pole only when the replaced Transformer was itself installed through the app.
- **Vocabulary:** "unit" and "production model" in model, pipeline and generator code and messages now use the glossary's terms (Transformer, full-history model). The MLflow metric `production_rows` became `full_history_rows`, and `ml.driver_importance.units` became `transformers`.
- **Clearer names:** the replay-gated check is `require_after_replay`, and the deliberate second copy of the Bad Batch definition on the model side now says why it exists.

**Left as they are, on purpose**

- **Shared helpers across `src/` folders:** the check helpers, argument parsers and table writers repeat across `ingest`, `synth`, `pipeline`, `ml` and `lakebase`. Each folder is a self-contained set of job entry points, so sharing code across them means packaging `src` as a wheel. That's worth doing if a sixth folder repeats them, not before.
- **The generator's `units` frame and `truth.unit_lifecycle`:** a "unit" there is one Transformer's life at a Pole before it has an ID, an internal synthetic concept. Renaming it needs a regeneration and changes no behaviour. Crew notes keep "unit" and "changeout", since they read as real field text.
- **`aidevkit_project` tags:** they come from the serverless guidance for resource tracking. Q10 rejected installing the AI Dev Kit, not tagging.
- **Early items:** the `photos` volume and the endpoint variables were scaffolded in Phase 0 for Phase 6.
- **One-row persona:** `ref.demo_persona` checks its values but not its row count. Only setup and the runbook write it.

**Carried into later phases**

- **Q26, one run for concurrent saves:** the queued job gives each save its own run, and a run that finds nothing appends nothing. Phase 6's app will skip starting a run when one is already queued, since that run hasn't read Postgres yet and will pick up the save. A run already in progress may have read too early, so a save during it still queues one more. That gives the "one run" the decision describes.
- **Feeder average Risk:** the spec fix moved it out of the pipeline because scores didn't exist on the first run. Setup now creates `ml.predictions`, so Phase 7 computes it in the pipeline.

## Phase 7 results

On 2026-11-29 Isaac cut Phase 7 down to the feeder average Risk. The AI/BI dashboards, the Genie space (Q29) and Delta Sharing (Q17) are out of scope, so the dashboard spec fix and the open-sharing check no longer apply.

- **`mean_in_service_risk`:** a new column on `serving.feeder_summary`, so it reaches `gold.feeder_summary` and the Lakebase sync too. It's the average Risk of each Feeder's scored in-service Transformers, rounded to 4 places. Setup creates `ml.predictions` empty, so the column is null until the first scoring run instead of failing the pipeline.
- **Check:** `pipeline/checks.py` recomputes the average from `serving.transformer` and fails if any Feeder disagrees.
- **Live result:** built from scratch on 2026-11-30 in the `main` workspace (dbc-23c9f740). All 100 Feeders have an average Risk, from 0.0009 up, with a mean of 0.0045. The check found none that disagree with `serving.transformer`.
- **Fresh-build fixes:** the catalog takes a managed location when the metastore has no storage root, the Lakebase database waits for its project, and `compare` creates its tables empty before the first Challenger so they can be synced. The two-stage first build is in the README.
- **State left behind:** version 1 is Champion with no Challenger, so the retrain screen has nothing to compare until a retrain. The earlier workspace's after-replay state doesn't apply here.

## Phase 9 results

The Plan page, specified in issue #2 and designed on 2026-11-30 (Q1–Q25 of that session). Deployed to the `main` workspace on 2026-11-30.

- **Customers supplied:** `serving.transformer.customers` counts meters per Pole, so a Transformer an app Replacement opens inherits its predecessor's customers. The one live unit with no meters on its Pole, `T-008689` (Failed Awaiting Replacement), is estimated from Transformers of the same kVA and flagged `customers_estimated`. The checks match 565,503 customers to 565,503 meters.
- **Around the bay:** travel between the Bellarine's area and the other owners' areas goes around the top of the bay, over the West Gate Bridge, because a straight line crossed the water. The side comes from the Network Owner, since the Point Nepean and Point Lonsdale tips share a longitude.
- **Live solve:** 300 candidates, 3 Crews and 5 days solved in 30.4 seconds through the app, covering 25% of the candidates' Outage Exposure with 15 stops.
- **Default candidates:** Failed Awaiting Replacement and critical Transformers only (201 live), changed by Isaac from every `replace` Transformer (978, over the 300 cap). A Transformer rated 5 but at lower risk can still be added by hand.
- **Open:** with 4-hour Replacements and 8-hour shifts, each Crew-day fits only one Replacement. The defaults stay as they are for now; both can be changed on the form.

## Unproven until built

| Risk | Tested in | If it fails |
|---|---|---|
| Synced table and database bundle resources work on Free Edition | Phase 5: proven | |
| Compute quota handles 10,000 units | Phase 2 | Go back to the user before cutting further |
| Bad batch and retrain shift are visible enough | Phases 2–5: proven, with the Q4 check after the replay | |
| `llama-4-maverick` handles extraction and photo tags | Phase 6: photo tags kept by the user, 2026-11-09, after 14 Commons photos found 6 of 7 defects with 2 invented tags; extraction on hold | Go back to the user about photo tagging |
| Voice works reliably on the iPhone | Phase 6: transcript accurate on the device test, 2026-11-09 | Typed notes, with voice optional |
| Open sharing is allowed | Dropped from scope, 2026-11-29 | |
