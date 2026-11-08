"""Attach customer meters, solar and EV adoption to each position."""

import numpy as np
import pandas as pd

from synth_common import HISTORY_START, make_rng, parse_args, read_table, write_table

METERS_PER_KVA = 0.25
MIN_METERS, MAX_METERS = 4, 80
COMMERCIAL_SHARE = 0.08
MEAN_SOLAR_PENETRATION = 0.30
SOLAR_PENETRATION_RANGE = (0.05, 0.60)
FINAL_EV_SHARE = 0.06
EXISTING_EV_SHARE_OF_FINAL = 1 / 6  # EV adoption ramps from 1% in 2021 to 6% in 2026


def solar_penetration(solar: pd.DataFrame, poles_per_postcode: pd.Series) -> pd.Series:
    """Relative solar uptake per pole, as the sources don't give dwellings per postcode. Illustrative."""
    installs = solar.groupby("postcode")["installations"].sum().reindex(poles_per_postcode.index).fillna(0)
    per_pole = installs / poles_per_postcode.clip(lower=1)
    return (per_pole / per_pole.mean() * MEAN_SOLAR_PENETRATION).clip(*SOLAR_PENETRATION_RANGE)


def draw_solar_start(postcode_solar: pd.DataFrame, count: int, rng: np.random.Generator) -> np.ndarray:
    """Solar start dates follow the postcode's real monthly install history."""
    weights = postcode_solar["installations"].to_numpy(dtype=float)
    months = pd.to_datetime(postcode_solar["month"]).to_numpy()
    if weights.sum() == 0:
        return np.full(count, np.datetime64(HISTORY_START))
    return rng.choice(months, count, p=weights / weights.sum())


def build_meters(
    positions: pd.DataFrame, solar: pd.DataFrame, penetration: pd.Series, shape_customers: np.ndarray, seed: int, history_end
) -> pd.DataFrame:
    rng = make_rng(seed, 20)
    counts = np.clip(
        np.round(positions["kva_rating"].to_numpy() * METERS_PER_KVA * rng.lognormal(0, 0.1, len(positions))),
        MIN_METERS,
        MAX_METERS,
    ).astype(int)
    total = counts.sum()
    meters = pd.DataFrame(
        {
            "meter_id": [f"M-{index + 1:07d}" for index in range(total)],
            "position": np.repeat(positions["position"].to_numpy(), counts),
            "pole_id": np.repeat(positions["pole_id"].to_numpy(), counts),
            "postcode": np.repeat(positions["postcode"].to_numpy(), counts),
        }
    )
    meters["customer_type"] = np.where(rng.random(total) < COMMERCIAL_SHARE, "commercial", "residential")
    meters["shape_customer_id"] = rng.choice(shape_customers, total)

    meters["solar_kw"] = 0.0
    meters["solar_from_date"] = pd.NaT
    meters["solar_from_date"] = meters["solar_from_date"].astype("datetime64[ns]")
    for postcode, group in meters.groupby("postcode"):
        has_solar = rng.random(len(group)) < penetration.get(postcode, SOLAR_PENETRATION_RANGE[0])
        chosen = group.index[has_solar]
        history = solar[solar["postcode"] == postcode]
        installs, capacity = history["installations"].sum(), history["capacity_kw"].sum()
        mean_kw = capacity / installs if installs else 5.0
        meters.loc[chosen, "solar_kw"] = (mean_kw * rng.lognormal(0, 0.25, len(chosen))).round(2)
        meters.loc[chosen, "solar_from_date"] = draw_solar_start(history, len(chosen), rng)

    has_ev = rng.random(total) < FINAL_EV_SHARE
    history_span = (pd.Timestamp(history_end) - pd.Timestamp(HISTORY_START)).days
    offsets = rng.integers(0, history_span + 1, total)
    offsets[rng.random(total) < EXISTING_EV_SHARE_OF_FINAL] = 0
    meters["ev_flag"] = has_ev
    meters["ev_from_date"] = (pd.Timestamp(HISTORY_START) + pd.to_timedelta(offsets, unit="D")).where(has_ev)
    return meters


def main() -> None:
    args = parse_args()
    positions = read_table(args, "truth.fleet_position")
    poles = read_table(args, "bronze.pole")
    solar = read_table(args, "ref.postcode_solar")[["postcode", "month", "installations", "capacity_kw"]]
    shapes = read_table(args, "ref.load_profile_shapes")

    penetration = solar_penetration(solar, poles.groupby("postcode").size())
    meters = build_meters(positions, solar, penetration, np.sort(shapes["customer_id"].unique()), args.seed, args.history_end)
    write_table(meters, args, "truth.meter_position")


if __name__ == "__main__":
    main()
