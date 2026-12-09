"""Tests for the RotorHazard to DRI heat transformation."""

from __future__ import annotations

import pytest

from custom_plugins.dri.mapping import (
    HeatBuildError,
    build_heat,
    is_rateable,
    iso_utc_from_epoch_ms,
    leaderboard_rows,
    new_external_event_id,
)


def _leaderboard() -> list[dict]:
    return [
        {
            "pilot_id": 1,
            "callsign": "Falcon",
            "starts": 2,
            "laps": 5,
            "total_time_raw": 90000.4,
        },
        {
            "pilot_id": 2,
            "callsign": "Hawk",
            "starts": 2,
            "laps": 5,
            "total_time_raw": 90000.4,
        },
        {
            "pilot_id": 3,
            "callsign": "Raven",
            "starts": 1,
            "laps": 3,
            "total_time_raw": None,
        },
        {
            "pilot_id": 4,
            "callsign": "Owl",
            "starts": 0,
            "laps": 0,
        },
    ]


def test_build_heat_assigns_dense_positions_and_marks_dns() -> None:
    payload = build_heat(
        external_heat_id="rh-h-1",
        sequence=1,
        occurred_at="2026-12-08T12:00:00Z",
        leaderboard=_leaderboard(),
        pilot_ids={1: "dri-1", 2: "dri-2", 3: "dri-3", 4: "dri-4"},
    )
    assert payload is not None
    assert payload.status == "VALID"
    assert [result["position"] for result in payload.results] == [1, 2, 3, None]
    assert [result["status"] for result in payload.results] == [
        "FINISHED",
        "FINISHED",
        "FINISHED",
        "DNS",
    ]
    assert payload.results[0]["total_time_ms"] == 90000
    assert payload.results[3]["laps"] == 0


def test_build_heat_ignores_rotorhazard_tied_positions() -> None:
    rows = _leaderboard()[:2]
    payload = build_heat(
        external_heat_id="rh-h-1",
        sequence=1,
        occurred_at="2026-12-08T12:00:00Z",
        leaderboard=rows,
        pilot_ids={1: "dri-1", 2: "dri-2"},
    )
    assert payload is not None
    assert [result["position"] for result in payload.results] == [1, 2]


def test_build_heat_returns_none_with_less_than_two_starters() -> None:
    rows = [
        {"pilot_id": 1, "callsign": "Falcon", "starts": 1, "laps": 2},
        {"pilot_id": 2, "callsign": "Owl", "starts": 0, "laps": 0},
    ]
    assert is_rateable(rows) is False
    assert (
        build_heat(
            external_heat_id="rh-h-1",
            sequence=1,
            occurred_at="2026-12-08T12:00:00Z",
            leaderboard=rows,
            pilot_ids={1: "dri-1", 2: "dri-2"},
        )
        is None
    )


def test_build_heat_requires_dri_pilot_ids() -> None:
    rows = _leaderboard()[:2]
    with pytest.raises(HeatBuildError, match="Hawk"):
        build_heat(
            external_heat_id="rh-h-1",
            sequence=1,
            occurred_at="2026-12-08T12:00:00Z",
            leaderboard=rows,
            pilot_ids={1: "dri-1"},
        )


def test_leaderboard_rows_uses_primary_leaderboard() -> None:
    results = {
        "meta": {"primary_leaderboard": "by_fastest_lap"},
        "by_race_time": [{"pilot_id": 1}],
        "by_fastest_lap": [{"pilot_id": 9}],
    }
    assert leaderboard_rows(results) == [{"pilot_id": 9}]
    assert leaderboard_rows(False) == []


def test_external_event_id_is_slugged() -> None:
    external_id = new_external_event_id("Copa FPV Otoño", "Tiny Whoop", token="abc")
    assert external_id.startswith("rh-copa-fpv-otono-tiny-whoop-")
    assert external_id.endswith("abc")


def test_iso_utc_from_epoch_ms() -> None:
    assert iso_utc_from_epoch_ms(0) == "1970-01-01T00:00:00Z"
    assert iso_utc_from_epoch_ms(1700000000000) == "2023-11-14T22:13:20Z"
