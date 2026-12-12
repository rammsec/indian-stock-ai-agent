"""Hard Paper-Only Safety Guards & Secret-Redacting Structured Logging for Upstox.

HARD SAFETY INVARIANTS:
- TRADING_MODE = "PAPER"
- LIVE_ORDERS_ENABLED = False
- LIVE_TRADING_ENABLED = False
- READ_ONLY_MODE = True
- Strict positive allowlist for Upstox hosts and read-only endpoints only.
- Rejects userinfo, non-443 ports, encoded path traversal, redirects, and any order/HFT path.
- Secrets (API key, API secret, access token, bearer headers, JWTs, query auth codes)
  are NEVER logged or exposed.
"""

from __future__ import annotations

import json
import logging
import os
import posixpath
import re
from datetime import datetime
from typing import Any, Final
from urllib.parse import unquote, urlparse

from trader.config import IST_TZ

TRADING_MODE: Final[str] = "PAPER"
LIVE_ORDERS_ENABLED: Final[bool] = False
LIVE_TRADING_ENABLED: Final[bool] = False
READ_ONLY_MODE: Final[bool] = True

# Strictly read-only Upstox hosts permitted by BharatAlpha.
ALLOWED_UPSTOX_HTTP_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "api.upstox.com",
        "assets.upstox.com",
    }
)

# Strict positive path allowlist per host (normalized & percent-decoded).
ALLOWED_API_EXACT_PATHS: Final[frozenset[str]] = frozenset(
    {
        "/v2/user/profile",
        "/v3/feed/market-data-feed/authorize",
    }
)
ALLOWED_API_PATH_PREFIXES: Final[tuple[str, ...]] = (
    "/v3/historical-candle/",
)
ALLOWED_ASSETS_PATH_PREFIXES: Final[tuple[str, ...]] = (
    "/market-quote/instruments/",
)
ALLOWED_WSS_PATH_PREFIXES: Final[tuple[str, ...]] = (
    "/market-data-feeder/v3/",
    "/feeds",
)

# Defense-in-depth denylist for order/trading paths and hosts.
FORBIDDEN_PATH_FRAGMENTS: Final[tuple[str, ...]] = (
    "/order",
    "/orders",
    "/gtt",
    "/trade",
    "/place",
    "/modify",
    "/cancel",
    "api-hft.upstox.com",
)

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE)
_CODE_QUERY_RE = re.compile(
    r"([?&](?:code|token|access_token|api_key|api_secret|requestId)=)[^&\s]+",
    re.IGNORECASE,
)
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")


class UpstoxSafetyViolationError(RuntimeError):
    """Raised whenever a paper-only or read-only safety invariant is violated."""


def assert_upstox_paper_only(
    *,
    trading_mode: str | None = None,
    live_orders_enabled: bool | None = None,
) -> None:
    """Fail-closed guard enforcing all four paper-only / read-only safety invariants.

    Checks module constants, explicit arguments, and environment variables:
    - TRADING_MODE=PAPER
    - LIVE_ORDERS_ENABLED=false
    - LIVE_TRADING_ENABLED=false
    - READ_ONLY_MODE=true
    """
    if TRADING_MODE != "PAPER" or LIVE_ORDERS_ENABLED or LIVE_TRADING_ENABLED or not READ_ONLY_MODE:
        raise UpstoxSafetyViolationError(
            "SAFETY VIOLATION: Upstox integration is strictly PAPER / READ-ONLY."
        )

    env_mode = (trading_mode if trading_mode is not None else os.environ.get("TRADING_MODE", "PAPER")).strip().upper()
    if env_mode != "PAPER":
        raise UpstoxSafetyViolationError(
            f"SAFETY VIOLATION: TRADING_MODE must be 'PAPER' (got {env_mode!r}). Live trading is disabled."
        )

    if live_orders_enabled is not None:
        if live_orders_enabled:
            raise UpstoxSafetyViolationError(
                "SAFETY VIOLATION: LIVE_ORDERS_ENABLED must be False. Real order placement is prohibited."
            )
    else:
        env_live = os.environ.get("LIVE_ORDERS_ENABLED", "false").strip().lower()
        if env_live not in ("false", "0", "no", "off", ""):
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: LIVE_ORDERS_ENABLED must be 'false' (got {env_live!r})."
            )

    env_live_trading = os.environ.get("LIVE_TRADING_ENABLED", "false").strip().lower()
    if env_live_trading not in ("false", "0", "no", "off", ""):
        raise UpstoxSafetyViolationError(
            f"SAFETY VIOLATION: LIVE_TRADING_ENABLED must be 'false' (got {env_live_trading!r})."
        )

    env_read_only = os.environ.get("READ_ONLY_MODE", "true").strip().lower()
    if env_read_only not in ("true", "1", "yes", "on", ""):
        raise UpstoxSafetyViolationError(
            f"SAFETY VIOLATION: READ_ONLY_MODE must be 'true' (got {env_read_only!r})."
        )


def assert_read_only_upstox_url(url: str) -> None:
    """Fail-closed strict positive allowlist guard for Upstox REST (https) and Feed V3 (wss) URLs."""
    if not isinstance(url, str) or not url.strip():
        raise UpstoxSafetyViolationError("SAFETY VIOLATION: Empty URL rejected.")

    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()

    if scheme not in ("https", "wss"):
        raise UpstoxSafetyViolationError(f"SAFETY VIOLATION: Disallowed URL scheme {scheme!r} (only https/wss).")

    if parsed.username is not None or parsed.password is not None:
        raise UpstoxSafetyViolationError("SAFETY VIOLATION: URL userinfo (username/password) is prohibited.")

    if parsed.port not in (None, 443):
        raise UpstoxSafetyViolationError(f"SAFETY VIOLATION: Non-standard port {parsed.port!r} is prohibited.")

    # Decode percent-encoding (double-decode to catch %252f / %2e%2e tricks) and normalize path
    decoded_once = unquote(parsed.path or "")
    decoded_twice = unquote(decoded_once)
    if ".." in decoded_once or ".." in decoded_twice or "\\" in decoded_twice:
        raise UpstoxSafetyViolationError("SAFETY VIOLATION: Path traversal sequence rejected.")
    norm_path = posixpath.normpath(decoded_twice) if decoded_twice else "/"
    norm_lower = norm_path.lower()

    # Defense-in-depth denylist check on normalized path and host
    combined_check = f"{host}{norm_lower}"
    for forbidden in FORBIDDEN_PATH_FRAGMENTS:
        if forbidden in combined_check:
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: Forbidden order/trading endpoint fragment {forbidden!r} blocked."
            )

    if scheme == "https":
        if host not in ALLOWED_UPSTOX_HTTP_HOSTS:
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: Host {host!r} is not in ALLOWED_UPSTOX_HTTP_HOSTS."
            )
        if host == "api.upstox.com":
            if norm_lower not in ALLOWED_API_EXACT_PATHS and not any(
                norm_lower.startswith(prefix) for prefix in ALLOWED_API_PATH_PREFIXES
            ):
                raise UpstoxSafetyViolationError(
                    f"SAFETY VIOLATION: Endpoint path {norm_path!r} is not in approved read-only api.upstox.com allowlist."
                )
        elif host == "assets.upstox.com":
            if not any(norm_lower.startswith(prefix) for prefix in ALLOWED_ASSETS_PATH_PREFIXES):
                raise UpstoxSafetyViolationError(
                    f"SAFETY VIOLATION: Asset path {norm_path!r} is not in approved assets.upstox.com allowlist."
                )
    elif scheme == "wss":
        if not (host == "upstox.com" or host.endswith(".upstox.com")):
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: WebSocket host {host!r} is not an official Upstox domain."
            )
        if not any(norm_lower.startswith(prefix) for prefix in ALLOWED_WSS_PATH_PREFIXES):
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: WebSocket path {norm_path!r} is not in approved Market Data Feed V3 allowlist."
            )


def redact_sensitive_text(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Redact bearer tokens, JWTs, query auth codes, and any known secret values from strings."""
    out = _BEARER_RE.sub(r"\1[REDACTED]", text)
    out = _CODE_QUERY_RE.sub(r"\1[REDACTED]", out)
    out = _JWT_RE.sub("[REDACTED_JWT]", out)
    for secret in secrets:
        if secret and len(secret) >= 4:
            out = out.replace(secret, "[REDACTED]")
    return out


def get_structured_logger(name: str = "bharatalpha.upstox") -> logging.Logger:
    """Return a structured JSON logger that never emits sensitive credentials."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def log_structured_event(
    logger: logging.Logger,
    level: int,
    event: str,
    *,
    secrets: tuple[str, ...] = (),
    **fields: Any,
) -> None:
    """Emit a single-line JSON log record with automatic secret redaction."""
    payload: dict[str, Any] = {
        "ts_ist": datetime.now(IST_TZ).isoformat(),
        "event": event,
        "trading_mode": TRADING_MODE,
        "live_orders_enabled": LIVE_ORDERS_ENABLED,
    }
    for k, v in fields.items():
        if isinstance(v, str):
            payload[k] = redact_sensitive_text(v, secrets=secrets)
        else:
            payload[k] = v
    serialized = redact_sensitive_text(json.dumps(payload, default=str), secrets=secrets)
    logger.log(level, serialized)
