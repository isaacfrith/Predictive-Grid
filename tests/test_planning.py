import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "app"))

pytest.importorskip("ortools")
from field_app import planning  # noqa: E402


def transformer(**overrides):
    return {"status": "in_service", "risk_band": "high", "latest_condition": 3, "p_fail_12m": 0.1,
            "customers": 50} | overrides


@pytest.mark.parametrize(
    ("overrides", "work"),
    [
        ({"status": "failed_awaiting_replacement", "risk_band": None, "p_fail_12m": None}, "replacement"),
        ({"risk_band": "critical"}, "replacement"),
        ({"risk_band": "low", "latest_condition": 5}, "replacement"),
        ({}, "inspection"),
        ({"risk_band": "medium", "latest_condition": None}, "inspection"),
    ],
)
def test_work_is_a_replacement_for_failed_critical_or_rated_5_and_otherwise_an_inspection(overrides, work):
    assert planning.work_type(transformer(**overrides)) == work


def test_outage_exposure_is_risk_times_customers():
    assert planning.outage_exposure(transformer(p_fail_12m=0.2, customers=40)) == pytest.approx(8.0)


def test_a_failed_awaiting_replacement_transformer_counts_as_certain_to_fail():
    failed = transformer(status="failed_awaiting_replacement", p_fail_12m=None, customers=30)
    assert planning.outage_exposure(failed) == 30


def test_a_rated_5_transformer_with_low_risk_gets_a_replacement_but_earns_little():
    rated_5 = transformer(risk_band="low", latest_condition=5, p_fail_12m=0.002, customers=100)
    settings = planning.Settings(crews={"bellarine": 1})
    assert planning.earned(rated_5, settings) == pytest.approx(0.2)


def test_an_inspection_earns_its_credit_share_of_the_outage_exposure():
    settings = planning.Settings(crews={"bellarine": 1}, inspection_credit=0.25)
    assert planning.earned(transformer(p_fail_12m=0.1, customers=80), settings) == pytest.approx(2.0)


def test_travel_time_is_straight_line_distance_with_a_detour_at_the_average_speed():
    # About 11.1 km due north: × 1.3 at 40 km/h is about 21.7 minutes.
    minutes = planning.travel_minutes((-38.0, 145.0), (-37.9, 145.0), planning.Settings(crews={}))
    assert minutes == pytest.approx(21.7, abs=0.2)


def test_a_trip_across_the_bay_drives_around_it_through_the_west_gate():
    settings = planning.Settings(crews={})
    hastings = (planning.DEPOTS["peninsula"]["lat"], planning.DEPOTS["peninsula"]["lon"])
    point_lonsdale = (-38.29, 144.61)
    around = planning.road_minutes((*hastings, "peninsula"), (*point_lonsdale, "bellarine"), settings)

    via = planning.travel_minutes(hastings, planning.AROUND_THE_BAY, settings) + planning.travel_minutes(
        planning.AROUND_THE_BAY, point_lonsdale, settings)
    assert around == pytest.approx(via)
    assert around > 2 * planning.travel_minutes(hastings, point_lonsdale, settings)


def test_a_trip_on_one_side_of_the_bay_stays_a_straight_line():
    settings = planning.Settings(crews={})
    minutes = planning.road_minutes((-38.0, 145.0, "baycoast"), (-38.3, 145.1, "peninsula"), settings)
    assert minutes == pytest.approx(planning.travel_minutes((-38.0, 145.0), (-38.3, 145.1), settings))
