"""OpenStreetMap poles, transformers, power lines and coastline (ODbL)."""

import json
import os
from pathlib import Path

import pandas as pd
import requests
from shapely.geometry import LineString

import common
from common import USER_AGENT, Bbox, fetch_raw, parse_args, save_table

MIRRORS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)
SNAPSHOT_PATH = "osm/overpass.json"


def build_query(bbox: Bbox) -> str:
    # Serverless Python tasks don't define __file__, but imported modules do.
    template = Path(common.__file__).with_name("osm_query.overpassql")
    return template.read_text().replace("{bbox}", f"{bbox.south},{bbox.west},{bbox.north},{bbox.east}")


def download(query: str) -> bytes:
    error = None
    for mirror in MIRRORS:
        try:
            response = requests.post(mirror, data={"data": query}, headers={"User-Agent": USER_AGENT}, timeout=(20, 220))
            response.raise_for_status()
            if response.content[:1] == b"{":
                return response.content
            error = RuntimeError(f"{mirror} returned a non-JSON response")
        except requests.RequestException as request_error:
            error = request_error
        print(f"{mirror} failed: {error}")
    raise RuntimeError(f"All Overpass mirrors failed: {error}")


def way_wkt(element: dict) -> str | None:
    points = [(point["lon"], point["lat"]) for point in element.get("geometry", [])]
    return LineString(points).wkt if len(points) >= 2 else None


def parse(content: bytes) -> dict[str, pd.DataFrame]:
    points, lines, coastline = [], [], []
    for element in json.loads(content)["elements"]:
        tags = element.get("tags", {})
        if element["type"] == "node":
            points.append(
                {
                    "osm_id": element["id"],
                    "lat": element["lat"],
                    "lon": element["lon"],
                    "power": tags.get("power"),
                    "has_transformer": tags.get("power") == "transformer" or "transformer" in tags,
                    "voltage": tags.get("voltage"),
                    "tags": json.dumps(tags),
                }
            )
        elif tags.get("natural") == "coastline":
            coastline.append({"osm_id": element["id"], "wkt": way_wkt(element)})
        else:
            lines.append(
                {
                    "osm_id": element["id"],
                    "power": tags.get("power"),
                    "voltage": tags.get("voltage"),
                    "wkt": way_wkt(element),
                    "tags": json.dumps(tags),
                }
            )
    return {
        "osm_power_points": pd.DataFrame(points),
        "osm_power_lines": pd.DataFrame(lines).dropna(subset=["wkt"]),
        "coastline": pd.DataFrame(coastline).dropna(subset=["wkt"]),
    }


def main() -> None:
    args = parse_args()
    saved = f"{args.raw_dir}/{SNAPSHOT_PATH}"
    # The snapshot stays pinned once saved, so live OSM edits can't change the fleet for a given seed.
    if os.path.exists(saved):
        print(f"Using pinned snapshot {saved}")
        with open(saved, "rb") as snapshot:
            content = snapshot.read()
    else:
        query = build_query(args.bbox)
        content = fetch_raw(args, SNAPSHOT_PATH, lambda: download(query))
    for table, frame in parse(content).items():
        save_table(frame, f"{args.catalog}.ref.{table}", "openstreetmap", MIRRORS[0])


if __name__ == "__main__":
    main()
