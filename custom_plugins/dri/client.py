"""Minimal client for the DRI public HTTP API v1."""

from __future__ import annotations

import hashlib
import time
from typing import Any
from urllib.parse import quote

import requests

from .constants import MAX_MATCHMAKING_PILOTS, ROTORHAZARD_SOURCE_CODE
from .settings import Credentials, Settings


class DriApiError(RuntimeError):
    """An error returned by the DRI API or by the connection layer."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str = "DRI_ERROR",
        details: Any = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details
        self.request_id = request_id

    def __str__(self) -> str:
        if self.status is None:
            return f"{self.code}: {self.args[0]}"
        return f"{self.code} (HTTP {self.status}): {self.args[0]}"


def idempotency_key(prefix: str, *parts: Any) -> str:
    """Build a deterministic idempotency key from request content."""
    digest = hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()
    return f"rh-{prefix}-{digest[:32]}"


class DriClient:
    """Call the DRI API while isolating tokens and caches per environment."""

    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self._settings = settings
        self._session = session or requests.Session()
        self._token_cache: dict[tuple[str, str, str, str], tuple[str, float, dict[str, Any]]] = {}
        self._catalogs_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._pilot_cache: dict[tuple[str, str, str], str] = {}

    def invalidate(self) -> None:
        """Drop cached tokens, catalogs and pilot resolutions."""
        self._token_cache.clear()
        self._catalogs_cache.clear()
        self._pilot_cache.clear()

    def remembered_pilot_id(self, external_pilot_id: str) -> str | None:
        """Return a cached DRI pilot ID for an external identifier."""
        environment, base_url, _ = self._identity()
        return self._pilot_cache.get((environment, base_url, external_pilot_id))

    def remember_pilot_id(self, external_pilot_id: str, pilot_id: str) -> None:
        """Cache the DRI pilot ID resolved for an external identifier."""
        environment, base_url, _ = self._identity()
        self._pilot_cache[(environment, base_url, external_pilot_id)] = pilot_id

    def _identity(self) -> tuple[str, str, str]:
        credentials = self._credentials(require_org=False)
        return (
            credentials.environment,
            credentials.base_url.rstrip("/"),
            credentials.key_id,
        )

    def _credentials(self, *, require_org: bool = True) -> Credentials:
        credentials = self._settings.credentials()
        missing = credentials.missing_fields()
        if missing:
            joined = ", ".join(missing)
            raise DriApiError(
                f"Missing DRI connection settings for environment "
                f"'{credentials.environment}': {joined}.",
                code="DRI_CONFIGURATION",
            )
        if require_org and not credentials.org_id:
            raise DriApiError(
                "The active environment is missing its DRI organization (ORG) ID. "
                "Add it in the plugin settings.",
                code="ORGANIZATION_REQUIRED",
            )
        if not credentials.base_url.casefold().startswith(("http://", "https://")):
            raise DriApiError(
                "The DRI base URL must start with http:// or https://.",
                code="INVALID_BASE_URL",
            )
        return credentials

    @staticmethod
    def _base_url(credentials: Credentials) -> str:
        base = credentials.base_url.rstrip("/")
        if not base.casefold().endswith("/v1"):
            base = f"{base}/v1"
        return base

    def _token_key(self, credentials: Credentials) -> tuple[str, str, str, str]:
        return (
            credentials.environment,
            credentials.base_url.rstrip("/"),
            credentials.key_id,
            credentials.org_id,
        )

    def _exchange(
        self,
        *,
        credentials: Credentials,
        force: bool = False,
        require_org: bool = True,
    ) -> dict[str, Any]:
        token_key = self._token_key(credentials)
        cached = self._token_cache.get(token_key)
        if cached and not force and cached[1] > time.monotonic() + 30:
            return cached[2]

        payload: dict[str, Any] = {
            "key_id": credentials.key_id,
            "secret": credentials.secret,
        }
        if credentials.org_id:
            payload["org_id"] = credentials.org_id

        _, data, _ = self._raw_request(
            "POST",
            "/auth/token",
            credentials=credentials,
            json_payload=payload,
            authenticated=False,
        )
        if not isinstance(data, dict) or not data.get("access_token"):
            raise DriApiError(
                "The DRI authentication response did not include a token.",
                code="INVALID_AUTH_RESPONSE",
            )
        reported_environment = str(data.get("environment") or "")
        accepted_environments = {credentials.environment}
        if credentials.environment == "sandbox":
            accepted_environments.add("development")
        if reported_environment and reported_environment not in accepted_environments:
            raise DriApiError(
                f"DRI reported environment '{reported_environment}' but the plugin is "
                f"configured for '{credentials.environment}'. Check the active "
                "environment credentials.",
                code="ENVIRONMENT_MISMATCH",
            )
        if require_org and not data.get("org_id"):
            raise DriApiError(
                "The DRI token has no active organization (ORG). "
                "Configure the active environment ORG ID.",
                code="ORGANIZATION_REQUIRED",
            )
        expires_in = data.get("expires_in")
        try:
            lifetime = float(expires_in) if expires_in is not None else 900.0
        except (TypeError, ValueError):
            lifetime = 900.0
        self._token_cache[token_key] = (
            str(data["access_token"]),
            time.monotonic() + max(lifetime, 30.0),
            data,
        )
        return data

    def exchange_credentials(self, *, force: bool = False) -> dict[str, Any]:
        """Exchange the active environment credentials for a JWT."""
        credentials = self._credentials(require_org=False)
        return self._exchange(credentials=credentials, force=force, require_org=False)

    def _token(
        self,
        credentials: Credentials,
        *,
        force: bool = False,
        require_org: bool = True,
    ) -> str:
        data = self._exchange(
            credentials=credentials,
            force=force,
            require_org=require_org,
        )
        return str(data["access_token"])

    def _request(
        self,
        method: str,
        path: str,
        *,
        credentials: Credentials | None = None,
        json_payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        require_org: bool = True,
        idempotency: str | None = None,
    ) -> tuple[int, Any, Any]:
        credentials = credentials or self._credentials(require_org=require_org)
        for attempt in range(2):
            token = self._token(
                credentials,
                force=attempt > 0,
                require_org=require_org,
            )
            try:
                return self._raw_request(
                    method,
                    path,
                    credentials=credentials,
                    json_payload=json_payload,
                    params=params,
                    authenticated=True,
                    token=token,
                    idempotency=idempotency,
                )
            except DriApiError as error:
                if error.status == 401 and attempt == 0:
                    self._token_cache.pop(self._token_key(credentials), None)
                    continue
                raise
        raise DriApiError("Could not authenticate with DRI.", code="INVALID_TOKEN")

    def _raw_request(
        self,
        method: str,
        path: str,
        *,
        credentials: Credentials,
        json_payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        authenticated: bool = True,
        token: str | None = None,
        idempotency: str | None = None,
    ) -> tuple[int, Any, Any]:
        headers = {"Accept": "application/json"}
        if authenticated:
            if token is None:
                raise DriApiError("Token required.", code="INVALID_TOKEN")
            headers["Authorization"] = f"Bearer {token}"
        if json_payload is not None:
            headers["Content-Type"] = "application/json"
        if idempotency is not None:
            headers["Idempotency-Key"] = idempotency

        url = f"{self._base_url(credentials)}{path}"
        try:
            response = self._session.request(
                method,
                url,
                json=json_payload,
                params=params,
                headers=headers,
                timeout=self._settings.timeout,
            )
        except requests.RequestException as error:
            raise DriApiError(
                f"Could not connect to DRI ({type(error).__name__}).",
                code="NETWORK_ERROR",
            ) from error

        data: Any = None
        if response.content:
            try:
                data = response.json()
            except ValueError:
                data = response.text

        if response.status_code >= 400:
            raise self._error_from_response(response.status_code, data)
        return response.status_code, data, response.headers

    @staticmethod
    def _error_from_response(status: int, data: Any) -> DriApiError:
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            return DriApiError(
                str(error.get("message") or "DRI error."),
                status=status,
                code=str(error.get("code") or "DRI_ERROR"),
                details=error.get("details"),
                request_id=error.get("request_id"),
            )
        message = data[:200] if isinstance(data, str) and data.strip() else f"HTTP {status}"
        return DriApiError(message, status=status, code="HTTP_ERROR")

    def catalogs(self) -> dict[str, Any]:
        """Return the DRI catalogs, cached per environment."""
        self._credentials(require_org=False)
        cache_key = self._identity()
        cached = self._catalogs_cache.get(cache_key)
        if cached is not None:
            return cached
        _, data, _ = self._request("GET", "/catalogs", require_org=False)
        if not isinstance(data, dict):
            raise DriApiError("Invalid DRI catalogs.", code="INVALID_CATALOGS")
        self._catalogs_cache[cache_key] = data
        return data

    def source_system_id(self, sport: str) -> int:
        """Return the DRI pilot source ID for RotorHazard."""
        for source in self.catalogs().get("pilot_sources", []):
            if not isinstance(source, dict):
                continue
            if source.get("code") == ROTORHAZARD_SOURCE_CODE and source.get("sport_code") in (
                None,
                "",
                sport,
            ):
                return int(source["id"])
        raise DriApiError(
            f"The DRI catalog does not include the 'rotorhazard' pilot source for sport '{sport}'.",
            code="SOURCE_SYSTEM_NOT_AVAILABLE",
        )

    def sport_codes(self) -> set[str]:
        """Return the active DRI sport codes."""
        return {
            str(item.get("code"))
            for item in self.catalogs().get("sports", [])
            if isinstance(item, dict) and item.get("code")
        }

    def class_codes(self, sport: str) -> dict[str, dict[str, Any]]:
        """Return the active DRI classes of a sport, keyed by code."""
        result: dict[str, dict[str, Any]] = {}
        for item in self.catalogs().get("classes", []):
            if not isinstance(item, dict):
                continue
            if item.get("sport_code") == sport and item.get("code"):
                result[str(item["code"])] = item
        return result

    def country_codes(self) -> set[str]:
        """Return the active DRI country codes."""
        return {
            str(item.get("code"))
            for item in self.catalogs().get("countries", [])
            if isinstance(item, dict) and item.get("code")
        }

    def matchmaking(
        self,
        external_pilot_ids: list[str],
        sport: str,
        classes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Resolve external pilot identifiers and return their DRI ratings."""
        result: dict[str, Any] = {"items": []}
        for start in range(0, len(external_pilot_ids), MAX_MATCHMAKING_PILOTS):
            chunk = external_pilot_ids[start : start + MAX_MATCHMAKING_PILOTS]
            if not chunk:
                continue
            payload: dict[str, Any] = {
                "external_pilot_ids": chunk,
                "sport": sport,
            }
            if classes:
                payload["classes"] = classes
            _, data, _ = self._request("POST", "/pilots/matchmaking", json_payload=payload)
            if not isinstance(data, dict):
                raise DriApiError("Invalid matchmaking response.", code="INVALID_RESPONSE")
            result["items"].extend(data.get("items") or [])
        return result

    def find_pilot_by_callsign(self, sport: str, callsign: str) -> list[dict[str, Any]]:
        """Find DRI pilots by callsign."""
        _, data, _ = self._request(
            "GET",
            "/pilots",
            params={"sport": sport, "callsign": callsign, "limit": 10},
        )
        if not isinstance(data, dict):
            return []
        items = data.get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def pilot_ratings(self, pilot_id: str) -> list[dict[str, Any]]:
        """Return the ratings of a DRI pilot across classes."""
        _, data, _ = self._request("GET", f"/pilots/{quote(pilot_id, safe='')}/ratings")
        if not isinstance(data, dict):
            return []
        classes = data.get("classes")
        if not isinstance(classes, list):
            return []
        return [item for item in classes if isinstance(item, dict)]

    def create_pilot(self, payload: dict[str, Any], *, idempotency: str) -> dict[str, Any]:
        """Create or resolve a DRI pilot."""
        _, data, _ = self._request("POST", "/pilots", json_payload=payload, idempotency=idempotency)
        if not isinstance(data, dict) or not data.get("pilot_id"):
            raise DriApiError("Invalid pilot creation response.", code="INVALID_RESPONSE")
        return data

    def find_events_by_external_id(self, external_event_id: str) -> list[dict[str, Any]]:
        """Find DRI events by their external identifier."""
        _, data, _ = self._request(
            "GET",
            "/events",
            params={"external_event_id": external_event_id},
        )
        if not isinstance(data, dict):
            return []
        items = data.get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def create_event(self, payload: dict[str, Any], *, idempotency: str) -> dict[str, Any]:
        """Create a DRI event."""
        _, data, _ = self._request("POST", "/events", json_payload=payload, idempotency=idempotency)
        if not isinstance(data, dict) or not data.get("id"):
            raise DriApiError("Invalid event creation response.", code="INVALID_RESPONSE")
        return data

    def add_heats(
        self,
        event_id: str,
        heats: list[dict[str, Any]],
        *,
        idempotency: str,
    ) -> dict[str, Any]:
        """Add a batch of heats to a DRI event draft."""
        _, data, _ = self._request(
            "POST",
            f"/events/{quote(event_id, safe='')}/heats",
            json_payload={"heats": heats},
            idempotency=idempotency,
        )
        if not isinstance(data, dict):
            raise DriApiError("Invalid heat submission response.", code="INVALID_RESPONSE")
        return data

    def submit_event(self, event_id: str, *, idempotency: str) -> dict[str, Any]:
        """Submit a DRI event for validation and calculation."""
        _, data, _ = self._request(
            "POST",
            f"/events/{quote(event_id, safe='')}/submit",
            json_payload={},
            idempotency=idempotency,
        )
        if not isinstance(data, dict):
            raise DriApiError("Invalid event submission response.", code="INVALID_RESPONSE")
        return data

    def get_event(self, event_id: str) -> dict[str, Any]:
        """Return a DRI event with its revisions and heats."""
        _, data, _ = self._request("GET", f"/events/{quote(event_id, safe='')}")
        if not isinstance(data, dict):
            raise DriApiError("Invalid event response.", code="INVALID_RESPONSE")
        return data


__all__ = [
    "DriApiError",
    "DriClient",
    "idempotency_key",
]
