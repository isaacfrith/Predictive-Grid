"""Place the fleet on real poles and build owners, feeders, poles and spans.

A position is a pole carrying a transformer. Replacing a transformer keeps the position.
"""

import datetime as dt

import numpy as np
import pandas as pd
import shapely
from scipy.cluster.vq import kmeans2
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import minimum_spanning_tree
from scipy.spatial import cKDTree
from shapely.geometry import LineString, Polygon

from synth_common import (
    BAD_BATCH_MANUFACTURER,
    BAD_BATCH_SHARE,
    BAD_BATCH_YEARS,
    OWNER_SHARES,
    make_rng,
    parse_args,
    read_table,
    write_table,
)

OWNER_NAMES = {"baycoast": "BayCoast Networks", "peninsula": "Peninsula Grid", "bellarine": "Bellarine Power"}
BAYCOAST = Polygon([(144.88, -37.80), (145.22, -37.80), (145.25, -38.20), (145.05, -38.20), (144.88, -37.95)])
PENINSULA = Polygon([(144.63, -38.30), (144.80, -38.20), (145.35, -38.20), (145.35, -38.55), (144.63, -38.55)])
BELLARINE = Polygon(
    [(144.10, -37.95), (144.72, -37.95), (144.72, -38.26), (144.62, -38.30), (144.62, -38.55), (144.10, -38.55)]
).difference(PENINSULA)
OWNER_REGIONS = {"baycoast": BAYCOAST, "peninsula": PENINSULA, "bellarine": BELLARINE}

KM_PER_DEGREE_LAT = 111.0
KM_PER_DEGREE_LON = 111.0 * np.cos(np.radians(38.2))
TRANSFORMERS_PER_FEEDER = 100
RURAL_FIFTH_NEIGHBOUR_M = 150
MAX_SPAN_M = 300
SPAN_NEIGHBOURS = 8

KVA_RURAL = ([25, 63, 100], [0.35, 0.40, 0.25])
KVA_URBAN = ([200, 315, 500], [0.50, 0.35, 0.15])
OTHER_MANUFACTURERS = (["Northbank Electric", "Tarrant Power", "Corvane", "Halden & Reed"], [0.45, 0.27, 0.17, 0.11])
VOLTARIS_MARKET_SHARE = 0.10  # Outside the bad batch, so the manufacturer alone doesn't identify it
NO_ARRESTOR_SHARE = 0.08
COASTAL_KM = 2.0


def to_km(lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    return np.column_stack([lon * KM_PER_DEGREE_LON, lat * KM_PER_DEGREE_LAT])


def assign_owners(lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    owners = np.full(len(lon), None, dtype=object)
    for owner, region in OWNER_REGIONS.items():
        owners[shapely.contains_xy(region, lon, lat)] = owner
    return owners


def assign_feeders(poles: pd.DataFrame, fleet_size: int, seed: int) -> pd.DataFrame:
    """Group each owner's poles into synthetic feeders by location."""
    labels = np.empty(len(poles), dtype=object)
    for stream, (owner, share) in enumerate(OWNER_SHARES.items()):
        mask = (poles["network_owner"] == owner).to_numpy()
        count = max(1, round(fleet_size * share / TRANSFORMERS_PER_FEEDER))
        points = to_km(poles.loc[mask, "lon"].to_numpy(), poles.loc[mask, "lat"].to_numpy())
        _, cluster = kmeans2(points, count, minit="++", seed=make_rng(seed, 10, stream))
        labels[mask] = [f"{owner[:3].upper()}-{value + 1:03d}" for value in cluster]
    return poles.assign(feeder_id=labels)


def classify_feeders(poles: pd.DataFrame, seed: int) -> pd.DataFrame:
    rng = make_rng(seed, 11)
    points = to_km(poles["lon"].to_numpy(), poles["lat"].to_numpy())
    fifth_neighbour_m = cKDTree(points).query(points, k=6)[0][:, 5] * 1000
    density = poles.assign(fifth_neighbour_m=fifth_neighbour_m).groupby(["feeder_id", "network_owner"], as_index=False)[
        "fifth_neighbour_m"
    ].median()
    density["urban_rural"] = np.where(density["fifth_neighbour_m"] > RURAL_FIFTH_NEIGHBOUR_M, "rural", "urban")
    density["voltage_kv"] = rng.choice([22, 11], len(density), p=[0.75, 0.25])
    density["zone_substation"] = density["network_owner"].str[:3].str.upper() + "-ZS" + (
        (density.index // 8) + 1
    ).astype(str).str.zfill(2)
    return density[["feeder_id", "network_owner", "zone_substation", "urban_rural", "voltage_kv"]]


def build_spans(poles: pd.DataFrame) -> pd.DataFrame:
    """Connect nearby poles within each feeder. Spans are inferred, not real conductor routes."""
    rows = []
    for feeder_id, group in poles.groupby("feeder_id", sort=True):
        if len(group) < 2:
            continue
        points = to_km(group["lon"].to_numpy(), group["lat"].to_numpy())
        neighbours = min(SPAN_NEIGHBOURS + 1, len(group))
        distances, indexes = cKDTree(points).query(points, k=neighbours)
        keep = (distances[:, 1:] > 0) & (distances[:, 1:] * 1000 <= MAX_SPAN_M)
        origin = np.repeat(np.arange(len(group)), neighbours - 1).reshape(-1, neighbours - 1)
        graph = coo_matrix(
            (distances[:, 1:][keep], (origin[keep], indexes[:, 1:][keep])), shape=(len(group), len(group))
        )
        tree = minimum_spanning_tree(graph).tocoo()
        pole_ids = group["pole_id"].to_numpy()
        for start, end, length in zip(tree.row, tree.col, tree.data):
            rows.append((feeder_id, pole_ids[start], pole_ids[end], length * 1000))
    spans = pd.DataFrame(rows, columns=["feeder_id", "from_pole_id", "to_pole_id", "length_m"])
    spans.insert(0, "span_id", [f"S-{index + 1:06d}" for index in range(len(spans))])
    return spans


def coastal_distance_km(lon: np.ndarray, lat: np.ndarray, coastline: pd.DataFrame) -> np.ndarray:
    lines = shapely.from_wkt(coastline["wkt"].to_numpy())
    scaled = shapely.transform(lines, lambda xy: xy * [KM_PER_DEGREE_LON, KM_PER_DEGREE_LAT])
    points = to_km(lon, lat)
    return shapely.distance(shapely.points(points), shapely.union_all(scaled))


def in_bushfire_zone(lon: np.ndarray, lat: np.ndarray, areas: pd.DataFrame) -> np.ndarray:
    return shapely.contains_xy(shapely.union_all(shapely.from_wkt(areas["wkt"].to_numpy())), lon, lat)


def nearest_postcode(lon: np.ndarray, lat: np.ndarray, postal_areas: pd.DataFrame) -> np.ndarray:
    """Points just offshore in the boundary data still take the nearest postcode."""
    tree = shapely.STRtree(shapely.from_wkt(postal_areas["wkt"].to_numpy()))
    point_index, area_index = tree.query_nearest(shapely.points(lon, lat), all_matches=False)
    postcodes = np.empty(len(lon), dtype=object)
    postcodes[point_index] = postal_areas["postcode"].to_numpy()[area_index]
    return postcodes


def draw_install_years(count: int, rng: np.random.Generator) -> np.ndarray:
    """1975 to 2025, weighted older."""
    years = np.arange(1975, 2026)
    weights = 1 + 1.5 * (2025 - years) / 50
    return rng.choice(years, count, p=weights / weights.sum())


def draw_install_dates(years: np.ndarray, rng: np.random.Generator) -> pd.DatetimeIndex:
    return pd.to_datetime(years.astype(str), format="%Y") + pd.to_timedelta(rng.integers(0, 365, len(years)), unit="D")


def build_positions(poles: pd.DataFrame, feeders: pd.DataFrame, fleet_size: int, seed: int) -> pd.DataFrame:
    rng = make_rng(seed, 12)
    picks = []
    for owner, share in OWNER_SHARES.items():
        candidates = poles.index[poles["network_owner"] == owner].to_numpy()
        count = round(fleet_size * share)
        if count > len(candidates):
            raise ValueError(f"{owner} needs {count:,} poles but has {len(candidates):,}")
        picks.append(rng.choice(candidates, count, replace=False))
    positions = poles.loc[np.concatenate(picks)].merge(feeders[["feeder_id", "urban_rural"]], on="feeder_id")
    positions = positions.sort_values("pole_id").reset_index(drop=True)
    count = len(positions)

    positions["kva_rating"] = 0
    for kind, (ratings, weights) in (("rural", KVA_RURAL), ("urban", KVA_URBAN)):
        mask = (positions["urban_rural"] == kind).to_numpy()
        positions.loc[mask, "kva_rating"] = rng.choice(ratings, mask.sum(), p=weights)
    positions["phases"] = np.where((positions["kva_rating"] <= 25) & (rng.random(count) < 0.7), 1, 3)

    years = draw_install_years(count, rng)
    manufacturers = rng.choice(OTHER_MANUFACTURERS[0], count, p=OTHER_MANUFACTURERS[1]).astype(object)
    manufacturers[rng.random(count) < VOLTARIS_MARKET_SHARE] = BAD_BATCH_MANUFACTURER

    # Other Voltaris Transformers keep out of the batch years, so the batch is exactly the planted cohort.
    first, last = BAD_BATCH_YEARS
    clash = (manufacturers == BAD_BATCH_MANUFACTURER) & (years >= first) & (years <= last)
    years[clash] = rng.choice(np.setdiff1d(np.arange(1975, 2026), np.arange(first, last + 1)), clash.sum())
    batch = rng.choice(count, round(count * BAD_BATCH_SHARE), replace=False)
    manufacturers[batch] = BAD_BATCH_MANUFACTURER
    years[batch] = rng.integers(first, last + 1, len(batch))
    in_batch = np.zeros(count, dtype=bool)
    in_batch[batch] = True

    positions["manufacturer"] = manufacturers
    positions["in_batch"] = in_batch
    positions["install_date"] = draw_install_dates(years, rng).date
    positions["oil_type"] = rng.choice(["mineral", "natural_ester"], count, p=[0.92, 0.08])
    positions["has_surge_arrestor"] = rng.random(count) >= NO_ARRESTOR_SHARE
    positions.insert(0, "position", np.arange(count))
    return positions


def rule_status(age: np.ndarray, coastal_km: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Rule-based condition for poles and spans. This is not a model prediction."""
    score = age / 60 + 0.25 * (coastal_km < COASTAL_KM) + rng.normal(0, 0.12, len(age))
    return score, np.select([score >= 1.0, score >= 0.8], ["replace", "monitor"], "ok")


def status_reason(age: np.ndarray, coastal_km: np.ndarray) -> list[str]:
    return [
        f"{years:.0f} years old" + (f", {km:.1f} km from the coast" if km < COASTAL_KM else "")
        for years, km in zip(age, coastal_km)
    ]


def main() -> None:
    args = parse_args()
    points = read_table(args, "ref.osm_power_points")
    points = points[points["power"] == "pole"].sort_values("osm_id")
    points = points.assign(network_owner=assign_owners(points["lon"].to_numpy(), points["lat"].to_numpy()))
    poles = points.dropna(subset=["network_owner"])[["osm_id", "lat", "lon", "network_owner"]].reset_index(drop=True)
    poles.insert(0, "pole_id", [f"P-{index + 1:06d}" for index in range(len(poles))])
    poles = assign_feeders(poles, args.fleet_size, args.seed)
    feeders = classify_feeders(poles, args.seed)

    lon, lat = poles["lon"].to_numpy(), poles["lat"].to_numpy()
    poles["coastal_distance_km"] = coastal_distance_km(lon, lat, read_table(args, "ref.coastline"))
    poles["bushfire_zone"] = in_bushfire_zone(lon, lat, read_table(args, "ref.bushfire_prone_area"))
    poles["postcode"] = nearest_postcode(lon, lat, read_table(args, "ref.postal_area"))

    positions = build_positions(poles, feeders, args.fleet_size, args.seed)

    rng = make_rng(args.seed, 13)
    today_year = args.history_end.year
    pole_years = draw_install_years(len(poles), rng)
    pole_age = (today_year - pole_years).astype(float)
    poles["install_year"] = pole_years
    poles["condition_score"], poles["replace_status"] = rule_status(pole_age, poles["coastal_distance_km"].to_numpy(), rng)
    poles["status_reason"] = status_reason(pole_age, poles["coastal_distance_km"].to_numpy())

    spans = build_spans(poles)
    ends = poles.set_index("pole_id")[["lat", "lon", "coastal_distance_km", "network_owner"]]
    start, end = ends.loc[spans["from_pole_id"]], ends.loc[spans["to_pole_id"]]
    spans["network_owner"] = start["network_owner"].to_numpy()
    spans["wkt"] = [
        LineString([(a, b), (c, d)]).wkt
        for a, b, c, d in zip(start["lon"], start["lat"], end["lon"], end["lat"])
    ]
    span_coastal = (start["coastal_distance_km"].to_numpy() + end["coastal_distance_km"].to_numpy()) / 2
    span_years = draw_install_years(len(spans), rng)
    span_age = (today_year - span_years).astype(float)
    spans["install_year"] = span_years
    spans["condition_score"], spans["replace_status"] = rule_status(span_age, span_coastal, rng)
    spans["status_reason"] = status_reason(span_age, span_coastal)

    owners = pd.DataFrame(
        [
            {"network_owner": owner, "display_name": OWNER_NAMES[owner], "region_polygon_wkt": region.wkt}
            for owner, region in OWNER_REGIONS.items()
        ]
    )
    write_table(owners, args, "bronze.network_owner")
    write_table(feeders, args, "bronze.feeder")
    write_table(poles, args, "bronze.pole")
    write_table(spans, args, "bronze.line_span")
    write_table(positions, args, "truth.fleet_position")


if __name__ == "__main__":
    main()
