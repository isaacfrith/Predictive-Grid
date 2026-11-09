import re
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "src" / "pipeline"))
sys.path.insert(0, str(ROOT / "src" / "synth"))

import failures  # noqa: E402
import setup  # noqa: E402

TRANSFORMATIONS = ROOT / "src" / "pipeline" / "transformations"


def test_pipeline_model_write_back_and_app_never_read_ground_truth():
    # Grants can't enforce this for a single admin user, so the code is checked instead.
    for folder in (ROOT / "src" / "pipeline", ROOT / "src" / "ml", ROOT / "src" / "lakebase", ROOT / "app"):
        for path in folder.rglob("*"):
            if path.suffix in {".py", ".sql"}:
                assert not re.search(r"\btruth\.", path.read_text()), path


def test_validation_accepts_every_failure_mode_the_generator_draws():
    assert set(setup.FAILURE_MODES) == set(failures.FAILURE_MODES)


def test_every_serving_table_has_a_filtered_gold_twin():
    serving = {path.stem for path in (TRANSFORMATIONS / "serving").glob("*.sql")}
    gold = {path.stem for path in (TRANSFORMATIONS / "gold").glob("*.sql")}
    assert serving == gold
    for path in (TRANSFORMATIONS / "gold").glob("*.sql"):
        text = path.read_text()
        assert "WITH ROW FILTER ${catalog}.ref.owner_visible ON (network_owner)" in text, path
        assert f"FROM serving.{path.stem};" in text, path


def test_setup_creates_the_functions_the_pipeline_calls():
    created = set(re.findall(r"FUNCTION \{c\}\.(ref\.\w+)", Path(setup.__file__).read_text()))
    called = set()
    for path in TRANSFORMATIONS.rglob("*.sql"):
        called |= set(re.findall(r"\$\{catalog\}\.(ref\.\w+)", path.read_text()))
    assert called <= created
    assert called == {"ref.owner_visible", "ref.mask_crew", "ref.work_event_problem"}


def test_the_app_checks_work_events_against_the_pipeline_lists():
    sys.path.insert(0, str(ROOT / "app"))
    from field_app import work_events

    assert work_events.EVENT_TYPES == setup.EVENT_TYPES
    assert work_events.FAILURE_MODES == setup.FAILURE_MODES
