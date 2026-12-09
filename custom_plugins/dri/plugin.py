"""RotorHazard plugin entry point and UI wiring for DRI."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable
from typing import Any

from eventmanager import Evt
from RHUI import UIField, UIFieldSelectOption, UIFieldType

from . import ui
from .client import DriApiError, DriClient
from .constants import (
    CLASS_EVENT_CLASS_ATTRIBUTE,
    CLASS_EVENT_EXTERNAL_ID_ATTRIBUTE,
    CLASS_EVENT_ID_ATTRIBUTE,
    CLASS_EVENT_NAME_ATTRIBUTE,
    CLASS_LAST_SEQUENCE_ATTRIBUTE,
    CLASS_RH_CLASS_ATTRIBUTE,
    CONFIG_PANEL,
    CONNECTION_MARKDOWN,
    DEFAULT_DRONE_TYPE,
    DRI_BASE_URLS,
    DRONE_TYPES,
    PILOT_EXTERNAL_ID_ATTRIBUTE,
    PILOTS_MARKDOWN,
    PRODUCTION,
    RACE_EXTERNAL_HEAT_ID_ATTRIBUTE,
    RACE_PANEL,
    RACE_SEQUENCE_ATTRIBUTE,
    SANDBOX,
    SECTION,
    STATUS_MARKDOWN,
)
from .models import SyncReport
from .settings import Settings
from .sync import DriSyncService, SyncError

log = logging.getLogger(__name__)


class DriPlugin:
    """Register the DRI panels, settings and synchronization hooks."""

    def __init__(self, rhapi: Any) -> None:
        self.rhapi = rhapi
        self.settings = Settings(rhapi)
        self.client = DriClient(self.settings)
        self.sync = DriSyncService(rhapi, self.settings, self.client)
        self._last_auto_error: str | None = None

    def initialize(self) -> None:
        """Register the plugin with RotorHazard."""
        self.rhapi.config.register_section(SECTION)
        self._register_attributes()
        self._register_settings()
        self._register_panels()
        self._register_events()
        log.info(
            "DRI plugin initialized (environment=%s, drone_type=%s)",
            self.settings.active_environment,
            self.settings.drone_type,
        )

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------
    def _register_attributes(self) -> None:
        text = UIFieldType.TEXT
        self.rhapi.fields.register_pilot_attribute(
            UIField(
                PILOT_EXTERNAL_ID_ATTRIBUTE,
                "DRI external pilot id",
                field_type=text,
                value="",
                private=True,
            )
        )
        for name in (
            CLASS_EVENT_ID_ATTRIBUTE,
            CLASS_EVENT_EXTERNAL_ID_ATTRIBUTE,
            CLASS_EVENT_NAME_ATTRIBUTE,
            CLASS_EVENT_CLASS_ATTRIBUTE,
            CLASS_RH_CLASS_ATTRIBUTE,
            CLASS_LAST_SEQUENCE_ATTRIBUTE,
        ):
            self.rhapi.fields.register_raceclass_attribute(
                UIField(name, name, field_type=text, value="", private=True)
            )
        for name in (RACE_EXTERNAL_HEAT_ID_ATTRIBUTE, RACE_SEQUENCE_ATTRIBUTE):
            self.rhapi.fields.register_race_attribute(
                UIField(name, name, field_type=text, value="", private=True)
            )

    @staticmethod
    def _option(
        name: str,
        label: str,
        *,
        field_type: UIFieldType = UIFieldType.TEXT,
        value: Any = "",
        desc: str | None = None,
        placeholder: str | None = None,
        options: list[UIFieldSelectOption] | None = None,
    ) -> UIField:
        return UIField(
            name,
            label,
            field_type=field_type,
            value=value,
            desc=desc,
            placeholder=placeholder,
            options=options,
            persistent_section=SECTION,
        )

    def _register_settings(self) -> None:
        fields = self.rhapi.fields
        fields.register_option(
            self._option(
                "active_environment",
                "Active DRI environment",
                field_type=UIFieldType.SELECT,
                value=SANDBOX,
                desc=(
                    "Only the selected environment credentials are used. "
                    f"Production: {DRI_BASE_URLS[PRODUCTION]} · "
                    f"Sandbox: {DRI_BASE_URLS[SANDBOX]}"
                ),
                options=[
                    UIFieldSelectOption(SANDBOX, "Sandbox"),
                    UIFieldSelectOption(PRODUCTION, "Production"),
                ],
            ),
            CONFIG_PANEL,
        )

        for environment, label in ((SANDBOX, "Sandbox"), (PRODUCTION, "Production")):
            endpoint = DRI_BASE_URLS[environment]
            fields.register_option(
                self._option(
                    f"{environment}_key_id",
                    f"{label} · API key ID",
                    desc=f"Account API key ID for {label}. Endpoint: {endpoint}",
                ),
                CONFIG_PANEL,
            )
            fields.register_option(
                self._option(
                    f"{environment}_secret",
                    f"{label} · Secret",
                    field_type=UIFieldType.PASSWORD,
                    value="",
                    desc=(
                        "Stored in the RotorHazard server configuration. Type a new "
                        "secret to replace it."
                    ),
                ),
                CONFIG_PANEL,
            )
            fields.register_option(
                self._option(
                    f"{environment}_org_id",
                    f"{label} · Organization (ORG ID)",
                    desc="Organization UUID used for pilots, events and heats.",
                ),
                CONFIG_PANEL,
            )

        fields.register_option(
            self._option(
                "drone_type",
                "Drone type",
                field_type=UIFieldType.SELECT,
                value=DEFAULT_DRONE_TYPE,
                desc=(
                    "DRI class sent with every event. It applies to all RotorHazard "
                    "classes in this event."
                ),
                options=[UIFieldSelectOption(code, label) for code, label in DRONE_TYPES],
            ),
            CONFIG_PANEL,
        )
        fields.register_option(
            self._option(
                "country",
                "Event ISO country",
                placeholder="DE",
                desc="Required to create new pilots and events in DRI.",
            ),
            CONFIG_PANEL,
        )
        fields.register_option(
            self._option(
                "auto_sync",
                "Send each heat automatically",
                field_type=UIFieldType.CHECKBOX,
                value=True,
                desc=("Practice is never sent. Heats are added to the DRI event draft."),
            ),
            CONFIG_PANEL,
        )
        fields.register_option(
            self._option(
                "auto_create_pilots",
                "Create missing pilots in DRI",
                field_type=UIFieldType.CHECKBOX,
                value=True,
                desc=(
                    "When disabled, heats are rejected if any pilot is not already "
                    "registered in DRI."
                ),
            ),
            CONFIG_PANEL,
        )
        fields.register_option(
            self._option(
                "request_timeout",
                "HTTP timeout (seconds)",
                field_type=UIFieldType.BASIC_INT,
                value=10,
            ),
            CONFIG_PANEL,
        )

    def _register_panels(self) -> None:
        self.rhapi.ui.register_panel(CONFIG_PANEL, "DRI", "settings", order=850)
        self.rhapi.ui.register_panel(
            RACE_PANEL,
            "DRI",
            "format",
            order=250,
            open=True,
        )
        self.rhapi.ui.register_markdown(
            CONFIG_PANEL,
            CONNECTION_MARKDOWN,
            (
                "Fixed sport: `drone-racing-fpv` · "
                f"Production `{DRI_BASE_URLS[PRODUCTION]}` · "
                f"Sandbox `{DRI_BASE_URLS[SANDBOX]}`. Configure the API key ID, "
                "secret and ORG for each environment you use, then press "
                "**Test DRI connection**."
            ),
        )
        self.rhapi.ui.register_markdown(
            RACE_PANEL,
            STATUS_MARKDOWN,
            ui.render_idle_status(self.settings),
        )
        self.rhapi.ui.register_markdown(
            RACE_PANEL,
            PILOTS_MARKDOWN,
            "Press **Refresh DRI list** to see the categories of the current race.",
        )

        self._quickbutton(
            CONFIG_PANEL,
            "dri_test_connection",
            "Test DRI connection",
            self._on_test_connection,
        )
        self._quickbutton(
            CONFIG_PANEL,
            "dri_sync_event",
            "Sync full event",
            self._on_sync_event,
        )
        self._quickbutton(
            CONFIG_PANEL,
            "dri_send_event",
            "Submit full event to DRI",
            self._on_send_event,
        )
        self._quickbutton(
            RACE_PANEL,
            "dri_refresh_pilots",
            "Refresh DRI list",
            self._on_refresh_pilots,
        )
        self._quickbutton(
            RACE_PANEL,
            "dri_register_pilots",
            "Register pilots in DRI",
            self._on_register_pilots,
        )
        self._quickbutton(
            RACE_PANEL,
            "dri_sync_class",
            "Sync current class",
            self._on_sync_class,
        )
        self._quickbutton(
            RACE_PANEL,
            "dri_send_class",
            "Sync and submit current class",
            self._on_send_class,
        )
        self._quickbutton(
            RACE_PANEL,
            "dri_reset_event",
            "New DRI event (current class)",
            self._on_reset_event,
        )

    def _quickbutton(
        self,
        panel: str,
        name: str,
        label: str,
        callback: Callable[[Any], None],
    ) -> None:
        register = self.rhapi.ui.register_quickbutton
        try:
            parameters = inspect.signature(register).parameters
        except (TypeError, ValueError):
            parameters = {}
        if "requires_auth" in parameters:
            register(
                panel,
                name,
                label,
                callback,
                requires_auth=True,
            )
            return
        register(panel, name, label, callback)

    def _register_events(self) -> None:
        self.rhapi.events.on(
            Evt.LAPS_SAVE,
            self._on_laps_save,
            priority=150,
            name="dri_laps_save",
        )
        self.rhapi.events.on(
            Evt.CONFIG_SET,
            self._on_config_set,
            priority=75,
            name="dri_config_set",
        )

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------
    def _on_laps_save(self, args: dict[str, Any]) -> None:
        if not self.settings.auto_sync:
            return
        race_id = args.get("race_id")
        if not race_id:
            return
        try:
            outcome = self.sync.sync_race(int(race_id))
        except (DriApiError, SyncError) as error:
            self._report_auto_error(str(error))
            log.warning("DRI auto-sync failed for race %s: %s", race_id, error)
            return
        if outcome is None:
            return
        self._last_auto_error = None
        if outcome.heats_sent == 0:
            self._notify("DRI: heat not sent because it has no rateable data.")
            return
        log.info(
            "DRI auto-sync race=%s drone_type=%s heats=%s accepted=%s skipped=%s",
            race_id,
            outcome.dri_class,
            outcome.heats_sent,
            outcome.heats_accepted,
            outcome.heats_skipped,
        )
        self._notify(f"DRI: heat sent to drone type {outcome.dri_class}.")
        report = SyncReport(
            environment=self.settings.active_environment,
            outcomes=[outcome],
        )
        self._update_markdown(
            RACE_PANEL,
            STATUS_MARKDOWN,
            ui.render_sync_report(report, submit=False),
        )

    def _on_config_set(self, args: dict[str, Any]) -> None:
        if args.get("section") == SECTION:
            self.client.invalidate()
            self._last_auto_error = None
            self._refresh_idle_status()

    def _report_auto_error(self, message: str) -> None:
        if message == self._last_auto_error:
            return
        self._last_auto_error = message
        self._notify(f"DRI: could not send heat: {message}")

    # ------------------------------------------------------------------
    # Quickbutton handlers
    # ------------------------------------------------------------------
    def _on_test_connection(self, _args: Any) -> None:
        try:
            report = self.sync.test_connection()
        except (DriApiError, SyncError) as error:
            self._update_markdown(
                CONFIG_PANEL,
                CONNECTION_MARKDOWN,
                ui.render_error("DRI connection", error),
            )
            self._notify(f"DRI: connection failed: {error}")
            return
        self._last_auto_error = None
        self._update_markdown(
            CONFIG_PANEL,
            CONNECTION_MARKDOWN,
            ui.render_connection(report),
        )
        self._refresh_idle_status()
        if report.warnings:
            self._notify("DRI: connection checked with warnings.")
        else:
            self._notify("DRI: connection OK.")

    def _on_refresh_pilots(self, _args: Any) -> None:
        self._refresh_pilot_list()

    def _on_register_pilots(self, _args: Any) -> None:
        try:
            count = self.sync.register_current_pilots()
        except (DriApiError, SyncError) as error:
            self._update_markdown(
                RACE_PANEL,
                PILOTS_MARKDOWN,
                ui.render_error("Pilot registration", error),
            )
            self._notify(f"DRI: could not register pilots: {error}")
            return
        self._notify(f"DRI: {count} pilots verified/registered.")
        self._refresh_pilot_list()

    def _on_sync_class(self, _args: Any) -> None:
        class_id = self.sync.current_class_id()
        if class_id is None:
            self._notify("DRI: no current class with saved heats.")
            return
        try:
            outcome = self.sync.sync_class(class_id, submit=False)
        except (DriApiError, SyncError) as error:
            self._show_sync_error("Class sync", error)
            return
        report = SyncReport(
            environment=self.settings.active_environment,
            outcomes=[outcome],
        )
        self._update_markdown(
            RACE_PANEL,
            STATUS_MARKDOWN,
            ui.render_sync_report(report, submit=False),
        )
        self._notify(self._sync_summary(outcome, submit=False))

    def _on_send_class(self, _args: Any) -> None:
        class_id = self.sync.current_class_id()
        if class_id is None:
            self._notify("DRI: no current class with saved heats.")
            return
        try:
            outcome = self.sync.sync_class(class_id, submit=True)
        except (DriApiError, SyncError) as error:
            self._show_sync_error("Send class to DRI", error)
            return
        report = SyncReport(
            environment=self.settings.active_environment,
            outcomes=[outcome],
        )
        self._update_markdown(
            RACE_PANEL,
            STATUS_MARKDOWN,
            ui.render_sync_report(report, submit=True),
        )
        self._notify(self._sync_summary(outcome, submit=True))

    def _on_sync_event(self, _args: Any) -> None:
        self._run_event_sync(submit=False)

    def _on_send_event(self, _args: Any) -> None:
        self._run_event_sync(submit=True)

    def _on_reset_event(self, _args: Any) -> None:
        class_id = self.sync.current_class_id()
        if class_id is None:
            self._notify("DRI: no current class to reset.")
            return
        try:
            race_count = self.sync.reset_class_event(class_id)
        except (DriApiError, SyncError) as error:
            self._show_sync_error("New DRI event", error)
            return
        message = (
            f"DRI: forgot the current class event ({race_count} heats). "
            "The next sync creates a new DRI event."
        )
        self._notify(message)
        self._update_markdown(
            RACE_PANEL,
            STATUS_MARKDOWN,
            f"**DRI** · {ui.escape(message)}",
        )

    def _run_event_sync(self, *, submit: bool) -> None:
        try:
            report = self.sync.sync_all_classes(submit=submit)
        except (DriApiError, SyncError) as error:
            self._show_sync_error("Event sync", error)
            return
        self._update_markdown(
            RACE_PANEL,
            STATUS_MARKDOWN,
            ui.render_sync_report(report, submit=submit),
        )
        if report.errors:
            self._notify(f"DRI: sync finished with {len(report.errors)} error(s).")
        elif submit:
            self._notify(f"DRI: event submitted ({report.heats_sent} heats).")
        else:
            self._notify(f"DRI: event synced ({report.heats_sent} heats).")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _refresh_idle_status(self) -> None:
        self._update_markdown(
            RACE_PANEL,
            STATUS_MARKDOWN,
            ui.render_idle_status(self.settings),
        )

    def _refresh_pilot_list(self) -> None:
        try:
            pilot_list = self.sync.pilot_list()
        except (DriApiError, SyncError) as error:
            self._update_markdown(
                RACE_PANEL,
                PILOTS_MARKDOWN,
                ui.render_error("Pilot list", error),
            )
            self._notify(f"DRI: could not read the pilot list: {error}")
            return
        self._update_markdown(
            RACE_PANEL,
            PILOTS_MARKDOWN,
            ui.render_pilots(pilot_list),
        )

    def _show_sync_error(self, title: str, error: BaseException) -> None:
        self._update_markdown(
            RACE_PANEL,
            STATUS_MARKDOWN,
            ui.render_error(title, error),
        )
        self._notify(f"DRI: {error}")

    def _sync_summary(self, outcome: Any, *, submit: bool) -> str:
        if outcome.heats_sent == 0:
            return "DRI: no valid heats to send."
        suffix = "synced and submitted" if submit else "synced"
        return f"DRI: {outcome.heats_sent} heats {suffix} ({outcome.heats_accepted} new)."

    def _update_markdown(self, panel: str, name: str, text: str) -> None:
        update = getattr(self.rhapi.ui, "update_markdown", None)
        if callable(update):
            update(panel, name, text)
            return
        self.rhapi.ui.register_markdown(panel, name, text)
        page = "settings" if panel == CONFIG_PANEL else "format"
        self.rhapi.ui.broadcast_ui(page)

    def _notify(self, message: str) -> None:
        notify = getattr(self.rhapi.ui, "message_notify", None)
        if callable(notify):
            notify(message)


__all__ = ["DriPlugin"]
