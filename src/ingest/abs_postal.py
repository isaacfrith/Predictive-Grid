"""ABS Postal Areas 2021 (CC BY 4.0), limited to areas touching the study area."""

import io
import zipfile

import pandas as pd
import shapefile
from shapely.geometry import box, shape

from common import Bbox, fetch_raw, http_get, parse_args, save_table

SOURCE_URL = (
    "https://www.abs.gov.au/statistics/standards/australian-statistical-geography-standard-asgs-edition-3/"
    "jul2021-jun2026/access-and-downloads/digital-boundary-files/POA_2021_AUST_GDA2020_SHP.zip"
)
LAYER = "POA_2021_AUST_GDA2020"


def parse(content: bytes, bbox: Bbox) -> pd.DataFrame:
    archive = zipfile.ZipFile(io.BytesIO(content))
    reader = shapefile.Reader(
        shp=io.BytesIO(archive.read(f"{LAYER}.shp")),
        shx=io.BytesIO(archive.read(f"{LAYER}.shx")),
        dbf=io.BytesIO(archive.read(f"{LAYER}.dbf")),
    )
    study_area = box(bbox.west, bbox.south, bbox.east, bbox.north)
    rows = []
    for record in reader.iterShapeRecords():
        if record.shape.shapeTypeName == "NULL":
            continue  # ABS placeholder areas have no geometry
        geometry = shape(record.shape.__geo_interface__)
        if geometry.intersects(study_area):
            rows.append({"postcode": record.record["POA_CODE21"], "wkt": geometry.wkt})
    return pd.DataFrame(rows)


def main() -> None:
    args = parse_args()
    content = fetch_raw(args, "abs/poa_2021.zip", lambda: http_get(SOURCE_URL, timeout=600))
    save_table(parse(content, args.bbox), f"{args.catalog}.ref.postal_area", "abs", SOURCE_URL)


if __name__ == "__main__":
    main()
