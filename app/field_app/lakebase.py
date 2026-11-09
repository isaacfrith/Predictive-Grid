"""Connections to the fieldapp database as the app's service principal."""

import os
import time

import psycopg

TOKEN_SECONDS = 50 * 60  # Lakebase tokens last an hour
CONNECT_ATTEMPTS = 4


class LakebaseConnector:
    """Opens connections with a cached OAuth token, retrying while an idle compute wakes up.

    PGHOST, PGDATABASE, PGUSER and PGSSLMODE come from the app's postgres resource.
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

    def __call__(self) -> psycopg.Connection:
        for attempt in range(CONNECT_ATTEMPTS):
            try:
                return psycopg.connect(password=self._password(), connect_timeout=10)
            except psycopg.OperationalError:
                if attempt == CONNECT_ATTEMPTS - 1:
                    raise
                time.sleep(2**attempt)


def production_dependencies():
    from databricks.sdk import WorkspaceClient

    from field_app.store import PostgresStore
    from field_app.write_back import WriteBack

    workspace = WorkspaceClient()
    store = PostgresStore(LakebaseConnector(workspace, os.environ["LAKEBASE_ENDPOINT"]))
    write_back = WriteBack(workspace.jobs, job_id=int(os.environ["WRITE_BACK_JOB_ID"]))
    return {"store": store, "write_back": write_back}
