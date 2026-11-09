"""Connections to the fieldapp database as the app's service principal."""

import os
import time

import psycopg
from psycopg_pool import ConnectionPool

TOKEN_SECONDS = 50 * 60  # Lakebase tokens last an hour
# A connection authenticates once, so it outlives its token; recycling it anyway keeps each one short-lived.
CONNECTION_SECONDS = 30 * 60


class LakebaseConnector:
    """A pool of connections, each opened with a cached OAuth token.

    PGHOST, PGDATABASE, PGUSER and PGSSLMODE come from the app's postgres resource. Reusing connections keeps
    a map viewport within its 2 seconds (Q35). Each connection is checked before use, and a new one is retried
    while an idle compute wakes up, so the first tap of a demo doesn't fail.
    """

    def __init__(self, workspace, endpoint: str):
        self._workspace = workspace
        self._endpoint = endpoint
        self._token, self._expires = None, 0.0

    def _password(self) -> str:
        if time.monotonic() >= self._expires:
            self._token = self._workspace.postgres.generate_database_credential(endpoint=self._endpoint).token
            self._expires = time.monotonic() + TOKEN_SECONDS
        return self._token

    def pool(self) -> ConnectionPool:
        password = self._password

        class TokenConnection(psycopg.Connection):
            @classmethod
            def connect(cls, conninfo: str = "", **kwargs):
                return super().connect(conninfo, password=password(), connect_timeout=10, **kwargs)

        return ConnectionPool(
            connection_class=TokenConnection, min_size=1, max_size=8, max_lifetime=CONNECTION_SECONDS,
            check=ConnectionPool.check_connection, reconnect_timeout=120, open=True,
        )


def production_dependencies():
    from databricks.sdk import WorkspaceClient

    from field_app.photos import PhotoVolume, VisionEndpoint
    from field_app.retrain import Retrain
    from field_app.store import PostgresStore
    from field_app.write_back import WriteBack

    workspace = WorkspaceClient()
    pool = LakebaseConnector(workspace, os.environ["LAKEBASE_ENDPOINT"]).pool()
    store = PostgresStore(pool.connection)
    write_back = WriteBack(workspace.jobs, job_id=int(os.environ["WRITE_BACK_JOB_ID"]))
    vision = VisionEndpoint(workspace, os.environ["VISION_ENDPOINT"])
    photo_volume = PhotoVolume(workspace.files, os.environ["PHOTOS_VOLUME"])
    retrain = Retrain(workspace.jobs, int(os.environ["TRAIN_JOB_ID"]), int(os.environ["PROMOTE_JOB_ID"]))
    return {"store": store, "write_back": write_back, "vision": vision, "photo_volume": photo_volume,
            "retrain": retrain}
