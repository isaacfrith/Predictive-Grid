"""Create the field app's own Postgres objects. Safe to re-run.

The app writes only to schema `app`, one row per saved version of a Work Event (ADR 0006). The synced
`lakebase` schema is read-only, since writing to a synced table breaks its sync.
"""

from lakebase_common import APP_TABLE, SOURCES, connect, parse_args


def statements() -> list[str]:
    sources = ", ".join(f"'{source}'" for source in SOURCES)
    return [
        "CREATE SCHEMA IF NOT EXISTS app",
        f"""
        CREATE TABLE IF NOT EXISTS {APP_TABLE} (
          version_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          event_id UUID NOT NULL,
          transformer_id TEXT NOT NULL,
          pole_id TEXT,
          network_owner TEXT,
          event_ts TIMESTAMPTZ NOT NULL,
          entered_at TIMESTAMPTZ NOT NULL,
          updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          event_type TEXT NOT NULL,
          crew_id TEXT,
          oil_leak BOOLEAN,
          bushing_condition SMALLINT,
          tank_corrosion SMALLINT,
          arrestor_condition SMALLINT,
          overall_condition SMALLINT,
          failure_mode TEXT,
          replaced_with_transformer_id TEXT,
          new_manufacturer TEXT,
          notes TEXT,
          source TEXT NOT NULL CHECK (source IN ({sources})),
          UNIQUE (event_id, updated_at)
        )
        """,
        f"CREATE INDEX IF NOT EXISTS work_event_version_updated_at ON {APP_TABLE} (updated_at)",
        f"CREATE INDEX IF NOT EXISTS work_event_version_transformer ON {APP_TABLE} (transformer_id)",
        # The latest version of each app event, so the app shows a save at once, before the sync catches up.
        f"""
        CREATE OR REPLACE VIEW app.work_event_latest AS
        SELECT DISTINCT ON (event_id) * FROM {APP_TABLE} ORDER BY event_id, updated_at DESC, version_id DESC
        """,
    ]


def main() -> None:
    args = parse_args()
    with connect(args.project) as connection:
        for statement in statements():
            connection.execute(statement)
    print(f"App objects ready in {args.project}")


if __name__ == "__main__":
    main()
