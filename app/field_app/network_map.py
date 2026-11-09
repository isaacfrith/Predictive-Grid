"""The Network Map's viewport: what to draw for a box, a zoom level and the Planner's filters (Q35).

Zoomed out, assets are grid clusters coloured by the worst Replace Status inside. From mid zoom, Poles and
Transformers are drawn one by one, and close in, Spans too.
"""

import re
from dataclasses import dataclass

ASSET_TYPES = ("transformer", "pole", "span")
REPLACE_STATUSES = ("ok", "monitor", "replace")  # least to most urgent
CLUSTER_BELOW_ZOOM = 14
SPANS_FROM_ZOOM = 16
# Clusters are about a quarter of a 256-pixel map tile across.
CLUSTERS_PER_TILE = 4
ROW_CAP = 5000


@dataclass(frozen=True)
class Viewport:
    west: float
    south: float
    east: float
    north: float
    zoom: int
    network_owner: str | None
    replace_statuses: tuple[str, ...]
    asset_types: tuple[str, ...]

    @property
    def cluster_degrees(self) -> float:
        return 360 / 2**self.zoom / CLUSTERS_PER_TILE

    def shows(self, asset_type: str) -> bool:
        return asset_type in self.asset_types and (asset_type != "span" or self.zoom >= SPANS_FROM_ZOOM)


def point(lon: float, lat: float, properties: dict) -> dict:
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": properties}


def line(wkt: str, properties: dict) -> dict:
    coordinates = [[float(x), float(y)] for x, y in re.findall(r"(-?[\d.]+) (-?[\d.]+)", wkt)]
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": coordinates}, "properties": properties}


def viewport_features(store, viewport: Viewport, row_cap: int = ROW_CAP) -> dict:
    if viewport.zoom < CLUSTER_BELOW_ZOOM:
        clusters = store.map_clusters(viewport)
        return {"mode": "clusters", "truncated": False, "features": [
            point(c["lon"], c["lat"], {"kind": "cluster", "id": f"{c['x']}:{c['y']}", "count": c["count"],
                                       "replace_status": REPLACE_STATUSES[c["worst"]]})
            for c in clusters
        ]}

    found, truncated = [], False
    for asset_type in ASSET_TYPES:
        if not viewport.shows(asset_type):
            continue
        rows = store.map_assets(asset_type, viewport, limit=row_cap - len(found) + 1)
        if len(found) + len(rows) > row_cap:
            rows, truncated = rows[: row_cap - len(found)], True
        for row in rows:
            properties = {key: value for key, value in row.items() if key not in ("lat", "lon", "wkt")}
            found.append(line(row["wkt"], properties) if asset_type == "span"
                         else point(row["lon"], row["lat"], properties))
        if truncated:
            break
    return {"mode": "assets", "truncated": truncated, "features": found}
