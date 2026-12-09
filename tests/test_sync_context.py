"""Tests for RotorHazard context handling in the sync service."""

from __future__ import annotations

from types import SimpleNamespace

from custom_plugins.dri.settings import Settings
from custom_plugins.dri.sync import DriSyncService


class FakeConfig:
    def get(self, section: str, name: str, as_int: bool = False) -> object:
        del section, name, as_int
        return False

    def set(self, section: str, name: str, value: object) -> None:
        del section, name, value


class FakeRhapi:
    def __init__(self, rider_pilots: object) -> None:
        self.config = FakeConfig()
        self.race = SimpleNamespace(pilots=rider_pilots)


def make_service(pilots: object) -> DriSyncService:
    rhapi = FakeRhapi(pilots)
    settings = Settings(rhapi)
    return DriSyncService(rhapi, settings, client=SimpleNamespace())


def test_current_race_pilots_handles_dict_from_rotorhazard() -> None:
    service = make_service({0: 5, 1: None, 2: 7})
    assert service.current_race_slots() == [(1, 5), (3, 7)]
    assert service.current_race_pilot_ids() == [5, 7]


def test_current_race_pilots_handles_list_for_compatibility() -> None:
    service = make_service([5, None, 7])
    assert service.current_race_slots() == [(1, 5), (3, 7)]
    assert service.current_race_pilot_ids() == [5, 7]
