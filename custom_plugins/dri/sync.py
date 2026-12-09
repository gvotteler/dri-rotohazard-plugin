"""Synchronize RotorHazard race data with the DRI platform."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterable, Sequence
from typing import Any
from uuid import uuid4

from .client import DriApiError, DriClient, idempotency_key
from .constants import (
    CLASS_EVENT_CLASS_ATTRIBUTE,
    CLASS_EVENT_EXTERNAL_ID_ATTRIBUTE,
    CLASS_EVENT_ID_ATTRIBUTE,
    CLASS_EVENT_NAME_ATTRIBUTE,
    CLASS_LAST_SEQUENCE_ATTRIBUTE,
    CLASS_RH_CLASS_ATTRIBUTE,
    CONFIG_PANEL,
    DEFAULT_EVENT_NAME,
    MAX_HEATS_PER_REQUEST,
    PILOT_EXTERNAL_ID_ATTRIBUTE,
    RACE_EXTERNAL_HEAT_ID_ATTRIBUTE,
    RACE_SEQUENCE_ATTRIBUTE,
)
from .mapping import (
    HeatBuildError,
    HeatPayload,
    build_heat,
    is_rateable,
    iso_utc_from_epoch_ms,
    leaderboard_rows,
    new_external_event_id,
)
from .models import ConnectionReport, PilotList, PilotRow, SyncOutcome, SyncReport
from .settings import Settings

log = logging.getLogger(__name__)


class SyncError(RuntimeError):
    """Configuration or data problem that prevents a DRI synchronization."""


class DriSyncService:
    """Move RotorHazard heats and pilots into DRI."""

    def __init__(self, rhapi: Any, settings: Settings, client: DriClient) -> None:
        self._rhapi = rhapi
        self._settings = settings
        self._client = client
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # RotorHazard context helpers
    # ------------------------------------------------------------------
    def current_race_slots(self) -> list[tuple[int, int]]:
        """Return (seat number, pilot ID) pairs assigned to the active race."""
        raw_pilots = self._rhapi.race.pilots
        slots: list[tuple[int, int]] = []
        if isinstance(raw_pilots, dict):
            for seat, pilot_id in sorted(
                raw_pilots.items(),
                key=lambda item: int(item[0]),
            ):
                if pilot_id:
                    slots.append((int(seat) + 1, int(pilot_id)))
        else:
            for seat, pilot_id in enumerate(raw_pilots or [], start=1):
                if pilot_id:
                    slots.append((seat, int(pilot_id)))
        return slots

    def current_race_pilot_ids(self) -> list[int]:
        """Return the pilot IDs assigned to the active race, in seat order."""
        pilot_ids: list[int] = []
        for _, pilot_id in self.current_race_slots():
            if pilot_id not in pilot_ids:
                pilot_ids.append(pilot_id)
        return pilot_ids

    def current_class_id(self) -> int | None:
        """Return the active class, or the last saved class as a fallback."""
        heat_id = self._rhapi.race.heat
        if heat_id:
            heat = self._rhapi.db.heat_by_id(heat_id)
            class_id = getattr(heat, "class_id", None) if heat else None
            if class_id:
                return int(class_id)
        races = self._rhapi.db.races
        if races:
            latest = max(
                races,
                key=lambda race: (
                    float(getattr(race, "start_time", 0) or 0),
                    int(getattr(race, "id", 0) or 0),
                ),
            )
            class_id = getattr(latest, "class_id", None)
            if class_id:
                return int(class_id)
        return None

    def current_class_name(self) -> str | None:
        """Return the name of the active class."""
        class_id = self.current_class_id()
        if class_id is None:
            return None
        rh_class = self._rhapi.db.raceclass_by_id(class_id)
        return str(getattr(rh_class, "name", "")) if rh_class else None

    def _class_or_raise(self, class_id: int) -> Any:
        rh_class = self._rhapi.db.raceclass_by_id(class_id)
        if rh_class is None:
            raise SyncError(f"RotorHazard class {class_id} does not exist.")
        return rh_class

    def _class_races(self, class_id: int) -> list[Any]:
        races = list(self._rhapi.db.races_by_raceclass(class_id) or [])
        return sorted(
            races,
            key=lambda race: (
                float(getattr(race, "start_time", 0) or 0),
                int(getattr(race, "id", 0) or 0),
            ),
        )

    def _event_name(self) -> str:
        value = self._rhapi.db.option("eventName")
        name = str(value).strip() if value else ""
        return name or DEFAULT_EVENT_NAME

    # ------------------------------------------------------------------
    # Attribute helpers
    # ------------------------------------------------------------------
    def _class_attribute(self, class_id: int, name: str) -> str:
        value = self._rhapi.db.raceclass_attribute_value(class_id, name, "")
        return str(value or "").strip()

    def _race_attribute(self, race_id: int, name: str) -> str:
        value = self._rhapi.db.race_attribute_value(race_id, name, "")
        return str(value or "").strip()

    def _pilot_attribute(self, pilot_id: int, name: str) -> str:
        value = self._rhapi.db.pilot_attribute_value(pilot_id, name, "")
        return str(value or "").strip()

    def _set_class_attributes(self, class_id: int, values: dict[str, Any]) -> None:
        self._rhapi.db.raceclass_alter(
            class_id,
            attributes={key: str(value) for key, value in values.items()},
        )

    def _set_race_attributes(self, race_id: int, values: dict[str, Any]) -> None:
        self._rhapi.db.race_alter(
            race_id,
            attributes={key: str(value) for key, value in values.items()},
        )

    def _set_pilot_attributes(self, pilot_id: int, values: dict[str, Any]) -> None:
        self._rhapi.db.pilot_alter(
            pilot_id,
            attributes={key: str(value) for key, value in values.items()},
        )

    def _external_pilot_id(self, pilot_id: int) -> str:
        value = self._pilot_attribute(pilot_id, PILOT_EXTERNAL_ID_ATTRIBUTE)
        if value:
            return value
        value = f"rh-p-{uuid4().hex[:16]}"
        self._set_pilot_attributes(pilot_id, {PILOT_EXTERNAL_ID_ATTRIBUTE: value})
        return value

    def _external_heat_id(self, race_id: int) -> str:
        value = self._race_attribute(race_id, RACE_EXTERNAL_HEAT_ID_ATTRIBUTE)
        if value:
            return value
        value = f"rh-h-{uuid4().hex[:16]}"
        self._set_race_attributes(race_id, {RACE_EXTERNAL_HEAT_ID_ATTRIBUTE: value})
        return value

    def _heat_sequence(self, race: Any, rh_class: Any) -> int:
        raw = self._race_attribute(int(race.id), RACE_SEQUENCE_ATTRIBUTE)
        try:
            sequence = int(raw)
        except (TypeError, ValueError):
            sequence = 0
        if sequence > 0:
            return sequence

        raw_last = self._class_attribute(int(rh_class.id), CLASS_LAST_SEQUENCE_ATTRIBUTE)
        try:
            last = int(raw_last)
        except (TypeError, ValueError):
            last = 0
        sequence = last + 1
        self._set_race_attributes(int(race.id), {RACE_SEQUENCE_ATTRIBUTE: sequence})
        self._set_class_attributes(
            int(rh_class.id),
            {CLASS_LAST_SEQUENCE_ATTRIBUTE: sequence},
        )
        return sequence

    def _occurred_at(self, race: Any) -> str:
        start = getattr(race, "start_time", None)
        now_ms = time.time() * 1000.0
        epoch_ms: float | None = None

        converter = getattr(self._rhapi.server, "monotonic_to_epoch_millis", None)
        if callable(converter) and start is not None:
            try:
                epoch_ms = float(converter(start))
            except (TypeError, ValueError, OverflowError):
                epoch_ms = None

        if epoch_ms is None and start is not None:
            try:
                offset = float(self._rhapi.server.program_start_epoch_time) - (
                    float(self._rhapi.server.program_start_mtonic) * 1000.0
                )
                epoch_ms = (float(start) * 1000.0) + offset
            except (TypeError, ValueError, OverflowError):
                epoch_ms = None

        if epoch_ms is None or epoch_ms <= 0 or epoch_ms > now_ms + 60_000:
            epoch_ms = now_ms
        return iso_utc_from_epoch_ms(epoch_ms)

    # ------------------------------------------------------------------
    # DRI class and event resolution
    # ------------------------------------------------------------------
    def _resolve_dri_class(self) -> tuple[str, dict[str, dict[str, Any]]]:
        sport = self._settings.sport
        sport_codes = self._client.sport_codes()
        if sport not in sport_codes:
            available = ", ".join(sorted(sport_codes)) or "—"
            raise SyncError(
                f"The DRI sport '{sport}' is not active. Available sports: {available}."
            )
        classes = self._client.class_codes(sport)
        code = self._settings.drone_type
        if code not in classes:
            available = ", ".join(sorted(classes)) or "—"
            raise SyncError(
                f"The selected drone type '{code}' is not available in DRI for "
                f"'{sport}'. Available types: {available}."
            )
        return code, classes

    def _event_mapping(self, class_id: int) -> dict[str, str]:
        return {
            "event_id": self._class_attribute(class_id, CLASS_EVENT_ID_ATTRIBUTE),
            "event_external_id": self._class_attribute(
                class_id,
                CLASS_EVENT_EXTERNAL_ID_ATTRIBUTE,
            ),
            "event_name": self._class_attribute(class_id, CLASS_EVENT_NAME_ATTRIBUTE),
            "event_class": self._class_attribute(class_id, CLASS_EVENT_CLASS_ATTRIBUTE),
            "rh_class_id": self._class_attribute(class_id, CLASS_RH_CLASS_ATTRIBUTE),
        }

    def _ensure_event(self, rh_class: Any, dri_class: str) -> tuple[str, str]:
        class_id = int(rh_class.id)
        event_name = self._event_name()
        mapping = self._event_mapping(class_id)
        same_context = (
            mapping["event_name"] == event_name
            and mapping["event_class"] == dri_class
            and mapping["rh_class_id"] == str(class_id)
        )

        if mapping["event_id"] and same_context:
            return mapping["event_id"], mapping["event_external_id"]

        if mapping["event_id"] and mapping["event_class"] and mapping["event_class"] != dri_class:
            raise SyncError(
                f"The DRI event for RotorHazard class '{getattr(rh_class, 'name', '')}' "
                f"already uses drone type '{mapping['event_class']}'. Use "
                "'New DRI event (current class)' to start a new DRI event."
            )

        country = self._settings.country
        if not country:
            raise SyncError(
                "Set the event ISO country (for example DE) in the DRI settings; "
                "DRI requires it to create the event."
            )
        sport = self._settings.sport
        source_system_id = self._client.source_system_id(sport)

        context_matches = (
            mapping["event_name"] == event_name
            and mapping["event_class"] == dri_class
            and mapping["rh_class_id"] == str(class_id)
        )
        if context_matches and mapping["event_external_id"]:
            external_event_id = mapping["event_external_id"]
        else:
            external_event_id = new_external_event_id(
                event_name,
                str(getattr(rh_class, "name", "")),
            )

        self._set_class_attributes(
            class_id,
            {
                CLASS_EVENT_ID_ATTRIBUTE: "",
                CLASS_EVENT_EXTERNAL_ID_ATTRIBUTE: external_event_id,
                CLASS_EVENT_NAME_ATTRIBUTE: event_name,
                CLASS_EVENT_CLASS_ATTRIBUTE: dri_class,
                CLASS_RH_CLASS_ATTRIBUTE: str(class_id),
            },
        )

        existing = self._client.find_events_by_external_id(external_event_id)
        if existing:
            event_id = str(existing[0]["id"])
        else:
            payload = {
                "name": f"{event_name} · {getattr(rh_class, 'name', '')}"[:200],
                "sport": sport,
                "class": dri_class,
                "country": country,
                "external_event_id": external_event_id,
                "source_system_id": source_system_id,
            }
            try:
                created = self._client.create_event(
                    payload,
                    idempotency=idempotency_key(
                        "event",
                        external_event_id,
                        json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    ),
                )
                event_id = str(created["id"])
            except DriApiError as error:
                if error.code != "EVENT_ALREADY_EXISTS":
                    raise
                existing = self._client.find_events_by_external_id(external_event_id)
                if not existing:
                    raise
                event_id = str(existing[0]["id"])

        self._set_class_attributes(class_id, {CLASS_EVENT_ID_ATTRIBUTE: event_id})
        return event_id, external_event_id

    def reset_class_event(self, class_id: int) -> int:
        """Forget the DRI event mapping and per-race identifiers of a class."""
        races = self._class_races(class_id)
        for race in races:
            self._set_race_attributes(
                int(race.id),
                {
                    RACE_EXTERNAL_HEAT_ID_ATTRIBUTE: "",
                    RACE_SEQUENCE_ATTRIBUTE: "",
                },
            )
        self._set_class_attributes(
            class_id,
            {
                CLASS_EVENT_ID_ATTRIBUTE: "",
                CLASS_EVENT_EXTERNAL_ID_ATTRIBUTE: "",
                CLASS_EVENT_NAME_ATTRIBUTE: "",
                CLASS_EVENT_CLASS_ATTRIBUTE: "",
                CLASS_RH_CLASS_ATTRIBUTE: "",
                CLASS_LAST_SEQUENCE_ATTRIBUTE: "",
            },
        )
        return len(races)

    # ------------------------------------------------------------------
    # Pilots
    # ------------------------------------------------------------------
    def ensure_pilots(
        self,
        pilot_ids: Iterable[int],
        dri_class: str | None = None,
        *,
        create: bool | None = None,
    ) -> dict[int, str]:
        """Resolve RotorHazard pilots to DRI pilot IDs, creating them if allowed."""
        unique_ids: list[int] = []
        for pilot_id in pilot_ids:
            if pilot_id and int(pilot_id) not in unique_ids:
                unique_ids.append(int(pilot_id))
        if not unique_ids:
            return {}

        create = self._settings.auto_create_pilots if create is None else create
        result: dict[int, str] = {}
        pending: list[tuple[int, Any, str]] = []

        for pilot_id in unique_ids:
            pilot = self._rhapi.db.pilot_by_id(pilot_id)
            if pilot is None:
                raise SyncError(f"RotorHazard pilot {pilot_id} does not exist.")
            external_id = self._external_pilot_id(pilot_id)
            remembered = self._client.remembered_pilot_id(external_id)
            if remembered:
                result[pilot_id] = remembered
            else:
                pending.append((pilot_id, pilot, external_id))

        if not pending:
            return result

        sport = self._settings.sport
        classes = [dri_class] if dri_class else None
        response = self._client.matchmaking(
            [external_id for _, _, external_id in pending],
            sport,
            classes,
        )
        found: dict[str, str] = {}
        for item in response.get("items", []):
            if not isinstance(item, dict):
                continue
            if item.get("found") and item.get("external_pilot_id") and item.get("pilot_id"):
                found[str(item["external_pilot_id"])] = str(item["pilot_id"])

        still_missing: list[tuple[int, Any, str]] = []
        for pilot_id, pilot, external_id in pending:
            pilot_id_dri = found.get(external_id)
            if pilot_id_dri:
                result[pilot_id] = pilot_id_dri
                self._client.remember_pilot_id(external_id, pilot_id_dri)
            else:
                still_missing.append((pilot_id, pilot, external_id))

        if not still_missing:
            return result
        if not create:
            names = ", ".join(
                sorted(
                    {str(getattr(pilot, "callsign", "") or "—") for _, pilot, _ in still_missing}
                )
            )
            raise SyncError(
                "Some pilots are not registered in DRI and automatic pilot creation "
                f"is disabled: {names}."
            )

        country = self._settings.country
        if not country:
            raise SyncError(
                "DRI requires a country to create new pilots. Set the event ISO "
                "country (for example DE) in the plugin settings."
            )
        source_system_id = self._client.source_system_id(sport)

        for rh_pilot_id, pilot, external_id in still_missing:
            callsign = str(getattr(pilot, "callsign", "") or "").strip()
            if not callsign:
                raise SyncError(
                    f"RotorHazard pilot {rh_pilot_id} has no callsign and cannot be "
                    "registered in DRI."
                )
            payload = {
                "sport": sport,
                "external_pilot_id": external_id,
                "callsign": callsign,
                "country": country,
                "source_system_id": source_system_id,
            }
            try:
                data = self._client.create_pilot(
                    payload,
                    idempotency=idempotency_key(
                        "pilot",
                        external_id,
                        sport,
                        callsign.casefold(),
                        country,
                        source_system_id,
                    ),
                )
            except DriApiError as error:
                if error.code == "IDENTITY_REVIEW_REQUIRED":
                    raise SyncError(
                        f"Pilot '{callsign}' requires DRI identity review (the alias "
                        "already exists with a different callsign). Resolve the case in "
                        f"DRI before continuing. Detail: {error.details or ''}"
                    ) from error
                if error.code == "COUNTRY_REQUIRED":
                    raise SyncError(
                        "DRI requires a country to create new pilots. Set the event "
                        "ISO country in the plugin settings."
                    ) from error
                raise
            pilot_id_dri = str(data["pilot_id"])
            result[rh_pilot_id] = pilot_id_dri
            self._client.remember_pilot_id(external_id, pilot_id_dri)

        return result

    def register_current_pilots(self) -> int:
        """Create or resolve the pilots assigned to the current race."""
        with self._lock:
            pilot_ids = self.current_race_pilot_ids()
            if not pilot_ids:
                raise SyncError("No pilots are assigned to the current race.")
            dri_class = self._current_dri_class(strict=False)
            result = self.ensure_pilots(pilot_ids, dri_class, create=True)
            return len(result)

    # ------------------------------------------------------------------
    # Heat synchronization
    # ------------------------------------------------------------------
    def _race_payloads(
        self,
        races: Sequence[Any],
        rh_class: Any,
        dri_class: str,
    ) -> tuple[list[tuple[Any, HeatPayload]], list[str]]:
        leaderboards: dict[int, list[dict[str, Any]]] = {}
        pilot_ids: list[int] = []

        for race in races:
            rows = leaderboard_rows(self._rhapi.db.race_results(race))
            leaderboards[int(race.id)] = rows
            for row in rows:
                raw_pilot_id = row.get("pilot_id")
                if raw_pilot_id is None:
                    continue
                try:
                    pilot_id = int(raw_pilot_id)
                except (TypeError, ValueError):
                    continue
                if pilot_id not in pilot_ids:
                    pilot_ids.append(pilot_id)

        pilot_map = self.ensure_pilots(pilot_ids, dri_class)

        payloads: list[tuple[Any, HeatPayload]] = []
        skipped: list[str] = []
        for race in races:
            rows = leaderboards[int(race.id)]
            if not is_rateable(rows):
                skipped.append(
                    f"Heat {getattr(race, 'heat_id', '?')} round "
                    f"{getattr(race, 'round_id', '?')}: fewer than 2 valid pilots."
                )
                continue
            try:
                payload = build_heat(
                    external_heat_id=self._external_heat_id(int(race.id)),
                    sequence=self._heat_sequence(race, rh_class),
                    occurred_at=self._occurred_at(race),
                    leaderboard=rows,
                    pilot_ids=pilot_map,
                )
            except HeatBuildError as error:
                skipped.append(
                    f"Heat {getattr(race, 'heat_id', '?')} round "
                    f"{getattr(race, 'round_id', '?')}: {error}"
                )
                continue
            if payload is None:
                skipped.append(
                    f"Heat {getattr(race, 'heat_id', '?')} round "
                    f"{getattr(race, 'round_id', '?')}: not rateable."
                )
                continue
            payloads.append((race, payload))
        return payloads, skipped

    @staticmethod
    def _chunks(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
        for start in range(0, len(items), size):
            yield items[start : start + size]

    def _sync_races(
        self,
        rh_class: Any,
        races: Sequence[Any],
        *,
        submit: bool,
    ) -> SyncOutcome:
        class_name = str(getattr(rh_class, "name", "") or f"Class {getattr(rh_class, 'id', '')}")
        dri_class, _ = self._resolve_dri_class()
        payloads, skipped = self._race_payloads(races, rh_class, dri_class)
        outcome = SyncOutcome(
            class_name=class_name,
            dri_class=dri_class,
            heats_skipped=len(skipped),
            skipped=skipped,
        )
        if not payloads:
            outcome.status = "SIN_HEATS"
            return outcome

        event_id, external_event_id = self._ensure_event(rh_class, dri_class)
        outcome.event_id = event_id
        outcome.external_event_id = external_event_id

        heats = [payload.as_dict() for _, payload in payloads]
        outcome.heats_sent = len(heats)
        for chunk in self._chunks(heats, MAX_HEATS_PER_REQUEST):
            chunk_json = json.dumps(chunk, ensure_ascii=False, sort_keys=True)
            response = self._client.add_heats(
                event_id,
                list(chunk),
                idempotency=idempotency_key("heats", external_event_id, chunk_json),
            )
            outcome.heats_accepted += int(response.get("accepted") or 0)

        if submit:
            fingerprint = json.dumps(heats, ensure_ascii=False, sort_keys=True)
            response = self._client.submit_event(
                event_id,
                idempotency=idempotency_key("submit", event_id, fingerprint),
            )
            outcome.submitted = True
            outcome.status = str(response.get("status") or "")
            outcome.run_id = str(response["run_id"]) if response.get("run_id") is not None else None

        return outcome

    def sync_race(self, race_id: int) -> SyncOutcome | None:
        """Send one saved race to DRI (used after a heat is saved)."""
        with self._lock:
            race = self._rhapi.db.race_by_id(race_id)
            if race is None:
                return None
            class_id = getattr(race, "class_id", None)
            if not class_id:
                return None
            rh_class = self._rhapi.db.raceclass_by_id(int(class_id))
            if rh_class is None:
                return None
            return self._sync_races(rh_class, [race], submit=False)

    def sync_class(self, class_id: int, *, submit: bool = False) -> SyncOutcome:
        """Send every saved race of a class to DRI."""
        with self._lock:
            rh_class = self._class_or_raise(class_id)
            races = self._class_races(class_id)
            if not races:
                raise SyncError(
                    f"Class '{getattr(rh_class, 'name', class_id)}' has no saved heats."
                )
            return self._sync_races(rh_class, races, submit=submit)

    def sync_all_classes(self, *, submit: bool = False) -> SyncReport:
        """Send every class with saved races to DRI."""
        with self._lock:
            report = SyncReport(environment=self._settings.active_environment)
            for rh_class in self._rhapi.db.raceclasses:
                class_id = int(getattr(rh_class, "id", 0) or 0)
                if not class_id:
                    continue
                if not self._class_races(class_id):
                    continue
                try:
                    outcome = self._sync_races(
                        rh_class,
                        self._class_races(class_id),
                        submit=submit,
                    )
                except (DriApiError, SyncError) as error:
                    report.errors.append((str(getattr(rh_class, "name", class_id)), str(error)))
                else:
                    report.outcomes.append(outcome)
            return report

    # ------------------------------------------------------------------
    # Pilot reference list
    # ------------------------------------------------------------------
    def _current_dri_class(self, *, strict: bool) -> str | None:
        del strict
        return self._settings.drone_type

    def _pilot_dri_info(
        self,
        pilot_ids: Sequence[int],
        dri_class: str | None,
    ) -> dict[int, dict[str, Any] | None]:
        sport = self._settings.sport
        external_by_pilot: dict[int, str] = {}
        for pilot_id in pilot_ids:
            external_by_pilot[pilot_id] = self._external_pilot_id(pilot_id)

        info: dict[int, dict[str, Any] | None] = {}
        if dri_class:
            response = self._client.matchmaking(
                list(external_by_pilot.values()),
                sport,
                [dri_class],
            )
            for item in response.get("items", []):
                if not isinstance(item, dict) or not item.get("found"):
                    continue
                external_id = item.get("external_pilot_id")
                if not external_id:
                    continue
                class_entry = None
                for entry in item.get("classes") or []:
                    if isinstance(entry, dict) and entry.get("class") == dri_class:
                        class_entry = entry
                        break
                info[str(external_id)] = class_entry or {}

        result: dict[int, dict[str, Any] | None] = {}
        for pilot_id, external_id in external_by_pilot.items():
            if external_id in info:
                result[pilot_id] = info[external_id]
                continue
            pilot = self._rhapi.db.pilot_by_id(pilot_id)
            callsign = str(getattr(pilot, "callsign", "") or "").strip() if pilot else ""
            if not callsign:
                result[pilot_id] = None
                continue
            found = self._client.find_pilot_by_callsign(sport, callsign)
            if len(found) != 1:
                result[pilot_id] = None
                continue
            class_entry = None
            if dri_class:
                for entry in self._client.pilot_ratings(str(found[0]["pilot_id"])):
                    if entry.get("class") == dri_class:
                        class_entry = entry
                        break
            result[pilot_id] = class_entry or {}
        return result

    def pilot_list(self) -> PilotList:
        """Return the pilots assigned to the current race with their DRI category."""
        with self._lock:
            return self._pilot_list_locked()

    def _pilot_list_locked(self) -> PilotList:
        slots = self.current_race_slots()
        if slots:
            entries: list[tuple[int | None, int, str]] = [
                (seat, pilot_id, "race") for seat, pilot_id in slots
            ]
            note = None
        else:
            pilots = sorted(
                self._rhapi.db.pilots,
                key=lambda pilot: str(getattr(pilot, "callsign", "")).casefold(),
            )
            entries = [
                (None, int(pilot.id), "event") for pilot in pilots if getattr(pilot, "id", None)
            ]
            note = (
                "No active heat has assigned pilots; listing every pilot registered in the event."
            )

        pilot_ids = [pilot_id for _, pilot_id, _ in entries]
        environment = self._settings.active_environment
        class_name = self.current_class_name()
        dri_class = self._current_dri_class(strict=False) if pilot_ids else None

        if not pilot_ids:
            return PilotList(
                environment=environment,
                dri_class=dri_class,
                class_name=class_name,
                rows=[],
                note="No pilots are registered in the event.",
            )

        info = self._pilot_dri_info(pilot_ids, dri_class) if dri_class else {}
        rows = []
        for seat, pilot_id, _scope in entries:
            pilot = self._rhapi.db.pilot_by_id(pilot_id)
            entry = info.get(pilot_id)
            found = entry is not None if dri_class else False
            category = None
            level = None
            rating = None
            provisional = False
            if entry:
                category = str(entry.get("current_rank") or "") or None
                level = str(entry.get("achieved_rank") or entry.get("rank") or "") or None
                raw_rating = entry.get("rating")
                if isinstance(raw_rating, int | float) and not isinstance(raw_rating, bool):
                    rating = float(raw_rating)
                provisional = str(entry.get("calibration_status") or "") == "CALIBRATING"
            rows.append(
                PilotRow(
                    seat=seat,
                    callsign=str(getattr(pilot, "callsign", "—")) if pilot else "—",
                    found=found,
                    category=category,
                    level=level,
                    rating=rating,
                    provisional=provisional,
                )
            )
        return PilotList(
            environment=environment,
            dri_class=dri_class,
            class_name=class_name,
            rows=rows,
            note=note,
        )

    # ------------------------------------------------------------------
    # Connection validation
    # ------------------------------------------------------------------
    def test_connection(self) -> ConnectionReport:
        """Validate the active environment and return a connection report."""
        with self._lock:
            return self._test_connection_locked()

    def _test_connection_locked(self) -> ConnectionReport:
        credentials = self._settings.credentials()
        session = self._client.exchange_credentials(force=True)
        warnings: list[str] = []
        organizations = session.get("organizations") or []
        org_id = credentials.org_id or str(session.get("org_id") or "")
        org_name = ""

        if not org_id and isinstance(organizations, list) and len(organizations) == 1:
            organization = organizations[0]
            if isinstance(organization, dict) and organization.get("id"):
                org_id = str(organization["id"])
                org_name = str(organization.get("name") or "")
                self._settings.set_value(
                    f"{credentials.environment}_org_id",
                    org_id,
                )
                update_field = getattr(self._rhapi.ui, "update_field", None)
                if callable(update_field):
                    update_field(
                        CONFIG_PANEL,
                        f"{credentials.environment}_org_id",
                        org_id,
                    )
                else:
                    broadcast_ui = getattr(self._rhapi.ui, "broadcast_ui", None)
                    if callable(broadcast_ui):
                        broadcast_ui("settings")
                warnings.append("The only available organization was saved to the plugin settings.")

        for organization in organizations if isinstance(organizations, list) else []:
            if isinstance(organization, dict) and org_id and str(organization.get("id")) == org_id:
                org_name = str(organization.get("name") or "")
                break

        if not org_id:
            warnings.append(
                "No organization is configured. Add the environment ORG ID; without "
                "an ORG the plugin cannot send pilots, events, or heats."
            )
        elif not org_name:
            org_name = "—"

        catalogs = self._client.catalogs()
        sport = self._settings.sport
        sport_codes = self._client.sport_codes()
        if sport not in sport_codes:
            warnings.append(
                f"Sport '{sport}' is not active. Available: "
                f"{', '.join(sorted(sport_codes)) or '—'}."
            )

        classes = self._client.class_codes(sport)
        drone_type = self._settings.drone_type
        if drone_type not in classes:
            warnings.append(f"Drone type '{drone_type}' is not available for '{sport}'.")

        country = self._settings.country
        if not country:
            warnings.append(
                "No country configured: DRI requires it to create new pilots and events."
            )
        elif country not in self._client.country_codes():
            warnings.append(f"Country '{country}' is not active in DRI.")

        try:
            source_system_id = self._client.source_system_id(sport)
        except DriApiError as error:
            source_system_id = 0
            warnings.append(str(error))

        if not isinstance(catalogs.get("classes"), list):
            warnings.append("The DRI class catalog is not available.")

        return ConnectionReport(
            environment=str(session.get("environment") or credentials.environment),
            base_url=credentials.base_url,
            org_name=org_name,
            org_id=org_id or "—",
            sport=sport,
            source_system_id=source_system_id,
            class_codes=sorted(classes),
            warnings=warnings,
        )
