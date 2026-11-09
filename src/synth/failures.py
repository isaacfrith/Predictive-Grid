"""Draw failures from a Weibull hazard with planted effects, and track each transformer's life."""

import datetime as dt
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from fleet import COASTAL_KM, OTHER_MANUFACTURERS, VOLTARIS_MARKET_SHARE, to_km
from synth_common import (
    BAD_BATCH_HAZARD,
    BAD_BATCH_MANUFACTURER,
    HELD_BACK_SHARE,
    HISTORY_START,
    history_months,
    load_arrays,
    make_rng,
    parse_args,
    read_table,
    spark_session,
    write_table,
)

WEIBULL_SHAPE, WEIBULL_SCALE_YEARS = 3.0, 45.0
TARGET_ANNUAL_FAILURE_RATE = 0.008
AGEING_PER_SIGMA = np.log(1.6)
COASTAL_HAZARD = 1.6
NO_ARRESTOR_STORM_HAZARD = 1.5
REVERSE_FLOW_HAZARD = 1.3
REVERSE_FLOW_HOURS_PER_YEAR = 400
CYCLE_MONTHS_BUSHFIRE, CYCLE_MONTHS_OTHER = 36, 60
RATING_QUANTILES = (0.25, 0.55, 0.83, 0.95)
RATING_NOISE = 0.6
PRE_FAILURE_MONTHS, PRE_FAILURE_SHIFT = 18, 0.7
PROACTIVE_REPLACEMENT_SHARE = 0.10
REPAIR_SHARE = 0.15
STORM_EVENTS_PER_YEAR = 45
STORM_RADIUS_KM = (25, 55)
FAILURE_MODES = (
    "winding_insulation",
    "bushing",
    "oil_leak_moisture",
    "lightning_surge",
    "overload_thermal",
    "corrosion",
    "animal_contact",
    "connection",
    "unknown",
)


def baseline_hazard(age_years: np.ndarray) -> np.ndarray:
    """Annual Weibull hazard at an age."""
    scaled = np.maximum(age_years, 0) / WEIBULL_SCALE_YEARS
    return WEIBULL_SHAPE / WEIBULL_SCALE_YEARS * scaled ** (WEIBULL_SHAPE - 1)


def build_storm_days(weather: pd.DataFrame, history_end: dt.date, seed: int) -> pd.DataFrame:
    """Regional storm events favouring hot, wet days. Lightning has no free source, so it's synthetic."""
    rng = make_rng(seed, 40)
    in_history = weather[(weather["date"] >= HISTORY_START) & (weather["date"] <= history_end)]
    cells = in_history.drop_duplicates("grid_cell").reset_index(drop=True)
    cell_points = to_km(cells["lon"].to_numpy(), cells["lat"].to_numpy())
    regional = in_history.groupby("date", as_index=False)[["max_temp", "daily_rain"]].mean().sort_values("date")
    weights = (regional["daily_rain"].to_numpy() > 1) * 1.0 + 0.05
    weights *= 1 + np.maximum(regional["max_temp"].to_numpy() - 18, 0) / 5
    years = (history_end - HISTORY_START).days / 365.25
    event_count = round(STORM_EVENTS_PER_YEAR * years)
    event_days = rng.choice(regional["date"].to_numpy(), event_count, replace=False, p=weights / weights.sum())

    tree = cKDTree(cell_points)
    rows = []
    for event_day in sorted(event_days):
        center = cell_points[rng.integers(len(cell_points))]
        for cell in tree.query_ball_point(center, rng.uniform(*STORM_RADIUS_KM)):
            rows.append((event_day, cells["grid_cell"][cell], float(rng.lognormal(1.0, 0.6))))
    return pd.DataFrame(rows, columns=["date", "grid_cell", "lightning_intensity"])


def storm_matrix(
    storms: pd.DataFrame, positions_cell: np.ndarray, cell_ids: np.ndarray, months: pd.DatetimeIndex
) -> np.ndarray:
    """Whether each position's cell has a storm in each month."""
    cell_index = {cell: index for index, cell in enumerate(cell_ids)}
    by_cell = np.zeros((len(cell_ids), len(months)), dtype=bool)
    month_index = np.searchsorted(months.values, pd.to_datetime(storms["date"]).values, side="right") - 1
    by_cell[storms["grid_cell"].map(cell_index).to_numpy(), month_index] = True
    return by_cell[positions_cell]


def ageing_rate_matrix(
    monthly_aged: np.ndarray, monthly_days: np.ndarray, install_dates: pd.Series, seed: int
) -> np.ndarray:
    """Lifetime ageing rate per position and month, with pre-history ageing backfilled from the recent rate."""
    rng = make_rng(seed, 41)
    recent_rate = monthly_aged.sum(axis=1) / monthly_days.sum()
    pre_days = np.maximum((pd.Timestamp(HISTORY_START) - pd.to_datetime(install_dates)).dt.days.to_numpy(), 0)
    backfill = recent_rate * pre_days * rng.lognormal(0, 0.1, len(pre_days))
    return (backfill[:, None] + np.cumsum(monthly_aged, axis=1)) / (pre_days[:, None] + np.cumsum(monthly_days))


def ageing_multiplier(rate: np.ndarray) -> np.ndarray:
    """The hazard effect of ageing faster or slower than the rest of the fleet."""
    log_rate = np.log(np.maximum(rate, 1e-9))
    sigma = np.clip((log_rate - log_rate.mean()) / log_rate.std(), -3, 3)
    return np.exp(AGEING_PER_SIGMA * sigma)


def reverse_multiplier(monthly_reverse: np.ndarray) -> np.ndarray:
    multiplier = np.ones_like(monthly_reverse)
    for month in range(monthly_reverse.shape[1]):
        window = monthly_reverse[:, max(0, month - 11) : month + 1]
        annualised = window.sum(axis=1) * 12 / window.shape[1]
        multiplier[annualised > REVERSE_FLOW_HOURS_PER_YEAR, month] = REVERSE_FLOW_HAZARD
    return multiplier


@dataclass
class Simulation:
    units: pd.DataFrame
    inspections: pd.DataFrame
    repairs: pd.DataFrame
    hazards: pd.DataFrame
    scale: float


def month_ages(install: pd.Timestamp, months: pd.DatetimeIndex) -> np.ndarray:
    return (months.values - np.datetime64(install)) / np.timedelta64(1, "D") / 365.25 + 1 / 24


def pick_failure_mode(batch: bool, coastal: bool, stormy: bool, reverse: bool, rng: np.random.Generator) -> str:
    weights = np.array([1.5, 1.2, 1.0, 0.5, 0.6, 0.5, 0.5, 0.5, 0.3])
    if batch:
        weights[0] += 6
    if coastal:
        weights[5] += 1.5
    if stormy:
        weights[3] += 2.5
    if reverse:
        weights[4] += 1
    return FAILURE_MODES[rng.choice(len(FAILURE_MODES), p=weights / weights.sum())]


def draw_new_manufacturer(rng: np.random.Generator) -> str:
    if rng.random() < VOLTARIS_MARKET_SHARE:
        return BAD_BATCH_MANUFACTURER
    return str(rng.choice(OTHER_MANUFACTURERS[0], p=OTHER_MANUFACTURERS[1]))


def simulate(
    positions: pd.DataFrame,
    ageing: np.ndarray,
    reverse: np.ndarray,
    storms: np.ndarray,
    months: pd.DatetimeIndex,
    history_end: dt.date,
    seed: int,
) -> Simulation:
    count, month_count = len(positions), len(months)
    install = pd.to_datetime(positions["install_date"]).reset_index(drop=True)
    coastal = positions["coastal_distance_km"].to_numpy() < COASTAL_KM
    batch = positions["in_batch"].to_numpy()
    arrestor = positions["has_surge_arrestor"].to_numpy()
    bushfire = positions["bushfire_zone"].to_numpy()
    static = ageing * reverse * np.where(coastal, COASTAL_HAZARD, 1.0)[:, None]

    def effects(position: int, original: bool) -> np.ndarray:
        multiplier = static[position].copy()
        if original and batch[position]:
            multiplier *= BAD_BATCH_HAZARD
        if original and not arrestor[position]:
            multiplier = multiplier * np.where(storms[position], NO_ARRESTOR_STORM_HAZARD, 1.0)
        return multiplier

    # Calibrate the baseline, so the fleet's expected failure rate meets the target.
    expected = np.zeros(count)
    for position in range(count):
        ages = month_ages(install[position], months)
        in_service = ages > 0
        hazard = baseline_hazard(ages) * effects(position, True)
        expected[position] = hazard[in_service].sum() / month_count
    scale = TARGET_ANNUAL_FAILURE_RATE / expected.mean()

    # Ratings cut points come from the fleet's cumulative hazard at the start of the history.
    start_ages = np.array([max(month_ages(install[p], months)[0], 0.0) for p in range(count)])
    start_effect = np.array([effects(p, True)[0] for p in range(count)])
    start_cumulative = scale * (start_ages / WEIBULL_SCALE_YEARS) ** WEIBULL_SHAPE * start_effect
    rating_cuts = np.quantile(np.log(np.maximum(start_cumulative, 1e-6)), RATING_QUANTILES)

    units, inspections, repairs, hazard_rows = [], [], [], []
    end_timestamp = pd.Timestamp(history_end)

    for position in range(count):
        rng = make_rng(seed, 42, position)
        unit_install = install[position]
        original = True
        unit_number = 0
        while True:
            ages = month_ages(unit_install, months)
            first = int(np.argmax(ages > 0)) if (ages > 0).any() else month_count
            multiplier = effects(position, original)
            hazard = scale * baseline_hazard(ages) * multiplier
            draws = rng.random(month_count)
            failed_now = (draws < 1 - np.exp(-hazard / 12)) & (ages > 0)
            failure_month = int(np.argmax(failed_now)) if failed_now.any() else None

            start_age = max(float(ages[first]) if first < month_count else 0.0, 0.0)
            cumulative = scale * (start_age / WEIBULL_SCALE_YEARS) ** WEIBULL_SHAPE * multiplier[min(first, month_count - 1)]
            cumulative_path = cumulative + np.cumsum(np.where(ages > 0, hazard / 12, 0.0))

            end_month = failure_month if failure_month is not None else month_count - 1
            end_date, end_reason, failure_date, replacement_date, failure_mode = None, None, None, None, None
            if failure_month is not None:
                month_start = months[failure_month]
                days_in_month = month_start.days_in_month
                failure_date = month_start + pd.Timedelta(days=int(rng.integers(days_in_month)))
                failure_date = max(min(failure_date, end_timestamp), unit_install + pd.Timedelta(days=1))
                end_date, end_reason = failure_date, "failed"
                replacement_date = failure_date + pd.Timedelta(days=int(rng.integers(1, 15)))
                failure_mode = pick_failure_mode(
                    original and batch[position],
                    coastal[position],
                    bool(storms[position, failure_month]) and original and not arrestor[position],
                    reverse[position, failure_month] > 1,
                    rng,
                )

            cycle = CYCLE_MONTHS_BUSHFIRE if bushfire[position] else CYCLE_MONTHS_OTHER
            unit_inspections = []
            for month in range(int(rng.integers(cycle)), month_count, cycle):
                if month < first or month > end_month:
                    continue
                inspection_date = months[month] + pd.Timedelta(days=int(rng.integers(months[month].days_in_month)))
                if inspection_date <= unit_install or inspection_date > end_timestamp:
                    continue
                if end_date is not None and inspection_date >= end_date:
                    continue
                soon = failure_month is not None and failure_month - month <= PRE_FAILURE_MONTHS
                severity = np.log(max(cumulative_path[month], 1e-6)) + rng.normal(0, RATING_NOISE)
                rating = 1 + int(np.searchsorted(rating_cuts, severity + (PRE_FAILURE_SHIFT if soon else 0)))
                unit_inspections.append((position, unit_number, inspection_date, rating))
                # A poor rating sometimes triggers a planned replacement, which ends this Transformer's life early.
                if rating >= 4 and rng.random() < PROACTIVE_REPLACEMENT_SHARE:
                    planned = inspection_date + pd.Timedelta(days=int(rng.integers(30, 90)))
                    if planned <= end_timestamp:
                        end_date, end_reason, replacement_date = planned, "planned", planned
                        failure_date, failure_mode = None, None
                        end_month = int(np.searchsorted(months.values, planned.to_datetime64(), side="right")) - 1
                        break
            inspections.extend(unit_inspections)

            for _, _, inspection_date, rating in unit_inspections:
                if rating >= 3 and rng.random() < REPAIR_SHARE:
                    repair_date = inspection_date + pd.Timedelta(days=int(rng.integers(14, 180)))
                    if repair_date <= end_timestamp and (end_date is None or repair_date < end_date):
                        repairs.append((position, unit_number, repair_date))

            units.append(
                {
                    "position": position,
                    "unit_number": unit_number,
                    "install_date": unit_install,
                    "original": original,
                    "manufacturer": positions["manufacturer"].iloc[position] if original else draw_new_manufacturer(rng),
                    "has_surge_arrestor": bool(arrestor[position]) if original else True,
                    "oil_type": positions["oil_type"].iloc[position] if original else "natural_ester",
                    "end_date": end_date,
                    "end_reason": end_reason,
                    "failure_date": failure_date,
                    "failure_mode": failure_mode,
                    "replacement_date": replacement_date,
                }
            )
            live = np.arange(first, end_month + 1)
            if len(live):
                hazard_rows.append(
                    (
                        np.full(len(live), position),
                        np.full(len(live), unit_number),
                        live,
                        np.exp(-cumulative_path[live]),
                        hazard[live] / 12,
                        ageing[position, live],
                        np.full(len(live), COASTAL_HAZARD if coastal[position] else 1.0),
                        np.full(len(live), BAD_BATCH_HAZARD if original and batch[position] else 1.0),
                        np.where(storms[position, live] & original & ~arrestor[position], NO_ARRESTOR_STORM_HAZARD, 1.0),
                        reverse[position, live],
                    )
                )

            if replacement_date is None or replacement_date > end_timestamp:
                break
            unit_install, original = replacement_date, False
            unit_number += 1

    units_frame = pd.DataFrame(units)
    inspections_frame = pd.DataFrame(inspections, columns=["position", "unit_number", "date", "rating"])
    repairs_frame = pd.DataFrame(repairs, columns=["position", "unit_number", "date"])
    columns = [
        "position", "unit_number", "month_index", "true_health", "true_hazard",
        "driver_ageing", "driver_coastal", "driver_batch", "driver_storm", "driver_reverse_flow",
    ]
    hazards_frame = pd.DataFrame({name: np.concatenate([row[i] for row in hazard_rows]) for i, name in enumerate(columns)})
    return Simulation(units_frame, inspections_frame, repairs_frame, hazards_frame, scale)


def hold_back(simulation: Simulation, positions: pd.DataFrame, fleet_size: int) -> Simulation:
    """Hide the most recent Bad Batch failures, which the demo later replays as field records.

    Until then these transformers look in service, so anything after the failure is removed.
    """
    units = simulation.units
    in_batch = positions.set_index("position")["in_batch"]
    failed = units[
        units["original"] & (units["end_reason"] == "failed") & units["position"].map(in_batch)
    ].sort_values("failure_date", ascending=False)
    chosen = failed.head(round(fleet_size * HELD_BACK_SHARE))
    chosen_positions = set(chosen["position"])

    keep = ~(units["position"].isin(chosen_positions) & (units["unit_number"] > 0))
    units = units[keep].copy()
    held_back = units["position"].isin(chosen_positions)
    units["held_back"] = held_back
    units["held_back_failure_date"] = units["failure_date"].where(held_back)
    units["held_back_failure_mode"] = units["failure_mode"].where(held_back)
    for column in ("end_date", "end_reason", "failure_date", "failure_mode", "replacement_date"):
        units.loc[held_back, column] = None

    def later_units_removed(frame: pd.DataFrame) -> pd.DataFrame:
        return frame[~(frame["position"].isin(chosen_positions) & (frame["unit_number"] > 0))]

    return Simulation(
        units,
        later_units_removed(simulation.inspections),
        later_units_removed(simulation.repairs),
        later_units_removed(simulation.hazards),
        simulation.scale,
    )


def assign_transformer_ids(units: pd.DataFrame, fleet_size: int) -> pd.DataFrame:
    units = units.sort_values(["position", "unit_number"]).reset_index(drop=True)
    identifiers = []
    next_number = fleet_size + 1
    for position, unit_number in zip(units["position"], units["unit_number"]):
        if unit_number == 0:
            identifiers.append(f"T-{position + 1:06d}")
        else:
            identifiers.append(f"T-{next_number:06d}")
            next_number += 1
    return units.assign(transformer_id=identifiers)


def build_assets(units: pd.DataFrame, positions: pd.DataFrame, history_end: dt.date) -> pd.DataFrame:
    attributes = positions[
        [
            "position", "pole_id", "network_owner", "feeder_id", "lat", "lon", "postcode", "kva_rating", "phases",
            "coastal_distance_km", "bushfire_zone",
        ]
    ]
    assets = units.merge(attributes, on="position")
    next_unit = assets["replacement_date"].notna() & (pd.to_datetime(assets["replacement_date"]) <= pd.Timestamp(history_end))
    assets["status"] = np.select(
        [assets["end_reason"].isna(), next_unit],
        ["in_service", "decommissioned"],
        "failed_awaiting_replacement",
    )
    assets["decommission_date"] = pd.to_datetime(assets["replacement_date"]).where(next_unit).dt.date
    assets["install_date"] = pd.to_datetime(assets["install_date"]).dt.date
    return assets[
        [
            "transformer_id", "network_owner", "feeder_id", "pole_id", "lat", "lon", "postcode", "kva_rating", "phases",
            "manufacturer", "install_date", "oil_type", "has_surge_arrestor", "coastal_distance_km", "bushfire_zone",
            "status", "decommission_date",
        ]
    ]


def main() -> None:
    args = parse_args()
    positions = read_table(args, "truth.fleet_position").sort_values("position").reset_index(drop=True)
    weather = read_table(args, "bronze.silo_daily")[["grid_cell", "lat", "lon", "date", "max_temp", "daily_rain"]]
    summary = load_arrays(args, "load_summary")
    months = history_months(args.history_end)

    storms = build_storm_days(weather, args.history_end, args.seed)
    cells = weather.drop_duplicates("grid_cell").sort_values("grid_cell").reset_index(drop=True)
    cell_of = cKDTree(to_km(cells["lon"].to_numpy(), cells["lat"].to_numpy())).query(
        to_km(positions["lon"].to_numpy(), positions["lat"].to_numpy())
    )[1]
    storm_flags = storm_matrix(storms, cell_of, cells["grid_cell"].to_numpy(), months)

    rate = ageing_rate_matrix(summary["monthly_aged"], summary["monthly_days"], positions["install_date"], args.seed)
    simulation = simulate(
        positions, ageing_multiplier(rate), reverse_multiplier(summary["monthly_reverse"]), storm_flags, months,
        args.history_end, args.seed,
    )
    print(f"Calibrated baseline scale: {simulation.scale:.3f}")
    simulation = hold_back(simulation, positions, args.fleet_size)
    units = assign_transformer_ids(simulation.units, args.fleet_size)
    assets = build_assets(units, positions, args.history_end)

    identity = units[["position", "unit_number", "transformer_id"]]
    pole_of = positions[["position", "pole_id"]]

    lifecycle = units.merge(pole_of, on="position").merge(positions[["position", "in_batch"]], on="position")
    lifecycle["in_batch"] = lifecycle["in_batch"] & lifecycle["original"]
    for column in ("install_date", "end_date", "failure_date", "replacement_date", "held_back_failure_date"):
        lifecycle[column] = pd.to_datetime(lifecycle[column]).dt.date
    write_table(
        lifecycle[
            [
                "transformer_id", "position", "pole_id", "install_date", "end_date", "end_reason", "failure_date",
                "failure_mode", "replacement_date", "in_batch", "held_back", "held_back_failure_date",
                "held_back_failure_mode",
            ]
        ].astype({"end_reason": "string", "failure_mode": "string", "held_back_failure_mode": "string"}),
        args,
        "truth.unit_lifecycle",
    )

    inspections = simulation.inspections.merge(identity, on=["position", "unit_number"])
    inspections["date"] = pd.to_datetime(inspections["date"]).dt.date
    write_table(inspections[["transformer_id", "date", "rating"]], args, "truth.true_inspection")
    repairs = simulation.repairs.merge(identity, on=["position", "unit_number"])
    repairs["date"] = pd.to_datetime(repairs["date"]).dt.date
    write_table(repairs[["transformer_id", "date"]], args, "truth.true_repair")

    hazards = simulation.hazards.merge(identity, on=["position", "unit_number"])
    hazards["month"] = months[hazards["month_index"].to_numpy()].date
    write_table(
        hazards[
            [
                "transformer_id", "month", "true_health", "true_hazard", "driver_ageing", "driver_coastal",
                "driver_batch", "driver_storm", "driver_reverse_flow",
            ]
        ],
        args,
        "truth.transformer_hazard",
    )

    write_table(assets, args, "bronze.transformer_asset")
    write_table(storms, args, "bronze.storm_day")

    spark = spark_session()
    catalog = args.catalog
    # Each position's load belongs to whichever transformer was in service that day.
    spark.sql(
        f"""
        CREATE OR REPLACE TABLE {catalog}.bronze.transformer_load_daily AS
        SELECT u.transformer_id, l.date, l.peak_kva, l.avg_kva, l.hours_over_nameplate, l.reverse_flow_hours,
               l.peak_load_factor
        FROM {catalog}.truth.pole_load_daily l
        JOIN {catalog}.truth.unit_lifecycle u
          ON l.pole_id = u.pole_id AND l.date >= u.install_date AND (u.end_date IS NULL OR l.date < u.end_date)
        """
    )
    spark.sql(
        f"""
        CREATE OR REPLACE TABLE {catalog}.bronze.customer_meter AS
        SELECT m.meter_id, a.transformer_id, m.customer_type, m.solar_kw, m.ev_flag, m.ev_from_date
        FROM {catalog}.truth.meter_position m
        JOIN {catalog}.truth.unit_lifecycle u ON m.pole_id = u.pole_id AND u.end_date IS NULL
        JOIN {catalog}.bronze.transformer_asset a ON a.transformer_id = u.transformer_id
        """
    )


if __name__ == "__main__":
    main()
