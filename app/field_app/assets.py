"""What the field screens show about a Transformer, worked out from its synced serving row."""

import datetime as dt

# Every model feature in plain words, for Drivers. A test keeps this equal to the model's feature list.
PLAIN_DRIVERS = {
    "age_years": "Age",
    "install_year": "Install year",
    "kva_rating": "kVA rating",
    "phases": "Number of phases",
    "has_surge_arrestor": "Surge arrestor",
    "coastal_distance_km": "Distance from the coast",
    "bushfire_zone": "Bushfire zone",
    "rural": "Rural feeder",
    "peak_load_factor_max_12m": "Highest peak load in the last 12 months",
    "peak_load_factor_mean_12m": "Average peak load in the last 12 months",
    "peak_load_factor_mean_all": "Average peak load over its life",
    "hours_over_nameplate_12m": "Hours over its kVA rating in the last 12 months",
    "reverse_flow_hours_12m": "Hours of reverse flow from solar in the last 12 months",
    "meters": "Customers connected",
    "commercial_meters": "Commercial customers connected",
    "solar_kw": "Rooftop solar connected",
    "ev_meters": "Customers with electric vehicles",
    "latest_condition": "Latest Condition Rating",
    "latest_bushing": "Latest bushing rating",
    "latest_tank_corrosion": "Latest tank corrosion rating",
    "latest_oil_leak": "Oil leak at the last Inspection",
    "months_since_inspection": "Time since the last Inspection",
    "poor_inspections_24m": "Poor Inspections in the last 24 months",
    "repairs": "Past Repairs",
    "manufacturer_voltaris": "Manufacturer: Voltaris",
    "manufacturer_northbank_electric": "Manufacturer: Northbank Electric",
    "manufacturer_tarrant_power": "Manufacturer: Tarrant Power",
    "manufacturer_corvane": "Manufacturer: Corvane",
    "manufacturer_halden_reed": "Manufacturer: Halden & Reed",
    "manufacturer_unknown": "Manufacturer unknown",
    "oil_mineral": "Mineral oil",
    "oil_natural_ester": "Natural ester oil",
    "oil_unknown": "Oil type unknown",
}
# Transformers with no Risk: scoring covers only in-service units, so any score left on these is stale.
UNSCORED = ("failed_awaiting_replacement", "decommissioned")
DETAIL_COLUMNS = (
    "transformer_id", "pole_id", "status", "network_owner", "network_owner_name", "feeder_id", "manufacturer",
    "install_date", "kva_rating", "phases", "oil_type", "has_surge_arrestor", "latest_condition",
    "latest_condition_date", "last_inspection_date", "replace_status",
)

SUMMARY_COLUMNS = ("transformer_id", "pole_id", "status", "network_owner", "feeder_id", "replace_status")
RISK_COLUMNS = ("p_fail_12m", "risk_rank", "risk_band")


def summary(transformer: dict) -> dict:
    """One line in a search result or list."""
    scored = transformer["status"] not in UNSCORED
    return {column: transformer[column] for column in SUMMARY_COLUMNS} | {
        column: transformer[column] if scored else None for column in RISK_COLUMNS
    }


def asset_detail(transformer: dict, today: dt.date) -> dict:
    return {column: transformer[column] for column in DETAIL_COLUMNS} | {
        "age_years": round((today - transformer["install_date"]).days / 365.25, 1),
        "replace_reason": replace_reason(transformer),
        "risk": risk(transformer),
    }


def risk(transformer: dict) -> dict | None:
    if transformer["status"] in UNSCORED or transformer["risk_rank"] is None:
        return None
    return {
        "p_fail_12m": transformer["p_fail_12m"],
        "risk_rank": transformer["risk_rank"],
        "scored_transformers": transformer["scored_transformers"],
        "risk_band": transformer["risk_band"],
        "drivers": [PLAIN_DRIVERS.get(name, name.replace("_", " ")) for name in transformer["drivers"] or []],
        "model_version": transformer["model_version"],
        "score_date": transformer["score_date"],
    }


def replace_reason(transformer: dict) -> str | None:
    """Why it has its Replace Status, following serving.transformer's rules in their order (Q33)."""
    band, condition = transformer["risk_band"], transformer["latest_condition"]
    if transformer["status"] == "decommissioned":
        return None
    if transformer["status"] == "failed_awaiting_replacement":
        return "Failed Awaiting Replacement"
    if band == "critical":
        return "Risk Band is critical"
    if condition == 5:
        return "Condition Rating is 5"
    if band == "high":
        return "Risk Band is high"
    if condition == 4:
        return "Condition Rating is 4"
    return "Risk Band is not high or critical and Condition Rating is below 4"
