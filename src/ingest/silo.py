"""SILO gridded daily climate (CC BY 4.0), clipped to the study area."""

import datetime as dt
import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor

import fsspec
import pandas as pd
import xarray as xr

from common import Args, Bbox, parse_args, save_table

SOURCE_URL = "https://s3-ap-southeast-2.amazonaws.com/silo-open-data/Official/annual"
VARIABLES = ("max_temp", "min_temp", "daily_rain", "radiation")
FIRST_YEAR = 2021
READ_THREADS = 4


def read_clip(variable: str, year: int, bbox: Bbox) -> xr.Dataset:
    """Range-read one annual file, so only the study area crosses the network."""
    url = f"{SOURCE_URL}/{variable}/{year}.{variable}.nc"
    with fsspec.open(url, block_size=2**20).open() as remote:
        with xr.open_dataset(remote, engine="h5netcdf") as dataset:
            clipped = dataset[[variable]].sel(
                lat=slice(bbox.south, bbox.north), lon=slice(bbox.west, bbox.east)
            )
            return clipped.load()


def read_saved(path: str) -> pd.DataFrame:
    with tempfile.NamedTemporaryFile(suffix=".nc") as local:
        shutil.copyfile(path, local.name)
        with xr.open_dataset(local.name, engine="h5netcdf") as saved:
            return saved.load().to_dataframe().reset_index()


def load_clip(args: Args, variable: str, year: int) -> pd.DataFrame:
    path = f"{args.raw_dir}/silo/{year}.{variable}.nc"
    # Finished years never change, so saved clips are reused. The current year is re-read when SILO is reachable.
    if os.path.exists(path) and year < dt.date.today().year:
        return read_saved(path)

    try:
        clipped = read_clip(variable, year, args.bbox)
    except Exception as error:
        if not os.path.exists(path):
            raise
        print(f"Download failed ({error}); using saved copy {path}")
        return read_saved(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".nc") as local:
        clipped.to_netcdf(local.name, engine="h5netcdf")
        shutil.copyfile(local.name, path)
    return clipped.to_dataframe().reset_index()


def combine(frames: dict[str, list[pd.DataFrame]], history_end: dt.date) -> pd.DataFrame:
    combined = None
    for variable, parts in frames.items():
        long = pd.concat(parts)[["time", "lat", "lon", variable]]
        combined = long if combined is None else combined.merge(long, on=["time", "lat", "lon"], how="outer")
    combined = combined.dropna(subset=list(frames), how="all")  # Sea cells have no values
    combined = combined[combined["time"].dt.date <= history_end]
    combined["date"] = combined.pop("time").dt.date
    combined[list(frames)] = combined[list(frames)].round(1)  # SILO's precision, without float noise
    combined["lat"] = combined["lat"].round(2)
    combined["lon"] = combined["lon"].round(2)
    combined["grid_cell"] = combined["lat"].map("{:.2f}".format) + "_" + combined["lon"].map("{:.2f}".format)
    return combined[["grid_cell", "lat", "lon", "date", *frames]].sort_values(["grid_cell", "date"])


def main() -> None:
    args = parse_args()
    jobs = [(variable, year) for variable in VARIABLES for year in range(FIRST_YEAR, args.history_end.year + 1)]
    with ThreadPoolExecutor(READ_THREADS) as pool:
        results = list(pool.map(lambda job: load_clip(args, *job), jobs))

    frames: dict[str, list[pd.DataFrame]] = {variable: [] for variable in VARIABLES}
    for (variable, _), frame in zip(jobs, results):
        frames[variable].append(frame)
    save_table(combine(frames, args.history_end), f"{args.catalog}.bronze.silo_daily", "silo", SOURCE_URL)


if __name__ == "__main__":
    main()
