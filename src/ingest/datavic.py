"""DataVic Bushfire Prone Areas (CC BY 4.0)."""

import json
from urllib.parse import urlencode

import pandas as pd
from shapely.geometry import shape

from common import Bbox, fetch_raw, http_get, parse_args, save_table

WFS_URL = "https://opendata.maps.vic.gov.au/geoserver/wfs"
LAYER = "open-data-platform:bushfire_prone_area"


def feature_url(bbox: Bbox) -> str:
    query = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": LAYER,
        "outputFormat": "application/json",
        "srsName": "EPSG:4326",
        "bbox": f"{bbox.south},{bbox.west},{bbox.north},{bbox.east},urn:ogc:def:crs:EPSG:4326",
    }
    return f"{WFS_URL}?{urlencode(query)}"


def parse(content: bytes) -> pd.DataFrame:
    collection = json.loads(content)
    if collection["numberReturned"] != collection["numberMatched"]:
        raise ValueError(f"WFS returned {collection['numberReturned']} of {collection['numberMatched']} features")

    rows = []
    for feature in collection["features"]:
        properties = feature["properties"]
        rows.append(
            {
                "lga_code": properties["lga_code"],
                "lga_name": properties["lga_name"],
                "plan_number": properties["plan_number"],
                "gazettal_date": properties["gazettal_date"],
                "area_ha": properties["bpa_area_ha"],
                "wkt": shape(feature["geometry"]).wkt,
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    args = parse_args()
    url = feature_url(args.bbox)
    content = fetch_raw(args, "datavic/bushfire_prone_area.json", lambda: http_get(url))
    save_table(parse(content), f"{args.catalog}.ref.bushfire_prone_area", "datavic", WFS_URL)


if __name__ == "__main__":
    main()
