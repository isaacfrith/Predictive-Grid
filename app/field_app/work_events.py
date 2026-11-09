"""A Work Event as the Crew Member enters it, and the saved version it becomes."""

import datetime as dt
import uuid
from typing import Literal

from pydantic import BaseModel

# The same lists as the pipeline's ref.work_event_problem; a test keeps them equal.
EVENT_TYPES = ("inspection", "repair", "fault", "replacement")
FAILURE_MODES = (
    "winding_insulation",
    "bushing",
    "oil_leak_moisture",
    "lightning_surge",
    "overload_thermal",
    "corrosion",
    "animal_contact",
    "connection",
    "unknown",
)
RATINGS = ("overall_condition", "bushing_condition", "tank_corrosion", "arrestor_condition")

EventType = Literal[EVENT_TYPES]


class WorkEventIn(BaseModel):
    transformer_id: str
    event_type: EventType
    event_ts: dt.datetime
    crew_id: str | None = None
    oil_leak: bool | None = None
    overall_condition: int | None = None
    bushing_condition: int | None = None
    tank_corrosion: int | None = None
    arrestor_condition: int | None = None
    failure_mode: str | None = None
    new_manufacturer: str | None = None
    notes: str | None = None
    source: Literal["form", "voice"] = "form"


def new_version(event: WorkEventIn, transformer: dict, now: dt.datetime, previous: dict | None = None) -> dict:
    """The version to store. An edit keeps the event's identity, first entry time and any Transformer it opened."""
    opened = previous["replaced_with_transformer_id"] if previous else None
    return event.model_dump() | {
        "event_id": previous["event_id"] if previous else uuid.uuid4(),
        "transformer_id": transformer["transformer_id"],
        "pole_id": transformer["pole_id"],
        "network_owner": transformer["network_owner"],
        "entered_at": previous["entered_at"] if previous else now,
        "updated_at": now,
        "replaced_with_transformer_id": (opened or new_transformer_id()) if event.event_type == "replacement" else None,
    }


def new_transformer_id() -> str:
    """The Transformer a Replacement puts on the Pole (Q37). Register IDs are T- and six digits, so these can't clash."""
    return f"T-APP-{uuid.uuid4().hex[:10].upper()}"


def problem(version: dict) -> str | None:
    """Why a version is invalid, in the pipeline's words and order, or None if it is valid."""
    if version["entered_at"] < version["event_ts"]:
        return "entered before it happened"
    if any(version[rating] is not None and not 1 <= version[rating] <= 5 for rating in RATINGS):
        return "rating outside 1 to 5"
    if version["failure_mode"] is not None and version["failure_mode"] not in FAILURE_MODES:
        return "unknown failure mode"
    if version["event_type"] == "fault" and version["failure_mode"] is None:
        return "fault without failure mode"
    if version["event_type"] == "replacement" and version["replaced_with_transformer_id"] is None:
        return "replacement without new transformer"
    if version["event_type"] in ("inspection", "repair") and version["failure_mode"] is not None:
        return "failure mode on a non-failure event"
    return None
