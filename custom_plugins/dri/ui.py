"""Markdown rendering helpers for the DRI plugin panels."""

from __future__ import annotations

import html
import json
from typing import Any

from .client import DriApiError
from .models import ConnectionReport, PilotList, SyncOutcome, SyncReport
from .settings import Settings


def escape(value: Any) -> str:
    """Escape untrusted text for the Showdown markdown renderer and tables."""
    text = str(value)
    text = html.escape(text, quote=False)
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _plural(count: int, singular: str, plural: str) -> str:
    return singular if count == 1 else plural


def _environment_state(settings: Settings, environment: str) -> str:
    credentials = settings.credentials(environment)
    if not credentials.configured:
        missing = ", ".join(credentials.missing_fields())
        return f"missing {missing}"
    if not credentials.org_id:
        return "configured (ORG missing)"
    return "configured"


def render_idle_status(settings: Settings) -> str:
    """Render the live connection summary without touching the network."""
    active = settings.credentials()
    lines = [
        f"**DRI** · Active environment: `{escape(active.environment)}`",
        (
            f"- Sandbox: {_environment_state(settings, 'sandbox')} · "
            f"`{escape(settings.credentials('sandbox').base_url)}`"
        ),
        (
            f"- Production: {_environment_state(settings, 'production')} · "
            f"`{escape(settings.credentials('production').base_url)}`"
        ),
        (f"- Drone type: `{escape(settings.drone_type)}` · Sport: `{escape(settings.sport)}`"),
    ]
    if settings.country:
        lines.append(f"- Country: `{escape(settings.country)}`")
    else:
        lines.append("- Country: not set (required to create new pilots and events in DRI)")
    lines.extend(
        [
            "",
            (
                "Use **Refresh DRI list** to read the current race categories or "
                "**Sync current class** to send the saved heats."
            ),
        ]
    )
    return "\n".join(lines)


def render_pilots(pilot_list: PilotList) -> str:
    """Render the current-race pilots and their DRI categories."""
    header = f"**DRI · current race pilots** · environment `{escape(pilot_list.environment)}`"
    if pilot_list.dri_class:
        rh_class = escape(pilot_list.class_name) if pilot_list.class_name else "—"
        class_line = f"RH class **{rh_class}** → DRI drone type `{escape(pilot_list.dri_class)}`"
    else:
        class_line = "No DRI drone type selected. Configure it in the DRI settings."

    lines = [header, "", class_line, ""]
    if not pilot_list.rows:
        lines.append("_No pilots are assigned to the current race._")
    else:
        lines.extend(
            [
                "| Seat | Pilot | DRI category | DRI level | Rating |",
                "|---:|---|---|---|---:|",
            ]
        )
        for row in pilot_list.rows:
            if not row.found:
                category = "_not registered_"
                level = "—"
                rating = "—"
            else:
                category = escape(row.category or "—")
                if row.category and row.provisional:
                    category = f"{category} (calibrating)"
                level = escape(row.level or "—")
                rating = f"{row.rating:.0f}" if row.rating is not None else "—"
            seat = str(row.seat) if row.seat else "—"
            lines.append(f"| {seat} | {escape(row.callsign)} | {category} | {level} | {rating} |")
        lines.append("")
        lines.append(
            "_DRI category = current/provisional category from rating. "
            "DRI level = confirmed level. Reference list only; it does not modify "
            "DRI data._"
        )

    if pilot_list.note:
        lines.extend(["", escape(pilot_list.note)])

    return "\n".join(lines)


def _outcome_line(outcome: SyncOutcome) -> str:
    counts = f"{outcome.heats_sent} {_plural(outcome.heats_sent, 'heat', 'heats')}"
    if outcome.heats_sent:
        counts += f" ({outcome.heats_accepted} new)"
    if outcome.heats_skipped:
        counts += f", {outcome.heats_skipped} skipped"
    event = ""
    if outcome.event_id:
        event = f" · event `{escape(outcome.event_id)}`"
    state = ""
    if outcome.submitted:
        state = f" · submitted (`{escape(outcome.status or 'SUBMITTED')}`)"
        if outcome.run_id:
            state += f" · run `{escape(outcome.run_id)}`"
    elif outcome.event_id:
        state = " · DRI draft"
    return (
        f"- **{escape(outcome.class_name)}** → drone type "
        f"`{escape(outcome.dri_class)}`: {counts}{event}{state}"
    )


def render_sync_report(report: SyncReport, *, submit: bool) -> str:
    """Render the result of a class or event synchronization."""
    title = "Sending event to DRI" if submit else "DRI synchronization"
    lines = [f"**{title}** · environment `{escape(report.environment)}`", ""]
    if not report.outcomes and not report.errors:
        lines.append("_No classes with saved heats to send._")
        return "\n".join(lines)
    lines.extend(_outcome_line(outcome) for outcome in report.outcomes)
    lines.extend(
        f"- **{escape(class_name)}**: error: {escape(message)}"
        for class_name, message in report.errors
    )
    skipped = [
        f"{outcome.class_name}: {reason}"
        for outcome in report.outcomes
        for reason in outcome.skipped
    ]
    if skipped:
        lines.extend(["", "**Skipped heats**"])
        lines.extend(f"- {escape(reason)}" for reason in skipped[:8])
        if len(skipped) > 8:
            lines.append(f"- … and {len(skipped) - 8} more.")
    return "\n".join(lines)


def render_connection(report: ConnectionReport) -> str:
    """Render a successful connection validation."""
    type_text = ", ".join(escape(code) for code in report.class_codes[:30])
    if len(report.class_codes) > 30:
        type_text += ", …"
    lines = [
        f"**DRI connection** · environment `{escape(report.environment)}`",
        "",
        f"- URL: `{escape(report.base_url)}`",
        f"- Organization: {escape(report.org_name)} (`{escape(report.org_id)}`)",
        (f"- Sport: `{escape(report.sport)}` · RotorHazard source: `{report.source_system_id}`"),
        f"- Available drone types: {type_text or '—'}",
    ]
    if report.warnings:
        lines.extend(["", "**Warnings**"])
        lines.extend(f"- {escape(warning)}" for warning in report.warnings)
    else:
        lines.extend(["", "_Connection OK._"])
    return "\n".join(lines)


def _details_text(details: Any) -> str:
    if details is None:
        return ""
    if isinstance(details, str | int | float | bool):
        return str(details)
    try:
        return json.dumps(details, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(details)


def render_error(title: str, error: BaseException) -> str:
    """Render an error without leaking credentials or stack traces."""
    lines = [f"**DRI · {escape(title)}**", ""]
    if isinstance(error, DriApiError):
        lines.append(f"- Code: `{escape(error.code)}`")
        if error.status is not None:
            lines.append(f"- HTTP: `{error.status}`")
        lines.append(f"- Detail: {escape(error.args[0])}")
        if error.details:
            lines.append(f"- Data: `{escape(_details_text(error.details))}`")
        if error.request_id:
            lines.append(f"- request_id: `{escape(error.request_id)}`")
    else:
        lines.append(f"- {escape(str(error))}")
    return "\n".join(lines)
