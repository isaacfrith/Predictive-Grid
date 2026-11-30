"""Plans: which candidate Transformers each Crew visits on each working day, and in what order (issue #2).

The solver is a vehicle routing problem with optional stops. Each Crew-day is a vehicle that leaves its Depot and
must be back within the shift. Skipping a candidate costs the value its work would earn, so value comes first and
travel time only breaks ties. A Plan is never kept and never changes any record.
"""

import math
from dataclasses import dataclass

# Fictional, one inside each Network Owner's area, flagged as synthetic like the network.
DEPOTS = {
    "baycoast": {"name": "Moorabbin", "lat": -37.9386, "lon": 145.0583},
    "peninsula": {"name": "Hastings", "lat": -38.3060, "lon": 145.1890},
    "bellarine": {"name": "Geelong North", "lat": -38.1080, "lon": 144.3520},
}
CANDIDATE_CAP = 300
CREW_SIZE = 2  # shown, not modelled
EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class Settings:
    crews: dict[str, int]
    days: int = 5
    day_start: str = "07:00"
    shift_hours: float = 8
    replacement_hours: float = 4
    inspection_hours: float = 0.5
    inspection_credit: float = 0.25
    speed_kmh: float = 40
    detour_factor: float = 1.3


def work_type(transformer: dict) -> str:
    replace = (transformer["status"] == "failed_awaiting_replacement" or transformer["risk_band"] == "critical"
               or transformer["latest_condition"] == 5)
    return "replacement" if replace else "inspection"


def outage_exposure(transformer: dict) -> float:
    # The model doesn't score a failed Transformer, and its outage is certain.
    risk = 1.0 if transformer["status"] == "failed_awaiting_replacement" else transformer["p_fail_12m"] or 0.0
    return risk * (transformer["customers"] or 0)


def earned(transformer: dict, settings: Settings) -> float:
    credit = 1.0 if work_type(transformer) == "replacement" else settings.inspection_credit
    return outage_exposure(transformer) * credit


def travel_minutes(origin: tuple[float, float], destination: tuple[float, float], settings: Settings) -> float:
    (lat1, lon1), (lat2, lon2) = (tuple(map(math.radians, point)) for point in (origin, destination))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    km = 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))
    return km * settings.detour_factor / settings.speed_kmh * 60
