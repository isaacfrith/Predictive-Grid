"""Ausgrid solar home data (CC BY), reduced to average household load and solar shapes.

Ausgrid no longer hosts this dataset, so it comes from the Internet Archive's copy.
"""

import io
import zipfile

import pandas as pd

from common import fetch_raw, http_get, parse_args, save_table

SOURCE_URL = (
    "https://web.archive.org/web/2024id_/https://www.ausgrid.com.au/-/media/Documents/Data-to-share/"
    "Solar-home-electricity-data/Solar-home-half-hour-data---1-July-2012-to-30-June-2013.zip"
)
CATEGORIES = {"GC": "general_consumption", "CL": "controlled_load", "GG": "gross_generation"}


def parse(content: bytes) -> pd.DataFrame:
    archive = zipfile.ZipFile(io.BytesIO(content))
    name = next(item for item in archive.namelist() if item.endswith(".csv"))
    wide = pd.read_csv(archive.open(name), skiprows=1)

    time_columns = [column for column in wide.columns if ":" in column]
    long = wide.melt(
        id_vars=["Customer", "Generator Capacity", "Consumption Category", "date"],
        value_vars=time_columns,
        var_name="time_ending",
        value_name="kwh",
    )
    dates = pd.to_datetime(long["date"], format="%d/%m/%Y")
    long["month"] = dates.dt.month
    long["day_type"] = dates.dt.day_of_week.map(lambda day: "weekend" if day >= 5 else "weekday")
    # Slot 0 is the half hour ending 0:30, so slot 47 is the half hour ending at midnight.
    long["half_hour"] = long["time_ending"].map({column: index for index, column in enumerate(time_columns)})

    shapes = (
        long.groupby(["Customer", "Generator Capacity", "Consumption Category", "month", "day_type", "half_hour"])["kwh"]
        .mean()
        .reset_index()
    )
    shapes["category"] = shapes.pop("Consumption Category").map(CATEGORIES)
    return shapes.rename(
        columns={"Customer": "customer_id", "Generator Capacity": "generator_capacity_kw", "kwh": "mean_kwh"}
    )[["customer_id", "generator_capacity_kw", "category", "month", "day_type", "half_hour", "mean_kwh"]]


def main() -> None:
    args = parse_args()
    content = fetch_raw(args, "ausgrid/solar_home_2012_13.zip", lambda: http_get(SOURCE_URL, timeout=600))
    save_table(parse(content), f"{args.catalog}.ref.load_profile_shapes", "ausgrid", SOURCE_URL)


if __name__ == "__main__":
    main()
