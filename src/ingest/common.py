"""Shared helpers for the public data ingestion tasks."""

import argparse
import datetime as dt
import os
from dataclasses import dataclass

import pandas as pd
import requests

USER_AGENT = "predictive-grid-demo/1.0"


@dataclass(frozen=True)
class Bbox:
    south: float
    west: float
    north: float
    east: float

    @classmethod
    def parse(cls, text: str) -> "Bbox":
        return cls(*(float(part) for part in text.split(",")))


@dataclass(frozen=True)
class Args:
    catalog: str
    bbox: Bbox
    history_end: dt.date

    @property
    def raw_dir(self) -> str:
        return f"/Volumes/{self.catalog}/bronze/raw_files"


def parse_args() -> Args:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--bbox", required=True, help="south,west,north,east")
    parser.add_argument("--history-end", required=True)
    parsed = parser.parse_args()
    return Args(parsed.catalog, Bbox.parse(parsed.bbox), dt.date.fromisoformat(parsed.history_end))


def http_get(url: str, timeout: int = 300) -> bytes:
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    response.raise_for_status()
    return response.content


def fetch_raw(args: Args, relative_path: str, download) -> bytes:
    """Save a source file to the raw volume, reusing the saved copy if the source is unreachable."""
    path = f"{args.raw_dir}/{relative_path}"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        content = download()
    except Exception as error:
        if not os.path.exists(path):
            raise
        print(f"Download failed ({error}); using saved copy {path}")
        with open(path, "rb") as saved:
            return saved.read()
    with open(path, "wb") as target:
        target.write(content)
    return content


def save_table(frame: pd.DataFrame, table: str, source: str, source_url: str) -> None:
    from pyspark.sql import SparkSession
    from pyspark.sql import functions as F

    spark = SparkSession.builder.getOrCreate()
    (
        spark.createDataFrame(frame)
        .withColumn("_source", F.lit(source))
        .withColumn("_source_url", F.lit(source_url))
        .withColumn("_ingested_at", F.current_timestamp())
        .write.mode("overwrite")
        .option("overwriteSchema", "true")
        .saveAsTable(table)
    )
    print(f"{table}: {len(frame):,} rows")
