"""Plans: which candidate Transformers each Crew visits on each working day, and in what order (issue #2).

The solver is a vehicle routing problem with optional stops. Each Crew-day is a vehicle that leaves its Depot and
must be back within the shift. Skipping a candidate costs the value its work would earn, so value comes first and
travel time only breaks ties. A Plan is never kept and never changes any record.
"""

import math
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, Field

# Fictional, one inside each Network Owner's area, flagged as synthetic like the network.
DEPOTS = {
    "baycoast": {"name": "Moorabbin", "lat": -37.9386, "lon": 145.0583},
    "peninsula": {"name": "Hastings", "lat": -38.3060, "lon": 145.1890},
    "bellarine": {"name": "Geelong North", "lat": -38.1080, "lon": 144.3520},
}
# Port Phillip Bay splits the Study Area: Bellarine's area is west of it and the other owners' areas east. A trip
# between the sides drives around the top of the bay, over the West Gate Bridge, rather than across the water.
WEST_OF_BAY = {"bellarine"}
AROUND_THE_BAY = (-37.8295, 144.8990)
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


class PlanIn(BaseModel):
    transformer_ids: list[str] = Field(min_length=1)
    crews: dict[Literal[tuple(DEPOTS)], Annotated[int, Field(ge=0, le=10)]]
    days: int = Field(Settings.days, ge=1, le=10)
    day_start: str = Field(Settings.day_start, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    shift_hours: float = Field(Settings.shift_hours, gt=0, le=12)
    replacement_hours: float = Field(Settings.replacement_hours, gt=0, le=12)
    inspection_hours: float = Field(Settings.inspection_hours, gt=0, le=12)
    inspection_credit: float = Field(Settings.inspection_credit, ge=0, le=1)
    speed_kmh: float = Field(Settings.speed_kmh, gt=0, le=110)
    detour_factor: float = Field(Settings.detour_factor, ge=1, le=3)

    def settings(self) -> Settings:
        return Settings(**self.model_dump(exclude={"transformer_ids"}))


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


def crosses_bay(origin_owner: str, destination_owner: str) -> bool:
    return (origin_owner in WEST_OF_BAY) != (destination_owner in WEST_OF_BAY)


def road_minutes(origin: tuple[float, float, str], destination: tuple[float, float, str], settings: Settings) -> float:
    """Travel time between two (lat, lon, Network Owner) points, around the bay when they're on opposite sides."""
    if crosses_bay(origin[2], destination[2]):
        return (travel_minutes(origin[:2], AROUND_THE_BAY, settings)
                + travel_minutes(AROUND_THE_BAY, destination[:2], settings))
    return travel_minutes(origin[:2], destination[:2], settings)


def clock(day_start: str, minutes: float) -> str:
    hours, mins = map(int, day_start.split(":"))
    total = hours * 60 + mins + round(minutes)
    return f"{total // 60:02d}:{total % 60:02d}"


def candidate(transformer: dict, settings: Settings) -> dict:
    return {
        "transformer_id": transformer["transformer_id"], "network_owner": transformer["network_owner"],
        "feeder_id": transformer["feeder_id"], "lat": transformer["lat"], "lon": transformer["lon"],
        "status": transformer["status"], "risk_band": transformer["risk_band"],
        "p_fail_12m": transformer["p_fail_12m"], "latest_condition": transformer["latest_condition"],
        "customers": transformer["customers"], "customers_estimated": transformer["customers_estimated"],
        "work": work_type(transformer), "outage_exposure": outage_exposure(transformer),
        "earned": earned(transformer, settings),
    }


def solve(transformers: list[dict], settings: Settings, seconds: float) -> dict:
    """The Plan for these candidates: a route per Crew per day, the candidates skipped, and the totals."""
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2

    candidates = sorted((candidate(t, settings) for t in transformers), key=lambda c: -c["earned"])
    vehicles = [(owner, crew, day) for owner in DEPOTS for crew in range(1, settings.crews.get(owner, 0) + 1)
                for day in range(1, settings.days + 1)]
    depot_owners = sorted({owner for owner, _, _ in vehicles}, key=list(DEPOTS).index)
    points = [(DEPOTS[o]["lat"], DEPOTS[o]["lon"], o) for o in depot_owners] + [
        (c["lat"], c["lon"], c["network_owner"]) for c in candidates]
    service = [0] * len(depot_owners) + [
        round(60 * (settings.replacement_hours if c["work"] == "replacement" else settings.inspection_hours))
        for c in candidates
    ]
    travel = [[round(road_minutes(a, b, settings)) for b in points] for a in points]
    depot_node = {owner: node for node, owner in enumerate(depot_owners)}
    ends = [depot_node[owner] for owner, _, _ in vehicles]

    manager = pywrapcp.RoutingIndexManager(len(points), len(vehicles), ends, ends)
    routing = pywrapcp.RoutingModel(manager)

    def drive(from_index: int, to_index: int) -> int:
        return travel[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]

    def elapsed(from_index: int, to_index: int) -> int:
        return service[manager.IndexToNode(from_index)] + drive(from_index, to_index)

    routing.SetArcCostEvaluatorOfAllVehicles(routing.RegisterTransitCallback(drive))
    shift = round(settings.shift_hours * 60)
    routing.AddDimension(routing.RegisterTransitCallback(elapsed), 0, shift, True, "time")
    time = routing.GetDimensionOrDie("time")
    # Value comes first: one unit of value outweighs any amount of driving in a Plan.
    for node, c in enumerate(candidates, start=len(depot_owners)):
        routing.AddDisjunction([manager.NodeToIndex(node)], round(c["earned"] * 1_000_000))

    parameters = pywrapcp.DefaultRoutingSearchParameters()
    parameters.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    parameters.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    parameters.time_limit.FromMilliseconds(round(seconds * 1000))
    solution = routing.SolveWithParameters(parameters)

    routes, visited = [], set()
    for vehicle, (owner, crew, day) in enumerate(vehicles):
        index = routing.Start(vehicle)
        stops, path, driving, working = [], [[DEPOTS[owner]["lon"], DEPOTS[owner]["lat"]]], 0, 0
        side = owner
        while solution and not routing.IsEnd(index):
            following = solution.Value(routing.NextVar(index))
            driving += drive(index, following)
            node = manager.IndexToNode(following)
            if not routing.IsEnd(following):
                c = candidates[node - len(depot_owners)]
                arrive = solution.Value(time.CumulVar(following))
                stops.append({**c, "arrive": clock(settings.day_start, arrive),
                              "finish": clock(settings.day_start, arrive + service[node])})
                if crosses_bay(side, c["network_owner"]):
                    path.append([AROUND_THE_BAY[1], AROUND_THE_BAY[0]])
                path.append([c["lon"], c["lat"]])
                side = c["network_owner"]
                working += service[node]
                visited.add(c["transformer_id"])
            index = following
        if not stops:
            continue
        if crosses_bay(side, owner):
            path.append([AROUND_THE_BAY[1], AROUND_THE_BAY[0]])
        path.append(path[0])
        back = solution.Value(time.CumulVar(index))
        routes.append({
            "crew": f"{DEPOTS[owner]['name']} {crew}", "network_owner": owner, "day": day,
            "depot": {"network_owner": owner, **DEPOTS[owner]}, "stops": stops, "path": path,
            "leave": settings.day_start, "back": clock(settings.day_start, back),
            "drive_hours": driving / 60, "work_hours": working / 60,
        })

    skipped = [c for c in candidates if c["transformer_id"] not in visited]
    total = sum(c["earned"] for c in candidates)
    covered = total - sum(c["earned"] for c in skipped)
    return {
        "routes": routes, "skipped": skipped,
        "totals": {"earned": covered, "candidate_total": total, "covered_share": covered / total if total else 0.0,
                   "drive_hours": sum(r["drive_hours"] for r in routes),
                   "work_hours": sum(r["work_hours"] for r in routes)},
        "assumptions": {"crew_size": CREW_SIZE, "speed_kmh": settings.speed_kmh,
                        "detour_factor": settings.detour_factor},
    }
