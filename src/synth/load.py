"""Build half-hourly load per position from real weather, then keep only daily rollups.

Half-hourly transformer load is computed in memory and never stored. Meter reads are stored
for sample feeders only.
"""

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.spatial import cKDTree

import ageing
from fleet import to_km
from synth_common import ParquetChunks, history_days, history_months, make_rng, parse_args, read_table, save_arrays

SAMPLE_FEEDERS = 2
MAX_SAMPLE_DAYS = 50
SAMPLE_READ_BUDGET = 20_000_000
COMMERCIAL_WEIGHT = 3.0
COOLING_ABOVE_C, COOLING_PER_DEGREE = 28.0, 0.05
HEATING_BELOW_C, HEATING_PER_DEGREE = 12.0, 0.008  # Low, as Melbourne heating is often gas
POWER_FACTOR = 0.95
PEAK_TARGET_MEDIAN, PEAK_TARGET_SIGMA, PEAK_TARGET_MAX = 0.62, 0.2, 1.0
EV_KWH_PER_HALF_HOUR = 1.8
EV_SLOTS = np.arange(36, 44)  # 6:30pm to 10pm
SOLAR_OUTPUT_FACTOR = 0.55  # Inverter and rooftop losses against gross generation
CHUNK_DAYS = 100


def remove_seasonality(consumption: np.ndarray) -> np.ndarray:
    """The source homes are in Sydney, with electric heating that doesn't suit Melbourne.

    Levelling their monthly energy keeps the daily shape and lets real weather drive the seasons.
    """
    monthly = consumption.reshape(consumption.shape[0], 12, 2, 48).sum(axis=(0, 2, 3))
    factor = monthly.mean() / monthly
    return consumption * np.repeat(factor, 2)[None, :, None]


def shape_tensors(shapes: pd.DataFrame) -> tuple[np.ndarray, dict[int, int], np.ndarray]:
    """Household kWh per customer, month, day type and half-hour, and solar kWh per kWp by month."""
    customers = np.sort(shapes["customer_id"].unique())
    index = {customer: position for position, customer in enumerate(customers)}
    consumption = np.zeros((len(customers), 24, 48), dtype=np.float32)
    used = shapes[shapes["category"].isin(["general_consumption", "controlled_load"])]
    np.add.at(
        consumption,
        (
            used["customer_id"].map(index).to_numpy(),
            (used["month"].to_numpy() - 1) * 2 + (used["day_type"] == "weekend").to_numpy(),
            used["half_hour"].to_numpy(),
        ),
        used["mean_kwh"].to_numpy(dtype=np.float32),
    )
    consumption = remove_seasonality(consumption)
    generated = shapes[(shapes["category"] == "gross_generation") & (shapes["generator_capacity_kw"] > 0)]
    per_kwp = (generated["mean_kwh"] / generated["generator_capacity_kw"]).to_numpy()
    solar = np.zeros((12, 48), dtype=np.float32)
    frame = pd.DataFrame({"month": generated["month"].to_numpy(), "slot": generated["half_hour"].to_numpy(), "value": per_kwp})
    means = frame.groupby(["month", "slot"])["value"].mean()
    for (month, slot), value in means.items():
        solar[month - 1, slot] = value
    return consumption, index, solar * SOLAR_OUTPUT_FACTOR


def choose_sample(positions: pd.DataFrame, meters: pd.DataFrame) -> tuple[np.ndarray, int]:
    """Median-sized feeders, with fewer days if their meters would exceed the read budget."""
    sizes = positions.groupby("feeder_id").size().sort_index()
    order = (sizes - sizes.median()).abs().sort_values(kind="stable").index[:SAMPLE_FEEDERS]
    chosen = positions["position"][positions["feeder_id"].isin(order)].to_numpy()
    meter_count = int(meters["position"].isin(chosen).sum())
    days = min(MAX_SAMPLE_DAYS, max(1, SAMPLE_READ_BUDGET // (48 * max(meter_count, 1))))
    return chosen, days


def monthly_adoption(meters: pd.DataFrame, positions: int, months: pd.DatetimeIndex, column: str, values: np.ndarray) -> np.ndarray:
    """Cumulative adopted amount per position and month."""
    totals = np.zeros((positions, len(months)), dtype=np.float32)
    starts = pd.to_datetime(meters[column])
    active = starts.notna().to_numpy()
    month_index = np.searchsorted(months.values, starts[active].values, side="left")
    month_index = np.clip(month_index, 0, len(months) - 1)
    np.add.at(totals, (meters["position"].to_numpy()[active], month_index), values[active])
    return np.cumsum(totals, axis=1)


def weather_arrays(weather: pd.DataFrame, days: pd.DatetimeIndex):
    cells = weather.drop_duplicates("grid_cell").sort_values("grid_cell").reset_index(drop=True)
    cell_index = {cell: index for index, cell in enumerate(cells["grid_cell"])}
    day_index = {day.date(): index for index, day in enumerate(days)}
    inside = weather[weather["date"].isin(day_index)]
    rows = inside["grid_cell"].map(cell_index).to_numpy()
    columns = inside["date"].map(day_index).to_numpy()
    arrays = {}
    for name in ("max_temp", "min_temp", "radiation"):
        array = np.zeros((len(cells), len(days)), dtype=np.float32)
        array[rows, columns] = inside[name].to_numpy(dtype=np.float32)
        arrays[name] = array
    arrays["max_temp"], arrays["min_temp"] = (
        np.maximum(arrays["max_temp"], arrays["min_temp"]),
        np.minimum(arrays["max_temp"], arrays["min_temp"]),
    )
    return cells, arrays


def main() -> None:
    args = parse_args()
    positions = read_table(args, "truth.fleet_position").sort_values("position").reset_index(drop=True)
    meters = read_table(args, "truth.meter_position")
    shapes = read_table(args, "ref.load_profile_shapes")
    weather = read_table(args, "bronze.silo_daily")
    days, months = history_days(args.history_end), history_months(args.history_end)
    count = len(positions)

    consumption, customer_index, solar_shape = shape_tensors(shapes)
    del shapes
    cells, climate = weather_arrays(weather, days)
    del weather
    cell_of = cKDTree(to_km(cells["lon"].to_numpy(), cells["lat"].to_numpy())).query(
        to_km(positions["lon"].to_numpy(), positions["lat"].to_numpy())
    )[1]
    max_temp, min_temp, radiation = climate["max_temp"], climate["min_temp"], climate["radiation"]

    meter_customer = meters["shape_customer_id"].map(customer_index).to_numpy()
    meter_weight = np.where(meters["customer_type"] == "commercial", COMMERCIAL_WEIGHT, 1.0).astype(np.float32)
    meter_position = meters["position"].to_numpy()
    weights = csr_matrix((meter_weight, (meter_position, meter_customer)), shape=(count, consumption.shape[0]))
    profile = (weights @ consumption.reshape(consumption.shape[0], -1)).reshape(count, 24, 48).astype(np.float32)

    solar_kw = monthly_adoption(meters, count, months, "solar_from_date", meters["solar_kw"].to_numpy(dtype=np.float32))
    ev_count = monthly_adoption(meters, count, months, "ev_from_date", np.ones(len(meters), dtype=np.float32))

    rng = make_rng(args.seed, 30)
    kva = positions["kva_rating"].to_numpy(dtype=np.float32)
    # Sets each position's size, so its typical top-of-year peak sits at a drawn share of nameplate.
    peak_target = np.minimum(rng.lognormal(np.log(PEAK_TARGET_MEDIAN), PEAK_TARGET_SIGMA, count), PEAK_TARGET_MAX)
    raw_peak_kva = profile.max(axis=(1, 2)) * 2 / POWER_FACTOR
    scale = (peak_target * kva / np.maximum(raw_peak_kva, 1e-3)).astype(np.float32)
    growth = rng.normal(0.01, 0.01, count).astype(np.float32)

    sample_positions, sample_days = choose_sample(positions, meters)
    sample = meters[meters["position"].isin(sample_positions)].reset_index(drop=True)
    sample_customer = sample["shape_customer_id"].map(customer_index).to_numpy()
    sample_weight = np.where(sample["customer_type"] == "commercial", COMMERCIAL_WEIGHT, 1.0).astype(np.float32)
    sample_position = sample["position"].to_numpy()
    sample_solar_from = pd.to_datetime(sample["solar_from_date"]).to_numpy()
    sample_ev_from = pd.to_datetime(sample["ev_from_date"]).to_numpy()
    sample_solar_kw = sample["solar_kw"].to_numpy(dtype=np.float32)
    sample_ids = sample["meter_id"].to_numpy()
    slots = pd.timedelta_range(start="0 min", periods=48, freq="30min")

    monthly_aged = np.zeros((count, len(months)), dtype=np.float32)
    monthly_days = np.zeros(len(months), dtype=np.float32)
    monthly_reverse = np.zeros((count, len(months)), dtype=np.float32)
    daily = ParquetChunks(args, "truth.pole_load_daily")
    reads = ParquetChunks(args, "bronze.meter_reading_30min_sample")
    pole_ids = positions["pole_id"].to_numpy()
    month_of_day = np.searchsorted(months.values, days.values, side="right") - 1
    ev_shape = np.zeros(48, dtype=np.float32)
    ev_shape[EV_SLOTS] = EV_KWH_PER_HALF_HOUR
    buffer = []

    for day_number, day in enumerate(days):
        draw = make_rng(args.seed, 31, day_number)
        month_slot = (day.month - 1) * 2 + int(day.dayofweek >= 5)
        month_number = month_of_day[day_number]
        years = day_number / 365.25

        high, low = max_temp[cell_of, day_number], min_temp[cell_of, day_number]
        mean_temp = (high + low) / 2
        weather_factor = (
            1
            + COOLING_PER_DEGREE * np.maximum(high - COOLING_ABOVE_C, 0)
            + HEATING_PER_DEGREE * np.maximum(HEATING_BELOW_C - mean_temp, 0)
        )
        month_radiation = radiation[:, month_of_day == month_number].mean(axis=1)
        sun = np.clip(radiation[cell_of, day_number] / np.maximum(month_radiation[cell_of], 0.1), 0.2, 1.3)

        day_factor = draw.lognormal(0, 0.08, count).astype(np.float32)
        slot_noise = draw.lognormal(0, 0.05, (count, 48)).astype(np.float32)
        size = scale * (1 + growth) ** years
        demand = profile[:, month_slot, :] * (weather_factor * day_factor)[:, None] * slot_noise
        demand += ev_count[:, month_number, None] * ev_shape
        generation = (solar_kw[:, month_number] * sun)[:, None] * solar_shape[day.month - 1]
        net_kwh = size[:, None] * (demand - generation)

        net_kva = net_kwh * 2 / POWER_FACTOR
        absolute = np.abs(net_kva)
        peak = absolute.max(axis=1)
        factor = absolute / kva[:, None]
        ambient = ageing.ambient_half_hours(low, high)
        aged = ageing.relative_ageing_rate(ageing.hot_spot_c(factor, ambient)).mean(axis=1)
        reverse_hours = (net_kwh < 0).sum(axis=1) * 0.5

        monthly_aged[:, month_number] += aged
        monthly_days[month_number] += 1
        monthly_reverse[:, month_number] += reverse_hours

        buffer.append(
            pd.DataFrame(
                {
                    "pole_id": pole_ids,
                    "date": day.date(),
                    "peak_kva": peak.round(2),
                    "avg_kva": net_kva.mean(axis=1).round(2),
                    "hours_over_nameplate": (absolute > kva[:, None]).sum(axis=1) * 0.5,
                    "reverse_flow_hours": reverse_hours,
                    "peak_load_factor": (peak / kva).round(3),
                }
            )
        )
        if len(buffer) == CHUNK_DAYS or day_number == len(days) - 1:
            daily.add(pd.concat(buffer))
            buffer = []

        if day_number >= len(days) - sample_days:
            meter_noise = draw.lognormal(0, 0.15, (len(sample), 48)).astype(np.float32)
            household = consumption[sample_customer, month_slot, :] * sample_weight[:, None] * meter_noise
            household *= weather_factor[sample_position, None] * day_factor[sample_position, None]
            day_value = np.datetime64(day)
            household += (sample_ev_from <= day_value)[:, None] * ev_shape
            sunshine = ((sample_solar_from <= day_value) * sample_solar_kw * sun[sample_position])[:, None]
            net = size[sample_position, None] * (household - sunshine * solar_shape[day.month - 1])
            reads.add(
                pd.DataFrame(
                    {
                        "meter_id": np.repeat(sample_ids, 48),
                        "ts": np.tile((day + slots).values, len(sample)),
                        "import_kwh": np.maximum(net, 0).ravel().round(3),
                        "export_kwh": np.maximum(-net, 0).ravel().round(3),
                    }
                )
            )

    daily.load()
    reads.load()
    save_arrays(
        args,
        "load_summary",
        monthly_aged=monthly_aged,
        monthly_days=monthly_days,
        monthly_reverse=monthly_reverse,
    )


if __name__ == "__main__":
    main()
