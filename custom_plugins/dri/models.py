"""Data structures shared by the DRI plugin modules."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PilotRow:
    """A pilot assigned to the current race with its DRI category."""

    seat: int | None
    callsign: str
    found: bool
    category: str | None = None
    level: str | None = None
    rating: float | None = None
    provisional: bool = False


@dataclass(frozen=True)
class PilotList:
    """Pilot reference list for the current race."""

    environment: str
    dri_class: str | None
    class_name: str | None
    rows: list[PilotRow]
    note: str | None = None


@dataclass
class SyncOutcome:
    """Result of synchronizing one RotorHazard class."""

    class_name: str
    dri_class: str
    event_id: str | None = None
    external_event_id: str | None = None
    heats_sent: int = 0
    heats_accepted: int = 0
    heats_skipped: int = 0
    skipped: list[str] = field(default_factory=list)
    submitted: bool = False
    status: str = ""
    run_id: str | None = None


@dataclass
class SyncReport:
    """Result of synchronizing several RotorHazard classes."""

    environment: str
    outcomes: list[SyncOutcome] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)

    @property
    def heats_sent(self) -> int:
        """Total heats sent across all classes."""
        return sum(outcome.heats_sent for outcome in self.outcomes)


@dataclass(frozen=True)
class ConnectionReport:
    """Result of validating the active DRI connection."""

    environment: str
    base_url: str
    org_name: str
    org_id: str
    sport: str
    source_system_id: int
    class_codes: list[str]
    warnings: list[str]
