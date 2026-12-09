"""Tests for the DRI HTTP client without network access."""

from __future__ import annotations

import json

import pytest

from custom_plugins.dri.client import DriApiError, DriClient, idempotency_key
from custom_plugins.dri.settings import Settings


class FakeConfig:
    def __init__(self, values: dict | None = None) -> None:
        self.values = values or {}
        self.sets: list[tuple[str, str, object]] = []

    def get(self, section: str, name: str, as_int: bool = False) -> object:
        del as_int
        return self.values.get(section, {}).get(name, False)

    def set(self, section: str, name: str, value: object) -> None:
        self.values.setdefault(section, {})[name] = value
        self.sets.append((section, name, value))


class FakeRhapi:
    def __init__(self, config: FakeConfig) -> None:
        self.config = config


class FakeResponse:
    def __init__(self, status_code: int, data: object, headers: dict | None = None) -> None:
        self.status_code = status_code
        self._data = data
        self.headers = headers or {}
        self.content = b"" if data is None else json.dumps(data).encode()

    def json(self) -> object:
        return self._data


class FakeSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append((method, url, kwargs))
        if not self.responses:
            raise AssertionError("unexpected request")
        return self.responses.pop(0)


def make_settings(values: dict, **overrides: object) -> Settings:
    base = {
        "DRI": {
            "active_environment": "sandbox",
            "sandbox_key_id": "key",
            "sandbox_secret": "secret",
            "sandbox_org_id": "org",
        }
    }
    for section, items in values.items():
        base.setdefault(section, {}).update(items)
    for key, value in overrides.items():
        base["DRI"][key] = value
    return Settings(FakeRhapi(FakeConfig(base)))


def test_base_url_appends_v1_once() -> None:
    client = DriClient(make_settings({}))
    credentials = client._credentials()
    assert client._base_url(credentials) == "https://api.sandbox.go-dri.com/v1"

    credentials = credentials.__class__(
        environment="sandbox",
        base_url="https://sandbox.test/v1",
        key_id="key",
        secret="secret",
        org_id="org",
    )
    assert client._base_url(credentials) == "https://sandbox.test/v1"


def test_exchange_credentials_checks_environment() -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                {
                    "access_token": "token",
                    "environment": "sandbox",
                    "expires_in": 900,
                    "org_id": "org",
                },
            )
        ]
    )
    client = DriClient(make_settings({}), session=session)
    response = client.exchange_credentials(force=True)
    assert response["access_token"] == "token"
    method, url, kwargs = session.calls[0]
    assert method == "POST"
    assert url.endswith("/v1/auth/token")
    assert kwargs["json"]["key_id"] == "key"
    assert kwargs["json"]["org_id"] == "org"


def test_sandbox_accepts_local_development_environment() -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                {
                    "access_token": "token",
                    "environment": "development",
                    "expires_in": 900,
                    "org_id": "org",
                },
            )
        ]
    )
    client = DriClient(make_settings({}), session=session)
    assert client.exchange_credentials(force=True)["environment"] == "development"


def test_exchange_credentials_rejects_environment_mismatch() -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                {
                    "access_token": "token",
                    "environment": "production",
                    "expires_in": 900,
                    "org_id": "org",
                },
            )
        ]
    )
    client = DriClient(make_settings({}), session=session)
    with pytest.raises(DriApiError) as error:
        client.exchange_credentials(force=True)
    assert error.value.code == "ENVIRONMENT_MISMATCH"


def test_catalogs_can_use_an_account_token_without_org() -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                {
                    "access_token": "token",
                    "environment": "sandbox",
                    "expires_in": 900,
                    "org_id": None,
                },
            ),
            FakeResponse(200, {"classes": [], "pilot_sources": []}),
        ]
    )
    settings = make_settings({}, sandbox_org_id="")
    client = DriClient(settings, session=session)
    assert client.catalogs() == {"classes": [], "pilot_sources": []}
    assert session.calls[1][0] == "GET"
    assert session.calls[1][1].endswith("/v1/catalogs")


def test_http_error_envelope_is_mapped() -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                {
                    "access_token": "token",
                    "environment": "sandbox",
                    "expires_in": 900,
                    "org_id": "org",
                },
            ),
            FakeResponse(
                422,
                {
                    "error": {
                        "code": "INVALID_HEAT",
                        "message": "Heat inválido.",
                        "details": [{"path": "heats[0]"}],
                        "request_id": "req-1",
                    }
                },
            ),
        ]
    )
    client = DriClient(make_settings({}), session=session)
    with pytest.raises(DriApiError) as error:
        client.add_heats("event", [], idempotency="k")
    assert error.value.status == 422
    assert error.value.code == "INVALID_HEAT"
    assert error.value.details == [{"path": "heats[0]"}]
    assert error.value.request_id == "req-1"


def test_source_system_lookup_requires_rotorhazard() -> None:
    session = FakeSession(
        [
            FakeResponse(
                200,
                {
                    "access_token": "token",
                    "environment": "sandbox",
                    "expires_in": 900,
                    "org_id": "org",
                },
            ),
            FakeResponse(
                200,
                {
                    "pilot_sources": [
                        {"id": 2, "code": "rotorhazard", "sport_code": "drone-racing-fpv"}
                    ]
                },
            ),
        ]
    )
    client = DriClient(make_settings({}), session=session)
    assert client.source_system_id("drone-racing-fpv") == 2


def test_idempotency_key_is_stable_and_short() -> None:
    first = idempotency_key("heats", "event", '{"a":1}')
    second = idempotency_key("heats", "event", '{"a":1}')
    third = idempotency_key("heats", "event", '{"a":2}')
    assert first == second
    assert first != third
    assert first.startswith("rh-heats-")
    assert len(first) < 64
