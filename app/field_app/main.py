"""The Predictive Grid field app: one process serving the JSON API and the browser screens."""

import datetime as dt
import logging
import os
import uuid
from dataclasses import asdict
from typing import Literal
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Query, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from field_app.assets import asset_detail, summary
from field_app.network_map import ASSET_TYPES, REPLACE_STATUSES, ROW_CAP, Viewport, viewport_features
from field_app.planning import CANDIDATE_CAP, CREW_SIZE, DEPOTS, PlanIn, Settings, candidate, solve
from field_app.photos import DEFECT_TAGS, photo_key, suggest_tags
from field_app.retrain import JOBS as RETRAIN_JOBS, challenger_is_current
from field_app.store import RANKING_ORDER
from field_app.work_events import EVENT_TYPES, FAILURE_MODES, WorkEventIn, new_version, problem

STATIC = Path(__file__).parent / "static"
logger = logging.getLogger(__name__)


def create_app(store, write_back, today=dt.date.today, map_row_cap=ROW_CAP, vision=None, photo_volume=None,
               retrain=None, plan_seconds=30) -> FastAPI:
    app = FastAPI(title="Predictive Grid")
    # A close-in map view is thousands of features, which compress about tenfold (Q35's 2 seconds).
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def field_screens() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/map")
    def network_map_page() -> FileResponse:
        return FileResponse(STATIC / "map.html")

    @app.get("/plan")
    def plan_page() -> FileResponse:
        return FileResponse(STATIC / "plan.html")

    @app.get("/about")
    def about() -> FileResponse:
        return FileResponse(STATIC / "about.html")

    # Q23: voice is checked on the iPhone before anything is built on it.
    @app.get("/voice-check")
    def voice_check() -> FileResponse:
        return FileResponse(STATIC / "voice-check.html")

    def save(event: WorkEventIn, transformer_id: str, previous: dict | None = None) -> dict:
        transformer = store.transformer(transformer_id)
        if transformer is None:
            raise HTTPException(404, f"No Transformer {transformer_id}")
        version = new_version(event, transformer, dt.datetime.now(dt.timezone.utc), previous)
        if reason := problem(version):
            raise HTTPException(422, reason)
        saved = store.insert_version(version)
        return {"event_id": str(saved["event_id"]), "version_id": saved["version_id"],
                "updated_at": saved["updated_at"].isoformat(),
                "replaced_with_transformer_id": version["replaced_with_transformer_id"], **start_write_back()}

    def start_write_back() -> dict:
        # The version is already in Lakebase, so the next run picks it up even if this start fails.
        try:
            status, run_id = write_back.start()
        except Exception:
            logger.exception("Couldn't start lakebase_to_bronze")
            status, run_id = "failed", None
        return {"write_back": status, "write_back_run_id": run_id}

    # Story 53: the presenter watches the run that carries a save, until it has reached bronze.
    @app.get("/api/write-back/{run_id}")
    def write_back_status(run_id: int) -> dict:
        status = write_back.status(run_id)
        if status is None:
            raise HTTPException(404, f"Run {run_id} isn't a write-back run")
        return status

    @app.post("/api/work-events", status_code=201)
    def save_work_event(event: WorkEventIn) -> dict:
        return save(event, event.transformer_id)

    # An edit is a new version of the same event; earlier versions stay (ADR 0006).
    @app.put("/api/work-events/{event_id}")
    def edit_work_event(event_id: uuid.UUID, event: WorkEventIn) -> dict:
        versions = store.versions(str(event_id))
        if not versions:
            raise HTTPException(404, f"No Work Event {event_id}")
        return save(event, versions[0]["transformer_id"], previous=versions[-1])

    @app.get("/api/work-events/{event_id}/versions")
    def work_event_versions(event_id: uuid.UUID) -> list[dict]:
        return [row | {"event_id": str(row["event_id"])} for row in store.versions(str(event_id))]

    # Tags are only suggestions, shown before the save; a failure leaves the photo untagged (story 50).
    @app.post("/api/photo-tags")
    def photo_tags(photo: UploadFile) -> dict:
        tags = suggest_tags(vision, photo.file.read(), photo.content_type)
        return {"tags": tags or [], "tagging": "failed" if tags is None else "ok"}

    # Attached after the save, so a photo that fails to upload never loses the record. The tags are the ones kept.
    @app.post("/api/work-events/{event_id}/photos", status_code=201)
    def attach_photo(event_id: uuid.UUID, photo: UploadFile, tags: list[Literal[DEFECT_TAGS]] = Form(default=[])) -> dict:
        if not store.versions(str(event_id)):
            raise HTTPException(404, f"No Work Event {event_id}")
        photo_id = str(uuid.uuid4())
        path = photo_volume.upload(photo_key(str(event_id), photo_id, photo.content_type), photo.file.read())
        saved = store.insert_photo(photo_id, str(event_id), path, tags)
        return {"photo_id": photo_id, "tags": tags, "created_at": saved["created_at"].isoformat(),
                **start_write_back()}

    @app.get("/api/work-events/{event_id}/photos")
    def work_event_photos(event_id: uuid.UUID) -> list[dict]:
        return store.photos(str(event_id))

    def compared() -> tuple[dict, dict | None]:
        comparison = store.model_comparison()
        champion_version = store.champion_version()
        if challenger_is_current(comparison, champion_version):
            return comparison["champion"], comparison["challenger"]
        return store.model_evaluation(champion_version) or {"model_version": champion_version}, None

    # The retrain screen (ADR 0004): the Challenger, if any, with its replayed records and when it was trained.
    @app.get("/api/retrain")
    def retrain_screen() -> dict:
        champion, challenger = compared()
        return {"champion": champion, "challenger": challenger,
                "batch": store.batch_movement() if challenger else None,
                "runs": {kind: latest_run(kind) for kind in RETRAIN_JOBS}}

    def latest_run(kind: str) -> dict | None:
        # The comparison still shows if the Jobs API is down; only the run status is missing.
        try:
            return retrain.latest(kind)
        except Exception:
            logger.exception("Couldn't read the %s runs", kind)
            return None

    def start(kind: str) -> dict:
        if retrain.active(kind):
            raise HTTPException(409, f"ml_{kind} is already running.")
        return {"run_id": retrain.start(kind)}

    @app.post("/api/retrain/train", status_code=202)
    def start_retrain() -> dict:
        return start("train")

    @app.get("/api/retrain/ranking")
    def retrain_ranking(sort: Literal[tuple(RANKING_ORDER)] = "rank_change",
                        limit: int = Query(100, ge=1, le=1000)) -> list[dict]:
        return store.ranking(sort, limit) if compared()[1] else []

    @app.post("/api/retrain/promote", status_code=202)
    def promote() -> dict:
        if compared()[1] is None:
            raise HTTPException(409, "No Challenger to promote. Start a retrain first.")
        return start("promote")

    @app.get("/api/transformers")
    def search(q: str) -> list[dict]:
        return [summary(row) for row in store.find(q.strip().upper())]

    @app.get("/api/transformers/nearest")
    def nearest(lat: float, lon: float, limit: int = Query(10, ge=1, le=50)) -> list[dict]:
        return [summary(row) | {"distance_m": row["distance_m"]} for row in store.nearest(lat, lon, limit)]

    @app.get("/api/transformers/at-risk")
    def at_risk(network_owner: str | None = None, feeder_id: str | None = None,
                limit: int = Query(100, ge=1, le=500)) -> list[dict]:
        return [summary(row) for row in store.at_risk(network_owner, feeder_id, limit)]

    # The app serves every Network Owner (ADR 0002); these filters are a convenience, not access control.
    @app.get("/api/filters")
    def filters() -> dict:
        return {"network_owners": store.network_owners()}

    @app.get("/api/form-options")
    def form_options() -> dict:
        return {"event_types": EVENT_TYPES, "failure_modes": FAILURE_MODES,
                "crews": store.crews(), "manufacturers": store.manufacturers()}

    @app.get("/api/map/extent")
    def network_map_extent() -> dict:
        return store.map_extent()

    # The app serves every Network Owner (ADR 0002); the owner filter is a convenience, not access control.
    @app.get("/api/map")
    def network_map(
        west: float, south: float, east: float, north: float, zoom: int = Query(ge=0, le=22),
        network_owner: str | None = None,
        replace_status: list[Literal[REPLACE_STATUSES]] = Query(default=[]),
        asset_type: list[Literal[ASSET_TYPES]] = Query(default=list(ASSET_TYPES)),
    ) -> dict:
        viewport = Viewport(west, south, east, north, zoom, network_owner, tuple(replace_status), tuple(asset_type))
        return viewport_features(store, viewport, map_row_cap)

    # Plans (issue #2): a what-if that reads the synced tables, writes nothing and starts no job.
    @app.get("/api/plan/candidates")
    def plan_candidates(extra: list[str] = Query(default=[]),
                        inspection_credit: float = Query(Settings.inspection_credit, ge=0, le=1)) -> dict:
        settings = Settings(crews={}, inspection_credit=inspection_credit)
        candidates = [candidate(row, settings) for row in store.plan_candidates(extra)]
        return {"candidates": sorted(candidates, key=lambda c: -c["earned"]),
                "depots": [{"network_owner": owner, **depot} for owner, depot in DEPOTS.items()],
                "cap": CANDIDATE_CAP, "crew_size": CREW_SIZE,
                "defaults": asdict(Settings(crews={owner: 1 for owner in DEPOTS}))}

    @app.post("/api/plan")
    def plan(request: PlanIn) -> dict:
        transformer_ids = list(dict.fromkeys(request.transformer_ids))
        if len(transformer_ids) > CANDIDATE_CAP:
            raise HTTPException(422, f"Narrow the list to {CANDIDATE_CAP} candidates or fewer, by owner or Risk Band.")
        if not any(request.crews.values()):
            raise HTTPException(422, "Add at least one Crew")
        transformers = store.current_transformers(transformer_ids)
        found = {row["transformer_id"] for row in transformers}
        if missing := [t for t in transformer_ids if t not in found]:
            raise HTTPException(422, f"No current Transformer {', '.join(missing)}")
        return solve(transformers, request.settings(), plan_seconds)

    @app.get("/api/transformers/{transformer_id}")
    def transformer_detail(transformer_id: str) -> dict:
        transformer = store.asset(transformer_id)
        if transformer is None:
            raise HTTPException(404, f"No Transformer {transformer_id}")
        detail = asset_detail(transformer, today())
        return detail | {"work_events": store.history(transformer_id)}

    @app.get("/api/transformers/{transformer_id}/app-events")
    def app_events(transformer_id: str) -> list[dict]:
        return [row | {"event_id": str(row["event_id"])} for row in store.app_events(transformer_id)]

    return app


if __name__ == "__main__":
    import uvicorn

    from field_app.lakebase import production_dependencies

    logging.basicConfig(level=logging.INFO)
    app = create_app(**production_dependencies())
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("DATABRICKS_APP_PORT", 8000)))
