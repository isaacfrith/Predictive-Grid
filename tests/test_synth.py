import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).parents[1] / "src" / "synth"))

import ageing  # noqa: E402
import failures  # noqa: E402
import fleet  # noqa: E402
import history  # noqa: E402
import load  # noqa: E402
import synth_common  # noqa: E402
from synth_common import HISTORY_START, history_months, make_rng  # noqa: E402

HISTORY_END = dt.date(2026, 10, 31)


def test_parquet_chunks_write_timestamps_spark_can_read(monkeypatch, tmp_path):
    monkeypatch.setattr(synth_common.Args, "work_dir", property(lambda _: str(tmp_path)))
    args = synth_common.Args("c", 10, HISTORY_END, 1)
    chunks = synth_common.ParquetChunks(args, "bronze.reads")
    chunks.add(pd.DataFrame({"ts": pd.to_datetime(["2026-10-31 00:30:00"])}))
    written = next((tmp_path / "bronze.reads").glob("*.parquet"))
    assert pq.read_schema(written).field("ts").type == pa.timestamp("us")


def test_owner_regions_are_disjoint_and_place_real_towns():
    regions = list(fleet.OWNER_REGIONS.values())
    for first in range(len(regions)):
        for second in range(first + 1, len(regions)):
            assert regions[first].intersection(regions[second]).area == 0
    towns = {
        "Queenscliff": (144.66, -38.27, "bellarine"),
        "Portsea": (144.71, -38.32, "peninsula"),
        "Frankston": (145.12, -38.14, "baycoast"),
        "Geelong": (144.36, -38.15, "bellarine"),
    }
    for lon, lat, owner in towns.values():
        assert fleet.assign_owners(np.array([lon]), np.array([lat]))[0] == owner
    assert fleet.assign_owners(np.array([144.9]), np.array([-37.6]))[0] is None


def test_hot_spot_matches_iec_reference_point():
    assert ageing.hot_spot_c(np.array(1.0), np.array(20.0)) == 98.0
    assert ageing.relative_ageing_rate(np.array(98.0)) == 1.0
    assert ageing.relative_ageing_rate(np.array(104.0)) == 2.0


def test_ambient_curve_stays_between_min_and_max():
    curve = ageing.ambient_half_hours(np.array([10.0]), np.array([30.0]))[0]
    assert curve.max() == 30.0 and curve.min() >= 10.0
    assert 26 <= curve.argmax() <= 32


def test_spans_stay_within_feeder_and_under_the_length_limit():
    # Two groups of poles 50 m apart, 5 km from each other, so they can't be joined.
    step = 0.05 / fleet.KM_PER_DEGREE_LAT
    lats = np.concatenate([-38.0 + step * np.arange(5), -38.05 + step * np.arange(5)])
    poles = pd.DataFrame(
        {
            "pole_id": [f"P-{i}" for i in range(10)],
            "feeder_id": ["A"] * 10,
            "lat": lats,
            "lon": 145.0,
        }
    )
    spans = fleet.build_spans(poles)
    assert len(spans) == 8
    assert spans["length_m"].max() <= fleet.MAX_SPAN_M


def test_sample_uses_median_feeders_and_respects_the_read_budget():
    positions = pd.DataFrame(
        {
            "position": np.arange(160),
            "feeder_id": ["big"] * 100 + ["mid1"] * 25 + ["mid2"] * 20 + ["small"] * 15,
        }
    )
    meters = pd.DataFrame({"position": np.repeat(np.arange(160), 60)})
    chosen, days = load.choose_sample(positions, meters)
    assert set(positions["feeder_id"][chosen]) == {"mid1", "mid2"}
    assert len(meters[meters["position"].isin(chosen)]) * 48 * days <= load.SAMPLE_READ_BUDGET
    assert days == load.MAX_SAMPLE_DAYS


def test_remove_seasonality_levels_months_but_keeps_the_daily_shape():
    consumption = np.ones((2, 24, 48), dtype=np.float32)
    consumption[:, 12:14, :] *= 3  # A heavy July
    consumption[:, :, 36] *= 2  # An evening peak
    levelled = load.remove_seasonality(consumption)
    monthly = levelled.reshape(2, 12, 2, 48).sum(axis=(0, 2, 3))
    assert np.allclose(monthly, monthly[0])
    assert np.allclose(levelled[0, 12, 36] / levelled[0, 12, 0], 2.0)


def small_positions(count=400):
    rng = make_rng(1, 1)
    years = fleet.draw_install_years(count, rng)
    return pd.DataFrame(
        {
            "position": np.arange(count),
            "pole_id": [f"P-{i}" for i in range(count)],
            "install_date": fleet.draw_install_dates(years, rng).date,
            "coastal_distance_km": rng.uniform(0, 10, count),
            "in_batch": np.arange(count) < 40,
            "has_surge_arrestor": rng.random(count) > 0.08,
            "bushfire_zone": rng.random(count) < 0.3,
            "manufacturer": "Corvane",
            "oil_type": "mineral",
        }
    )


def run_simulation(positions, seed=7):
    months = history_months(HISTORY_END)
    shape = (len(positions), len(months))
    return failures.simulate(
        positions, np.ones(shape), np.ones(shape), np.zeros(shape, dtype=bool), months, HISTORY_END, seed
    )


def test_simulation_is_reproducible_for_a_seed():
    positions = small_positions()
    first, second = run_simulation(positions), run_simulation(positions)
    pd.testing.assert_frame_equal(first.units, second.units)
    pd.testing.assert_frame_equal(first.inspections, second.inspections)


def test_unit_lives_are_ordered_and_replacements_follow_failures():
    positions = small_positions()
    units = run_simulation(positions).units
    ended = units[units["end_reason"].notna()]
    assert (pd.to_datetime(ended["end_date"]) > pd.to_datetime(ended["install_date"])).all()
    for _, group in units.groupby("position"):
        group = group.sort_values("unit_number")
        for earlier, later in zip(group.itertuples(), group.iloc[1:].itertuples()):
            assert later.install_date == earlier.replacement_date
            assert not later.original
    planned = units[units["end_reason"] == "planned"]
    assert planned["failure_date"].isna().all() and planned["failure_mode"].isna().all()
    failed = units[units["end_reason"] == "failed"]
    gap = (pd.to_datetime(failed["replacement_date"]) - pd.to_datetime(failed["failure_date"])).dt.days
    assert gap.between(1, 14).all()


def test_inspections_fall_inside_a_units_life():
    positions = small_positions()
    simulation = run_simulation(positions)
    merged = simulation.inspections.merge(simulation.units, on=["position", "unit_number"])
    assert (pd.to_datetime(merged["date"]) > pd.to_datetime(merged["install_date"])).all()
    ended = merged[merged["end_date"].notna()]
    assert (pd.to_datetime(ended["date"]) < pd.to_datetime(ended["end_date"])).all()
    assert simulation.inspections["rating"].between(1, 5).all()


def test_calibration_hits_the_target_failure_rate():
    positions = small_positions(2000)
    units = run_simulation(positions).units
    years = (HISTORY_END - HISTORY_START).days / 365.25
    rate = (units["end_reason"] == "failed").sum() / (len(positions) * years)
    assert 0.004 < rate < 0.012


def test_hold_back_keeps_recent_batch_failures_looking_in_service():
    positions = small_positions(2000)
    simulation = run_simulation(positions)
    held = failures.hold_back(simulation, positions, fleet_size=2000)
    chosen = held.units[held.units["held_back"]]
    assert len(chosen) == 5
    assert chosen["end_date"].isna().all() and chosen["replacement_date"].isna().all()
    assert chosen["held_back_failure_date"].notna().all()
    assert (held.units[held.units["position"].isin(chosen["position"])]["unit_number"] == 0).all()
    batch_failures = simulation.units[
        (simulation.units["end_reason"] == "failed")
        & simulation.units["original"]
        & simulation.units["position"].isin(positions["position"][positions["in_batch"]])
    ]
    latest = pd.to_datetime(batch_failures["failure_date"]).sort_values(ascending=False).head(5)
    assert set(pd.to_datetime(chosen["held_back_failure_date"])) == set(latest)


def test_transformer_ids_keep_original_numbers_and_continue_after_the_fleet():
    units = pd.DataFrame({"position": [0, 0, 1, 1], "unit_number": [0, 1, 0, 1]})
    ids = failures.assign_transformer_ids(units, fleet_size=2)["transformer_id"].tolist()
    assert ids == ["T-000001", "T-000003", "T-000002", "T-000004"]


def test_failure_rules_set_asset_status():
    units = pd.DataFrame(
        {
            "transformer_id": ["a", "b", "c"],
            "position": [0, 1, 2],
            "manufacturer": "Corvane",
            "install_date": [dt.date(2000, 1, 1)] * 3,
            "oil_type": "mineral",
            "has_surge_arrestor": True,
            "end_reason": [None, "failed", "failed"],
            "replacement_date": [None, pd.Timestamp("2025-01-01"), pd.Timestamp("2026-11-05")],
        }
    )
    positions = pd.DataFrame(
        {
            "position": [0, 1, 2],
            "pole_id": ["p", "q", "r"],
            "network_owner": "baycoast",
            "feeder_id": "f",
            "lat": 0.0,
            "lon": 0.0,
            "postcode": "3000",
            "kva_rating": 200,
            "phases": 3,
            "coastal_distance_km": 5.0,
            "bushfire_zone": False,
        }
    )
    assets = failures.build_assets(units, positions, HISTORY_END).set_index("transformer_id")
    assert assets["status"].to_dict() == {
        "a": "in_service",
        "b": "decommissioned",
        "c": "failed_awaiting_replacement",
    }


def event_inputs():
    positions = small_positions()
    simulation = run_simulation(positions)
    units = failures.assign_transformer_ids(simulation.units.assign(held_back=False), len(positions))
    identity = units[["position", "unit_number", "transformer_id"]]
    assets = pd.DataFrame(
        {
            "transformer_id": units["transformer_id"],
            "network_owner": "baycoast",
            "has_surge_arrestor": units["has_surge_arrestor"],
            "coastal_distance_km": 1.0,
        }
    )
    lifecycle = units.copy()
    for column in ("install_date", "end_date", "failure_date", "replacement_date"):
        lifecycle[column] = pd.to_datetime(lifecycle[column]).dt.date
    inspections = simulation.inspections.merge(identity, on=["position", "unit_number"])
    repairs = simulation.repairs.merge(identity, on=["position", "unit_number"])
    return lifecycle, inspections, repairs, assets


def test_every_replacement_event_names_the_next_transformer():
    lifecycle, inspections, repairs, assets = event_inputs()
    events = history.build_events(lifecycle, inspections, repairs, assets, make_rng(3, 3))
    replacements = events[events["event_type"] == "replacement"]
    assert replacements["replaced_with_transformer_id"].notna().all()
    failed = lifecycle[lifecycle["end_reason"] == "failed"]
    assert set(failed["transformer_id"]) == set(events[events["event_type"] == "fault"]["transformer_id"])
    planned = replacements[replacements["failure_mode"].isna()]
    assert set(planned["transformer_id"]) == set(lifecycle[lifecycle["end_reason"] == "planned"]["transformer_id"])
    assert events["overall_condition"].dropna().between(1, 5).all()
    assert events["bushing_condition"].dropna().between(1, 5).all()


def test_mess_keeps_true_event_ids_and_is_cleanable():
    lifecycle, inspections, repairs, assets = event_inputs()
    events = history.build_events(lifecycle, inspections, repairs, assets, make_rng(3, 3))
    original_ids = set(events["event_id"])
    original_timestamps = events.set_index("event_id")["event_ts"].to_dict()
    messy = history.add_mess(events.copy(), make_rng(4, 4))
    assert set(messy["event_id"]) == original_ids
    assert messy["event_id"].duplicated().any()
    assert (messy["entered_at"] >= messy["event_ts"]).all()
    assert all(original_timestamps[row.event_id] == row.event_ts for row in messy.itertuples())
    assert set(messy["event_type"].str.lower()) <= {"inspection", "inspecton", "repair", "fault", "replacement"}


def test_storm_days_favour_wet_days_and_cover_regions():
    days = pd.date_range(HISTORY_START, HISTORY_END, freq="D").date
    weather = pd.DataFrame(
        [
            {
                "grid_cell": f"{lat}_{lon}",
                "lat": lat,
                "lon": lon,
                "date": day,
                "max_temp": 25.0,
                "daily_rain": 5.0 if index % 3 == 0 else 0.0,
            }
            for lat in (-38.0, -38.2)
            for lon in (144.5, 145.0)
            for index, day in enumerate(days)
        ]
    )
    storms = failures.build_storm_days(weather, HISTORY_END, 1)
    wet = {day for index, day in enumerate(days) if index % 3 == 0}
    assert np.mean([day in wet for day in storms["date"]]) > 0.8
    assert storms["lightning_intensity"].gt(0).all()
