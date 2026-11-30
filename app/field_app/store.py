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

# Each map asset type: its columns for the card, its tables, where it sits, and which rows are drawn.
# A Span sits at its from-Pole for clustering, and is in view if either end is.
MAP_ASSETS = {
    "transformer": (
        "'transformer' AS kind, transformer_id AS id, lat, lon, network_owner, feeder_id, pole_id, status, "
        "replace_status, risk_band, risk_rank, manufacturer, install_date",
        "lakebase.transformer a", "a.lat", "a.lon", "a.status != 'decommissioned'",
    ),
    "pole": (
        "'pole' AS kind, pole_id AS id, lat, lon, network_owner, feeder_id, transformer_id, install_year, "
        "replace_status, status_reason",
        "lakebase.pole a", "a.lat", "a.lon", "true",
    ),
    "span": (
        "'span' AS kind, span_id AS id, wkt, a.network_owner, a.feeder_id, from_pole_id, to_pole_id, length_m, "
        "a.install_year, a.replace_status, a.status_reason",
        "lakebase.line_span a JOIN lakebase.pole f ON f.pole_id = a.from_pole_id "
        "JOIN lakebase.pole t ON t.pole_id = a.to_pole_id",
        "f.lat", "f.lon", "true",
    ),
}
# The ranking table's sorts: biggest risers first, or either model's rank, riskiest first.
RANKING_ORDER = {
    "rank_change": "s.rank_change DESC", "challenger_rank": "s.challenger_risk_rank",
    "champion_rank": "s.champion_risk_rank",
}
# What a Plan needs to value and route a Transformer (issue #2).
PLAN_COLUMNS = (
    "transformer_id, network_owner, feeder_id, lat, lon, status, risk_band, p_fail_12m, latest_condition, customers, "
    "customers_estimated"
)
IN_BOX = "{lat} BETWEEN %(south)s AND %(north)s AND {lon} BETWEEN %(west)s AND %(east)s"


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

    def plan_candidates(self, extra_ids: list[str]) -> list[dict]:
        """Failed Awaiting Replacement and critical Transformers, plus any others the Planner added."""
        return self._query(
            f"SELECT {PLAN_COLUMNS} FROM lakebase.transformer WHERE status != 'decommissioned' "
            "AND (status = 'failed_awaiting_replacement' OR risk_band = 'critical' OR transformer_id = ANY(%s))",
            (extra_ids,),
        )

    def current_transformers(self, transformer_ids: list[str]) -> list[dict]:
        return self._query(
            f"SELECT {PLAN_COLUMNS} FROM lakebase.transformer WHERE status != 'decommissioned' "
            "AND transformer_id = ANY(%s)",
            (transformer_ids,),
        )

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

    def map_extent(self) -> dict:
        return self._query("SELECT min(lon) AS west, min(lat) AS south, max(lon) AS east, max(lat) AS north "
                           "FROM lakebase.pole")[0]

    def map_assets(self, asset_type: str, viewport, limit: int) -> list[dict]:
        columns, tables, lat, lon, condition = MAP_ASSETS[asset_type]
        in_view = IN_BOX.format(lat=lat, lon=lon)
        if asset_type == "span":
            in_view = f"(({in_view}) OR ({IN_BOX.format(lat='t.lat', lon='t.lon')}))"
        return self._query(
            f"SELECT {columns} FROM {tables} WHERE {condition} AND {in_view} AND {self._map_filters()} "
            "ORDER BY id LIMIT %(limit)s",
            self._map_params(viewport) | {"limit": limit},
        )

    def map_clusters(self, viewport) -> list[dict]:
        """Grid cells with a count, a centre and the worst Replace Status inside (0 ok, 1 monitor, 2 replace)."""
        located = " UNION ALL ".join(
            f"SELECT {lat} AS lat, {lon} AS lon, a.replace_status FROM {tables} "
            f"WHERE {condition} AND {IN_BOX.format(lat=lat, lon=lon)} AND {self._map_filters()}"
            for asset_type, (_, tables, lat, lon, condition) in MAP_ASSETS.items()
            if asset_type in viewport.asset_types
        )
        if not located:
            return []
        return self._query(
            f"""
            SELECT floor(lon / %(cell)s)::int AS x, floor(lat / %(cell)s)::int AS y, count(*) AS count,
                   avg(lat) AS lat, avg(lon) AS lon,
                   max(CASE replace_status WHEN 'replace' THEN 2 WHEN 'monitor' THEN 1 ELSE 0 END) AS worst
            FROM ({located}) located
            GROUP BY 1, 2
            ORDER BY 1, 2
            """,
            self._map_params(viewport) | {"cell": viewport.cluster_degrees},
        )

    @staticmethod
    def _map_filters() -> str:
        return ("(%(owner)s::text IS NULL OR a.network_owner = %(owner)s) "
                "AND (cardinality(%(statuses)s::text[]) = 0 OR a.replace_status = ANY(%(statuses)s::text[]))")

    @staticmethod
    def _map_params(viewport) -> dict:
        return {"south": viewport.south, "north": viewport.north, "west": viewport.west, "east": viewport.east,
                "owner": viewport.network_owner, "statuses": list(viewport.replace_statuses)}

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

    def insert_photo(self, photo_id: str, event_id: str, volume_path: str, tags: list[str]) -> dict:
        return self._query(
            "INSERT INTO app.work_event_photo (photo_id, event_id, volume_path, tags) VALUES (%s, %s, %s, %s) "
            "RETURNING created_at",
            (photo_id, event_id, volume_path, tags),
        )[0]

    def photos(self, event_id: str) -> list[dict]:
        return self._query(
            "SELECT photo_id::text, event_id::text, volume_path, tags, created_at FROM app.work_event_photo "
            "WHERE event_id = %s ORDER BY created_at, photo_id", (event_id,))

    def champion_version(self) -> str | None:
        """The version the fleet's current Risk comes from."""
        rows = self._query("SELECT model_version FROM lakebase.transformer WHERE risk_rank IS NOT NULL "
                           "GROUP BY model_version ORDER BY count(*) DESC LIMIT 1")
        return rows[0]["model_version"] if rows else None

    def model_comparison(self) -> dict:
        """The latest comparison by alias, each with its training context from the model evaluation."""
        rows = self._query(
            "SELECT c.*, e.trained_at, e.replayed_records FROM lakebase.model_comparison c "
            "LEFT JOIN lakebase.model_evaluation e ON e.model_version = c.model_version AND e.model = 'xgboost'")
        return {row["alias"]: row for row in rows}

    def model_evaluation(self, model_version: str) -> dict | None:
        rows = self._query("SELECT * FROM lakebase.model_evaluation WHERE model_version = %s AND model = 'xgboost'",
                           (model_version,))
        return rows[0] if rows else None

    def batch_movement(self) -> dict:
        """How the Challenger moved the Bad Batch: units moving up the ranking, and mean rank change against the rest."""
        return self._query(
            """
            SELECT count(*) FILTER (WHERE is_bad_batch_description) AS units,
                   count(*) FILTER (WHERE is_bad_batch_description AND rank_change > 0) AS moved_up,
                   round(avg(rank_change) FILTER (WHERE is_bad_batch_description), 1)::float AS mean_rank_change,
                   round(avg(rank_change) FILTER (WHERE NOT is_bad_batch_description), 1)::float AS rest_mean_rank_change
            FROM lakebase.challenger_scores
            """
        )[0]

    def ranking(self, order_by: str, limit: int) -> list[dict]:
        """Each Transformer's rank under both models. `order_by` is one of RANKING_ORDER's keys."""
        return self._query(
            "SELECT s.transformer_id, t.manufacturer, t.network_owner, s.champion_risk_rank, s.challenger_risk_rank, "
            "s.rank_change, s.champion_p_fail_12m, s.challenger_p_fail_12m, s.is_bad_batch_description "
            "FROM lakebase.challenger_scores s LEFT JOIN lakebase.transformer t USING (transformer_id) "
            f"ORDER BY {RANKING_ORDER[order_by]}, s.transformer_id LIMIT %s",
            (limit,),
        )
