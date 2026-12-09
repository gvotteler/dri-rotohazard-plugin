"""Persistent settings and fixed DRI connection data."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .constants import (
    DEFAULT_DRONE_TYPE,
    DRI_BASE_URLS,
    DRONE_TYPE_CODES,
    ENVIRONMENTS,
    SECTION,
    SPORT_DEFAULT,
)


def text_value(value: Any, default: str = "") -> str:
    """Return a stripped string for a configuration value."""
    if value is False or value is None:
        return default
    return str(value).strip()


def bool_value(value: Any, default: bool = False) -> bool:
    """Interpret a configuration value as a boolean."""
    if value is False or value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "si", "sí"}


@dataclass(frozen=True)
class Credentials:
    """Connection data for one DRI environment."""

    environment: str
    base_url: str
    key_id: str
    secret: str
    org_id: str

    @property
    def configured(self) -> bool:
        """Whether the API key fields needed to authenticate are present."""
        return bool(self.key_id and self.secret)

    def missing_fields(self) -> list[str]:
        """Return the human-readable list of missing connection fields."""
        missing: list[str] = []
        if not self.key_id:
            missing.append("key ID")
        if not self.secret:
            missing.append("secret")
        return missing


class Settings:
    """Read the plugin configuration from RotorHazard's server config."""

    def __init__(self, rhapi: Any) -> None:
        self._rhapi = rhapi

    def get(self, name: str, default: Any = "") -> Any:
        """Return a value from the plugin's persistent section."""
        get_all = getattr(self._rhapi.config, "get_all", None)
        if get_all is not None:
            values = get_all() if callable(get_all) else get_all
            section = values.get(SECTION) if isinstance(values, dict) else None
            if isinstance(section, dict) and name in section:
                return section[name]
            return default
        value = self._rhapi.config.get(SECTION, name)
        if value is False or value is None:
            return default
        return value

    @property
    def active_environment(self) -> str:
        """Return the selected environment, falling back to sandbox."""
        value = text_value(self.get("active_environment", "sandbox"), "sandbox").lower()
        return value if value in ENVIRONMENTS else "sandbox"

    def credentials(self, environment: str | None = None) -> Credentials:
        """Return the credentials and fixed URL for an environment."""
        selected = environment or self.active_environment
        if selected not in ENVIRONMENTS:
            selected = "sandbox"
        return Credentials(
            environment=selected,
            base_url=DRI_BASE_URLS[selected],
            key_id=text_value(self.get(f"{selected}_key_id")),
            secret=text_value(self.get(f"{selected}_secret")),
            org_id=text_value(self.get(f"{selected}_org_id")),
        )

    def secret(self, environment: str) -> str:
        """Return the secret configured for an environment."""
        return text_value(self.get(f"{environment}_secret"))

    def set_secret(self, environment: str, value: str) -> None:
        """Store the secret for an environment."""
        self._rhapi.config.set(SECTION, f"{environment}_secret", value.strip())

    def set_value(self, name: str, value: Any) -> None:
        """Store a value in the plugin's persistent section."""
        self._rhapi.config.set(SECTION, name, value)

    @property
    def sport(self) -> str:
        """Return the fixed DRI sport code."""
        return SPORT_DEFAULT

    @property
    def drone_type(self) -> str:
        """Return the selected DRI drone type (class)."""
        value = text_value(self.get("drone_type", DEFAULT_DRONE_TYPE), DEFAULT_DRONE_TYPE)
        value = value.casefold()
        return value if value in DRONE_TYPE_CODES else DEFAULT_DRONE_TYPE

    @property
    def country(self) -> str:
        """Return the ISO country code used for new DRI pilots."""
        return text_value(self.get("country")).upper()

    @property
    def auto_sync(self) -> bool:
        """Whether each saved heat is sent to DRI automatically."""
        return bool_value(self.get("auto_sync", True))

    @property
    def auto_create_pilots(self) -> bool:
        """Whether missing DRI pilots may be created automatically."""
        return bool_value(self.get("auto_create_pilots", True))

    @property
    def timeout(self) -> float:
        """Return the HTTP request timeout in seconds, clamped to a safe range."""
        raw = text_value(self.get("request_timeout", "10"), "10")
        try:
            value = float(raw)
        except ValueError:
            value = 10.0
        return min(max(value, 3.0), 60.0)
