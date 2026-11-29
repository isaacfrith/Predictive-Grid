import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src" / "ml"))

import ml_common  # noqa: E402

xgb = pytest.importorskip("xgboost")
train = pytest.importorskip("train")


def test_split_date_is_a_year_before_history_end():
    args = ml_common.Args("c", dt.date(2026, 10, 31), 1)
    assert args.split_date == dt.date(2025, 10, 31)
    assert args.model_name == "c.ml.transformer_failure"


def test_survival_bounds_censor_everything_after_the_label_end():
    snapshot = pd.Series(pd.to_datetime(["2024-12-31"] * 4))
    failure = pd.Series(pd.to_datetime(["2025-06-30", "2026-03-31", None, None]))
    decommission = pd.Series(pd.to_datetime([None, None, "2025-03-31", None]))
    lower, upper = ml_common.survival_bounds(snapshot, failure, decommission, dt.date(2025, 10, 31))
    years = lambda end: (pd.Timestamp(end) - pd.Timestamp("2024-12-31")).days / 365.25  # noqa: E731
    # Failed before the end: exact. Failed after it: censored at the end, so the outcome can't leak.
    assert lower[0] == upper[0] == pytest.approx(years("2025-06-30"))
    assert lower[1] == pytest.approx(years("2025-10-31")) and np.isinf(upper[1])
    # A planned replacement censors at its date; a Transformer still running censors at the end.
    assert lower[2] == pytest.approx(years("2025-03-31")) and np.isinf(upper[2])
    assert lower[3] == pytest.approx(years("2025-10-31")) and np.isinf(upper[3])


def test_failed_within_counts_only_the_next_year():
    snapshot = pd.Series(pd.to_datetime(["2025-10-31"] * 3))
    failure = pd.Series(pd.to_datetime(["2026-10-31", "2026-11-01", "2025-10-31"]))
    assert ml_common.failed_within(snapshot, failure).tolist() == [True, False, False]


@pytest.mark.parametrize("distribution", ["normal", "extreme"])
def test_p_fail_is_a_probability_that_falls_as_predicted_life_grows(distribution):
    p = ml_common.p_fail(np.array([-1.0, 0.0, 3.0]), distribution, scale=0.35)
    assert 1 > p[0] > p[1] > p[2] > 0


def test_extreme_p_fail_matches_a_weibull_life():
    shape, life_scale = 3.0, 20.0
    p = ml_common.p_fail(np.array([np.log(life_scale)]), "extreme", scale=1 / shape)[0]
    assert p == pytest.approx(1 - np.exp(-((1 / life_scale) ** shape)))


def test_risk_bands_follow_fleet_percentiles():
    p = np.linspace(0, 1, 1000)
    rank, percentile, band = ml_common.risk_bands(p)
    assert rank[-1] == 1 and rank[0] == 1000
    counts = pd.Series(band).value_counts()
    assert counts.to_dict() == {"low": 700, "medium": 200, "high": 80, "critical": 20}
    assert band[-1] == "critical" and band[0] == "low"


def test_design_matrix_has_fixed_columns_and_one_hot_categories():
    frame = pd.DataFrame({name: [1.0, None] for name in ml_common.NUMERIC_FEATURES})
    frame["manufacturer"] = ["Voltaris", "Halden & Reed"]
    frame["oil_type"] = ["mineral", "unknown"]
    matrix = ml_common.design_matrix(frame)
    assert list(matrix.columns) == ml_common.feature_names()
    assert matrix["manufacturer_voltaris"].tolist() == [1.0, 0.0]
    assert matrix["manufacturer_halden_reed"].tolist() == [0.0, 1.0]
    assert matrix["oil_unknown"].tolist() == [0.0, 1.0]
    assert np.isnan(matrix["age_years"].iloc[1])


def snapshots(units: dict[str, str | None], months: pd.DatetimeIndex) -> pd.DataFrame:
    rows = [
        {"transformer_id": unit, "snapshot_date": month.date(), "failure_date": failure, "decommission_date": None}
        for unit, failure in units.items()
        for month in months
        if failure is None or month < pd.Timestamp(failure)
    ]
    return pd.DataFrame(rows)


def test_training_rows_weight_each_unit_quarter_equally():
    months = pd.date_range("2024-01-31", "2024-12-31", freq="ME")
    rows = train.training_rows(snapshots({"ok": None, "failed": "2024-12-15"}, months), dt.date(2025, 10, 31))
    ok, failed = rows[rows["transformer_id"] == "ok"], rows[rows["transformer_id"] == "failed"]
    assert len(ok) == 4 and (ok["weight"] == 1).all()
    assert len(failed) == 11 and failed["weight"].sum() == pytest.approx(11 / 3)
    assert np.isfinite(failed["upper"]).all() and np.isinf(ok["upper"]).all()


def test_model_ranks_a_planted_high_hazard_group_first():
    rng = np.random.default_rng(0)
    count = 3000
    bad = rng.random(count) < 0.1
    frame = pd.DataFrame({name: rng.normal(size=count) for name in ml_common.NUMERIC_FEATURES})
    frame["install_year"] = np.where(bad, 2009, rng.integers(1975, 2025, count))
    frame["manufacturer"] = np.where(bad, "Voltaris", "Corvane")
    frame["oil_type"] = "mineral"
    life = rng.exponential(np.where(bad, 3.0, 30.0))
    frame["lower"] = np.minimum(life, 5.0)
    frame["upper"] = np.where(life <= 5.0, life, np.inf)
    frame["weight"] = 1.0
    booster = train.fit(frame, seed=1)
    p = train.predict(booster, frame)
    assert p[bad].mean() > 3 * p[~bad].mean()


def test_the_field_app_has_plain_words_for_every_model_feature():
    sys.path.insert(0, str(Path(__file__).parents[1] / "app"))
    from field_app.assets import PLAIN_DRIVERS

    assert set(PLAIN_DRIVERS) == set(ml_common.feature_names())


def test_compare_creates_empty_tables_with_the_synced_keys_before_any_challenger():
    compare = pytest.importorskip("compare")
    import yaml

    synced = yaml.safe_load((Path(__file__).parents[1] / "resources" / "lakebase.yml").read_text())
    keys = {
        ".".join(table["source_table_full_name"].split(".")[-2:]): table["primary_key_columns"]
        for table in synced["resources"]["postgres_synced_tables"].values()
    }
    statements = compare.empty_table_statements("c")
    for name in ("ml.model_comparison", "ml.challenger_scores"):
        ddl = next(s for s in statements if f"c.{name} " in s)
        assert ddl.startswith("CREATE TABLE IF NOT EXISTS")
        for column in keys[name]:
            assert f"{column} " in ddl
