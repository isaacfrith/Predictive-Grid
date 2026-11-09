"""Refresh the Lakebase snapshot copies of the serving tables, one at a time.

Snapshot synced tables only update when their pipeline runs. Free Edition allows one active pipeline
of a type at once, so they run in turn.
"""

import time

from databricks.sdk import WorkspaceClient

from lakebase_common import SYNCED_SCHEMA, SYNCED_TABLES, connect, parse_args
from pg_setup import map_index_statements

POLL_SECONDS = 15
TIMEOUT_SECONDS = 30 * 60


def main() -> None:
    args = parse_args()
    workspace = WorkspaceClient()
    for table in SYNCED_TABLES:
        name = f"synced_tables/{args.catalog}.{SYNCED_SCHEMA}.{table}"
        pipeline_id = workspace.postgres.get_synced_table(name).status.pipeline_id
        update_id = workspace.pipelines.start_update(pipeline_id).update_id
        started = time.monotonic()
        while True:
            state = workspace.pipelines.get_update(pipeline_id, update_id).update.state.value
            if state in ("COMPLETED", "FAILED", "CANCELED"):
                break
            if time.monotonic() - started > TIMEOUT_SECONDS:
                raise TimeoutError(f"Sync of {table} still {state} after {TIMEOUT_SECONDS}s")
            time.sleep(POLL_SECONDS)
        print(f"{table}: {state} in {time.monotonic() - started:.0f}s")
        if state != "COMPLETED":
            raise RuntimeError(f"Sync of {table} ended {state}")
    with connect(args.project, workspace) as connection:
        for statement in map_index_statements():
            connection.execute(statement)
    print("Map indexes ready")


if __name__ == "__main__":
    main()
