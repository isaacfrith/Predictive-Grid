"""Settings and helpers shared by the synthetic data tasks."""

import argparse
import datetime as dt
import os
import shutil
import tempfile
from dataclasses import dataclass

import numpy as np
import pandas as pd

HISTORY_START = dt.date(2021, 7, 1)
OWNER_SHARES = {"baycoast": 0.45, "peninsula": 0.25, "bellarine": 0.30}
BAD_BATCH_MANUFACTURER = "Voltaris"
BAD_BATCH_YEARS = (2008, 2010)
BAD_BATCH_SHARE = 0.10
BAD_BATCH_HAZARD = 4.0
HELD_BACK_SHARE = 0.0025  # About 25 records at 10,000 Transformers


@dataclass(frozen=True)
class Args:
    catalog: str
    fleet_size: int
    history_end: dt.date
    seed: int

    @property
    def work_dir(self) -> str:
        return f"/Volumes/{self.catalog}/bronze/raw_files/synth_work"

    def table(self, name: str) -> str:
        return f"{self.catalog}.{name}"


def parse_args() -> Args:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--fleet-size", required=True, type=int)
    parser.add_argument("--history-end", required=True)
    parser.add_argument("--seed", required=True, type=int)
    parsed = parser.parse_args()
    return Args(parsed.catalog, parsed.fleet_size, dt.date.fromisoformat(parsed.history_end), parsed.seed)


def make_rng(seed: int, *stream: int) -> np.random.Generator:
    """A generator per stream, so one draw changing doesn't shift every later one."""
    return np.random.default_rng([seed, *stream])


def history_days(history_end: dt.date) -> pd.DatetimeIndex:
    return pd.date_range(HISTORY_START, history_end, freq="D")


def history_months(history_end: dt.date) -> pd.DatetimeIndex:
    return pd.date_range(HISTORY_START, history_end, freq="MS")


def spark_session():
    from pyspark.sql import SparkSession

    return SparkSession.builder.getOrCreate()


def read_table(args: Args, name: str) -> pd.DataFrame:
    return spark_session().table(args.table(name)).toPandas()


def write_table(frame: pd.DataFrame, args: Args, name: str) -> None:
    (
        spark_session()
        .createDataFrame(frame)
        .write.mode("overwrite")
        .option("overwriteSchema", "true")
        .saveAsTable(args.table(name))
    )
    print(f"{name}: {len(frame):,} rows")


class ParquetChunks:
    """Writes a large table in chunks through the volume, then loads it with Spark."""

    def __init__(self, args: Args, name: str):
        self.args = args
        self.name = name
        self.directory = f"{args.work_dir}/{name}"
        self.count = 0
        shutil.rmtree(self.directory, ignore_errors=True)
        os.makedirs(self.directory, exist_ok=True)

    def add(self, frame: pd.DataFrame) -> None:
        with tempfile.NamedTemporaryFile(suffix=".parquet") as local:
            # Spark can't read pandas' default nanosecond timestamps from Parquet.
            frame.to_parquet(local.name, index=False, coerce_timestamps="us")
            shutil.copyfile(local.name, f"{self.directory}/part-{self.count:05d}.parquet")
        self.count += 1

    def load(self) -> None:
        spark = spark_session()
        (
            spark.read.parquet(self.directory)
            .write.mode("overwrite")
            .option("overwriteSchema", "true")
            .saveAsTable(self.args.table(self.name))
        )
        print(f"{self.name}: {spark.table(self.args.table(self.name)).count():,} rows")
        shutil.rmtree(self.directory, ignore_errors=True)


def save_arrays(args: Args, name: str, **arrays) -> None:
    os.makedirs(args.work_dir, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".npz") as local:
        np.savez_compressed(local.name, **arrays)
        shutil.copyfile(local.name, f"{args.work_dir}/{name}.npz")


def load_arrays(args: Args, name: str) -> dict[str, np.ndarray]:
    with tempfile.NamedTemporaryFile(suffix=".npz") as local:
        shutil.copyfile(f"{args.work_dir}/{name}.npz", local.name)
        with np.load(local.name) as saved:
            return {key: saved[key] for key in saved.files}
