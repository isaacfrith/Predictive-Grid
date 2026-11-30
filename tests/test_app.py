import datetime as dt
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src" / "lakebase"))

pytest.importorskip("fastapi")
psycopg = pytest.importorskip("psycopg")
from fastapi.testclient import TestClient  # noqa: E402

import pg_setup  # noqa: E402
from field_app import planning  # noqa: E402
from field_app.main import create_app  # noqa: E402
from field_app.store import PostgresStore  # noqa: E402
from field_app.retrain import Retrain  # noqa: E402
from field_app.write_back import WriteBack  # noqa: E402

# A small slice of the synced serving tables, with the columns the app reads.
SYNCED = [
    "CREATE SCHEMA IF NOT EXISTS lakebase",
    """CREATE TABLE lakebase.network_owner (network_owner TEXT PRIMARY KEY, display_name TEXT, region_polygon_wkt TEXT)""",
    """INSERT INTO lakebase.network_owner VALUES
         ('baycoast', 'Baycoast Power', NULL), ('peninsula', 'Peninsula Networks', NULL)""",
    """CREATE TABLE lakebase.transformer (
         transformer_id TEXT PRIMARY KEY, network_owner TEXT, feeder_id TEXT, pole_id TEXT, lat DOUBLE PRECISION,
         lon DOUBLE PRECISION, kva_rating INT, phases INT, manufacturer TEXT, install_date DATE, oil_type TEXT,
         has_surge_arrestor BOOLEAN, status TEXT, latest_condition INT, latest_condition_date DATE,
         last_inspection_date DATE, p_fail_12m DOUBLE PRECISION, risk_rank BIGINT, risk_band TEXT, drivers JSONB,
         model_version TEXT, score_date DATE, replace_status TEXT)""",
    """INSERT INTO lakebase.transformer VALUES
         ('T-000001', 'baycoast', 'F-01', 'P-000001', -38.150, 144.360, 100, 3, 'Voltaris', '2009-03-01', 'mineral',
          true, 'in_service', 4, '2025-06-01', '2025-06-01', 0.21, 3, 'critical',
          '["latest_condition", "manufacturer_voltaris", "age_years"]', '5', '2026-11-08', 'replace'),
         ('T-000002', 'peninsula', 'F-02', 'P-000002', -38.300, 144.700, 50, 1, 'Corvane', '1990-01-01', 'mineral',
          false, 'decommissioned', 5, '2024-01-01', '2024-01-01', 0.40, 1, 'critical', '["age_years"]', '5',
          '2026-11-08', NULL),
         ('T-000003', 'peninsula', 'F-02', 'P-000002', -38.300, 144.700, 50, 1, 'Unknown', '2024-02-01', 'unknown',
          true, 'failed_awaiting_replacement', NULL, NULL, NULL, 0.30, 2, 'critical', '["age_years"]', '5',
          '2026-11-08', 'replace'),
         ('T-000004', 'baycoast', 'F-01', 'P-000004', -38.151, 144.361, 100, 3, 'Tarrant Power', '2001-05-01',
          'mineral', true, 'in_service', 3, '2025-01-01', '2025-01-01', 0.09, 10, 'high', '["age_years"]', '5',
          '2026-11-08', 'monitor'),
         ('T-000005', 'peninsula', 'F-02', 'P-000005', -38.400, 144.800, 25, 1, 'Corvane', '1998-05-01', 'mineral',
          true, 'in_service', 2, '2025-01-01', '2025-01-01', 0.12, 7, 'high', '["age_years"]', '5', '2026-11-08',
          'monitor'),
         ('T-000006', 'baycoast', 'F-03', 'P-000006', -38.160, 144.370, 100, 3, 'Halden & Reed', '2015-05-01',
          'natural_ester', true, 'in_service', 1, '2025-01-01', '2025-01-01', 0.01, 400, 'low', '[]', '5',
          '2026-11-08', 'ok')""",
    # Customers supplied, for Outage Exposure (issue #2).
    "ALTER TABLE lakebase.transformer ADD COLUMN customers BIGINT, ADD COLUMN customers_estimated BOOLEAN DEFAULT false",
    """UPDATE lakebase.transformer SET customers = CASE transformer_id
         WHEN 'T-000001' THEN 100 WHEN 'T-000003' THEN 30 WHEN 'T-000004' THEN 80 WHEN 'T-000005' THEN 50
         ELSE 60 END""",
    """CREATE TABLE lakebase.pole (
         pole_id TEXT PRIMARY KEY, osm_id BIGINT, lat DOUBLE PRECISION, lon DOUBLE PRECISION, network_owner TEXT,
         feeder_id TEXT, install_year INT, condition_score DOUBLE PRECISION, replace_status TEXT, status_reason TEXT,
         transformer_id TEXT)""",
    """INSERT INTO lakebase.pole VALUES
         ('P-000001', 101, -38.150, 144.360, 'baycoast', 'F-01', 1985, 0.5, 'ok', '41 years old', 'T-000001'),
         ('P-000002', 102, -38.300, 144.700, 'peninsula', 'F-02', 1960, 0.9, 'replace', '66 years old, 1 km from the coast',
          'T-000003'),
         ('P-000004', 104, -38.151, 144.361, 'baycoast', 'F-01', 1975, 0.7, 'monitor', '51 years old', 'T-000004'),
         ('P-000005', 105, -38.400, 144.800, 'peninsula', 'F-02', 1999, 0.2, 'ok', '27 years old', 'T-000005'),
         ('P-000006', 106, -38.160, 144.370, 'baycoast', 'F-03', 2010, 0.1, 'ok', '16 years old', 'T-000006'),
         ('P-000009', 109, -37.000, 146.000, 'baycoast', 'F-03', 2010, 0.1, 'ok', '16 years old', NULL)""",
    """CREATE TABLE lakebase.line_span (
         span_id TEXT PRIMARY KEY, feeder_id TEXT, network_owner TEXT, from_pole_id TEXT, to_pole_id TEXT,
         length_m DOUBLE PRECISION, wkt TEXT, install_year INT, condition_score DOUBLE PRECISION, replace_status TEXT,
         status_reason TEXT)""",
    """INSERT INTO lakebase.line_span VALUES
         ('S-000001', 'F-01', 'baycoast', 'P-000001', 'P-000004', 141.6,
          'LINESTRING (144.36 -38.15, 144.3605 -38.1505, 144.361 -38.151)', 1975, 0.7, 'monitor', '51 years old'),
         ('S-000002', 'F-02', 'peninsula', 'P-000002', 'P-000005', 14000,
          'LINESTRING (144.7 -38.3, 144.8 -38.4)', 1960, 0.9, 'replace', '66 years old')""",
    """CREATE TABLE lakebase.work_event (
         event_id TEXT PRIMARY KEY, transformer_id TEXT, network_owner TEXT, pole_id TEXT, event_ts TIMESTAMPTZ,
         entered_at TIMESTAMPTZ, updated_at TIMESTAMPTZ, event_type TEXT, crew_id TEXT, oil_leak BOOLEAN,
         bushing_condition BIGINT, tank_corrosion BIGINT, arrestor_condition BIGINT, overall_condition BIGINT,
         failure_mode TEXT, replaced_with_transformer_id TEXT, notes TEXT, source TEXT)""",
    """INSERT INTO lakebase.work_event VALUES
         ('E-1', 'T-000001', 'baycoast', 'P-000001', '2025-06-01 10:00+10', '2025-06-01 10:00+10',
          '2025-06-01 10:00+10', 'inspection', 'C-03', false, 3, 3, 2, 4, NULL, NULL, 'rust on tank', 'history'),
         ('E-2', 'T-000001', 'baycoast', 'P-000001', '2021-02-01 10:00+11', '2021-02-01 10:00+11',
          '2021-02-01 10:00+11', 'repair', 'C-01', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, 'history'),
         ('E-3', 'T-000004', 'baycoast', 'P-000004', '2025-01-01 10:00+11', '2025-01-01 10:00+11',
          '2025-01-01 10:00+11', 'inspection', 'C-02', false, 2, 2, 2, 3, NULL, NULL, NULL, 'history')""",
]
TODAY = dt.date(2026, 11, 9)


class FakeJobs:
    """Stands in for the Jobs API, with the run states the jobs can be in. Runs given at the start belong to every job."""

    def __init__(self, active_states=(), fail=False):
        self.runs = [{"run_id": 50 + i, "job_id": None, "state": state, "result": None}
                     for i, state in enumerate(active_states)]
        self.fail = fail
        self.started_jobs = []

    @property
    def started(self):
        return len(self.started_jobs)

    def _run(self, run):
        return SimpleNamespace(run_id=run["run_id"], job_id=run["job_id"], run_page_url=f"https://runs/{run['run_id']}",
                               state=SimpleNamespace(life_cycle_state=SimpleNamespace(value=run["state"]),
                                                     result_state=run["result"] and SimpleNamespace(value=run["result"])))

    def list_runs(self, job_id, active_only=False, limit=None):
        if self.fail:
            raise RuntimeError("Jobs API unavailable")
        runs = [run for run in self.runs if run["job_id"] in (job_id, None)
                and not (active_only and run["state"] == "TERMINATED")]
        return [self._run(run) for run in runs[::-1][:limit]]

    def get_run(self, run_id):
        return self._run(next(run for run in self.runs if run["run_id"] == run_id))

    def run_now(self, job_id):
        self.started_jobs.append(job_id)
        self.runs.append({"run_id": 100 + len(self.runs), "job_id": job_id, "state": "QUEUED", "result": None})
        return SimpleNamespace(run_id=self.runs[-1]["run_id"])

    def finish(self, run_id, result="SUCCESS"):
        run = next(run for run in self.runs if run["run_id"] == run_id)
        run["state"], run["result"] = "TERMINATED", result


@pytest.fixture(scope="module")
def database():
    containers = pytest.importorskip("testcontainers.postgres")
    try:
        container = containers.PostgresContainer("postgres:17", driver=None).start()
    except Exception as error:  # Docker not running
        pytest.skip(f"No test Postgres: {error}")
    yield container.get_connection_url()
    container.stop()


@pytest.fixture
def store(database):
    with psycopg.connect(database, autocommit=True) as connection:
        connection.execute("DROP SCHEMA IF EXISTS app CASCADE; DROP SCHEMA IF EXISTS lakebase CASCADE")
        for statement in pg_setup.statements() + SYNCED + pg_setup.map_index_statements():
            connection.execute(statement)
    return PostgresStore(lambda: psycopg.connect(database))


@pytest.fixture
def jobs():
    return FakeJobs()


@pytest.fixture
def client(store, jobs):
    return TestClient(create_app(store=store, write_back=WriteBack(jobs, job_id=1), today=lambda: TODAY, plan_seconds=1))


def test_health_reports_the_app_is_up():
    response = TestClient(create_app(store=None, write_back=None)).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_voice_check_page_is_served_for_the_iphone_device_test():
    response = TestClient(create_app(store=None, write_back=None)).get("/voice-check")
    assert response.status_code == 200
    assert "webkitSpeechRecognition" in response.text


def inspection(**overrides):
    return {
        "transformer_id": "T-000001", "event_type": "inspection", "event_ts": "2026-11-09T09:30:00+11:00",
        "crew_id": "C-07", "overall_condition": 4, "bushing_condition": 3, "tank_corrosion": 2,
        "arrestor_condition": 1, "oil_leak": True, "notes": "weeping at the drain valve", "source": "form",
    } | overrides


def test_saving_an_inspection_stores_one_version_and_starts_write_back(client, jobs):
    response = client.post("/api/work-events", json=inspection())

    assert response.status_code == 201
    saved = response.json()
    assert saved["write_back"] == "started"
    assert jobs.started == 1
    history = client.get("/api/transformers/T-000001/app-events").json()
    assert [(e["event_id"], e["event_type"], e["overall_condition"], e["pole_id"], e["network_owner"], e["source"])
            for e in history] == [(saved["event_id"], "inspection", 4, "P-000001", "baycoast", "form")]


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"event_type": "fault"}, "fault without failure mode"),
        ({"failure_mode": "bushing"}, "failure mode on a non-failure event"),
        ({"event_type": "fault", "failure_mode": "gremlins"}, "unknown failure mode"),
        ({"overall_condition": 6}, "rating outside 1 to 5"),
        ({"tank_corrosion": 0}, "rating outside 1 to 5"),
        ({"event_ts": "2999-01-01T00:00:00+00:00"}, "entered before it happened"),
    ],
)
def test_a_save_that_breaks_the_work_event_rules_is_refused_and_nothing_is_written(client, jobs, overrides, reason):
    response = client.post("/api/work-events", json=inspection(**overrides))

    assert response.status_code == 422
    assert response.json()["detail"] == reason
    assert client.get("/api/transformers/T-000001/app-events").json() == []
    assert jobs.started == 0


def test_a_replacement_opens_a_new_transformer_identity_that_cannot_collide_with_the_register(client):
    first = client.post("/api/work-events", json=inspection(event_type="replacement", failure_mode="bushing",
                                                             new_manufacturer="Corvane")).json()
    second = client.post("/api/work-events", json=inspection(event_type="replacement")).json()

    new_ids = {first["replaced_with_transformer_id"], second["replaced_with_transformer_id"]}
    assert len(new_ids) == 2
    assert all(new_id.startswith("T-APP-") for new_id in new_ids)
    stored = {e["event_id"]: e for e in client.get("/api/transformers/T-000001/app-events").json()}
    assert stored[first["event_id"]]["replaced_with_transformer_id"] == first["replaced_with_transformer_id"]
    assert stored[first["event_id"]]["new_manufacturer"] == "Corvane"


def test_editing_a_work_event_adds_a_version_and_keeps_the_earlier_one(client):
    saved = client.post("/api/work-events", json=inspection(overall_condition=3)).json()

    edited = client.put(f"/api/work-events/{saved['event_id']}", json=inspection(overall_condition=5))

    assert edited.status_code == 200
    assert edited.json()["event_id"] == saved["event_id"]
    latest = client.get("/api/transformers/T-000001/app-events").json()
    assert [(e["event_id"], e["overall_condition"]) for e in latest] == [(saved["event_id"], 5)]
    versions = client.get(f"/api/work-events/{saved['event_id']}/versions").json()
    assert [v["overall_condition"] for v in versions] == [3, 5]
    assert versions[0]["entered_at"] == versions[1]["entered_at"]


def test_editing_a_replacement_keeps_the_new_transformer_it_opened(client):
    saved = client.post("/api/work-events", json=inspection(event_type="replacement")).json()

    client.put(f"/api/work-events/{saved['event_id']}", json=inspection(event_type="replacement", notes="fixed typo"))

    versions = client.get(f"/api/work-events/{saved['event_id']}/versions").json()
    assert {v["replaced_with_transformer_id"] for v in versions} == {saved["replaced_with_transformer_id"]}


def test_editing_an_unknown_work_event_is_refused(client):
    response = client.put("/api/work-events/00000000-0000-0000-0000-000000000000", json=inspection())
    assert response.status_code == 404


def test_a_save_still_succeeds_when_write_back_cannot_be_started(store):
    client = TestClient(create_app(store=store, write_back=WriteBack(FakeJobs(fail=True), job_id=1)))

    response = client.post("/api/work-events", json=inspection())

    assert response.status_code == 201
    assert response.json()["write_back"] == "failed"
    assert len(client.get("/api/transformers/T-000001/app-events").json()) == 1


def test_saves_made_while_a_write_back_run_is_queued_share_that_run(client, jobs):
    # Q26: a queued run hasn't read Lakebase yet, so it will pick up every save made before it starts.
    outcomes = [client.post("/api/work-events", json=inspection()).json()["write_back"] for _ in range(3)]

    assert outcomes == ["started", "already_queued", "already_queued"]
    assert jobs.started == 1


def test_a_save_during_a_running_write_back_queues_one_more_run(store):
    # A run already in progress may have read Lakebase before this save, so it can't be relied on.
    jobs = FakeJobs(active_states=["RUNNING"])
    client = TestClient(create_app(store=store, write_back=WriteBack(jobs, job_id=1)))

    assert client.post("/api/work-events", json=inspection()).json()["write_back"] == "started"
    assert jobs.started == 1


def test_asset_detail_shows_what_a_crew_member_needs_at_the_pole(client):
    detail = client.get("/api/transformers/T-000001").json()

    assert {key: detail[key] for key in (
        "transformer_id", "pole_id", "status", "network_owner", "network_owner_name", "feeder_id", "manufacturer",
        "install_date", "age_years", "kva_rating", "phases", "oil_type", "has_surge_arrestor", "latest_condition",
        "last_inspection_date", "replace_status", "replace_reason")} == {
        "transformer_id": "T-000001", "pole_id": "P-000001", "status": "in_service", "network_owner": "baycoast",
        "network_owner_name": "Baycoast Power", "feeder_id": "F-01", "manufacturer": "Voltaris",
        "install_date": "2009-03-01", "age_years": 17.7, "kva_rating": 100, "phases": 3, "oil_type": "mineral",
        "has_surge_arrestor": True, "latest_condition": 4, "last_inspection_date": "2025-06-01",
        "replace_status": "replace", "replace_reason": "Risk Band is critical",
    }
    assert detail["risk"] == {
        "p_fail_12m": 0.21, "risk_rank": 3, "scored_transformers": 6, "risk_band": "critical",
        "drivers": ["Latest Condition Rating", "Manufacturer: Voltaris", "Age"],
        "model_version": "5", "score_date": "2026-11-08",
    }


@pytest.mark.parametrize(("transformer_id", "label", "replace_status"), [
    ("T-000003", "failed_awaiting_replacement", "replace"),
    ("T-000002", "decommissioned", None),
])
def test_a_transformer_out_of_service_is_labelled_and_shows_no_risk(client, transformer_id, label, replace_status):
    detail = client.get(f"/api/transformers/{transformer_id}").json()

    assert (detail["status"], detail["risk"], detail["replace_status"]) == (label, None, replace_status)


def test_asset_detail_for_an_unknown_transformer_is_not_found(client):
    assert client.get("/api/transformers/T-999999").status_code == 404


def sync(database, saved_event_id):
    """Stand in for the refresh carrying an app save through bronze and silver into the synced table."""
    with psycopg.connect(database, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO lakebase.work_event SELECT event_id::text, transformer_id, network_owner, pole_id, event_ts, "
            "entered_at, updated_at, event_type, crew_id, oil_leak, bushing_condition, tank_corrosion, "
            "arrestor_condition, overall_condition, failure_mode, replaced_with_transformer_id, notes, source "
            "FROM app.work_event_latest WHERE event_id = %s", (saved_event_id,))


def history(client, transformer_id="T-000001"):
    return [(e["event_id"], e["event_type"], e["overall_condition"], e["processed"])
            for e in client.get(f"/api/transformers/{transformer_id}").json()["work_events"]]


def test_asset_detail_history_is_newest_first_with_an_app_save_marked_not_yet_processed(client):
    saved = client.post("/api/work-events", json=inspection(overall_condition=5)).json()

    assert history(client) == [
        (saved["event_id"], "inspection", 5, False),
        ("E-1", "inspection", 4, True),
        ("E-2", "repair", None, True),
    ]


def test_an_app_save_shows_once_and_processed_after_the_refresh(client, database):
    saved = client.post("/api/work-events", json=inspection(overall_condition=5)).json()

    sync(database, saved["event_id"])

    assert history(client)[0] == (saved["event_id"], "inspection", 5, True)
    assert len(history(client)) == 3


def test_an_edit_made_after_the_refresh_shows_at_once_as_not_yet_processed(client, database):
    saved = client.post("/api/work-events", json=inspection(overall_condition=5)).json()
    sync(database, saved["event_id"])

    client.put(f"/api/work-events/{saved['event_id']}", json=inspection(overall_condition=2))

    assert history(client)[0] == (saved["event_id"], "inspection", 2, False)
    assert len(history(client)) == 3


def ids(response):
    return [t["transformer_id"] for t in response.json()]


def test_search_finds_a_transformer_by_its_id_however_it_is_typed(client):
    found = client.get("/api/transformers", params={"q": " t-000001 "}).json()

    assert [(t["transformer_id"], t["pole_id"], t["risk_band"], t["risk_rank"], t["replace_status"])
            for t in found] == [("T-000001", "P-000001", "critical", 3, "replace")]


def test_search_by_pole_id_lists_the_current_transformer_before_ones_it_replaced(client):
    found = client.get("/api/transformers", params={"q": "P-000002"}).json()

    assert [(t["transformer_id"], t["status"], t["risk_band"]) for t in found] == [
        ("T-000003", "failed_awaiting_replacement", None), ("T-000002", "decommissioned", None)]


def test_search_with_no_match_finds_nothing(client):
    assert client.get("/api/transformers", params={"q": "T-999999"}).json() == []


def test_nearest_lists_the_transformers_still_on_poles_closest_to_the_phone_first(client):
    nearest = client.get("/api/transformers/nearest", params={"lat": -38.150, "lon": 144.360, "limit": 3}).json()

    assert [t["transformer_id"] for t in nearest] == ["T-000001", "T-000004", "T-000006"]
    # 0.001 degrees north (111 m) and east (88 m at this latitude).
    assert nearest[1]["distance_m"] == pytest.approx(142, abs=2)


@pytest.mark.parametrize(("filters", "expected"), [
    ({}, ["T-000001", "T-000005", "T-000004"]),
    ({"network_owner": "baycoast"}, ["T-000001", "T-000004"]),
    ({"network_owner": "peninsula", "feeder_id": "F-02"}, ["T-000005"]),
    ({"feeder_id": "F-03"}, []),
])
def test_at_risk_lists_high_and_critical_transformers_in_service_by_risk_rank(client, filters, expected):
    assert ids(client.get("/api/transformers/at-risk", params=filters)) == expected


def test_filters_offer_every_network_owner_and_its_feeders(client):
    assert client.get("/api/filters").json() == {"network_owners": [
        {"network_owner": "baycoast", "display_name": "Baycoast Power", "feeders": ["F-01", "F-03"]},
        {"network_owner": "peninsula", "display_name": "Peninsula Networks", "feeders": ["F-02"]},
    ]}


def test_the_form_offers_the_work_event_rules_lists_and_the_crews_and_makers_on_record(client):
    options = client.get("/api/form-options").json()

    assert options["event_types"] == ["inspection", "repair", "fault", "replacement"]
    assert options["failure_modes"][-1] == "unknown" and "bushing" in options["failure_modes"]
    assert options["crews"] == ["C-01", "C-02", "C-03"]
    assert options["manufacturers"] == ["Corvane", "Halden & Reed", "Tarrant Power", "Unknown", "Voltaris"]


def test_the_field_screens_are_served_under_the_predictive_grid_name():
    client = TestClient(create_app(store=None, write_back=None))

    page = client.get("/")
    script = client.get("/static/app.js")

    assert page.status_code == 200 and "<title>Predictive Grid</title>" in page.text
    assert script.status_code == 200 and "webkitSpeechRecognition" in script.text


BAYCOAST_BOX = {"west": 144.35, "south": -38.17, "east": 144.38, "north": -38.14}


def features(client, **params):
    return client.get("/api/map", params=params).json()["features"]


def kinds_and_ids(found):
    return sorted((f["properties"]["kind"], f["properties"]["id"]) for f in found)


def test_the_map_at_mid_zoom_shows_poles_and_transformers_in_view_and_nothing_outside(client):
    found = features(client, zoom=15, **BAYCOAST_BOX)

    assert kinds_and_ids(found) == [
        ("pole", "P-000001"), ("pole", "P-000004"), ("pole", "P-000006"),
        ("transformer", "T-000001"), ("transformer", "T-000004"), ("transformer", "T-000006"),
    ]
    pole = next(f for f in found if f["properties"]["id"] == "P-000004")
    assert pole["geometry"] == {"type": "Point", "coordinates": [144.361, -38.151]}
    assert pole["properties"]["replace_status"] == "monitor"
    assert pole["properties"]["status_reason"] == "51 years old"


def test_close_in_the_map_adds_spans_in_view_drawn_from_their_stored_line(client):
    spans = [f for f in features(client, zoom=17, **BAYCOAST_BOX) if f["properties"]["kind"] == "span"]

    assert [s["properties"]["id"] for s in spans] == ["S-000001"]
    assert spans[0]["geometry"] == {"type": "LineString",
                                    "coordinates": [[144.36, -38.15], [144.3605, -38.1505], [144.361, -38.151]]}
    assert spans[0]["properties"]["status_reason"] == "51 years old"


# At zoom 6 a cluster is 1.4 degrees across, so the whole Study Area seed falls in one cell.
STUDY_AREA = {"west": 144.0, "south": -38.6, "east": 145.0, "north": -37.9, "zoom": 6}


def test_zoomed_out_the_map_clusters_assets_in_view_under_their_worst_replace_status(client):
    response = client.get("/api/map", params=STUDY_AREA).json()

    # 5 Transformers (not the decommissioned one), 5 Poles and 2 Spans; P-000009 is outside the box.
    assert response["mode"] == "clusters"
    assert [(f["properties"]["count"], f["properties"]["replace_status"]) for f in response["features"]] == [(12, "replace")]


@pytest.mark.parametrize(("filters", "expected"), [
    ({"replace_status": "ok"}, [(4, "ok")]),
    ({"replace_status": ["ok", "monitor"]}, [(8, "monitor")]),
    ({"network_owner": "baycoast", "asset_type": "pole"}, [(3, "monitor")]),
])
def test_cluster_filters_by_replace_status_network_owner_and_asset_type(client, filters, expected):
    found = client.get("/api/map", params=STUDY_AREA | filters).json()["features"]

    assert [(f["properties"]["count"], f["properties"]["replace_status"]) for f in found] == expected


def test_asset_filters_apply_close_in(client):
    found = features(client, zoom=17, network_owner="baycoast", replace_status="monitor", **BAYCOAST_BOX)

    assert kinds_and_ids(found) == [("pole", "P-000004"), ("span", "S-000001"), ("transformer", "T-000004")]


def test_the_map_caps_the_rows_it_returns_and_says_so(store):
    client = TestClient(create_app(store=store, write_back=None, map_row_cap=4))

    response = client.get("/api/map", params={"zoom": 17, **BAYCOAST_BOX}).json()

    assert response["truncated"] is True
    assert kinds_and_ids(response["features"]) == [
        ("pole", "P-000001"), ("transformer", "T-000001"), ("transformer", "T-000004"), ("transformer", "T-000006")]


def test_the_map_opens_on_the_extent_of_the_poles(client):
    assert client.get("/api/map/extent").json() == {"west": 144.36, "south": -38.4, "east": 146.0, "north": -37.0}


def test_the_network_map_page_is_served_with_its_synthetic_data_banner():
    page = TestClient(create_app(store=None, write_back=None)).get("/map")

    assert page.status_code == 200
    assert "Real public pole locations (OSM). Network, status and risk are synthetic." in page.text


def test_map_responses_are_compressed_for_the_planners_browser(client):
    response = client.get("/api/map", params={"zoom": 17, **BAYCOAST_BOX}, headers={"Accept-Encoding": "gzip"})

    assert response.headers["content-encoding"] == "gzip"


class FakeVision:
    """Stands in for the vision model endpoint: canned replies, or a failure such as a timeout."""

    def __init__(self, reply='{"tags": []}', error=None):
        self.reply = reply
        self.error = error
        self.images = []

    def chat(self, messages):
        self.images += [part["image_url"]["url"] for message in messages if isinstance(message["content"], list)
                        for part in message["content"] if part["type"] == "image_url"]
        if self.error:
            raise self.error
        return self.reply


class FakeVolume:
    """Stands in for the bronze photos volume."""

    def __init__(self):
        self.files = {}

    def upload(self, key, data):
        path = f"/Volumes/test/bronze/photos/{key}"
        self.files[path] = data
        return path


def photo_client(store, vision=None, volume=None):
    return TestClient(create_app(store=store, write_back=WriteBack(FakeJobs(), job_id=1), today=lambda: TODAY,
                                 vision=vision or FakeVision(), photo_volume=volume or FakeVolume()))


def tiny_jpeg() -> bytes:
    """The smallest JPEG markers around a few bytes; the fakes never decode it."""
    return b"\xff\xd8\xff\xe0" + bytes(range(32)) + b"\xff\xd9"


def suggest(client):
    return client.post("/api/photo-tags", files={"photo": ("pole.jpg", tiny_jpeg(), "image/jpeg")})


def test_a_photo_gets_the_defect_tags_the_model_sees_from_the_fixed_list(store):
    vision = FakeVision('{"tags": ["oil_leak", "corrosion", "rust_monster"]}')

    response = suggest(photo_client(store, vision))

    assert response.status_code == 200
    assert response.json() == {"tags": ["oil_leak", "corrosion"], "tagging": "ok"}
    assert vision.images[0].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize("vision", [
    FakeVision("I can see a transformer on a pole."),
    FakeVision('{"tags": "oil_leak"}'),
    FakeVision(error=TimeoutError("vision endpoint timed out")),
], ids=["not json", "tags not a list", "timeout"])
def test_a_photo_the_model_cannot_tag_comes_back_untagged_rather_than_failing(store, vision):
    response = suggest(photo_client(store, vision))

    assert response.status_code == 200
    assert response.json() == {"tags": [], "tagging": "failed"}


def attach(client, event_id, tags):
    return client.post(f"/api/work-events/{event_id}/photos", data={"tags": tags},
                       files={"photo": ("pole.jpg", tiny_jpeg(), "image/jpeg")})


def test_a_photo_is_kept_with_its_work_event_and_only_the_tags_the_crew_member_kept(store):
    volume = FakeVolume()
    client = photo_client(store, FakeVision('{"tags": ["oil_leak", "corrosion"]}'), volume)
    event_id = client.post("/api/work-events", json=inspection()).json()["event_id"]
    suggested = suggest(client).json()["tags"]

    response = attach(client, event_id, [tag for tag in suggested if tag != "corrosion"])

    assert response.status_code == 201
    photos = client.get(f"/api/work-events/{event_id}/photos").json()
    assert [(p["photo_id"], p["event_id"], p["tags"]) for p in photos] == [
        (response.json()["photo_id"], event_id, ["oil_leak"])]
    assert photos[0]["volume_path"].startswith(f"/Volumes/test/bronze/photos/{event_id}/")
    assert volume.files == {photos[0]["volume_path"]: tiny_jpeg()}


def test_when_tagging_fails_the_work_event_and_its_photo_still_save_untagged(store):
    client = photo_client(store, FakeVision(error=TimeoutError("vision endpoint timed out")))

    assert suggest(client).json()["tagging"] == "failed"
    saved = client.post("/api/work-events", json=inspection())
    attached = attach(client, saved.json()["event_id"], [])

    assert (saved.status_code, attached.status_code) == (201, 201)
    assert [p["tags"] for p in client.get(f"/api/work-events/{saved.json()['event_id']}/photos").json()] == [[]]


def test_a_photo_with_a_tag_off_the_fixed_list_is_refused_and_nothing_is_kept(store):
    volume = FakeVolume()
    client = photo_client(store, volume=volume)
    event_id = client.post("/api/work-events", json=inspection()).json()["event_id"]

    response = attach(client, event_id, ["oil_leak", "rust_monster"])

    assert response.status_code == 422
    assert client.get(f"/api/work-events/{event_id}/photos").json() == []
    assert volume.files == {}


def test_a_photo_for_an_unknown_work_event_is_refused(store):
    volume = FakeVolume()

    response = attach(photo_client(store, volume=volume), "00000000-0000-0000-0000-000000000000", [])

    assert response.status_code == 404
    assert volume.files == {}


def test_attaching_a_photo_sends_it_to_bronze_on_the_write_back_run_the_save_queued(store):
    jobs = FakeJobs()
    client = TestClient(create_app(store=store, write_back=WriteBack(jobs, job_id=1), vision=FakeVision(),
                                   photo_volume=FakeVolume()))
    event_id = client.post("/api/work-events", json=inspection()).json()["event_id"]

    response = attach(client, event_id, ["oil_leak"])

    assert response.json()["write_back"] == "already_queued"
    assert jobs.started == 1


# The synced comparison and evaluation tables. The fleet above is scored with version 5.
RETRAIN_SYNCED = [
    """CREATE TABLE lakebase.model_comparison (
         alias TEXT PRIMARY KEY, model_version TEXT, split_date DATE, auc DOUBLE PRECISION,
         top_10pct_capture DOUBLE PRECISION, brier DOUBLE PRECISION, expected_failures DOUBLE PRECISION,
         actual_failures DOUBLE PRECISION, batch_lift DOUBLE PRECISION, batch_units_top_10pct BIGINT,
         compared_at TIMESTAMPTZ)""",
    """CREATE TABLE lakebase.challenger_scores (
         transformer_id TEXT PRIMARY KEY, champion_version TEXT, champion_p_fail_12m DOUBLE PRECISION,
         champion_risk_rank BIGINT, challenger_version TEXT, challenger_p_fail_12m DOUBLE PRECISION,
         challenger_risk_rank BIGINT, rank_change BIGINT, is_bad_batch_description BOOLEAN, compared_at TIMESTAMPTZ)""",
    """CREATE TABLE lakebase.model_evaluation (
         model_version TEXT, run_id TEXT, trained_at TIMESTAMPTZ, model TEXT, split_date DATE, replayed_records BIGINT,
         auc DOUBLE PRECISION, top_10pct_capture DOUBLE PRECISION, brier DOUBLE PRECISION,
         expected_failures DOUBLE PRECISION, actual_failures DOUBLE PRECISION, PRIMARY KEY (model_version, model))""",
    """INSERT INTO lakebase.model_evaluation VALUES
         ('4', 'r4', '2026-11-08 23:34Z', 'xgboost', '2025-10-31', 0, 0.746, 0.369, 0.0067, 65.7, 65),
         ('4', 'r4', '2026-11-08 23:34Z', 'cox', '2025-10-31', 0, 0.70, 0.30, 0.0070, 60.0, 65),
         ('5', 'r5', '2026-11-09 00:21Z', 'xgboost', '2025-10-31', 25, 0.753, 0.277, 0.0071, 79.4, 65),
         ('6', 'r6', '2026-11-09 03:00Z', 'xgboost', '2025-10-31', 31, 0.760, 0.300, 0.0069, 70.1, 65)""",
]


def comparison(champion: str, challenger: str) -> list[str]:
    """A comparison of two versions, with T-000001 in the Bad Batch moving up and T-000004 moving down."""
    return [
        f"""INSERT INTO lakebase.model_comparison VALUES
             ('champion', '{champion}', '2025-10-31', 0.746, 0.369, 0.0067, 65.7, 65, 2.9, 29, '2026-11-09 00:23Z'),
             ('challenger', '{challenger}', '2025-10-31', 0.753, 0.277, 0.0071, 79.4, 65, 4.0, 136, '2026-11-09 00:23Z')""",
        f"""INSERT INTO lakebase.challenger_scores VALUES
             ('T-000001', '{champion}', 0.10, 20, '{challenger}', 0.21, 3, 17, true, '2026-11-09 00:23Z'),
             ('T-000005', '{champion}', 0.12, 7, '{challenger}', 0.12, 7, 0, true, '2026-11-09 00:23Z'),
             ('T-000004', '{champion}', 0.09, 4, '{challenger}', 0.09, 10, -6, false, '2026-11-09 00:23Z'),
             ('T-000006', '{champion}', 0.01, 400, '{challenger}', 0.01, 398, 2, false, '2026-11-09 00:23Z')""",
    ]


def retrain_client(database, store, jobs, *seed):
    with psycopg.connect(database, autocommit=True) as connection:
        for statement in RETRAIN_SYNCED + list(seed):
            connection.execute(statement)
    return TestClient(create_app(store=store, write_back=WriteBack(FakeJobs(), job_id=1), retrain=Retrain(jobs, 2, 3)))


def test_after_a_promotion_the_settled_comparison_shows_no_challenger_and_promote_is_refused(database, store):
    jobs = FakeJobs()
    client = retrain_client(database, store, jobs, *comparison(champion="4", challenger="5"))

    screen = client.get("/api/retrain").json()
    promote = client.post("/api/retrain/promote")

    assert screen["challenger"] is None
    assert (screen["champion"]["model_version"], screen["champion"]["replayed_records"]) == ("5", 25)
    assert promote.status_code == 409
    assert jobs.started == 0


def test_a_challenger_is_shown_beside_the_champion_with_how_it_was_trained_and_can_be_promoted(database, store):
    jobs = FakeJobs()
    client = retrain_client(database, store, jobs, *comparison(champion="5", challenger="6"))

    screen = client.get("/api/retrain").json()
    promote = client.post("/api/retrain/promote")

    assert [(m["model_version"], m["auc"], m["replayed_records"]) for m in (screen["champion"], screen["challenger"])] \
        == [("5", 0.746, 25), ("6", 0.753, 31)]
    assert screen["challenger"]["trained_at"].startswith("2026-11-09T03:00")
    assert screen["batch"] == {"units": 2, "moved_up": 1, "mean_rank_change": 8.5, "rest_mean_rank_change": -2.0}
    assert promote.status_code == 202
    assert jobs.started_jobs == [3]


@pytest.mark.parametrize(("sort", "expected"), [
    ("rank_change", ["T-000001", "T-000006", "T-000005", "T-000004"]),
    ("challenger_rank", ["T-000001", "T-000005", "T-000004", "T-000006"]),
    ("champion_rank", ["T-000004", "T-000005", "T-000001", "T-000006"]),
])
def test_the_ranking_table_sorts_rank_changes_by_the_column_chosen(database, store, sort, expected):
    client = retrain_client(database, store, FakeJobs(), *comparison(champion="5", challenger="6"))

    rows = client.get("/api/retrain/ranking", params={"sort": sort}).json()

    assert [row["transformer_id"] for row in rows] == expected
    first = next(row for row in rows if row["transformer_id"] == "T-000001")
    assert (first["manufacturer"], first["is_bad_batch_description"], first["rank_change"]) == ("Voltaris", True, 17)


def test_the_ranking_table_is_empty_without_a_challenger(database, store):
    client = retrain_client(database, store, FakeJobs(), *comparison(champion="4", challenger="5"))

    assert client.get("/api/retrain/ranking").json() == []


def test_start_retrain_runs_ml_train_and_the_screen_shows_the_run(database, store):
    jobs = FakeJobs()
    client = retrain_client(database, store, jobs, *comparison(champion="4", challenger="5"))

    started = client.post("/api/retrain/train")

    assert started.status_code == 202
    assert jobs.started_jobs == [2]
    runs = client.get("/api/retrain").json()["runs"]
    assert runs["train"] == {"run_id": started.json()["run_id"], "state": "QUEUED", "result": None,
                             "url": f"https://runs/{started.json()['run_id']}"}


def test_a_second_retrain_is_refused_while_one_is_running(database, store):
    jobs = FakeJobs(active_states=["RUNNING"])
    client = retrain_client(database, store, jobs, *comparison(champion="4", challenger="5"))

    assert client.post("/api/retrain/train").status_code == 409
    assert jobs.started == 0


def test_the_about_page_credits_each_public_source_and_says_the_results_are_synthetic():
    page = TestClient(create_app(store=None, write_back=None)).get("/about")

    assert page.status_code == 200
    for source, licence in [("OpenStreetMap", "ODbL"), ("Australian Bureau of Statistics", "CC BY 4.0"),
                            ("Clean Energy Regulator", "CC BY 4.0"), ("SILO", "CC BY 4.0"),
                            ("DataVic", "CC BY 4.0"), ("Ausgrid", "No explicit licence")]:
        assert source in page.text and licence in page.text
    assert "tuned above the published evidence" in page.text


def bronze(client, run_id):
    return client.get(f"/api/write-back/{run_id}").json()


def test_the_presenter_can_see_a_save_reach_bronze_when_its_write_back_run_finishes(client, jobs):
    first = client.post("/api/work-events", json=inspection()).json()
    second = client.post("/api/work-events", json=inspection(notes="a second save, close behind")).json()

    assert first["write_back_run_id"] == second["write_back_run_id"]
    assert bronze(client, first["write_back_run_id"]) == {"reached_bronze": False, "state": "QUEUED", "result": None}
    jobs.finish(first["write_back_run_id"])
    assert bronze(client, first["write_back_run_id"]) == {"reached_bronze": True, "state": "TERMINATED",
                                                          "result": "SUCCESS"}


def test_a_failed_write_back_run_says_the_save_has_not_reached_bronze(client, jobs):
    run_id = client.post("/api/work-events", json=inspection()).json()["write_back_run_id"]
    jobs.finish(run_id, result="FAILED")

    assert bronze(client, run_id)["reached_bronze"] is False


def test_write_back_status_is_only_given_for_the_write_back_job(store, jobs):
    retrain_run = jobs.run_now(job_id=2).run_id
    client = TestClient(create_app(store=store, write_back=WriteBack(jobs, job_id=1)))

    assert client.get(f"/api/write-back/{retrain_run}").status_code == 404


# Plans (issue #2). Depots are fixed, so the scenarios use their own Transformers, each on its owner's side of the
# bay: T-200001 and T-200003 are a few km from the Geelong North Depot, T-200002 and T-200004 are 25-35 km away,
# and T-200005 is near Hastings, across the bay.
PLAN_SEED = """INSERT INTO lakebase.transformer
    (transformer_id, network_owner, feeder_id, pole_id, lat, lon, status, latest_condition, p_fail_12m, risk_band,
     replace_status, customers, customers_estimated) VALUES
    ('T-200001', 'bellarine', 'F-04', 'P-200001', -38.150, 144.360, 'in_service', 4, 0.21, 'critical', 'replace', 100, false),
    ('T-200002', 'bellarine', 'F-04', 'P-200002', -38.280, 144.620, 'failed_awaiting_replacement', NULL, NULL, NULL,
     'replace', 30, false),
    ('T-200003', 'bellarine', 'F-04', 'P-200003', -38.151, 144.361, 'in_service', 3, 0.09, 'high', 'monitor', 80, false),
    ('T-200004', 'bellarine', 'F-05', 'P-200004', -38.330, 144.320, 'in_service', 2, 0.12, 'high', 'monitor', 50, false),
    ('T-200005', 'peninsula', 'F-06', 'P-200005', -38.330, 145.150, 'in_service', 4, 0.30, 'critical', 'replace', 60, false),
    ('T-200006', 'bellarine', 'F-04', 'P-200006', -38.160, 144.370, 'in_service', 5, 0.004, 'low', 'replace', 40, false)
"""


@pytest.fixture
def planner(database, store, jobs):
    with psycopg.connect(database, autocommit=True) as connection:
        connection.execute(PLAN_SEED)
    return TestClient(create_app(store=store, write_back=WriteBack(jobs, job_id=1), today=lambda: TODAY, plan_seconds=1))


def plan_request(transformer_ids, **settings):
    return {"transformer_ids": transformer_ids, "crews": {"bellarine": 1}, "days": 1} | settings


def visited(plan):
    return [stop["transformer_id"] for route in plan["routes"] for stop in route["stops"]]


def test_plan_page_is_served_for_the_planners_laptop(client):
    response = client.get("/plan")
    assert response.status_code == 200
    assert "plan.js" in response.text


def test_candidates_start_as_every_failed_or_critical_transformer_with_its_value(client):
    response = client.get("/api/plan/candidates").json()

    # T-000003 is failed, so certain: 30 customers. T-000001 is critical: 0.21 × 100.
    assert [(c["transformer_id"], c["work"], c["outage_exposure"], c["earned"]) for c in response["candidates"]] == [
        ("T-000003", "replacement", 30.0, 30.0), ("T-000001", "replacement", 21.0, 21.0)]
    assert {d["network_owner"]: d["name"] for d in response["depots"]} == {
        "baycoast": "Moorabbin", "peninsula": "Hastings", "bellarine": "Geelong North"}
    assert response["defaults"]["crews"] == {"baycoast": 1, "peninsula": 1, "bellarine": 1}
    assert (response["defaults"]["days"], response["defaults"]["shift_hours"], response["cap"]) == (5, 8, 300)


def test_a_rated_5_transformer_with_low_risk_is_not_a_default_candidate_but_can_be_added(planner):
    defaults = {c["transformer_id"] for c in planner.get("/api/plan/candidates").json()["candidates"]}
    added = planner.get("/api/plan/candidates", params={"extra": ["T-200006"]}).json()["candidates"]

    assert "T-200006" not in defaults
    assert {"T-200001", "T-200002", "T-200005"} <= defaults
    (rated_5,) = [c for c in added if c["transformer_id"] == "T-200006"]
    assert rated_5["work"] == "replacement"


def test_extra_candidates_can_be_asked_for_but_never_decommissioned_ones(client):
    response = client.get("/api/plan/candidates", params={"extra": ["T-000004", "T-000002"]}).json()

    extra = {c["transformer_id"]: c for c in response["candidates"]}
    assert set(extra) == {"T-000001", "T-000003", "T-000004"}
    assert extra["T-000004"]["work"] == "inspection"
    assert extra["T-000004"]["earned"] == pytest.approx(0.09 * 80 * 0.25)


def test_a_far_off_failed_transformer_beats_a_nearby_critical_one_when_only_one_fits(planner):
    plan = planner.post("/api/plan", json=plan_request(["T-200001", "T-200002"])).json()

    assert visited(plan) == ["T-200002"]
    assert [s["transformer_id"] for s in plan["skipped"]] == ["T-200001"]
    assert plan["totals"]["covered_share"] == pytest.approx(30 / 51)


def test_a_second_day_fits_both_on_different_days(planner):
    plan = planner.post("/api/plan", json=plan_request(["T-200001", "T-200002"], days=2)).json()

    assert sorted(visited(plan)) == ["T-200001", "T-200002"]
    assert sorted(route["day"] for route in plan["routes"]) == [1, 2]
    assert plan["skipped"] == []


def test_the_lowest_value_stop_is_skipped_when_the_day_is_full(planner):
    plan = planner.post("/api/plan", json=plan_request(["T-200001", "T-200003", "T-200004"], shift_hours=6)).json()

    assert sorted(visited(plan)) == ["T-200001", "T-200003"]
    assert [s["transformer_id"] for s in plan["skipped"]] == ["T-200004"]


def test_every_route_leaves_and_returns_to_its_depot_within_the_day(planner):
    plan = planner.post("/api/plan", json=plan_request(
        ["T-200001", "T-200002", "T-200003", "T-200004", "T-200005"], crews={"bellarine": 1, "peninsula": 1}, days=2,
        day_start="06:30", shift_hours=7)).json()

    assert {route["network_owner"] for route in plan["routes"]} == {"bellarine", "peninsula"}
    for route in plan["routes"]:
        depot = (route["depot"]["lon"], route["depot"]["lat"])
        assert route["path"][0] == route["path"][-1] == list(depot)
        assert route["leave"] == "06:30"
        assert route["back"] <= "13:30"
        times = [route["leave"]] + [t for stop in route["stops"] for t in (stop["arrive"], stop["finish"])] + [route["back"]]
        assert times == sorted(times)
    totals = plan["totals"]
    assert totals["drive_hours"] > 0
    assert totals["work_hours"] == pytest.approx(sum(
        4 if stop["work"] == "replacement" else 0.5 for route in plan["routes"] for stop in route["stops"]))


def test_a_route_across_the_bay_is_drawn_around_it(planner):
    plan = planner.post("/api/plan", json=plan_request(["T-200005"], shift_hours=12)).json()

    (route,) = plan["routes"]
    around = [planning.AROUND_THE_BAY[1], planning.AROUND_THE_BAY[0]]
    assert route["path"] == [route["path"][0], around, [145.150, -38.330], around, route["path"][0]]


def test_a_crew_wont_cross_the_bay_when_driving_around_leaves_no_time_for_the_work(planner):
    plan = planner.post("/api/plan", json=plan_request(["T-200005"])).json()

    assert plan["routes"] == []
    assert [s["transformer_id"] for s in plan["skipped"]] == ["T-200005"]


def test_more_than_300_candidates_are_refused_with_a_way_forward(client):
    response = client.post("/api/plan", json=plan_request([f"T-{n:06d}" for n in range(301)]))

    assert response.status_code == 422
    assert "Narrow" in response.json()["detail"]


@pytest.mark.parametrize(
    ("request_overrides", "reason"),
    [
        ({"transformer_ids": ["T-000001", "T-999999"]}, "No current Transformer T-999999"),
        ({"transformer_ids": ["T-000002"]}, "No current Transformer T-000002"),
        ({"crews": {"bellarine": 0}}, "Add at least one Crew"),
    ],
)
def test_a_plan_without_crews_or_with_unknown_transformers_is_refused(client, request_overrides, reason):
    response = client.post("/api/plan", json=plan_request(["T-000001"]) | request_overrides)

    assert response.status_code == 422
    assert response.json()["detail"] == reason


def test_a_plan_writes_nothing_and_starts_no_job(planner, jobs):
    planner.post("/api/plan", json=plan_request(["T-200001", "T-200002"], days=2))

    assert planner.get("/api/transformers/T-200001/app-events").json() == []
    assert jobs.started == 0
