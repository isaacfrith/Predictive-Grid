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
from field_app.main import create_app  # noqa: E402
from field_app.store import PostgresStore  # noqa: E402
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
    """Stands in for the Jobs API, with the run states the write-back job can be in."""

    def __init__(self, active_states=(), fail=False):
        self.active_states = list(active_states)
        self.fail = fail
        self.started = 0

    def list_runs(self, job_id, active_only):
        if self.fail:
            raise RuntimeError("Jobs API unavailable")
        return [SimpleNamespace(state=SimpleNamespace(life_cycle_state=SimpleNamespace(value=state)))
                for state in self.active_states]

    def run_now(self, job_id):
        self.started += 1
        self.active_states.append("QUEUED")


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
        for statement in pg_setup.statements() + SYNCED:
            connection.execute(statement)
    return PostgresStore(lambda: psycopg.connect(database))


@pytest.fixture
def jobs():
    return FakeJobs()


@pytest.fixture
def client(store, jobs):
    return TestClient(create_app(store=store, write_back=WriteBack(jobs, job_id=1), today=lambda: TODAY))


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
