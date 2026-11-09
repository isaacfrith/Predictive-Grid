"""Settings and helpers shared by the model tasks. Nothing here may read the ground truth schema."""

import argparse
import datetime as dt
import json
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.stats import norm

MODEL_NAME = "transformer_failure"
CHAMPION, CHALLENGER = "champion", "challenger"
# Tag on each registered version naming its backtest model, so versions can be compared on one window.
BACKTEST_TAG = "backtest_model_uri"
# The Bad Batch by its public description only (Voltaris, installed 2008 to 2010), and its same-era peers.
# The generator defines it too; this copy is deliberate, since the model side must never read the ground truth schema.
BATCH_MANUFACTURER, BATCH_YEARS = "Voltaris", (2008, 2010)
PEER_YEARS = (2005, 2013)
HORIZON_YEARS = 1.0
VALIDATION_MONTHS = 12
# Fleet percentile cut points for Risk Bands (Q29).
BAND_CUTS = ((0.98, "critical"), (0.90, "high"), (0.70, "medium"))
MANUFACTURERS = ("Voltaris", "Northbank Electric", "Tarrant Power", "Corvane", "Halden & Reed", "Unknown")
OIL_TYPES = ("mineral", "natural_ester", "unknown")
# The trailing weather and storm windows stay in the feature tables but not in the model: every Transformer in a
# month sees nearly the same values, so the trees used them as a calendar and over-predicted the backtest
# year five-fold (Phase 4 results).
NUMERIC_FEATURES = (
    "age_years",
    "install_year",
    "kva_rating",
    "phases",
    "has_surge_arrestor",
    "coastal_distance_km",
    "bushfire_zone",
    "rural",
    "peak_load_factor_max_12m",
    "peak_load_factor_mean_12m",
    "peak_load_factor_mean_all",
    "hours_over_nameplate_12m",
    "reverse_flow_hours_12m",
    "meters",
    "commercial_meters",
    "solar_kw",
    "ev_meters",
    "latest_condition",
    "latest_bushing",
    "latest_tank_corrosion",
    "latest_oil_leak",
    "months_since_inspection",
    "poor_inspections_24m",
    "repairs",
)


def feature_names() -> list[str]:
    def slug(value: str) -> str:
        return value.lower().replace(" & ", "_").replace(" ", "_")

    return (
        list(NUMERIC_FEATURES)
        + [f"manufacturer_{slug(value)}" for value in MANUFACTURERS]
        + [f"oil_{slug(value)}" for value in OIL_TYPES]
    )


@dataclass(frozen=True)
class Args:
    catalog: str
    history_end: dt.date
    seed: int

    @property
    def model_name(self) -> str:
        return f"{self.catalog}.ml.{MODEL_NAME}"

    @property
    def split_date(self) -> dt.date:
        """Labels for the backtest are censored here, and the year after it is the validation window."""
        return (pd.Timestamp(self.history_end) - pd.DateOffset(months=VALIDATION_MONTHS)).date()

    def table(self, name: str) -> str:
        return f"{self.catalog}.{name}"


def parse_args() -> Args:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--history-end", required=True)
    parser.add_argument("--seed", required=True, type=int)
    parsed = parser.parse_args()
    return Args(parsed.catalog, dt.date.fromisoformat(parsed.history_end), parsed.seed)


def design_matrix(features: pd.DataFrame) -> pd.DataFrame:
    """Model inputs in a fixed column order, with categories one-hot encoded."""
    matrix = features[list(NUMERIC_FEATURES)].astype("float64")
    names = feature_names()
    for value, name in zip(MANUFACTURERS, names[len(NUMERIC_FEATURES) :]):
        matrix[name] = (features["manufacturer"] == value).astype("float64")
    for value, name in zip(OIL_TYPES, names[len(NUMERIC_FEATURES) + len(MANUFACTURERS) :]):
        matrix[name] = (features["oil_type"] == value).astype("float64")
    return matrix[names]


def survival_bounds(
    snapshot: pd.Series, failure: pd.Series, decommission: pd.Series, label_end: dt.date
) -> tuple[np.ndarray, np.ndarray]:
    """Interval-censored AFT labels in years from each snapshot.

    A Failure on or before label_end gives an exact time. Anything else is right-censored at the
    earlier of a planned decommission and label_end, so nothing after label_end leaks in.
    """
    end = pd.Timestamp(label_end)
    snapshot, failure, decommission = (pd.to_datetime(values) for values in (snapshot, failure, decommission))
    failed = failure.notna() & (failure <= end)
    censor = decommission.where(decommission.notna() & (decommission < end), end)
    stop = failure.where(failed, censor)
    years = ((stop - snapshot).dt.days.clip(lower=1) / 365.25).to_numpy()
    upper = np.where(failed.to_numpy(), years, np.inf)
    return years, upper


def failed_within(snapshot: pd.Series, failure: pd.Series, years: float = HORIZON_YEARS) -> np.ndarray:
    snapshot, failure = pd.to_datetime(snapshot), pd.to_datetime(failure)
    return (failure.notna() & (failure > snapshot) & (failure <= snapshot + pd.DateOffset(years=int(years)))).to_numpy()


def p_fail(margin: np.ndarray, distribution: str, scale: float, years: float = HORIZON_YEARS) -> np.ndarray:
    """P(T <= years) under an AFT model, where log T = margin + scale * Z.

    With the extreme value distribution, T is Weibull with shape 1 / scale.
    """
    z = (np.log(years) - margin) / scale
    if distribution == "extreme":
        return -np.expm1(-np.exp(z))
    if distribution == "normal":
        return norm.cdf(z)
    raise ValueError(f"Unsupported AFT distribution {distribution}")


def risk_bands(p: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fleet rank (1 is riskiest), percentile and Risk Band."""
    order = (-p).argsort(kind="stable")
    rank = np.empty(len(p), dtype=int)
    rank[order] = np.arange(1, len(p) + 1)
    percentile = 1 - (rank - 1) / max(len(p), 1)
    band = np.full(len(p), "low", dtype=object)
    for cut, name in reversed(BAND_CUTS):
        band[percentile > cut] = name
    return rank, percentile, band


def load_booster(model_uri: str):
    import mlflow
    import xgboost as xgb

    model = mlflow.xgboost.load_model(model_uri)
    return model.get_booster() if isinstance(model, xgb.XGBModel) else model


def booster_p_fail(booster, features: pd.DataFrame) -> np.ndarray:
    """Risk from a saved booster, using the AFT distribution and scale it was trained with."""
    import xgboost as xgb

    aft = json.loads(booster.save_config())["learner"]["objective"]["aft_loss_param"]
    matrix = xgb.DMatrix(design_matrix(features), feature_names=feature_names())
    margin = booster.predict(matrix, output_margin=True)
    return p_fail(margin, aft["aft_loss_distribution"], float(aft["aft_loss_distribution_scale"]))
