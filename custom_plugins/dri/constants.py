"""Shared identifiers used across the DRI plugin."""

from __future__ import annotations

SECTION = "DRI"

CONFIG_PANEL = "dri_config"
RACE_PANEL = "dri_race"

CONNECTION_MARKDOWN = "dri_connection"
STATUS_MARKDOWN = "dri_status"
PILOTS_MARKDOWN = "dri_pilots"

PILOT_EXTERNAL_ID_ATTRIBUTE = "dri_external_pilot_id"
RACE_EXTERNAL_HEAT_ID_ATTRIBUTE = "dri_external_heat_id"
RACE_SEQUENCE_ATTRIBUTE = "dri_sequence"

CLASS_EVENT_ID_ATTRIBUTE = "dri_event_id"
CLASS_EVENT_EXTERNAL_ID_ATTRIBUTE = "dri_event_external_id"
CLASS_EVENT_NAME_ATTRIBUTE = "dri_event_name"
CLASS_EVENT_CLASS_ATTRIBUTE = "dri_event_class"
CLASS_RH_CLASS_ATTRIBUTE = "dri_rh_class_id"
CLASS_LAST_SEQUENCE_ATTRIBUTE = "dri_last_sequence"

SPORT_DEFAULT = "drone-racing-fpv"
ROTORHAZARD_SOURCE_CODE = "rotorhazard"
DEFAULT_EVENT_NAME = "RotorHazard event"

SANDBOX = "sandbox"
PRODUCTION = "production"
ENVIRONMENTS = (SANDBOX, PRODUCTION)

SANDBOX_BASE_URL = "https://api.sandbox.go-dri.com/v1"
PRODUCTION_BASE_URL = "https://api.go-dri.com/v1"
DRI_BASE_URLS = {
    SANDBOX: SANDBOX_BASE_URL,
    PRODUCTION: PRODUCTION_BASE_URL,
}

DRONE_TYPES = (
    ("5inch", "5inch (class.5inch)"),
    ("streetleague", "Street league (class.streetleague)"),
    ("tinywhoop", "Tinywhoop (class.tinywhoop)"),
)
DRONE_TYPE_CODES = tuple(code for code, _label in DRONE_TYPES)
DEFAULT_DRONE_TYPE = "5inch"

MAX_HEATS_PER_REQUEST = 100
MAX_MATCHMAKING_PILOTS = 100
