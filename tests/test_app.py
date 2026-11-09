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

# A small slice of the synced serving tables, enough for the app to look Transformers up.
SYNCED = [
    "CREATE SCHEMA IF NOT EXISTS lakebase",
    """CREATE TABLE lakebase.transformer (
         transformer_id TEXT PRIMARY KEY, pole_id TEXT, network_owner TEXT, feeder_id TEXT, status TEXT,
         manufacturer TEXT, kva_rating INT, phases INT)""",
    """INSERT INTO lakebase.transformer VALUES
         ('T-000001', 'P-1', 'baycoast', 'F-01', 'in_service', 'Voltaris', 100, 3),
         ('T-000002', 'P-2', 'peninsula', 'F-02', 'decommissioned', 'Corvane', 50, 1)""",
]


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
    return TestClient(create_app(store=store, write_back=WriteBack(jobs, job_id=1)))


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
            for e in history] == [(saved["event_id"], "inspection", 4, "P-1", "baycoast", "form")]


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
