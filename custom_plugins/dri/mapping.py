"""Pure transformations from RotorHazard results to the DRI heat format."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

MIN_ELIGIBLE_PILOTS = 2


class HeatBuildError(ValueError):
    """Raised when a RotorHazard heat cannot be converted to a DRI heat."""


@dataclass(frozen=True)
class HeatPayload:
    """One DRI heat ready to be posted."""

    external_heat_id: str
    sequence: int
    occurred_at: str
    status: str
    results: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        """Return the JSON-compatible representation used by the DRI API."""
        return {
            "external_heat_id": self.external_heat_id,
            "sequence": self.sequence,
            "occurred_at": self.occurred_at,
            "status": self.status,
            "results": [dict(result) for result in self.results],
        }


def pilot_external_id(value: Any) -> str:
    """Return a stable external identifier for a RotorHazard pilot ID."""
    return f"rh-p-{value}"


def event_slug(value: str, limit: int = 40) -> str:
    """Return a URL-safe slug used in external event identifiers."""
    normalized = unicodedata.normalize("NFKD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_value.casefold()).strip("-")
    return (slug or "event")[:limit].strip("-") or "event"


def new_external_event_id(
    event_name: str,
    class_name: str,
    *,
    token: str | None = None,
) -> str:
    """Return a fresh external event identifier for a RotorHazard class."""
    suffix = token or uuid4().hex[:12]
    return f"rh-{event_slug(event_name)}-{event_slug(class_name)}-{suffix}"


def iso_utc_from_epoch_ms(epoch_ms: float) -> str:
    """Format epoch milliseconds as an ISO 8601 UTC timestamp."""
    moment = datetime.fromtimestamp(float(epoch_ms) / 1000.0, tz=timezone.utc)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def leaderboard_rows(results: Any) -> list[dict[str, Any]]:
    """Extract the primary leaderboard from a RotorHazard results object."""
    if not isinstance(results, dict):
        return []
    meta = results.get("meta")
    primary = "by_race_time"
    if isinstance(meta, dict):
        primary = str(meta.get("primary_leaderboard") or primary)
    rows = results.get(primary)
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _has_started(row: Mapping[str, Any]) -> bool:
    if "starts" in row:
        return bool(row.get("starts"))
    return bool(row.get("pilot_crossings")) or bool(row.get("laps"))


def is_rateable(leaderboard: Sequence[Mapping[str, Any]]) -> bool:
    """Return whether a heat has at least two started pilots."""
    eligible = 0
    for row in leaderboard:
        if row.get("pilot_id") is None:
            continue
        if _has_started(row):
            eligible += 1
            if eligible >= MIN_ELIGIBLE_PILOTS:
                return True
    return False


def _total_time_ms(row: Mapping[str, Any]) -> int | None:
    raw = row.get("total_time_raw")
    if not isinstance(raw, int | float) or isinstance(raw, bool) or raw <= 0:
        return None
    return round(float(raw))


def build_heat(
    *,
    external_heat_id: str,
    sequence: int,
    occurred_at: str,
    leaderboard: Sequence[Mapping[str, Any]],
    pilot_ids: Mapping[int, str],
) -> HeatPayload | None:
    """Build a DRI heat payload, or ``None`` when the heat cannot be rated.

    RotorHazard positions may contain ties and omit positions for pilots without
    a time. DRI needs dense positions starting at 1, so the plugin keeps the
    RotorHazard order and assigns sequential positions; pilots that never
    started are reported as DNS with a null position.
    """
    results: list[dict[str, Any]] = []
    position = 0
    eligible = 0

    for row in leaderboard:
        raw_pilot_id = row.get("pilot_id")
        if raw_pilot_id is None:
            continue
        try:
            rh_pilot_id = int(raw_pilot_id)
        except (TypeError, ValueError):
            continue
        dri_pilot_id = pilot_ids.get(rh_pilot_id)
        if not dri_pilot_id:
            raise HeatBuildError(
                f"Pilot {row.get('callsign') or rh_pilot_id} is not registered in DRI."
            )

        started = _has_started(row)
        if started:
            position += 1
            eligible += 1
            result_position: int | None = position
            result_status = "FINISHED"
        else:
            result_position = None
            result_status = "DNS"

        results.append(
            {
                "pilot_id": dri_pilot_id,
                "position": result_position,
                "status": result_status,
                "laps": int(row.get("laps") or 0),
                "total_time_ms": _total_time_ms(row) if started else None,
            }
        )

    if eligible < MIN_ELIGIBLE_PILOTS:
        return None

    return HeatPayload(
        external_heat_id=external_heat_id,
        sequence=sequence,
        occurred_at=occurred_at,
        status="VALID",
        results=tuple(results),
    )
