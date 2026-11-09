"""Lakebase access: synced reads from schema `lakebase`, app writes to schema `app` (ADR 0006)."""

from collections.abc import Callable
from typing import Any

from psycopg.rows import dict_row

VERSION_COLUMNS = (
    "event_id", "transformer_id", "pole_id", "network_owner", "event_ts", "entered_at", "updated_at",
    "event_type", "crew_id", "oil_leak", "bushing_condition", "tank_corrosion", "arrestor_condition",
    "overall_condition", "failure_mode", "replaced_with_transformer_id", "new_manufacturer", "notes", "source",
)


class PostgresStore:
    def __init__(self, connect: Callable[[], Any]):
        self._connect = connect

    def _query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall() if cursor.description else []

    def transformer(self, transformer_id: str) -> dict | None:
        rows = self._query("SELECT * FROM lakebase.transformer WHERE transformer_id = %s", (transformer_id,))
        return rows[0] if rows else None

    def insert_version(self, version: dict) -> dict:
        columns = ", ".join(VERSION_COLUMNS)
        placeholders = ", ".join(["%s"] * len(VERSION_COLUMNS))
        return self._query(
            f"INSERT INTO app.work_event_version ({columns}) VALUES ({placeholders}) "
            "RETURNING version_id, event_id, updated_at",
            tuple(version[column] for column in VERSION_COLUMNS),
        )[0]

    def app_events(self, transformer_id: str) -> list[dict]:
        return self._query(
            "SELECT * FROM app.work_event_latest WHERE transformer_id = %s ORDER BY event_ts DESC", (transformer_id,)
        )

    def versions(self, event_id: str) -> list[dict]:
        return self._query("SELECT * FROM app.work_event_version WHERE event_id = %s ORDER BY version_id", (event_id,))
