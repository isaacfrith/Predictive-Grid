"""Lakebase access: synced reads from schema `lakebase`, app writes to schema `app` (ADR 0006)."""

from collections.abc import Callable
from typing import Any

from psycopg.rows import dict_row

VERSION_COLUMNS = (
    "event_id", "transformer_id", "pole_id", "network_owner", "event_ts", "entered_at", "updated_at",
    "event_type", "crew_id", "oil_leak", "bushing_condition", "tank_corrosion", "arrestor_condition",
    "overall_condition", "failure_mode", "replaced_with_transformer_id", "new_manufacturer", "notes", "source",
)

HISTORY_COLUMNS = (
    "event_id", "event_type", "event_ts", "entered_at", "updated_at", "crew_id", "oil_leak", "overall_condition",
    "bushing_condition", "tank_corrosion", "arrestor_condition", "failure_mode", "replaced_with_transformer_id",
    "notes", "source",
)


class PostgresStore:
    def __init__(self, connect: Callable[[], Any]):
        self._connect = connect

    def _query(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        with self._connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall() if cursor.description else []

    def transformer(self, transformer_id: str) -> dict | None:
        rows = self._query("SELECT * FROM lakebase.transformer WHERE transformer_id = %s", (transformer_id,))
        return rows[0] if rows else None

    def find(self, transformer_or_pole_id: str) -> list[dict]:
        """The Transformer with this ID, or every Transformer that has been on this Pole, current ones first."""
        return self._query(
            "SELECT * FROM lakebase.transformer WHERE transformer_id = %(id)s OR pole_id = %(id)s "
            "ORDER BY status = 'decommissioned', transformer_id",
            {"id": transformer_or_pole_id},
        )

    def nearest(self, lat: float, lon: float, limit: int) -> list[dict]:
        """Transformers still on a Pole, closest first. Flat-earth distance is accurate enough across a Study Area."""
        return self._query(
            """
            SELECT *, 111320 * sqrt(power(lat - %(lat)s, 2) + power((lon - %(lon)s) * cos(radians(%(lat)s)), 2))
                      AS distance_m
            FROM lakebase.transformer
            WHERE status != 'decommissioned'
            ORDER BY distance_m
            LIMIT %(limit)s
            """,
            {"lat": lat, "lon": lon, "limit": limit},
        )

    def at_risk(self, network_owner: str | None, feeder_id: str | None, limit: int) -> list[dict]:
        """In-service Transformers in the high or critical Risk Band, riskiest first."""
        return self._query(
            """
            SELECT * FROM lakebase.transformer
            WHERE status = 'in_service' AND risk_band IN ('high', 'critical')
              AND (%(owner)s::text IS NULL OR network_owner = %(owner)s)
              AND (%(feeder)s::text IS NULL OR feeder_id = %(feeder)s)
            ORDER BY risk_rank
            LIMIT %(limit)s
            """,
            {"owner": network_owner, "feeder": feeder_id, "limit": limit},
        )

    def network_owners(self) -> list[dict]:
        """Every Network Owner with the Feeders its Transformers are on, for the list filters."""
        return self._query(
            """
            SELECT o.network_owner, o.display_name,
                   coalesce(array_agg(DISTINCT t.feeder_id ORDER BY t.feeder_id)
                            FILTER (WHERE t.feeder_id IS NOT NULL), '{}') AS feeders
            FROM lakebase.network_owner o
            LEFT JOIN lakebase.transformer t USING (network_owner)
            GROUP BY o.network_owner, o.display_name
            ORDER BY o.network_owner
            """
        )

    def crews(self) -> list[str]:
        return [row["crew_id"] for row in self._query(
            "SELECT DISTINCT crew_id FROM lakebase.work_event WHERE crew_id IS NOT NULL ORDER BY crew_id")]

    def manufacturers(self) -> list[str]:
        return [row["manufacturer"] for row in self._query(
            "SELECT DISTINCT manufacturer FROM lakebase.transformer WHERE manufacturer IS NOT NULL ORDER BY manufacturer")]

    def asset(self, transformer_id: str) -> dict | None:
        """A Transformer with its Network Owner's name and the size of the fleet its Risk was ranked in."""
        rows = self._query(
            "SELECT t.*, o.display_name AS network_owner_name, "
            "(SELECT count(*) FROM lakebase.transformer WHERE risk_rank IS NOT NULL) AS scored_transformers "
            "FROM lakebase.transformer t LEFT JOIN lakebase.network_owner o USING (network_owner) "
            "WHERE t.transformer_id = %s",
            (transformer_id,),
        )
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

    def history(self, transformer_id: str) -> list[dict]:
        """Synced Work Events merged with app saves the refresh hasn't processed yet, newest first.

        An app save is pending until a synced row has caught up with its latest version, so an edit made
        after a refresh shows at once too. Status and Risk still change only after the next refresh (Q26).
        """
        columns = ", ".join(HISTORY_COLUMNS)
        app_columns = ", ".join(f"a.{c}::text" if c == "event_id" else f"a.{c}" for c in HISTORY_COLUMNS)
        return self._query(
            f"""
            WITH pending AS (
              SELECT {app_columns}, false AS processed
              FROM app.work_event_latest a
              LEFT JOIN lakebase.work_event s ON s.event_id = a.event_id::text
              WHERE a.transformer_id = %(id)s AND (s.event_id IS NULL OR s.updated_at < a.updated_at)
            )
            SELECT * FROM pending
            UNION ALL
            SELECT {columns}, true FROM lakebase.work_event
            WHERE transformer_id = %(id)s AND event_id NOT IN (SELECT event_id FROM pending)
            ORDER BY event_ts DESC, updated_at DESC
            """,
            {"id": transformer_id},
        )

    def versions(self, event_id: str) -> list[dict]:
        return self._query("SELECT * FROM app.work_event_version WHERE event_id = %s ORDER BY version_id", (event_id,))
