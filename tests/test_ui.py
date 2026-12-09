"""Tests for the plugin markdown rendering."""

from __future__ import annotations

from custom_plugins.dri.client import DriApiError
from custom_plugins.dri.models import (
    ConnectionReport,
    PilotList,
    PilotRow,
    SyncOutcome,
    SyncReport,
)
from custom_plugins.dri.ui import (
    escape,
    render_connection,
    render_error,
    render_pilots,
    render_sync_report,
)


def test_escape_prevents_html_and_table_breakage() -> None:
    assert escape("<b>|x|</b>") == "&lt;b&gt;\\|x\\|&lt;/b&gt;"


def test_render_pilots_marks_missing_and_provisional_rows() -> None:
    pilot_list = PilotList(
        environment="sandbox",
        dri_class="5inch",
        class_name="Open",
        rows=[
            PilotRow(
                seat=1,
                callsign="Falcon",
                found=True,
                category="pro",
                level=None,
                rating=1447.2,
                provisional=True,
            ),
            PilotRow(seat=2, callsign="Owl", found=False),
        ],
    )
    text = render_pilots(pilot_list)
    assert "Falcon" in text
    assert "pro (calibrating)" in text
    assert "1447" in text
    assert "not registered" in text
    assert "does not modify" in text


def test_render_sync_report_includes_counts_errors_and_skips() -> None:
    report = SyncReport(
        environment="production",
        outcomes=[
            SyncOutcome(
                class_name="Open",
                dri_class="5inch",
                event_id="event-1",
                heats_sent=2,
                heats_accepted=1,
                heats_skipped=1,
                skipped=["Heat 3 round 1: fewer than 2 valid pilots."],
            )
        ],
        errors=[("Whoop", "drone type not available")],
    )
    text = render_sync_report(report, submit=False)
    assert "2 heats (1 new)" in text
    assert "event-1" in text
    assert "DRI draft" in text
    assert "Whoop" in text
    assert "drone type not available" in text
    assert "Skipped heats" in text


def test_render_connection_and_error_do_not_leak_secrets() -> None:
    report = ConnectionReport(
        environment="sandbox",
        base_url="https://sandbox.test/v1",
        org_name="Club",
        org_id="org-1",
        sport="drone-racing-fpv",
        source_system_id=2,
        class_codes=["5inch"],
        warnings=[],
    )
    text = render_connection(report)
    assert "Club" in text
    assert "5inch" in text
    assert "sandbox.test" in text

    error = DriApiError(
        "Test failure",
        status=400,
        code="INVALID_BODY",
        details={"field": "name"},
        request_id="req-1",
    )
    rendered = render_error("Test", error)
    assert "INVALID_BODY" in rendered
    assert "req-1" in rendered
    assert "Test failure" in rendered
