import re
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "src" / "lakebase"))
sys.path.insert(0, str(ROOT / "src" / "pipeline"))

import lakebase_common  # noqa: E402
import pg_setup  # noqa: E402
import setup  # noqa: E402


def bronze_app_columns() -> list[str]:
    ddl = next(s for s in setup.statements("c") if "bronze.app_work_event (" in s)
    body = ddl[ddl.index("(") + 1 : ddl.rindex(")")]
    return [line.split()[0] for line in body.strip().splitlines() if line.strip()]


def test_app_versions_carry_exactly_the_bronze_columns():
    assert list(lakebase_common.EVENT_COLUMNS) == bronze_app_columns()


def test_app_table_has_every_event_column_and_allows_only_known_sources():
    ddl = next(s for s in pg_setup.statements() if "CREATE TABLE" in s)
    columns = {match for match in re.findall(r"^\s+([a-z_]+) ", ddl, re.MULTILINE)}
    assert set(lakebase_common.EVENT_COLUMNS) <= columns
    sources = re.search(r"source IN \(([^)]*)\)", ddl).group(1)
    assert sources == ", ".join(f"'{source}'" for source in lakebase_common.SOURCES)


def test_every_synced_table_is_declared_in_the_bundle():
    bundle = (ROOT / "resources" / "lakebase.yml").read_text()
    for table, source_schema in lakebase_common.SYNCED_TABLES.items():
        assert f"${{var.catalog}}.lakebase.{table}" in bundle
        assert f"${{var.catalog}}.{source_schema}.{table}" in bundle


def test_app_photos_carry_exactly_the_bronze_photo_columns():
    ddl = next(s for s in setup.statements("c") if "bronze.app_work_event_photo (" in s)
    body = ddl[ddl.index("(") + 1 : ddl.rindex(")")]
    bronze = [line.split()[0] for line in body.strip().splitlines() if line.strip()]
    app = next(s for s in pg_setup.statements() if f"{lakebase_common.PHOTO_TABLE} (" in s)
    assert list(lakebase_common.PHOTO_COLUMNS) == bronze
    assert set(bronze) <= set(re.findall(r"^\s+([a-z_]+) ", app, re.MULTILINE))
