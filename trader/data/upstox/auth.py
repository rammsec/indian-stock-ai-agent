"""Upstox OAuth2 Read-Only Authentication & WebSocket V3 Authorization.

Reads credentials strictly from environment variables:
- UPSTOX_API_KEY
- UPSTOX_API_SECRET
- UPSTOX_ACCESS_TOKEN

IMPORTANT:
- Never hardcodes, prints, logs, or exposes credentials or access tokens.
- Access tokens expire daily and are rotated manually via GitHub repository secrets
  or local encrypted storage; this module never assumes automatic token refresh
  without a valid interactive OAuth authorization flow.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Final

import httpx

from trader.config import IST_TZ
from .safety import (
    assert_read_only_upstox_url,
    assert_upstox_paper_only,
    get_structured_logger,
    log_structured_event,
    redact_sensitive_text,
)

UPSTOX_PROFILE_URL: Final[str] = "https://api.upstox.com/v2/user/profile"
UPSTOX_WS_AUTHORIZE_V3_URL: Final[str] = "https://api.upstox.com/v3/feed/market-data-feed/authorize"

UPSTOX_ENV_KEYS: Final[tuple[str, ...]] = (
    "UPSTOX_API_KEY",
    "UPSTOX_API_SECRET",
    "UPSTOX_ACCESS_TOKEN",
)


class UpstoxAuthError(RuntimeError):
    """Base error for Upstox authentication or authorization failures."""


class UpstoxCredentialsMissingError(UpstoxAuthError):
    """Raised when required Upstox environment variables are missing or empty."""


class UpstoxTokenExpiredError(UpstoxAuthError):
    """Raised when the Upstox access token is invalid, revoked, or expired (HTTP 401/403)."""


@dataclass(frozen=True)
class UpstoxCredentials:
    """In-memory Upstox credentials container with redacted repr/str."""

    api_key: str = field(repr=False)
    api_secret: str = field(repr=False)
    access_token: str = field(repr=False)

    def __repr__(self) -> str:
        return (
            "UpstoxCredentials("
            f"api_key_set={bool(self.api_key)}, "
            f"api_secret_set={bool(self.api_secret)}, "
            f"access_token_set={bool(self.access_token)})"
        )

    def __str__(self) -> str:
        return self.__repr__()

    @property
    def secret_values(self) -> tuple[str, ...]:
        """Return non-empty secret strings for redaction filters (never log directly)."""
        return tuple(v for v in (self.api_key, self.api_secret, self.access_token) if v)

    @classmethod
    def from_env(cls, *, require_api_key_secret: bool = True) -> "UpstoxCredentials":
        """Load Upstox credentials strictly from environment variables.

        Prefers long-lived read-only ``UPSTOX_ANALYTICS_ACCESS_TOKEN`` when set,
        falling back to daily ``UPSTOX_ACCESS_TOKEN``.
        """
        api_key = os.environ.get("UPSTOX_API_KEY", "").strip()
        api_secret = os.environ.get("UPSTOX_API_SECRET", "").strip()
        access_token = (
            os.environ.get("UPSTOX_ANALYTICS_ACCESS_TOKEN", "").strip()
            or os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
        )

        missing: list[str] = []
        if require_api_key_secret:
            if not api_key:
                missing.append("UPSTOX_API_KEY")
            if not api_secret:
                missing.append("UPSTOX_API_SECRET")
        if not access_token:
            missing.append("UPSTOX_ANALYTICS_ACCESS_TOKEN or UPSTOX_ACCESS_TOKEN")

        if missing:
            raise UpstoxCredentialsMissingError(
                f"Missing required Upstox environment variable(s): {', '.join(missing)}. "
                "Provide them via GitHub Actions secrets or local environment variables."
            )

        return cls(
            api_key=api_key,
            api_secret=api_secret,
            access_token=access_token,
        )

    def bearer_headers(self) -> dict[str, str]:
        """Return standard Upstox API v2/v3 read-only JSON request headers."""
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }


@dataclass(frozen=True)
class UpstoxAuthStatus:
    """Non-sensitive validation result from Upstox GET /v2/user/profile."""

    authenticated: bool
    checked_at_ist: datetime
    user_id_masked: str | None = None
    exchanges: tuple[str, ...] = ()
    is_active: bool | None = None
    error_code: str | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "authenticated": self.authenticated,
            "checked_at_ist": self.checked_at_ist.isoformat(),
            "user_id_masked": self.user_id_masked,
            "exchanges": list(self.exchanges),
            "is_active": self.is_active,
            "error_code": self.error_code,
            "message": self.message,
        }


HttpGetFn = Callable[[str, dict[str, str], float], tuple[int, dict[str, Any]]]


def _default_http_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
    from .safety import validated_upstox_http_get

    resp = validated_upstox_http_get(url, headers=headers, timeout=timeout)
    try:
        body = resp.json()
    except Exception:
        body = {"raw_status": resp.status_code}
    return resp.status_code, body


def _mask_user_id(raw_id: Any) -> str | None:
    if not raw_id:
        return None
    s = str(raw_id).strip()
    if len(s) <= 2:
        return "**"
    return f"{s[:2]}***{s[-1:]}"


def _extract_upstox_error_code(payload: dict[str, Any]) -> str | None:
    errors = payload.get("errors")
    if isinstance(errors, list) and errors:
        first = errors[0]
        if isinstance(first, dict):
            code = first.get("errorCode") or first.get("error_code") or first.get("code")
            if code:
                return str(code)
    return None


class UpstoxAuthClient:
    """Read-only Upstox authentication validator and WebSocket V3 authorizer."""

    def __init__(
        self,
        credentials: UpstoxCredentials | None = None,
        *,
        http_get_fn: HttpGetFn | None = None,
        timeout_seconds: float = 10.0,
        logger: logging.Logger | None = None,
    ) -> None:
        assert_upstox_paper_only()
        self._credentials = credentials
        self._http_get_fn = http_get_fn or _default_http_get
        self.timeout_seconds = timeout_seconds
        self.logger = logger or get_structured_logger("bharatalpha.upstox.auth")

    def _get_credentials(self) -> UpstoxCredentials:
        if self._credentials is None:
            self._credentials = UpstoxCredentials.from_env()
        return self._credentials

    def validate_token(self, *, raise_on_failure: bool = True) -> UpstoxAuthStatus:
        """Validate UPSTOX_ACCESS_TOKEN via GET /v2/user/profile without exposing secrets."""
        assert_upstox_paper_only()
        creds = self._get_credentials()
        now_ist = datetime.now(IST_TZ)

        try:
            assert_read_only_upstox_url(UPSTOX_PROFILE_URL)
            status_code, payload = self._http_get_fn(
                UPSTOX_PROFILE_URL,
                creds.bearer_headers(),
                self.timeout_seconds,
            )
        except UpstoxAuthError:
            raise
        except Exception as exc:
            safe_err = redact_sensitive_text(f"{type(exc).__name__}: {exc}", secrets=creds.secret_values)
            log_structured_event(
                self.logger,
                logging.ERROR,
                "upstox_auth_network_error",
                secrets=creds.secret_values,
                error=safe_err,
            )
            status = UpstoxAuthStatus(
                authenticated=False,
                checked_at_ist=now_ist,
                error_code="NETWORK_ERROR",
                message=f"Unable to reach Upstox profile API ({type(exc).__name__}).",
            )
            if raise_on_failure:
                raise UpstoxAuthError(status.message) from exc
            return status

        if status_code in (401, 403):
            err_code = _extract_upstox_error_code(payload) or f"HTTP_{status_code}"
            if err_code == "UDAPI1221":
                # Upstox read-only Analytics Tokens are scoped to market-data endpoints and
                # return UDAPI1221 on /v2/user/profile. Validate via V3 WS authorize instead.
                try:
                    self.authorize_market_data_feed_v3()
                except UpstoxTokenExpiredError as exc:
                    status = UpstoxAuthStatus(
                        authenticated=False,
                        checked_at_ist=now_ist,
                        error_code=err_code,
                        message=str(exc),
                    )
                    if raise_on_failure:
                        raise
                    return status
                except UpstoxAuthError as exc:
                    status = UpstoxAuthStatus(
                        authenticated=False,
                        checked_at_ist=now_ist,
                        error_code=err_code,
                        message=str(exc),
                    )
                    if raise_on_failure:
                        raise
                    return status

                status = UpstoxAuthStatus(
                    authenticated=True,
                    checked_at_ist=now_ist,
                    user_id_masked="ANALYTICS_TOKEN",
                    exchanges=("NSE",),
                    is_active=True,
                    message="Upstox analytics token validated via /v3/feed/market-data-feed/authorize.",
                )
                log_structured_event(
                    self.logger,
                    logging.INFO,
                    "upstox_auth_validated",
                    secrets=creds.secret_values,
                    user_id_masked=status.user_id_masked,
                    exchanges=list(status.exchanges),
                    is_active=status.is_active,
                    auth_mode="analytics_ws_authorize_fallback",
                )
                return status

            msg = (
                "Upstox access token is invalid or expired. Upstox access tokens expire daily "
                "and must be rotated manually via GitHub repository secrets (UPSTOX_ACCESS_TOKEN) "
                "or your local encrypted secret store."
            )
            log_structured_event(
                self.logger,
                logging.WARNING,
                "upstox_auth_token_expired",
                secrets=creds.secret_values,
                status_code=status_code,
                error_code=err_code,
            )
            status = UpstoxAuthStatus(
                authenticated=False,
                checked_at_ist=now_ist,
                error_code=err_code,
                message=msg,
            )
            if raise_on_failure:
                raise UpstoxTokenExpiredError(msg)
            return status

        if status_code != 200 or payload.get("status") != "success":
            err_code = _extract_upstox_error_code(payload) or f"HTTP_{status_code}"
            msg = f"Upstox profile validation failed (status={status_code}, error_code={err_code})."
            log_structured_event(
                self.logger,
                logging.ERROR,
                "upstox_auth_failed",
                secrets=creds.secret_values,
                status_code=status_code,
                error_code=err_code,
            )
            status = UpstoxAuthStatus(
                authenticated=False,
                checked_at_ist=now_ist,
                error_code=err_code,
                message=msg,
            )
            if raise_on_failure:
                raise UpstoxAuthError(msg)
            return status

        data = payload.get("data") or {}
        raw_exchanges = data.get("exchanges") or []
        exchanges = tuple(str(x).upper() for x in raw_exchanges if x)
        status = UpstoxAuthStatus(
            authenticated=True,
            checked_at_ist=now_ist,
            user_id_masked=_mask_user_id(data.get("user_id")),
            exchanges=exchanges,
            is_active=bool(data.get("is_active")) if "is_active" in data else None,
            message="Upstox access token validated via /v2/user/profile.",
        )
        log_structured_event(
            self.logger,
            logging.INFO,
            "upstox_auth_validated",
            secrets=creds.secret_values,
            user_id_masked=status.user_id_masked,
            exchanges=list(status.exchanges),
            is_active=status.is_active,
        )
        return status

    def authorize_market_data_feed_v3(self) -> str:
        """Obtain a single-use authorized WSS URI from Upstox Market Data Feed V3 Authorize API."""
        assert_upstox_paper_only()
        creds = self._get_credentials()
        assert_read_only_upstox_url(UPSTOX_WS_AUTHORIZE_V3_URL)

        try:
            status_code, payload = self._http_get_fn(
                UPSTOX_WS_AUTHORIZE_V3_URL,
                creds.bearer_headers(),
                self.timeout_seconds,
            )
        except Exception as exc:
            safe_err = redact_sensitive_text(f"{type(exc).__name__}: {exc}", secrets=creds.secret_values)
            log_structured_event(
                self.logger,
                logging.ERROR,
                "upstox_ws_authorize_network_error",
                secrets=creds.secret_values,
                error=safe_err,
            )
            raise UpstoxAuthError(
                f"Failed to call Upstox V3 WebSocket authorize endpoint ({type(exc).__name__})."
            ) from exc

        if status_code in (401, 403):
            err_code = _extract_upstox_error_code(payload) or f"HTTP_{status_code}"
            log_structured_event(
                self.logger,
                logging.WARNING,
                "upstox_ws_authorize_token_expired",
                secrets=creds.secret_values,
                status_code=status_code,
                error_code=err_code,
            )
            raise UpstoxTokenExpiredError(
                "Upstox V3 WebSocket authorization rejected (401/403): access token is invalid or expired. "
                "Rotate UPSTOX_ACCESS_TOKEN manually."
            )

        if status_code != 200 or payload.get("status") != "success":
            err_code = _extract_upstox_error_code(payload) or f"HTTP_{status_code}"
            raise UpstoxAuthError(
                f"Upstox V3 WebSocket authorization failed (status={status_code}, error_code={err_code})."
            )

        data = payload.get("data") or {}
        ws_uri = str(data.get("authorized_redirect_uri") or data.get("authorizedRedirectUri") or "").strip()
        if not ws_uri:
            raise UpstoxAuthError("Upstox V3 WebSocket authorize response missing authorized_redirect_uri.")

        assert_read_only_upstox_url(ws_uri)
        log_structured_event(
            self.logger,
            logging.INFO,
            "upstox_ws_authorized",
            secrets=creds.secret_values,
            ws_uri_redacted=redact_sensitive_text(ws_uri, secrets=creds.secret_values),
        )
        return ws_uri
