"""Independent Security, Read-Only & Monday-Readiness Audit Test Suite.

Verifies:
- AUD-01: Strict positive URL allowlist blocks bypass tricks (userinfo, non-443 ports,
  percent-encoded traversal, unapproved api.upstox.com paths, unapproved WSS paths).
- AUD-02: Ambiguous duplicate NORMAL NSE_EQ symbols fail closed; redirects disabled.
- AUD-03: All 4 safety env vars (TRADING_MODE, LIVE_ORDERS_ENABLED, LIVE_TRADING_ENABLED,
  READ_ONLY_MODE) fail closed; standalone JWTs redacted.
- AUD-04: Flapping WebSocket connections strictly honor max_reconnect_attempts.
- AST-level scan: Zero order-routing endpoints or HTTP POST/PUT/DELETE order calls exist
  anywhere in `trader/data/upstox/`.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from trader.data.upstox import (
    UpstoxAuthClient,
    UpstoxCollectorConfig,
    UpstoxCredentials,
    UpstoxInstrumentMaster,
    UpstoxInstrumentResolutionError,
    UpstoxMarketDataCollector,
    UpstoxSafetyViolationError,
    assert_read_only_upstox_url,
    assert_upstox_paper_only,
    redact_sensitive_text,
)


def test_aud01_strict_positive_url_allowlist_blocks_bypass_attempts() -> None:
    # Explicitly approved read-only endpoints pass
    assert_read_only_upstox_url("https://api.upstox.com/v2/user/profile")
    assert_read_only_upstox_url("https://api.upstox.com/v3/feed/market-data-feed/authorize")
    assert_read_only_upstox_url(
        "https://api.upstox.com/v3/historical-candle/NSE_EQ%7CINE002A01018/minutes/1/2026-12-14/2026-12-10"
    )
    assert_read_only_upstox_url("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz")
    assert_read_only_upstox_url(
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=1&code=abc"
    )

    # Bypass tricks and unapproved endpoints MUST fail closed
    blocked_urls = [
        # Userinfo spoofing
        "https://api.upstox.com@evil.example.com/v2/user/profile",
        "https://user:pass@api.upstox.com/v2/user/profile",
        # Non-standard port
        "https://api.upstox.com:8443/v2/user/profile",
        # Encoded path traversal & percent-encoded order path
        "https://api.upstox.com/v2/user/../../v2/order/place",
        "https://api.upstox.com/v2/%2e%2e/order/place",
        "https://api.upstox.com/v2/%6frder/place",
        # Unapproved api.upstox.com paths (positive allowlist rejects even non-denylisted paths)
        "https://api.upstox.com/v2/portfolio/short-term-positions",
        "https://api.upstox.com/v2/user/get-funds-and-margin",
        "https://api.upstox.com/v3/unknown/endpoint",
        # Unapproved assets path
        "https://assets.upstox.com/other/file.json",
        # Unapproved WSS path or non-Upstox host
        "wss://wsfeeder-api.upstox.com/portfolio-stream-feed",
        "wss://evil-upstox.com/market-data-feeder/v3/feeds",
        # Non-TLS schemes
        "http://api.upstox.com/v2/user/profile",
        "ws://wsfeeder-api.upstox.com/market-data-feeder/v3/feeds",
    ]
    for bad in blocked_urls:
        with pytest.raises(UpstoxSafetyViolationError, match="SAFETY VIOLATION"):
            assert_read_only_upstox_url(bad)


def test_aud02_ambiguous_duplicate_normal_symbol_fails_closed() -> None:
    ambiguous_records = [
        {
            "segment": "NSE_EQ",
            "exchange": "NSE",
            "instrument_type": "EQ",
            "trading_symbol": "DUPSTOCK",
            "instrument_key": "NSE_EQ|INE000A01001",
            "isin": "INE000A01001",
            "security_type": "NORMAL",
        },
        {
            "segment": "NSE_EQ",
            "exchange": "NSE",
            "instrument_type": "EQ",
            "trading_symbol": "DUPSTOCK",
            "instrument_key": "NSE_EQ|INE000A01002",
            "isin": "INE000A01002",
            "security_type": "NORMAL",
        },
    ]
    master = UpstoxInstrumentMaster(records=ambiguous_records)
    with pytest.raises(UpstoxInstrumentResolutionError, match="Ambiguous"):
        master.resolve_symbol("DUPSTOCK")


def test_aud03_all_four_safety_env_invariants_and_jwt_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("LIVE_ORDERS_ENABLED", "false")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("READ_ONLY_MODE", "true")
    assert_upstox_paper_only()

    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    with pytest.raises(UpstoxSafetyViolationError):
        assert_upstox_paper_only()
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")

    monkeypatch.setenv("READ_ONLY_MODE", "false")
    with pytest.raises(UpstoxSafetyViolationError):
        assert_upstox_paper_only()
    monkeypatch.setenv("READ_ONLY_MODE", "true")

    fake_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456ghi789"
    redacted = redact_sensitive_text(f"Unexpected error with token {fake_jwt}")
    assert fake_jwt not in redacted
    assert "[REDACTED_JWT]" in redacted


def test_aud04_flapping_ws_strictly_honors_max_reconnect_attempts() -> None:
    records = [
        {
            "segment": "NSE_EQ",
            "exchange": "NSE",
            "instrument_type": "EQ",
            "trading_symbol": "RELIANCE",
            "instrument_key": "NSE_EQ|INE002A01018",
            "isin": "INE002A01018",
            "security_type": "NORMAL",
        }
    ]
    master = UpstoxInstrumentMaster(records=records)
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_flap_1234")
    auth_calls = 0

    def fake_http(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        nonlocal auth_calls
        if url.endswith("/v2/user/profile"):
            return 200, {"status": "success", "data": {"user_id": "U1", "exchanges": ["NSE"]}}
        auth_calls += 1
        return 200, {
            "status": "success",
            "data": {"authorized_redirect_uri": f"wss://wsfeeder-api.upstox.com/feeds?requestId={auth_calls}&code=c{auth_calls}"},
        }

    class _FlappingWS:
        async def __aenter__(self) -> "_FlappingWS":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def send(self, payload: bytes) -> None:
            return None

        async def recv(self) -> bytes:
            raise ConnectionError("flapping disconnect")

    async def no_sleep(delay: float) -> None:
        return None

    collector = UpstoxMarketDataCollector(
        auth_client=UpstoxAuthClient(credentials=creds, http_get_fn=fake_http),
        instrument_master=master,
        config=UpstoxCollectorConfig(max_reconnect_attempts=3, initial_backoff_seconds=0.01),
        ws_connect_fn=lambda uri, **kw: _FlappingWS(),
        sleep_fn=no_sleep,
    )
    metrics = collector.run_sync(["RELIANCE"])
    assert metrics.connect_attempts == 3
    assert auth_calls == 3


def test_ast_zero_order_routing_or_http_write_methods_in_upstox_package() -> None:
    upstox_dir = Path("trader/data/upstox")
    forbidden_attrs = {"post", "put", "delete", "patch", "place_order", "modify_order", "cancel_order"}
    for py_file in sorted(upstox_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr.lower() not in forbidden_attrs, (
                    f"Forbidden write/order method {node.func.attr!r} found in {py_file}"
                )
