"""Turn each transformer's life into a work event history, with realistic mess."""

import uuid

import numpy as np
import pandas as pd

from synth_common import make_rng, parse_args, read_table, write_table

CREW_COUNT = 40
MISSING_RATING_SHARE = 0.05
DUPLICATE_SHARE = 0.01
LATE_ENTRY_SHARE = 0.03
ENUM_CASING_SHARE = 0.02
TYPO_SHARE = 0.001  # Invalid event types for silver to quarantine
OIL_LEAK_CHANCE = {1: 0.01, 2: 0.03, 3: 0.08, 4: 0.20, 5: 0.45}
NOTES = {
    "inspection": {
        1: ["routine inspection, unit in good order", "all clear on cyclic inspection"],
        2: ["minor weathering, no action needed", "light surface wear noted"],
        3: ["moderate wear on tank, keep an eye on it", "some staining around gasket"],
        4: ["heavy corrosion and weeping oil, recommend replacement", "bushing looks tired, tank rusting"],
        5: ["unit in poor condition, oil all down the tank", "cracked bushing and heavy oil staining"],
    },
    "repair": ["reseated bushing and tightened connections", "treated corrosion and repainted tank", "replaced gasket"],
    "fault": ["no supply to customers, unit failed on site", "fuse blown repeatedly, transformer faulty", "unit failed after storm"],
    "replacement": ["replaced transformer on pole", "changed out unit and restored supply", "new unit installed and energised"],
    "planned": ["planned replacement after poor inspection", "proactive changeout of aged unit"],
}


def make_event_ids(count: int, rng: np.random.Generator) -> list[str]:
    return [str(uuid.UUID(bytes=rng.bytes(16), version=4)) for _ in range(count)]


def component_ratings(overall: np.ndarray, coastal: np.ndarray, rng: np.random.Generator) -> dict[str, np.ndarray]:
    def around(extra: np.ndarray | int = 0) -> np.ndarray:
        return np.clip(overall + rng.integers(-1, 2, len(overall)) + extra, 1, 5)

    return {
        "bushing_condition": around(),
        "tank_corrosion": around(coastal.astype(int)),
        "arrestor_condition": around(),
    }


def choose_note(event_type: str, rating, rng: np.random.Generator) -> str:
    options = NOTES[event_type]
    if isinstance(options, dict):
        options = options[int(rating)]
    return str(rng.choice(options))


def build_events(lifecycle, inspections, repairs, assets, rng) -> pd.DataFrame:
    details = assets.set_index("transformer_id")[["network_owner", "has_surge_arrestor", "coastal_distance_km"]]
    next_unit = {}
    for _, group in lifecycle.sort_values("install_date").groupby("position"):
        identifiers = group["transformer_id"].tolist()
        next_unit.update(zip(identifiers[:-1], identifiers[1:]))

    rows = []
    for row in inspections.itertuples(index=False):
        rows.append(
            {
                "transformer_id": row.transformer_id,
                "date": row.date,
                "event_type": "inspection",
                "overall_condition": row.rating,
                "failure_mode": None,
                "replaced_with_transformer_id": None,
                "note_key": "inspection",
            }
        )
    for row in repairs.itertuples(index=False):
        rows.append(
            {
                "transformer_id": row.transformer_id,
                "date": row.date,
                "event_type": "repair",
                "overall_condition": None,
                "failure_mode": None,
                "replaced_with_transformer_id": None,
                "note_key": "repair",
            }
        )
    for row in lifecycle[lifecycle["end_reason"].notna()].itertuples(index=False):
        if row.end_reason == "failed":
            rows.append(
                {
                    "transformer_id": row.transformer_id,
                    "date": row.failure_date,
                    "event_type": "fault",
                    "overall_condition": 5,
                    "failure_mode": row.failure_mode,
                    "replaced_with_transformer_id": None,
                    "note_key": "fault",
                }
            )
        replacement = next_unit.get(row.transformer_id)
        if replacement is not None:
            rows.append(
                {
                    "transformer_id": row.transformer_id,
                    "date": row.replacement_date,
                    "event_type": "replacement",
                    "overall_condition": 5 if row.end_reason == "failed" else None,
                    "failure_mode": row.failure_mode if row.end_reason == "failed" else None,
                    "replaced_with_transformer_id": replacement,
                    "note_key": "replacement" if row.end_reason == "failed" else "planned",
                }
            )
    return finish_events(pd.DataFrame(rows), details, rng)


def finish_events(events: pd.DataFrame, details: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    count = len(events)
    events["event_id"] = make_event_ids(count, rng)
    events["network_owner"] = events["transformer_id"].map(details["network_owner"])
    events["crew_id"] = [f"C-{value:02d}" for value in rng.integers(1, CREW_COUNT + 1, count)]
    events["event_ts"] = pd.to_datetime(events["date"]) + pd.to_timedelta(rng.integers(7 * 60, 17 * 60, count), unit="min")
    events["entered_at"] = events["event_ts"] + pd.Timedelta(hours=2)

    rated = events["overall_condition"].notna().to_numpy()
    overall = events["overall_condition"].fillna(3).to_numpy(dtype=int)
    coastal = events["transformer_id"].map(details["coastal_distance_km"]).to_numpy() < 2
    for name, values in component_ratings(overall, coastal, rng).items():
        events[name] = pd.array(values, dtype="Int64").copy()
        events.loc[~rated, name] = pd.NA
    arrestor = events["transformer_id"].map(details["has_surge_arrestor"]).to_numpy(dtype=bool)
    events.loc[~arrestor, "arrestor_condition"] = pd.NA
    chance = np.array([OIL_LEAK_CHANCE[value] for value in overall])
    events["oil_leak"] = pd.array(rng.random(count) < chance, dtype="boolean")
    events.loc[~rated, "oil_leak"] = pd.NA
    events["overall_condition"] = pd.array(events["overall_condition"].astype("float").round(), dtype="Int64")
    events["notes"] = [
        choose_note(key, rating, rng) for key, rating in zip(events["note_key"], overall)
    ]
    return events


def add_mess(events: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    count = len(events)
    inspections = (events["event_type"] == "inspection").to_numpy()
    missing = inspections & (rng.random(count) < MISSING_RATING_SHARE)
    for name in ("overall_condition", "bushing_condition", "tank_corrosion", "arrestor_condition", "oil_leak"):
        events.loc[missing, name] = pd.NA

    late = rng.random(count) < LATE_ENTRY_SHARE
    events.loc[late, "entered_at"] = events.loc[late, "event_ts"] + pd.to_timedelta(
        rng.integers(1, 31, late.sum()), unit="D"
    )

    style = rng.choice(["keep", "upper", "title"], count, p=[0.7, 0.15, 0.15])
    events.loc[style == "upper", "notes"] = events.loc[style == "upper", "notes"].str.upper()
    events.loc[style == "title", "notes"] = events.loc[style == "title", "notes"].str.title()

    cased = rng.random(count) < ENUM_CASING_SHARE
    events.loc[cased, "event_type"] = events.loc[cased, "event_type"].str.upper()
    typo = inspections & (rng.random(count) < TYPO_SHARE)
    events.loc[typo, "event_type"] = "inspecton"

    duplicates = events[rng.random(count) < DUPLICATE_SHARE]
    return pd.concat([events, duplicates], ignore_index=True)


COLUMNS = [
    "event_id", "transformer_id", "network_owner", "event_ts", "entered_at", "event_type", "crew_id", "oil_leak",
    "bushing_condition", "tank_corrosion", "arrestor_condition", "overall_condition", "failure_mode",
    "replaced_with_transformer_id", "notes",
]
TEXT_COLUMNS = {"failure_mode": "string", "replaced_with_transformer_id": "string"}


def main() -> None:
    args = parse_args()
    rng = make_rng(args.seed, 50)
    lifecycle = read_table(args, "truth.unit_lifecycle")
    inspections = read_table(args, "truth.true_inspection")
    repairs = read_table(args, "truth.true_repair")
    assets = read_table(args, "bronze.transformer_asset")

    events = build_events(lifecycle, inspections, repairs, assets, rng)
    write_table(add_mess(events, rng)[COLUMNS].astype(TEXT_COLUMNS), args, "bronze.work_event_history")

    # Held-back faults stay clean, because they arrive later through the app's own validation.
    held = lifecycle[lifecycle["held_back"]]
    details = assets.set_index("transformer_id")[["network_owner", "has_surge_arrestor", "coastal_distance_km"]]
    held_events = finish_events(
        pd.DataFrame(
            {
                "transformer_id": held["transformer_id"].to_numpy(),
                "date": held["held_back_failure_date"].to_numpy(),
                "event_type": "fault",
                "overall_condition": 5,
                "failure_mode": held["held_back_failure_mode"].to_numpy(),
                "replaced_with_transformer_id": None,
                "note_key": "fault",
            }
        ),
        details,
        rng,
    )
    write_table(held_events[COLUMNS].astype(TEXT_COLUMNS), args, "bronze.held_back_work_event")


if __name__ == "__main__":
    main()
