"""Tests for the plugin settings and fixed DRI connection data."""

from __future__ import annotations

from custom_plugins.dri.settings import Settings, bool_value, text_value


class FakeConfig:
    """Small stand-in for RHAPI config."""

    def __init__(self, values: dict | None = None) -> None:
        self.values = values or {}

    def get(self, section: str, name: str, as_int: bool = False) -> object:
        del as_int
        return self.values.get(section, {}).get(name, False)

    def set(self, section: str, name: str, value: object) -> None:
        self.values.setdefault(section, {})[name] = value

    @property
    def get_all(self) -> dict:
        return self.values


class FakeRhapi:
    """Small stand-in for RHAPI."""

    def __init__(self, config: FakeConfig) -> None:
        self.config = config


def _settings(values: dict | None = None) -> Settings:
    return Settings(FakeRhapi(FakeConfig(values)))


def test_text_and_bool_values() -> None:
    assert text_value(None, "fallback") == "fallback"
    assert text_value("  hello  ") == "hello"
    assert text_value(False, "fallback") == "fallback"
    assert bool_value(True) is True
    assert bool_value("false") is False
    assert bool_value("1") is True
    assert bool_value(None, True) is True


def test_environment_credentials_use_fixed_urls_and_are_isolated() -> None:
    settings = _settings(
        {
            "DRI": {
                "active_environment": "production",
                "sandbox_key_id": "sbx-key",
                "sandbox_secret": "sbx-secret",
                "sandbox_org_id": "sbx-org",
                "production_key_id": "prod-key",
                "production_secret": "prod-secret",
                "production_org_id": "prod-org",
            }
        }
    )
    assert settings.active_environment == "production"
    credentials = settings.credentials()
    assert credentials.base_url == "https://api.go-dri.com/v1"
    assert credentials.key_id == "prod-key"
    assert credentials.secret == "prod-secret"
    assert credentials.org_id == "prod-org"
    assert credentials.configured is True
    sandbox = settings.credentials("sandbox")
    assert sandbox.base_url == "https://api.sandbox.go-dri.com/v1"
    assert sandbox.key_id == "sbx-key"
    assert sandbox.secret == "sbx-secret"


def test_invalid_environment_falls_back_to_sandbox() -> None:
    settings = _settings({"DRI": {"active_environment": "staging"}})
    assert settings.active_environment == "sandbox"


def test_secret_setter_writes_only_the_requested_environment() -> None:
    settings = _settings()
    settings.set_secret("sandbox", "new-secret")
    assert settings.secret("sandbox") == "new-secret"
    assert settings.secret("production") == ""


def test_missing_credentials_are_reported_without_url() -> None:
    credentials = _settings().credentials("sandbox")
    assert credentials.configured is False
    assert credentials.missing_fields() == ["key ID", "secret"]


def test_sport_is_fixed() -> None:
    settings = _settings({"DRI": {"sport": "something-else"}})
    assert settings.sport == "drone-racing-fpv"


def test_drone_type_defaults_and_validates() -> None:
    assert _settings().drone_type == "5inch"
    assert _settings({"DRI": {"drone_type": "StreetLeague"}}).drone_type == "streetleague"
    assert _settings({"DRI": {"drone_type": "tinywhoop"}}).drone_type == "tinywhoop"
    assert _settings({"DRI": {"drone_type": "invalid"}}).drone_type == "5inch"


def test_country_is_upper_case_and_timeout_is_clamped() -> None:
    settings = _settings(
        {
            "DRI": {
                "country": " de ",
                "request_timeout": "1",
            }
        }
    )
    assert settings.country == "DE"
    assert settings.timeout == 3.0
    assert settings.auto_sync is True
    assert settings.auto_create_pilots is True


def test_checkboxes_can_be_disabled() -> None:
    settings = _settings({"DRI": {"auto_sync": False, "auto_create_pilots": False}})
    assert settings.auto_sync is False
    assert settings.auto_create_pilots is False
