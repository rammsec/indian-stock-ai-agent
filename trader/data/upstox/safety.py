"""Hard Paper-Only Safety Guards, Strict Allowlist & Validated HTTP Boundary for Upstox.

HARD SAFETY INVARIANTS:
- TRADING_MODE = "PAPER"
- LIVE_ORDERS_ENABLED = False
- LIVE_TRADING_ENABLED = False
- READ_ONLY_MODE = True
- Exact allowlist of documented Upstox REST and Market Data Feed V3 WebSocket hosts and paths.
- Strictly HTTP GET only for REST; blocks POST/PUT/PATCH/DELETE, method-override headers,
  and all HTTP redirects (301/302/303/307/308).
- Rejects userinfo, non-443 ports, encoded/double-encoded traversal, backslashes, duplicate
  separators, and dot segments.
- Secrets (API key, API secret, access token, bearer headers, JWTs, query auth codes)
  are NEVER logged or exposed.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from typing import Any, Final, Mapping
from urllib.parse import unquote, urlparse

import httpx

from trader.config import IST_TZ

TRADING_MODE: Final[str] = "PAPER"
LIVE_ORDERS_ENABLED: Final[bool] = False
LIVE_TRADING_ENABLED: Final[bool] = False
READ_ONLY_MODE: Final[bool] = True

# Exact documented read-only Upstox REST hosts.
ALLOWED_UPSTOX_HTTP_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "api.upstox.com",
        "assets.upstox.com",
    }
)

# Exact documented & empirically verified Upstox Market Data Feed V3 WebSocket host -> path pairings.
# Verified from live V3 authorize response (run 48967595221):
#   wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds
# and official V3 direct endpoint:
#   wss://api.upstox.com/v3/feed/market-data-feed
ALLOWED_WSS_HOST_PATHS: Final[dict[str, frozenset[str]]] = {
    "wsfeeder-api.upstox.com": frozenset(
        {
            "/market-data-feeder/v3/upstox-developer-api/feeds",
        }
    ),
    "api.upstox.com": frozenset(
        {
            "/v3/feed/market-data-feed",
        }
    ),
}
ALLOWED_UPSTOX_WSS_HOSTS: Final[frozenset[str]] = frozenset(ALLOWED_WSS_HOST_PATHS.keys())

# Strict positive path allowlists.
ALLOWED_API_EXACT_PATHS: Final[frozenset[str]] = frozenset(
    {
        "/v2/user/profile",
        "/v3/feed/market-data-feed/authorize",
    }
)
ALLOWED_API_PATH_PREFIXES: Final[tuple[str, ...]] = (
    "/v3/historical-candle/",
)
ALLOWED_ASSETS_EXACT_PATHS: Final[frozenset[str]] = frozenset(
    {
        "/market-quote/instruments/exchange/nse.json.gz",
    }
)
ALLOWED_WSS_EXACT_PATHS: Final[frozenset[str]] = frozenset().union(*ALLOWED_WSS_HOST_PATHS.values())

ALLOWED_HTTP_METHODS: Final[frozenset[str]] = frozenset({"GET"})
FORBIDDEN_METHOD_OVERRIDE_HEADERS: Final[frozenset[str]] = frozenset(
    {
        "x-http-method-override",
        "x-http-method",
        "x-method-override",
    }
)
REDIRECT_STATUS_CODES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})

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
    """Raised whenever a paper-only, read-only, method, redirect, or URL allowlist invariant is violated."""


def assert_upstox_paper_only(
    *,
    trading_mode: str | None = None,
    live_orders_enabled: bool | None = None,
    live_trading_enabled: bool | None = None,
    read_only_mode: bool | None = None,
) -> None:
    """Fail-closed guard enforcing all four paper-only / read-only safety invariants."""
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

    if live_trading_enabled is not None:
        if live_trading_enabled:
            raise UpstoxSafetyViolationError(
                "SAFETY VIOLATION: LIVE_TRADING_ENABLED must be False. Live trading is prohibited."
            )
    else:
        env_live_trading = os.environ.get("LIVE_TRADING_ENABLED", "false").strip().lower()
        if env_live_trading not in ("false", "0", "no", "off", ""):
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: LIVE_TRADING_ENABLED must be 'false' (got {env_live_trading!r})."
            )

    if read_only_mode is not None:
        if not read_only_mode:
            raise UpstoxSafetyViolationError(
                "SAFETY VIOLATION: READ_ONLY_MODE must be True. Write access is prohibited."
            )
    else:
        env_read_only = os.environ.get("READ_ONLY_MODE", "true").strip().lower()
        if env_read_only not in ("true", "1", "yes", "on", ""):
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: READ_ONLY_MODE must be 'true' (got {env_read_only!r})."
            )


def _validate_and_decode_path(raw_path: str) -> str:
    """Strictly validate URL path against traversal, backslashes, duplicate slashes, and dot segments."""
    if not raw_path or not raw_path.startswith("/"):
        raise UpstoxSafetyViolationError("SAFETY VIOLATION: URL path must start with '/'.")

    decoded_once = unquote(raw_path)
    decoded_twice = unquote(decoded_once)

    for variant in (raw_path, decoded_once, decoded_twice):
        if "\\" in variant:
            raise UpstoxSafetyViolationError("SAFETY VIOLATION: Backslash in URL path is prohibited.")
        if "//" in variant:
            raise UpstoxSafetyViolationError("SAFETY VIOLATION: Duplicate path separator '//' is prohibited.")
        segments = variant.split("/")[1:]
        for seg in segments:
            if seg in (".", ".."):
                raise UpstoxSafetyViolationError("SAFETY VIOLATION: Dot segment in URL path is prohibited.")

    return decoded_twice


def assert_read_only_upstox_url(url: str) -> None:
    """Fail-closed exact allowlist guard for Upstox REST (https) and Market Data Feed V3 (wss) URLs."""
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

    clean_path = _validate_and_decode_path(parsed.path or "")
    path_lower = clean_path.lower()

    # Defense-in-depth denylist check on decoded path and host
    combined_check = f"{host}{path_lower}"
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
            if path_lower not in ALLOWED_API_EXACT_PATHS and not any(
                path_lower.startswith(prefix) for prefix in ALLOWED_API_PATH_PREFIXES
            ):
                raise UpstoxSafetyViolationError(
                    f"SAFETY VIOLATION: Endpoint path {clean_path!r} is not in approved read-only api.upstox.com allowlist."
                )
        elif host == "assets.upstox.com":
            if path_lower not in ALLOWED_ASSETS_EXACT_PATHS:
                raise UpstoxSafetyViolationError(
                    f"SAFETY VIOLATION: Asset path {clean_path!r} is not in approved assets.upstox.com allowlist."
                )
    elif scheme == "wss":
        allowed_paths_for_host = ALLOWED_WSS_HOST_PATHS.get(host)
        if allowed_paths_for_host is None:
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: WebSocket host {host!r} is not in exact ALLOWED_WSS_HOST_PATHS."
            )
        if path_lower not in allowed_paths_for_host:
            raise UpstoxSafetyViolationError(
                f"SAFETY VIOLATION: WebSocket path {clean_path!r} is not permitted for host {host!r}."
            )


def assert_read_only_upstox_request(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
) -> None:
    """Enforce read-only HTTP method + exact URL allowlist + no method-override headers."""
    assert_upstox_paper_only()

    norm_method = (method or "").strip().upper()
    if norm_method not in ALLOWED_HTTP_METHODS:
        raise UpstoxSafetyViolationError(
            f"SAFETY VIOLATION: HTTP method {norm_method!r} is prohibited; only GET is permitted."
        )

    if headers:
        for hdr_name in headers.keys():
            if str(hdr_name).strip().lower() in FORBIDDEN_METHOD_OVERRIDE_HEADERS:
                raise UpstoxSafetyViolationError(
                    f"SAFETY VIOLATION: Method-override header {hdr_name!r} is prohibited."
                )

    parsed = urlparse(url.strip())
    if (parsed.scheme or "").lower() != "https":
        raise UpstoxSafetyViolationError("SAFETY VIOLATION: REST requests require https:// scheme.")
    assert_read_only_upstox_url(url)


def validated_upstox_http_get(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 10.0,
    client: httpx.Client | None = None,
) -> httpx.Response:
    """Central validated read-only HTTP GET boundary for all Upstox REST calls.

    - Enforces paper-only invariants, HTTP GET only, exact URL allowlist, and no override headers.
    - Explicitly disables redirect following (`follow_redirects=False`) and raises
      `UpstoxSafetyViolationError` on any 301/302/303/307/308 redirect response so
      credentials are never forwarded to another host.
    """
    assert_read_only_upstox_request("GET", url, headers=headers)
    req_headers = dict(headers) if headers else {}

    if client is not None:
        resp = client.get(url, headers=req_headers, timeout=timeout, follow_redirects=False)
    else:
        resp = httpx.get(url, headers=req_headers, timeout=timeout, follow_redirects=False)

    if resp.status_code in REDIRECT_STATUS_CODES:
        raise UpstoxSafetyViolationError(
            f"SAFETY VIOLATION: HTTP redirect ({resp.status_code}) blocked; redirects are never followed."
        )
    return resp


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
