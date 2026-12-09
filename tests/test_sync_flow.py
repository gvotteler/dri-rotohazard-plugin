"""End-to-end synchronization test with in-memory RotorHazard and DRI fakes."""

from __future__ import annotations

from types import SimpleNamespace

from custom_plugins.dri.settings import Settings
from custom_plugins.dri.sync import DriSyncService


class FakeConfig:
    def __init__(self, values: dict) -> None:
        self.values = values

    def get(self, section: str, name: str, as_int: bool = False) -> object:
        del as_int
        return self.values.get(section, {}).get(name, False)

    @property
    def get_all(self) -> dict:
        return self.values


class FakeDB:
    def __init__(self) -> None:
        self.pilot_attrs: dict[tuple[int, str], str] = {}
        self.race_attrs: dict[tuple[int, str], str] = {}
        self.class_attrs: dict[tuple[int, str], str] = {}
        self.pilots = {
            1: SimpleNamespace(id=1, callsign="Falcon"),
            2: SimpleNamespace(id=2, callsign="Hawk"),
            3: SimpleNamespace(id=3, callsign="Owl"),
        }
        self.race = SimpleNamespace(
            id=10,
            heat_id=2,
            round_id=1,
            class_id=1,
            start_time=100.0,
        )
        self.race_class = SimpleNamespace(id=1, name="Open")
        self.results = {
            "meta": {"primary_leaderboard": "by_race_time"},
            "by_race_time": [
                {
                    "pilot_id": 1,
                    "callsign": "Falcon",
                    "starts": 2,
                    "laps": 5,
                    "total_time_raw": 90000.0,
                },
                {
                    "pilot_id": 2,
                    "callsign": "Hawk",
                    "starts": 2,
                    "laps": 4,
                    "total_time_raw": 91000.0,
                },
                {
                    "pilot_id": 3,
                    "callsign": "Owl",
                    "starts": 0,
                    "laps": 0,
                },
            ],
        }

    def race_by_id(self, race_id: int) -> object:
        return self.race if race_id == self.race.id else None

    def raceclass_by_id(self, class_id: int) -> object:
        return self.race_class if class_id == self.race_class.id else None

    def race_results(self, race: object) -> dict:
        del race
        return self.results

    def pilot_by_id(self, pilot_id: int) -> object:
        return self.pilots.get(pilot_id)

    def raceclass_attribute_value(self, class_id: int, name: str, default: object = None) -> object:
        return self.class_attrs.get((int(class_id), name), default)

    def race_attribute_value(self, race_id: int, name: str, default: object = None) -> object:
        return self.race_attrs.get((int(race_id), name), default)

    def pilot_attribute_value(self, pilot_id: int, name: str, default: object = None) -> object:
        return self.pilot_attrs.get((int(pilot_id), name), default)

    def raceclass_alter(self, class_id: int, **kwargs: object) -> None:
        self._set(self.class_attrs, int(class_id), kwargs.get("attributes"))

    def race_alter(self, race_id: int, **kwargs: object) -> None:
        self._set(self.race_attrs, int(race_id), kwargs.get("attributes"))

    def pilot_alter(self, pilot_id: int, **kwargs: object) -> None:
        self._set(self.pilot_attrs, int(pilot_id), kwargs.get("attributes"))

    @staticmethod
    def _set(store: dict, key: int, attributes: object) -> None:
        if isinstance(attributes, dict):
            for name, value in attributes.items():
                store[(key, name)] = str(value)

    def option(self, name: str) -> str:
        return "Copa de prueba" if name == "eventName" else ""


class FakeClient:
    def __init__(self) -> None:
        self.created_events: list[dict] = []
        self.heats_calls: list[list[dict]] = []
        self.event_lookup_calls = 0
        self.remembered: dict[str, str] = {}

    def invalidate(self) -> None:
        self.remembered.clear()

    def sport_codes(self) -> set[str]:
        return {"drone-racing-fpv"}

    def class_codes(self, sport: str) -> dict[str, dict]:
        del sport
        return {"5inch": {"code": "5inch"}}

    def source_system_id(self, sport: str) -> int:
        del sport
        return 2

    def remembered_pilot_id(self, external_id: str) -> str | None:
        return self.remembered.get(external_id)

    def remember_pilot_id(self, external_id: str, pilot_id: str) -> None:
        self.remembered[external_id] = pilot_id

    def matchmaking(self, external_ids: list[str], sport: str, classes: list[str] | None) -> dict:
        del sport, classes
        return {
            "items": [
                {
                    "external_pilot_id": external_id,
                    "found": False,
                }
                for external_id in external_ids
            ]
        }

    def create_pilot(self, payload: dict, *, idempotency: str) -> dict:
        del idempotency
        return {"pilot_id": f"dri-{payload['callsign'].casefold()}"}

    def find_events_by_external_id(self, external_event_id: str) -> list[dict]:
        del external_event_id
        self.event_lookup_calls += 1
        return []

    def create_event(self, payload: dict, *, idempotency: str) -> dict:
        del idempotency
        self.created_events.append(payload)
        return {"id": "event-1"}

    def add_heats(self, event_id: str, heats: list[dict], *, idempotency: str) -> dict:
        assert event_id == "event-1"
        assert idempotency.startswith("rh-heats-")
        self.heats_calls.append(heats)
        return {"accepted": len(heats)}


class FakeRhapi:
    def __init__(self) -> None:
        self.config = FakeConfig(
            {
                "DRI": {
                    "active_environment": "sandbox",
                    "sport": "drone-racing-fpv",
                    "country": "DE",
                    "drone_type": "5inch",
                    "auto_sync": True,
                    "auto_create_pilots": True,
                }
            }
        )
        self.db = FakeDB()
        self.server = SimpleNamespace(
            monotonic_to_epoch_millis=lambda seconds: 1_700_000_000_000 + seconds * 1000
        )
        self.race = SimpleNamespace(pilots={}, heat=None)
        self.ui = SimpleNamespace(update_field=self._update_field)

    @staticmethod
    def _update_field(*_args: object) -> None:
        pass


def make_service(rhapi: FakeRhapi, client: FakeClient) -> DriSyncService:
    settings = Settings(rhapi)
    return DriSyncService(rhapi, settings, client)


def test_sync_race_creates_event_pilots_and_heat() -> None:
    rhapi = FakeRhapi()
    client = FakeClient()
    service = make_service(rhapi, client)

    outcome = service.sync_race(10)
    assert outcome is not None
    assert outcome.event_id == "event-1"
    assert outcome.dri_class == "5inch"
    assert outcome.heats_sent == 1
    assert outcome.heats_accepted == 1

    assert len(client.created_events) == 1
    event_payload = client.created_events[0]
    assert event_payload["class"] == "5inch"
    assert event_payload["sport"] == "drone-racing-fpv"
    assert event_payload["country"] == "DE"
    assert event_payload["source_system_id"] == 2

    heat = client.heats_calls[0][0]
    assert heat["sequence"] == 1
    assert heat["external_heat_id"].startswith("rh-h-")
    assert [result["pilot_id"] for result in heat["results"]] == [
        "dri-falcon",
        "dri-hawk",
        "dri-owl",
    ]
    assert [result["position"] for result in heat["results"]] == [1, 2, None]
    assert [result["status"] for result in heat["results"]] == [
        "FINISHED",
        "FINISHED",
        "DNS",
    ]

    assert rhapi.db.class_attrs[(1, "dri_event_id")] == "event-1"
    assert rhapi.db.class_attrs[(1, "dri_event_class")] == "5inch"
    assert rhapi.db.race_attrs[(10, "dri_sequence")] == "1"
    assert rhapi.db.race_attrs[(10, "dri_external_heat_id")] == heat["external_heat_id"]
    assert rhapi.db.pilot_attrs[(1, "dri_external_pilot_id")].startswith("rh-p-")


def test_sync_race_is_idempotent_for_event_and_heat_identifiers() -> None:
    rhapi = FakeRhapi()
    client = FakeClient()
    service = make_service(rhapi, client)

    first = service.sync_race(10)
    first_heat_id = client.heats_calls[0][0]["external_heat_id"]
    second = service.sync_race(10)

    assert first is not None
    assert second is not None
    assert len(client.created_events) == 1
    assert client.heats_calls[1][0]["external_heat_id"] == first_heat_id
    assert client.heats_calls[1][0]["sequence"] == 1
