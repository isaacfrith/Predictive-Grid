"""Settings and the Postgres connection shared by the Lakebase tasks."""

import argparse
from dataclasses import dataclass

BRANCH = "production"
ENDPOINT = "primary"
DATABASE = "fieldapp"
SYNCED_SCHEMA = "lakebase"
APP_TABLE = "app.work_event_version"
PHOTO_TABLE = "app.work_event_photo"
# Each synced table and its source schema: the serving copies, then the retrain screen's model comparison.
SYNCED_TABLES = {
    "transformer": "serving", "pole": "serving", "line_span": "serving", "work_event": "serving",
    "feeder_summary": "serving", "network_owner": "serving",
    "model_comparison": "ml", "challenger_scores": "ml", "model_evaluation": "ml",
}
SOURCES = ("form", "voice", "replay")
# The columns a saved version carries, in bronze.app_work_event order.
EVENT_COLUMNS = (
    "event_id",
    "transformer_id",
    "pole_id",
    "network_owner",
    "event_ts",
    "entered_at",
    "updated_at",
    "event_type",
    "crew_id",
    "oil_leak",
    "bushing_condition",
    "tank_corrosion",
    "arrestor_condition",
    "overall_condition",
    "failure_mode",
    "replaced_with_transformer_id",
    "new_manufacturer",
    "notes",
    "source",
)


# The columns a photo carries, in bronze.app_work_event_photo order.
PHOTO_COLUMNS = ("photo_id", "event_id", "volume_path", "tags", "created_at")


@dataclass(frozen=True)
class Args:
    catalog: str
    project: str
    app_client_id: str | None = None

    def table(self, name: str) -> str:
        return f"{self.catalog}.{name}"


def parse_args() -> Args:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--app-client-id", help="The field app's service principal, granted access by pg_setup")
    parsed = parser.parse_args()
    return Args(parsed.catalog, parsed.project, parsed.app_client_id)


def connect(project: str, workspace=None):
    """A connection to the fieldapp database as the current user, with a fresh OAuth token."""
    import psycopg
    from databricks.sdk import WorkspaceClient

    workspace = workspace or WorkspaceClient()
    endpoint = f"projects/{project}/branches/{BRANCH}/endpoints/{ENDPOINT}"
    host = workspace.postgres.get_endpoint(endpoint).status.hosts.host
    token = workspace.postgres.generate_database_credential(endpoint=endpoint).token
    user = workspace.current_user.me().user_name
    return psycopg.connect(host=host, dbname=DATABASE, user=user, password=token, sslmode="require")
