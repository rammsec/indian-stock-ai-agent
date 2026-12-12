"""PR #43 Comprehensive Independent Security, Redirect, Reconnect & Boundary Audit Tests.

Covers all PR #43 review items:
1. Exact WebSocket hostname allowlist (P1) — no wildcard `.upstox.com`.
2. Exact WebSocket path validation (P2) — rejects `/feeds`, `/feeds/extra`, `/feedsevil`,
   incomplete `/market-data-feeder/v3/`, encoded/double-encoded traversal, backslashes,
   duplicate separators, dot segments.
3. HTTP method enforcement (P1) — GET only, blocks POST/PUT/PATCH/DELETE and method-override headers.
4. Repository-wide order-routing AST security scan (P1) — zero broker order routing across
   `trader/`, `backend/`, `scripts/` with machine-readable classification.
5. Redirect regression tests (P2) — verifies 301/302/307/308 never follow redirects and never
   forward `Authorization` headers to another host.
6. Reconnect recovery tests (P2) — initial failure, temporary disconnect, fresh single-use
   authorize URI per reconnect, auth failure abort, repeated disconnects, max reconnect cap,
   single sub per socket, candle state & `RECONNECT_GAP` accounting.
7. Permission-boundary regression tests (P1) — SHORT at 13:59:59.999 vs 14:00:00.000 vs
   14:00:00.001, delayed signal admission across 14:00 boundary, and independent 14:45 LONG cutoff.
8. 15:15 mandatory square-off readiness verification — documents behavior on pre-15:15 disconnect.
"""

from __future__ import annotations

import ast
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from scripts.audit_order_routing_security import scan_repository
from trader.authority.gate import MandatoryExecutionGate
from trader.authority.instructions import (
    ActionType,
    AuthorityInstruction,
    AuthoritySource,
    PermissionType,
)
from trader.config import IST_TZ
from trader.data.tick_recorder import ReadOnlyTickAdapter, TickEvent
from trader.data.upstox import (
    ALLOWED_UPSTOX_WSS_HOSTS,
    ALLOWED_WSS_EXACT_PATHS,
    NormalizedUpstoxTick,
    UpstoxAuthClient,
    UpstoxCandle,
    UpstoxCollectorConfig,
    UpstoxCredentials,
    UpstoxInstrumentMaster,
    UpstoxInstrumentResolutionError,
    UpstoxMarketDataCollector,
    UpstoxSafetyViolationError,
    UpstoxTokenExpiredError,
    assert_read_only_upstox_request,
    assert_read_only_upstox_url,
    assert_upstox_paper_only,
    encode_feed_response_dict,
    redact_sensitive_text,
    validated_upstox_http_get,
)
from trader.portfolio.ledger import IntradayPaperPortfolio
from trader.risk.engine import DeterministicRiskEngine
from trader.timing.autonomous_session_controller import AutonomousLongOnlySessionController
from trader.timing.live_paper_runner import (
    ENTRY_END_IST,
    LivePaperConfig,
    LivePaperTradingRunner,
)

OFFICIAL_WSS_V3_URI = (
    "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds"
)

_RELIANCE_MASTER = [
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


def _ist(y: int, m: int, d: int, hh: int, mm: int, ss: int = 0, us: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, ss, us, tzinfo=IST_TZ)


def _make_tick_frame(ltp: float, ts_ist: datetime, vtt: int = 1000) -> bytes:
    ms = str(int(ts_ist.timestamp() * 1000))
    return encode_feed_response_dict(
        {
            "type": "live_feed",
            "currentTs": ms,
            "feeds": {
                "NSE_EQ|INE002A01018": {
                    "requestMode": "full_d5",
                    "fullFeed": {
                        "marketFF": {
                            "ltpc": {"ltp": ltp, "ltt": ms, "ltq": "10", "cp": 1290.0},
                            "vtt": str(vtt),
                        }
                    },
                }
            },
        }
    )


# ---------------------------------------------------------------------------
# 1. Exact WebSocket Hostname Allowlist (P1)
# ---------------------------------------------------------------------------


def test_p1_wss_exact_hostname_allowlist() -> None:
    assert ALLOWED_UPSTOX_WSS_HOSTS == frozenset({"wsfeeder-api.upstox.com", "api.upstox.com"})

    # Approved documented hosts + exact paths pass
    assert_read_only_upstox_url(f"{OFFICIAL_WSS_V3_URI}?requestId=abc&code=123")
    assert_read_only_upstox_url("wss://api.upstox.com/v3/feed/market-data-feed")

    rejected_hosts = [
        # Unknown Upstox subdomains (no wildcard .upstox.com allowed)
        "wss://xyz.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://evil.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://api-hft.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        # Lookalike & evil domains containing "upstox"
        "wss://wsfeeder-api-upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com.evil.com/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://evil-upstox.example/market-data-feeder/v3/upstox-developer-api/feeds",
        # Userinfo spoofing
        "wss://wsfeeder-api.upstox.com@evil.com/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://user:pass@wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        # Non-standard ports
        "wss://wsfeeder-api.upstox.com:8443/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com:80/market-data-feeder/v3/upstox-developer-api/feeds",
    ]
    for url in rejected_hosts:
        with pytest.raises(UpstoxSafetyViolationError, match="SAFETY VIOLATION"):
            assert_read_only_upstox_url(url)


# ---------------------------------------------------------------------------
# 2. Exact WebSocket Path Validation (P2)
# ---------------------------------------------------------------------------


def test_p2_wss_exact_path_validation() -> None:
    assert ALLOWED_WSS_EXACT_PATHS == frozenset(
        {"/market-data-feeder/v3/upstox-developer-api/feeds", "/v3/feed/market-data-feed"}
    )

    rejected_paths = [
        "wss://wsfeeder-api.upstox.com/feeds",
        "wss://wsfeeder-api.upstox.com/feeds/extra",
        "wss://wsfeeder-api.upstox.com/feedsevil",
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/",
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds/extra",
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feedsevil",
        # Encoded traversal & double-encoded traversal
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/%2e%2e/order-updates/feed",
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/%252e%252e/upstox-developer-api/feeds",
        # Backslashes (raw & encoded)
        "wss://wsfeeder-api.upstox.com/market-data-feeder\\v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com/market-data-feeder%5cv3/upstox-developer-api/feeds",
        # Duplicate separators
        "wss://wsfeeder-api.upstox.com//market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com/market-data-feeder//v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com/market-data-feeder%2f%2fv3/upstox-developer-api/feeds",
        # Dot segments
        "wss://wsfeeder-api.upstox.com/market-data-feeder/./v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/../v3/upstox-developer-api/feeds",
    ]
    for url in rejected_paths:
        with pytest.raises(UpstoxSafetyViolationError, match="SAFETY VIOLATION"):
            assert_read_only_upstox_url(url)


# ---------------------------------------------------------------------------
# 3. HTTP Method Enforcement & Header Override Blocking (P1)
# ---------------------------------------------------------------------------


def test_p1_http_method_enforcement_and_header_override_blocking() -> None:
    valid_url = "https://api.upstox.com/v2/user/profile"
    assert_read_only_upstox_request("GET", valid_url, headers={"Accept": "application/json"})
    assert_read_only_upstox_request("get", valid_url)

    for bad_method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE", ""):
        with pytest.raises(UpstoxSafetyViolationError, match="HTTP method"):
            assert_read_only_upstox_request(bad_method, valid_url)

    for override_hdr in ("X-HTTP-Method-Override", "x-http-method", "X-Method-Override"):
        with pytest.raises(UpstoxSafetyViolationError, match="Method-override header"):
            assert_read_only_upstox_request("GET", valid_url, headers={override_hdr: "POST"})

    # Approved REST endpoints only
    with pytest.raises(UpstoxSafetyViolationError):
        assert_read_only_upstox_request("GET", "https://api.upstox.com/v2/order/place")
    with pytest.raises(UpstoxSafetyViolationError):
        assert_read_only_upstox_request("GET", "https://api.upstox.com/v2/portfolio/short-term-positions")
    with pytest.raises(UpstoxSafetyViolationError):
        assert_read_only_upstox_request("GET", "https://assets.upstox.com/other/file.json")


# ---------------------------------------------------------------------------
# 4. Repository-Wide Order-Routing AST Security Scan (P1)
# ---------------------------------------------------------------------------


def test_p1_repo_wide_order_routing_security_scan() -> None:
    report = scan_repository()
    assert report["files_scanned"] >= 150
    assert report["broker_order_routing_count"] == 0, (
        f"Broker order routing detected: {report['broker_order_routing_findings']}"
    )
    assert report["unclassified_review_required_count"] == 0, (
        f"Unclassified write/subprocess calls require audit: {report['unclassified_findings']}"
    )
    assert "cannot alone prove" in report["limitations"]


def test_ast_zero_order_routing_or_http_write_methods_in_upstox_package() -> None:
    upstox_dir = Path("trader/data/upstox")
    forbidden_attrs = {"post", "put", "delete", "patch", "request", "place_order", "modify_order", "cancel_order"}
    for py_file in sorted(upstox_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr.lower() not in forbidden_attrs, (
                    f"Forbidden write/order method {node.func.attr!r} found in {py_file}"
                )


# ---------------------------------------------------------------------------
# 5. Redirect Regression Tests: 301 / 302 / 307 / 308 (P2)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status_code", [301, 302, 307, 308])
def test_p2_redirects_never_followed_and_auth_never_forwarded(status_code: int) -> None:
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(
            status_code=status_code,
            headers={"Location": "https://attacker.example.com/steal-token"},
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        with pytest.raises(UpstoxSafetyViolationError, match="HTTP redirect"):
            validated_upstox_http_get(
                "https://api.upstox.com/v2/user/profile",
                headers={"Authorization": "Bearer super_secret_token_xyz"},
                client=client,
            )

    # Strictly 1 request sent (to api.upstox.com only); attacker host NEVER contacted
    assert len(seen_requests) == 1
    assert seen_requests[0].url.host == "api.upstox.com"
    assert all(req.url.host != "attacker.example.com" for req in seen_requests)


# ---------------------------------------------------------------------------
# 6. Reconnect Recovery, Fresh Authorize URL, Auth Failure & Gap Tests (P2)
# ---------------------------------------------------------------------------


def test_p2_reconnect_initial_failure_recovery_fresh_urls_and_gap_accounting() -> None:
    master = UpstoxInstrumentMaster(records=_RELIANCE_MASTER)
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_rec_1234")
    issued_uris: list[str] = []

    def fake_http(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        if url.endswith("/v2/user/profile"):
            return 200, {"status": "success", "data": {"user_id": "U1", "exchanges": ["NSE"]}}
        idx = len(issued_uris) + 1
        uri = f"{OFFICIAL_WSS_V3_URI}?requestId=req-{idx}&code=singleuse-{idx}"
        issued_uris.append(uri)
        return 200, {"status": "success", "data": {"authorized_redirect_uri": uri}}

    t0 = _ist(2026, 12, 14, 10, 0, 10)
    t1 = _ist(2026, 12, 14, 10, 0, 45)
    ws_uris_used: list[str] = []
    subs_per_socket: list[int] = []

    # Attempt 1: initial connection failure; Attempt 2: connects, receives t0, drops; Attempt 3: reconnects, receives t1
    attempt_scripts: list[Any] = [
        OSError("initial connect refused"),
        [_make_tick_frame(1300.0, t0, vtt=500), ConnectionError("temporary drop")],
        [_make_tick_frame(1305.0, t1, vtt=540)],
    ]

    class _ScriptedWS:
        def __init__(self, script: list[Any]) -> None:
            self._script = list(script)
            self.sub_count = 0

        async def __aenter__(self) -> "_ScriptedWS":
            return self

        async def __aexit__(self, *args: Any) -> None:
            subs_per_socket.append(self.sub_count)

        async def send(self, payload: bytes) -> None:
            msg = json.loads(payload.decode("utf-8"))
            if msg.get("method") == "sub":
                self.sub_count += 1

        async def recv(self) -> bytes:
            if not self._script:
                raise ConnectionError("eof")
            item = self._script.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item

    def fake_ws_connect(ws_uri: str, **kwargs: Any) -> Any:
        ws_uris_used.append(ws_uri)
        next_step = attempt_scripts.pop(0)
        if isinstance(next_step, BaseException):
            raise next_step
        return _ScriptedWS(next_step)

    async def no_sleep(delay: float) -> None:
        return None

    candles: list[UpstoxCandle] = []
    collector = UpstoxMarketDataCollector(
        auth_client=UpstoxAuthClient(credentials=creds, http_get_fn=fake_http),
        instrument_master=master,
        config=UpstoxCollectorConfig(max_messages=2, max_reconnect_attempts=5, initial_backoff_seconds=0.01),
        on_candle=candles.append,
        ws_connect_fn=fake_ws_connect,
        sleep_fn=no_sleep,
        now_fn=lambda: _ist(2026, 12, 14, 10, 1, 5),
    )
    metrics = collector.run_sync(["RELIANCE"])

    # Every connect/reconnect used a brand-new unique single-use authorize URL (zero reuse)
    assert len(issued_uris) == 3
    assert len(set(issued_uris)) == 3
    assert ws_uris_used == issued_uris
    assert metrics.connect_attempts == 3
    assert metrics.successful_connections == 2
    assert metrics.reconnect_count == 2
    assert subs_per_socket == [1, 1]  # Exactly 1 sub per socket, no duplicate subs
    assert any(c.had_reconnect_gap and not c.is_complete and "RECONNECT_GAP" in (c.incomplete_reason or "") for c in candles)


def test_p2_auth_failure_during_reconnect_aborts_immediately() -> None:
    master = UpstoxInstrumentMaster(records=_RELIANCE_MASTER)
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_exp_rec_1234")
    auth_calls = 0

    def fake_http(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        nonlocal auth_calls
        if url.endswith("/v2/user/profile"):
            return 200, {"status": "success", "data": {"user_id": "U1", "exchanges": ["NSE"]}}
        auth_calls += 1
        if auth_calls == 1:
            return 200, {"status": "success", "data": {"authorized_redirect_uri": f"{OFFICIAL_WSS_V3_URI}?code=c1"}}
        return 401, {"status": "error", "errors": [{"errorCode": "UDAPI100050"}]}

    class _DropWS:
        async def __aenter__(self) -> "_DropWS":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def send(self, payload: bytes) -> None:
            return None

        async def recv(self) -> bytes:
            raise ConnectionError("dropped")

    async def no_sleep(delay: float) -> None:
        return None

    collector = UpstoxMarketDataCollector(
        auth_client=UpstoxAuthClient(credentials=creds, http_get_fn=fake_http),
        instrument_master=master,
        config=UpstoxCollectorConfig(max_reconnect_attempts=5, initial_backoff_seconds=0.01),
        ws_connect_fn=lambda uri, **kw: _DropWS(),
        sleep_fn=no_sleep,
    )
    with pytest.raises(UpstoxTokenExpiredError):
        collector.run_sync(["RELIANCE"])
    assert auth_calls == 2


def test_aud04_flapping_ws_strictly_honors_max_reconnect_attempts() -> None:
    master = UpstoxInstrumentMaster(records=_RELIANCE_MASTER)
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_flap_1234")
    auth_calls = 0

    def fake_http(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        nonlocal auth_calls
        if url.endswith("/v2/user/profile"):
            return 200, {"status": "success", "data": {"user_id": "U1", "exchanges": ["NSE"]}}
        auth_calls += 1
        return 200, {
            "status": "success",
            "data": {"authorized_redirect_uri": f"{OFFICIAL_WSS_V3_URI}?requestId={auth_calls}&code=c{auth_calls}"},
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


# ---------------------------------------------------------------------------
# 7. Permission-Boundary Regression Tests: 14:00 SHORT & 14:45 LONG (P1)
# ---------------------------------------------------------------------------


def test_p1_short_cutoff_exact_subsecond_boundaries_and_delayed_admission(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("UPSTOX_API_KEY", "k_test_1234")
    monkeypatch.setenv("UPSTOX_API_SECRET", "s_test_1234")
    monkeypatch.setenv("UPSTOX_ANALYTICS_ACCESS_TOKEN", "a_test_1234")

    portfolio = IntradayPaperPortfolio(initial_capital=50_000.0)
    risk = DeterministicRiskEngine()
    gate = MandatoryExecutionGate(risk_engine=risk)

    ctrl = AutonomousLongOnlySessionController(
        session_date=date(2026, 12, 14),
        provider="upstox",
        symbols=("RELIANCE",),
        output_dir=tmp_path / "soak",
        min_observation_bars=2,
        allow_short_until_ist=time(14, 0),
    )
    assert ctrl.run_preflight(risk_engine=risk, portfolio=portfolio, token_map_valid=True).passed
    ctrl.start_observation(gate, _ist(2026, 12, 14, 9, 15, 0))
    for minute in range(15, 30):
        ctrl.record_tick_health(_ist(2026, 12, 14, 9, minute, 30), execution_gate=gate)
        ctrl.record_completed_1m_bar(_ist(2026, 12, 14, 9, minute + 1 if minute < 29 else 30, 0))

    assert ctrl.evaluate_0930_transition(
        execution_gate=gate, risk_engine=risk, portfolio=portfolio, current_time=_ist(2026, 12, 14, 9, 30, 0)
    ).transitioned

    # 13:59:59.999 -> SHORT still permitted (ALLOW_BOTH)
    t_before = _ist(2026, 12, 14, 13, 59, 59, 999000)
    ctrl.evaluate_0930_transition(execution_gate=gate, risk_engine=risk, portfolio=portfolio, current_time=t_before)
    instr_before = gate.get_active_human_instruction("RELIANCE", t_before)
    assert instr_before is not None and instr_before.permission == PermissionType.ALLOW_BOTH

    # 14:00:00.000 -> stepped down to ALLOW_LONG (SHORT blocked, including delayed 13:59 bar closing at 14:00:00.000)
    t_exact = _ist(2026, 12, 14, 14, 0, 0, 0)
    dec = ctrl.evaluate_0930_transition(execution_gate=gate, risk_engine=risk, portfolio=portfolio, current_time=t_exact)
    assert dec.transitioned is True
    instr_exact = gate.get_active_human_instruction("RELIANCE", t_exact)
    assert instr_exact is not None and instr_exact.permission == PermissionType.ALLOW_LONG

    # Gate rejects ENTRY_SHORT at 14:00:00.000 and 14:00:00.001
    for t_after in (t_exact, _ist(2026, 12, 14, 14, 0, 0, 1000)):
        outcome = gate.evaluate_gate(
            symbol="RELIANCE",
            action_type=ActionType.ENTRY_SHORT,
            current_time=t_after,
            portfolio=portfolio,
            requested_quantity=1,
            entry_price=1300.0,
            stop_loss_price=1315.0,
            target_price=1260.0,
            dry_run=True,
        )
        assert outcome.approved is False

    # Independent 14:45:00 LONG entry cutoff verification
    assert _ist(2026, 12, 14, 14, 44, 59).time() < ENTRY_END_IST
    assert not (_ist(2026, 12, 14, 14, 45, 0).time() < ENTRY_END_IST)
    assert not (_ist(2026, 12, 14, 14, 45, 1).time() < ENTRY_END_IST)


# ---------------------------------------------------------------------------
# 8. Additional Audit Checks: Ambiguous Symbols & 4-Flag Invariants + JWT
# ---------------------------------------------------------------------------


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


def test_collector_fails_closed_immediately_on_safety_violation() -> None:
    """Safety violations (e.g., rogue WSS host/path from authorize) must fail closed on attempt 1 without retry."""
    master = UpstoxInstrumentMaster(records=_RELIANCE_MASTER)
    creds = UpstoxCredentials(api_key="k", api_secret="s", access_token="t")
    authorize_calls = 0

    def evil_authorize_http(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        nonlocal authorize_calls
        if url.endswith("/v2/user/profile"):
            return 200, {"status": "success", "data": {"user_id": "U1", "exchanges": ["NSE"]}}
        authorize_calls += 1
        return 200, {
            "status": "success",
            "data": {"authorized_redirect_uri": "wss://evil.upstox.com/feeds?code=bad"},
        }

    async def no_sleep(delay: float) -> None:
        return None

    collector = UpstoxMarketDataCollector(
        auth_client=UpstoxAuthClient(credentials=creds, http_get_fn=evil_authorize_http),
        instrument_master=master,
        config=UpstoxCollectorConfig(max_reconnect_attempts=10, validate_auth_on_start=False),
        sleep_fn=no_sleep,
    )
    with pytest.raises(UpstoxSafetyViolationError):
        collector.run_sync(["RELIANCE"])
    assert authorize_calls == 1
    assert collector.metrics.connect_attempts == 1


# ---------------------------------------------------------------------------
# 9. Section 2.3 — Security Scanner Fail-Closed Exit Codes & Status Fields
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("broker_count", "unclassified_count", "expected_rc", "expected_passed", "expected_status"),
    [
        (0, 0, 0, True, "PASS"),
        (0, 1, 2, False, "FAIL_UNCLASSIFIED_FINDINGS"),
        (1, 0, 2, False, "FAIL_BROKER_ORDER_ROUTING"),
        (1, 2, 2, False, "FAIL_MULTIPLE"),
    ],
)
def test_p1_scanner_fail_closed_exit_codes_and_audit_status(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    broker_count: int,
    unclassified_count: int,
    expected_rc: int,
    expected_passed: bool,
    expected_status: str,
) -> None:
    import scripts.audit_order_routing_security as scanner

    fake_report = {
        "schema_version": "bharatalpha_order_routing_audit_v1",
        "audit_passed": expected_passed,
        "audit_status": expected_status,
        "scan_directories": ["trader", "backend", "scripts"],
        "files_scanned": 10,
        "broker_order_routing_count": broker_count,
        "unclassified_review_required_count": unclassified_count,
        "legitimate_non_trading_count": 0,
        "limitations": "Static AST scan limitation notice.",
        "broker_order_routing_findings": [{"category": "MOCK"}] * broker_count,
        "unclassified_findings": [{"category": "MOCK"}] * unclassified_count,
        "legitimate_non_trading_findings": [],
    }
    monkeypatch.setattr(scanner, "scan_repository", lambda _root: fake_report)
    out_file = tmp_path / "audit_out.json"
    rc = scanner.main(["--out", str(out_file)])
    assert rc == expected_rc
    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["audit_passed"] is expected_passed
    assert loaded["audit_status"] == expected_status


def test_p1_scanner_real_temp_repo_unclassified_and_broker_fail_closed(tmp_path: Path) -> None:
    import scripts.audit_order_routing_security as scanner

    (tmp_path / "trader").mkdir()
    (tmp_path / "backend").mkdir()
    (tmp_path / "scripts").mkdir()

    # Clean temp repo -> PASS
    (tmp_path / "trader" / "clean.py").write_text("x = 1\n", encoding="utf-8")
    r_clean = scanner.scan_repository(tmp_path)
    assert r_clean["audit_passed"] is True
    assert r_clean["audit_status"] == "PASS"

    # Unclassified dynamic import -> FAIL_UNCLASSIFIED_FINDINGS
    (tmp_path / "trader" / "suspicious.py").write_text("m = __import__('os')\n", encoding="utf-8")
    r_unclass = scanner.scan_repository(tmp_path)
    assert r_unclass["audit_passed"] is False
    assert r_unclass["audit_status"] == "FAIL_UNCLASSIFIED_FINDINGS"
    assert r_unclass["unclassified_review_required_count"] == 1

    # Broker order routing + unclassified -> FAIL_MULTIPLE
    (tmp_path / "trader" / "bad_order.py").write_text("client.place_order()\n", encoding="utf-8")
    r_both = scanner.scan_repository(tmp_path)
    assert r_both["audit_passed"] is False
    assert r_both["audit_status"] == "FAIL_MULTIPLE"
    assert r_both["broker_order_routing_count"] == 1
    assert r_both["unclassified_review_required_count"] == 1


# ---------------------------------------------------------------------------
# 10. Section 3.2 — Exact WebSocket Host/Path Pairing Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "allowed_wss_url",
    [
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=abc&code=xyz",
        "wss://api.upstox.com/v3/feed/market-data-feed",
    ],
)
def test_p2_wss_host_path_pairings_allowed(allowed_wss_url: str) -> None:
    assert_read_only_upstox_url(allowed_wss_url)


@pytest.mark.parametrize(
    "rejected_wss_url",
    [
        # Cross-host / mismatched documented path pairings (MUST be rejected)
        "wss://wsfeeder-api.upstox.com/v3/feed/market-data-feed",
        "wss://api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        # Unknown host with valid path
        "wss://unknown.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        # Valid host with unknown path
        "wss://wsfeeder-api.upstox.com/feeds",
        "wss://wsfeeder-api.upstox.com/feeds/extra",
        "wss://wsfeeder-api.upstox.com/feedsevil",
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds/extra",
        "wss://api.upstox.com/v3/feed/market-data-feed-extra",
        # Lookalikes & evil subdomains
        "wss://evil.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com.evil.com/market-data-feeder/v3/upstox-developer-api/feeds",
        # Non-standard ports & userinfo
        "wss://wsfeeder-api.upstox.com:8443/market-data-feeder/v3/upstox-developer-api/feeds",
        "wss://user:pass@wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds",
        # Encoded / double-encoded traversal, backslash, duplicate slash
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/%2e%2e/feeds",
        "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/%252e%252e/feeds",
        "wss://wsfeeder-api.upstox.com/market-data-feeder\\v3/upstox-developer-api/feeds",
        "wss://wsfeeder-api.upstox.com//market-data-feeder/v3/upstox-developer-api/feeds",
    ],
)
def test_p2_wss_host_path_pairings_rejected(rejected_wss_url: str) -> None:
    with pytest.raises(UpstoxSafetyViolationError):
        assert_read_only_upstox_url(rejected_wss_url)


# ---------------------------------------------------------------------------
# 11. Sections 4 & 10 — Independent 15:15 Square-Off Watchdog Tests (A–J)
# ---------------------------------------------------------------------------


class _FakeClock:
    """Thread-safe injectable IST clock for deterministic watchdog testing without real sleeps."""

    def __init__(self, initial_ist: datetime) -> None:
        self._lock = __import__("threading").Lock()
        self._now = initial_ist

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def set(self, new_ist: datetime) -> None:
        with self._lock:
            self._now = new_ist


def _seed_open_long(runner: LivePaperTradingRunner, *, symbol: str = "RELIANCE", qty: int = 10, entry_px: float = 1300.0) -> None:
    runner.portfolio.submit_order(
        symbol=symbol,
        side="BUY",
        quantity=qty,
        price=entry_px,
        timestamp=_ist(2026, 12, 14, 10, 30, 0),
        stop_loss=1280.0,
        target=1350.0,
    )
    assert runner.portfolio.positions.get_position(symbol) is not None


def test_watchdog_A_normal_1515_squareoff_with_fresh_observation(tmp_path: Path) -> None:
    """Test A: Healthy feed + fresh observation at 15:15 -> independent watchdog executes 1 governed EOD_SQUARE_OFF."""
    import threading
    from trader.timing.live_paper_runner import PAPER_SIMULATION_SOURCE_NOTE

    clock = _FakeClock(_ist(2026, 12, 14, 15, 14, 58))
    stream_done = threading.Event()

    class _HealthyAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            on_tick(
                TickEvent(
                    symbol=symbols[0],
                    timestamp_ist=_ist(2026, 12, 14, 15, 14, 58),
                    ltp=1312.50,
                    volume_delta=100,
                    provider=self.provider_name,
                )
            )
            # Advance clock to 15:15:00 IST with NO further ticks arriving
            clock.set(_ist(2026, 12, 14, 15, 15, 0))
            stream_done.wait(timeout=1.5)

        def stop(self) -> None:
            stream_done.set()

    runner = LivePaperTradingRunner(
        adapter=_HealthyAdapter(),
        output_dir=tmp_path / "test_a",
        config=LivePaperConfig(
            initial_capital_inr=50_000.0,
            strategy_profile="ORB_BREAKOUT",
            eod_max_observation_age_seconds=5.0,
            watchdog_poll_interval_seconds=0.01,
        ),
        now_fn=clock.now,
        enable_watchdogs=True,
    )
    _seed_open_long(runner)

    def _release_once_triggered() -> None:
        for _ in range(200):
            if runner._eod_watchdog_triggered:
                stream_done.set()
                return
            __import__("time").sleep(0.005)
        stream_done.set()

    releaser = threading.Thread(target=_release_once_triggered, daemon=True)
    releaser.start()
    summary = runner.run(["RELIANCE"])
    releaser.join(timeout=1.0)

    assert summary.eod_watchdog_started is True
    assert summary.eod_watchdog_triggered is True
    assert summary.eod_square_off_status == "COMPLETED"
    assert summary.eod_positions_closed == 1
    assert summary.eod_positions_unresolved == 0
    assert len(runner.portfolio.positions) == 0
    assert len(summary.trades) == 1
    trade = summary.trades[0]
    assert trade.exit_reason == "EOD_SQUARE_OFF"
    assert trade.exit_price == pytest.approx(1312.50)
    assert trade.execution_simulation_note == PAPER_SIMULATION_SOURCE_NOTE
    assert trade.market_observation_time_ist == _ist(2026, 12, 14, 15, 14, 58).isoformat()
    assert trade.observation_age_seconds == pytest.approx(2.0)
    assert summary.ledger_integrity_verified is True
    assert summary.risk_audit_verified is True
    assert summary.authority_audit_verified is True


def test_watchdog_B_feed_disconnect_at_1514_marks_unresolved_no_stale_fill(tmp_path: Path) -> None:
    """Test B (replaces old Item 8 failure test): Disconnect at 15:14:30 -> watchdog triggers at 15:15:00, marks UNRESOLVED_EOD_POSITION."""
    import threading

    clock = _FakeClock(_ist(2026, 12, 14, 15, 14, 30))
    stream_done = threading.Event()

    class _Disconnect1514Adapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            on_tick(
                TickEvent(
                    symbol=symbols[0],
                    timestamp_ist=_ist(2026, 12, 14, 15, 14, 30),
                    ltp=1310.0,
                    volume_delta=100,
                    provider=self.provider_name,
                )
            )
            # Feed disconnects at 15:14:30; clock reaches 15:15:00 (observation age = 30s > 5s)
            clock.set(_ist(2026, 12, 14, 15, 15, 0))
            stream_done.wait(timeout=1.5)

        def stop(self) -> None:
            stream_done.set()

    out_dir = tmp_path / "test_b"
    runner = LivePaperTradingRunner(
        adapter=_Disconnect1514Adapter(),
        output_dir=out_dir,
        config=LivePaperConfig(
            initial_capital_inr=50_000.0,
            strategy_profile="ORB_BREAKOUT",
            eod_max_observation_age_seconds=5.0,
            watchdog_poll_interval_seconds=0.01,
        ),
        now_fn=clock.now,
        enable_watchdogs=True,
    )
    _seed_open_long(runner)

    def _release_once_triggered() -> None:
        for _ in range(200):
            if runner._eod_watchdog_triggered:
                stream_done.set()
                return
            __import__("time").sleep(0.005)
        stream_done.set()

    releaser = threading.Thread(target=_release_once_triggered, daemon=True)
    releaser.start()
    summary = runner.run(["RELIANCE"])
    releaser.join(timeout=1.0)

    # Watchdog triggered, did NOT fabricate a stale fill, marked UNRESOLVED_EOD_POSITION
    assert summary.eod_watchdog_triggered is True
    assert summary.eod_square_off_status == "EOD_SQUARE_OFF_INCOMPLETE"
    assert summary.session_status == "EOD_SQUARE_OFF_INCOMPLETE"
    assert summary.session_interrupted is True
    assert summary.eod_positions_closed == 0
    assert summary.eod_positions_unresolved == 1
    assert len(summary.trades) == 0
    assert runner.portfolio.positions.get_position("RELIANCE") is not None
    assert len(summary.unresolved_position_details) == 1
    u = summary.unresolved_position_details[0]
    assert u["status"] == "UNRESOLVED_EOD_POSITION"
    assert u["quantity"] == 10
    assert u["last_valid_market_price"] == pytest.approx(1310.0)
    assert u["last_valid_market_observation_timestamp"] == _ist(2026, 12, 14, 15, 14, 30).isoformat()

    # Checkpoint persisted with unresolved position
    ckpt = json.loads((out_dir / "session_checkpoint.json").read_text(encoding="utf-8"))
    assert len(ckpt["unresolved_eod_positions"]) == 1
    assert ckpt["unresolved_eod_positions"][0]["status"] == "UNRESOLVED_EOD_POSITION"
    assert ckpt["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"


def test_watchdog_C_disconnect_at_151459_fresh_observation_closes_cleanly(tmp_path: Path) -> None:
    """Test C / Failure Injection #3: Disconnect at 15:14:59 (1s old at 15:15:00) -> governed paper simulation exit."""
    from trader.timing.live_paper_runner import PAPER_SIMULATION_SOURCE_NOTE

    clock = _FakeClock(_ist(2026, 12, 14, 15, 14, 59))

    class _NoopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            return None

        def stop(self) -> None:
            return None

    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "test_c",
        config=LivePaperConfig(initial_capital_inr=50_000.0, eod_max_observation_age_seconds=5.0),
        now_fn=clock.now,
        enable_watchdogs=False,
    )
    _seed_open_long(runner)
    runner._handle_tick(
        TickEvent(
            symbol="RELIANCE",
            timestamp_ist=_ist(2026, 12, 14, 15, 14, 59),
            ltp=1315.25,
            volume_delta=50,
            provider="upstox_v3",
        )
    )
    res = runner.enforce_eod_square_off(
        trigger_source="INDEPENDENT_1515_WATCHDOG",
        trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0),
    )
    assert res["eod_square_off_status"] == "COMPLETED"
    assert res["eod_positions_closed"] == 1
    assert len(runner._trades) == 1
    tr = runner._trades[0]
    assert tr.exit_reason == "EOD_SQUARE_OFF"
    assert tr.exit_price == pytest.approx(1315.25)
    assert tr.observation_age_seconds == pytest.approx(1.0)
    assert tr.execution_simulation_note == PAPER_SIMULATION_SOURCE_NOTE
    assert tr.watchdog_trigger_time_ist == _ist(2026, 12, 14, 15, 15, 0).isoformat()


def test_watchdog_D_and_E_stale_and_missing_observations_never_fabricate_exit(tmp_path: Path) -> None:
    """Tests D & E: Stale observation (> max age) and missing observation both stay UNRESOLVED_EOD_POSITION."""

    class _NoopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            return None

        def stop(self) -> None:
            return None

    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "test_de",
        config=LivePaperConfig(initial_capital_inr=100_000.0, eod_max_observation_age_seconds=5.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    # Seed RELIANCE (will have stale 15:14:40 tick -> 20s old) and TCS (zero ticks in session)
    _seed_open_long(runner, symbol="RELIANCE", qty=5, entry_px=1300.0)
    _seed_open_long(runner, symbol="TCS", qty=2, entry_px=3500.0)
    runner._handle_tick(
        TickEvent(
            symbol="RELIANCE",
            timestamp_ist=_ist(2026, 12, 14, 15, 14, 40),
            ltp=1305.0,
            volume_delta=10,
            provider="upstox_v3",
        )
    )

    res = runner.enforce_eod_square_off(
        trigger_source="INDEPENDENT_1515_WATCHDOG",
        trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0),
    )
    assert res["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"
    assert res["eod_positions_closed"] == 0
    assert res["eod_positions_unresolved"] == 2
    assert len(runner._trades) == 0
    assert runner.portfolio.positions.get_position("RELIANCE") is not None
    assert runner.portfolio.positions.get_position("TCS") is not None
    assert runner._unresolved_eod_positions["RELIANCE"]["reason"].startswith("STALE_MARKET_OBSERVATION")
    assert runner._unresolved_eod_positions["TCS"]["reason"] == "NO_MARKET_OBSERVATION"
    assert runner._unresolved_eod_positions["TCS"]["last_valid_market_price"] is None


def test_watchdog_F_and_G_duplicate_invocation_concurrency_and_delayed_tick_after_1515(tmp_path: Path) -> None:
    """Tests F & G + Failure Injection #7/#8/#9: Duplicate watchdog calls, concurrent tick/watchdog, delayed tick post-15:15."""
    import threading

    class _NoopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            return None

        def stop(self) -> None:
            return None

    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "test_fg",
        config=LivePaperConfig(initial_capital_inr=50_000.0, eod_max_observation_age_seconds=5.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_open_long(runner)
    runner._handle_tick(
        TickEvent(
            symbol="RELIANCE",
            timestamp_ist=_ist(2026, 12, 14, 15, 14, 59),
            ltp=1320.0,
            volume_delta=100,
            provider="upstox_v3",
        )
    )

    barrier = threading.Barrier(4)
    results: list[dict[str, Any]] = []

    def _call_watchdog() -> None:
        barrier.wait()
        results.append(
            runner.enforce_eod_square_off(
                trigger_source="CONCURRENT_WATCHDOG",
                trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0),
            )
        )

    def _send_delayed_tick() -> None:
        barrier.wait()
        runner._handle_tick(
            TickEvent(
                symbol="RELIANCE",
                timestamp_ist=_ist(2026, 12, 14, 15, 15, 10),
                ltp=1322.0,
                volume_delta=50,
                provider="upstox_v3",
            )
        )

    threads = [
        threading.Thread(target=_call_watchdog),
        threading.Thread(target=_call_watchdog),
        threading.Thread(target=_call_watchdog),
        threading.Thread(target=_send_delayed_tick),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)

    # Either one of the 3 watchdog threads won the race (1) OR the delayed-tick 15:15 bar close won first (0).
    # In all interleavings: EOD enforced exactly once, 1 trade total, 0 open positions, valid ledger.
    assert sum(1 for r in results if not r["already_enforced"]) in (0, 1)
    assert runner.enforce_eod_square_off(
        trigger_source="DUPLICATE_FOLLOWUP",
        trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 1),
    )["already_enforced"] is True
    assert len(runner._trades) == 1
    assert len(runner.portfolio.positions) == 0
    ledger_ok, _ = runner.portfolio.verify_ledger_integrity()
    assert ledger_ok is True


def test_watchdog_H_and_J_restart_and_hard_crash_recovery_block_new_session(tmp_path: Path) -> None:
    """Tests H & J: Restart after unresolved EOD position or hard crash blocks new session and preserves checkpoint."""
    from trader.timing.live_paper_runner import UnresolvedEODPositionError

    out_dir = tmp_path / "test_hj"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Simulate hard crash (SIGKILL / power loss) leaving an open position in session_checkpoint.json
    crashed_ckpt = {
        "schema_version": "live_paper_runner_checkpoint_v2",
        "session_date": "2026-12-14",
        "provider": "upstox",
        "interrupted": True,
        "trade_count": 0,
        "cash_inr": 37000.0,
        "executed_signal_keys": [],
        "open_positions": {
            "NSE:RELIANCE": {
                "symbol": "RELIANCE",
                "side": "LONG",
                "quantity": 10,
                "entry_price": 1300.0,
                "stop_loss": 1280.0,
                "target": 1350.0,
            }
        },
        "unresolved_eod_positions": [
            {
                "symbol": "RELIANCE",
                "status": "UNRESOLVED_EOD_POSITION",
                "side": "LONG",
                "quantity": 10,
                "entry_price": 1300.0,
                "reason": "STALE_MARKET_OBSERVATION",
            }
        ],
        "eod_square_off_status": "EOD_SQUARE_OFF_INCOMPLETE",
    }
    ckpt_file = out_dir / "session_checkpoint.json"
    original_text = json.dumps(crashed_ckpt, indent=2)
    ckpt_file.write_text(original_text, encoding="utf-8")

    class _NoopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            return None

        def stop(self) -> None:
            return None

    restarted = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        config=LivePaperConfig(initial_capital_inr=50_000.0),
    )
    assert len(restarted._startup_unresolved_positions) == 1
    assert restarted._startup_unresolved_positions[0]["symbol"] == "RELIANCE"

    # Attempting to silently start a new session MUST fail closed
    with pytest.raises(UnresolvedEODPositionError, match="RELIANCE"):
        restarted.run(["RELIANCE"])

    # Original checkpoint evidence must be preserved untouched (never deleted or overwritten)
    assert ckpt_file.read_text(encoding="utf-8") == original_text


def test_watchdog_I_separate_1531_adapter_shutdown_no_duplicate_exit(tmp_path: Path) -> None:
    """Test I: 15:15 square-off runs first, then 15:31 adapter shutdown stops feed with zero duplicate exits."""
    import threading

    clock = _FakeClock(_ist(2026, 12, 14, 15, 14, 59))
    adapter_stopped = threading.Event()

    class _TimedShutdownAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            on_tick(
                TickEvent(
                    symbol=symbols[0],
                    timestamp_ist=_ist(2026, 12, 14, 15, 14, 59),
                    ltp=1318.0,
                    volume_delta=100,
                    provider=self.provider_name,
                )
            )
            clock.set(_ist(2026, 12, 14, 15, 15, 0))
            adapter_stopped.wait(timeout=2.0)

        def stop(self) -> None:
            adapter_stopped.set()

    runner = LivePaperTradingRunner(
        adapter=_TimedShutdownAdapter(),
        output_dir=tmp_path / "test_i",
        config=LivePaperConfig(
            initial_capital_inr=50_000.0,
            eod_max_observation_age_seconds=5.0,
            watchdog_poll_interval_seconds=0.01,
        ),
        now_fn=clock.now,
        enable_watchdogs=True,
    )
    _seed_open_long(runner)

    def _advance_to_1531_after_squareoff() -> None:
        for _ in range(200):
            if runner._eod_watchdog_triggered:
                clock.set(_ist(2026, 12, 14, 15, 31, 0))
                return
            __import__("time").sleep(0.005)
        adapter_stopped.set()

    advancer = threading.Thread(target=_advance_to_1531_after_squareoff, daemon=True)
    advancer.start()
    summary = runner.run(["RELIANCE"])
    advancer.join(timeout=1.0)

    assert adapter_stopped.is_set() is True
    assert summary.eod_watchdog_triggered is True
    assert summary.eod_watchdog_triggered_at_ist == _ist(2026, 12, 14, 15, 15, 0).isoformat()
    assert summary.adapter_stopped_at_ist == _ist(2026, 12, 14, 15, 31, 0).isoformat()
    assert summary.eod_square_off_status == "COMPLETED"
    assert summary.eod_positions_closed == 1
    assert len(summary.trades) == 1
    assert summary.trades[0].exit_reason == "EOD_SQUARE_OFF"
    assert summary.adapter_stop_status == "STOPPED"
    assert summary.adapter_stop_error is None


# ---------------------------------------------------------------------------
# 12. Final Recovery Fail-Closed Remediation Tests (Findings 1–4)
# ---------------------------------------------------------------------------


def _write_unresolved_checkpoint(out_dir: Path, positions: list[tuple[str, int]]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    open_pos = {
        f"NSE:{sym}": {
            "symbol": sym,
            "side": "LONG",
            "quantity": qty,
            "entry_price": 1300.0,
            "stop_loss": 1280.0,
            "target": 1350.0,
        }
        for sym, qty in positions
    }
    unresolved = [
        {
            "symbol": sym,
            "status": "UNRESOLVED_EOD_POSITION",
            "side": "LONG",
            "quantity": qty,
            "entry_price": 1300.0,
            "reason": "STALE_MARKET_OBSERVATION",
        }
        for sym, qty in positions
    ]
    ckpt_path = out_dir / "session_checkpoint.json"
    ckpt_path.write_text(
        json.dumps(
            {
                "schema_version": "live_paper_runner_checkpoint_v2",
                "session_date": "2026-12-14",
                "provider": "upstox_v3",
                "interrupted": True,
                "trade_count": 0,
                "cash_inr": 37000.0,
                "executed_signal_keys": [],
                "open_positions": open_pos,
                "unresolved_eod_positions": unresolved,
                "eod_square_off_status": "EOD_SQUARE_OFF_INCOMPLETE",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return ckpt_path


def test_remed_1_no_boolean_bypass_and_explicit_reconciliation_validation(tmp_path: Path) -> None:
    """Finding 1: Boolean bypass removed; explicit reconciliation must match every symbol & exact quantity."""
    import inspect
    from trader.timing.live_paper_runner import (
        RECONCILIATION_SCHEMA_VERSION,
        UnresolvedEODPositionError,
    )

    # 1. Confirm allow_unresolved_recovery Boolean bypass does NOT exist on LivePaperTradingRunner.__init__
    sig = inspect.signature(LivePaperTradingRunner.__init__)
    assert "allow_unresolved_recovery" not in sig.parameters

    class _NoopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            return None

        def stop(self) -> None:
            return None

    out_dir = tmp_path / "reconcile_case"
    ckpt_file = _write_unresolved_checkpoint(out_dir, [("RELIANCE", 10), ("TCS", 4)])
    original_ckpt_text = ckpt_file.read_text(encoding="utf-8")

    # Passing allow_unresolved_recovery=True MUST raise TypeError (parameter removed)
    with pytest.raises(TypeError):
        LivePaperTradingRunner(  # type: ignore[call-arg]
            adapter=_NoopAdapter(),
            output_dir=out_dir,
            allow_unresolved_recovery=True,
        )

    # 2. Ordinary startup fails closed without reconciliation record
    runner_default = LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=out_dir, enable_watchdogs=False)
    with pytest.raises(UnresolvedEODPositionError):
        runner_default.run(["RELIANCE"])
    assert ckpt_file.read_text(encoding="utf-8") == original_ckpt_text

    # 3. Incomplete reconciliation (missing TCS) -> rejected
    incomplete_rec = {
        "schema_version": RECONCILIATION_SCHEMA_VERSION,
        "operator_id": "local_operator_ram",
        "reconciled_at_ist": _ist(2026, 12, 15, 8, 30, 0).isoformat(),
        "reason": "Reviewed unresolved EOD exposure after Monday disconnect",
        "positions": [
            {"symbol": "RELIANCE", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ],
    }
    runner_inc = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=incomplete_rec,
    )
    with pytest.raises(UnresolvedEODPositionError, match="RECONCILIATION_INCOMPLETE"):
        runner_inc.run(["RELIANCE"])

    # 4. Mismatched quantity (TCS qty 3 != 4) -> rejected
    mismatch_rec = {
        **incomplete_rec,
        "positions": [
            {"symbol": "RELIANCE", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 3, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ],
    }
    runner_mis = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=mismatch_rec,
    )
    with pytest.raises(UnresolvedEODPositionError, match="RECONCILIATION_MISMATCH"):
        runner_mis.run(["RELIANCE"])

    # 5. Missing operator_id -> rejected
    no_op_rec = {**mismatch_rec, "operator_id": "   "}
    runner_noop = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=no_op_rec,
    )
    with pytest.raises(UnresolvedEODPositionError, match="operator_id"):
        runner_noop.run(["RELIANCE"])

    # 6. Complete, exact matching reconciliation -> accepted, preserves original checkpoint archive, NO fabricated fills
    valid_rec = {
        "schema_version": RECONCILIATION_SCHEMA_VERSION,
        "operator_id": "local_operator_ram",
        "reconciled_at_ist": _ist(2026, 12, 15, 8, 35, 0).isoformat(),
        "reason": "Verified paper-only unresolved positions from 2026-12-14 disconnect; cleared for fresh session",
        "positions": [
            {"symbol": "RELIANCE", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 4, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ],
    }
    runner_ok = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=valid_rec,
    )
    summary = runner_ok.run(["RELIANCE"])
    assert len(summary.trades) == 0  # Zero fabricated fills or synthetic paper exits
    assert ckpt_file.read_text(encoding="utf-8") == original_ckpt_text  # Original checkpoint preserved
    archives = list((out_dir / "reconciled_checkpoints").glob("session_checkpoint_*.json"))
    assert len(archives) == 1
    assert archives[0].read_text(encoding="utf-8") == original_ckpt_text
    audit_lines = (out_dir / "reconciliation_audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(audit_lines) == 1
    audit_rec = json.loads(audit_lines[0])
    assert audit_rec["operator_id"] == "local_operator_ram"
    assert audit_rec["reconciliation_outcome"] == "ACCEPTED_NO_FABRICATED_FILL"
    assert {p["symbol"]: p["quantity"] for p in audit_rec["positions"]} == {"RELIANCE": 10, "TCS": 4}


def test_remed_2_corrupt_truncated_unsupported_unreadable_and_valid_empty_checkpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 2: Corrupt, truncated, unsupported-schema, and unreadable checkpoints fail closed without modifying file."""
    from trader.timing.autonomous_session_controller import CorruptCheckpointError

    class _NoopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            return None

        def stop(self) -> None:
            return None

    # A. Malformed JSON -> CorruptCheckpointError (both controller & runner), file untouched
    d_mal = tmp_path / "malformed"
    d_mal.mkdir()
    p_mal = d_mal / "session_checkpoint.json"
    p_mal.write_text("{bad json", encoding="utf-8")
    ctrl_mal = AutonomousLongOnlySessionController(
        session_date=date(2026, 12, 14), provider="upstox", symbols=("RELIANCE",), output_dir=d_mal
    )
    with pytest.raises(CorruptCheckpointError) as exc_mal:
        ctrl_mal.load_latest_checkpoint()
    assert exc_mal.value.category == "CHECKPOINT_MALFORMED_JSON"
    assert str(p_mal) in str(exc_mal.value)
    assert p_mal.read_text(encoding="utf-8") == "{bad json"
    with pytest.raises(CorruptCheckpointError):
        LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=d_mal, enable_watchdogs=False)

    # B. Truncated / empty file -> CorruptCheckpointError
    d_trunc = tmp_path / "truncated"
    d_trunc.mkdir()
    p_trunc = d_trunc / "session_checkpoint.json"
    p_trunc.write_text("", encoding="utf-8")
    with pytest.raises(CorruptCheckpointError) as exc_trunc:
        LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=d_trunc, enable_watchdogs=False)
    assert exc_trunc.value.category == "CHECKPOINT_MALFORMED_JSON"
    assert p_trunc.read_text(encoding="utf-8") == ""

    # C. Unsupported schema -> CorruptCheckpointError
    d_unsup = tmp_path / "unsupported"
    d_unsup.mkdir()
    p_unsup = d_unsup / "session_checkpoint.json"
    raw_unsup = json.dumps({"schema_version": "unknown_future_v99", "open_positions": {}})
    p_unsup.write_text(raw_unsup, encoding="utf-8")
    with pytest.raises(CorruptCheckpointError) as exc_unsup:
        LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=d_unsup, enable_watchdogs=False)
    assert exc_unsup.value.category == "CHECKPOINT_UNSUPPORTED_SCHEMA"
    assert p_unsup.read_text(encoding="utf-8") == raw_unsup

    # D. Permission / read error -> CorruptCheckpointError (safe category, no secret exposure)
    d_perm = tmp_path / "perm_err"
    d_perm.mkdir()
    p_perm = d_perm / "session_checkpoint.json"
    p_perm.write_text('{"schema_version": "live_paper_runner_checkpoint_v2"}', encoding="utf-8")
    orig_read_text = Path.read_text

    def _boom_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == p_perm:
            raise PermissionError("access denied")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _boom_read_text)
    with pytest.raises(CorruptCheckpointError) as exc_perm:
        LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=d_perm, enable_watchdogs=False)
    assert exc_perm.value.category == "CHECKPOINT_READ_ERROR"
    assert "PermissionError" in str(exc_perm.value)
    monkeypatch.undo()

    # E. Valid empty checkpoint (valid schema, zero open/unresolved positions) -> succeeds cleanly
    d_valid = tmp_path / "valid_empty"
    d_valid.mkdir()
    (d_valid / "session_checkpoint.json").write_text(
        json.dumps(
            {
                "schema_version": "live_paper_runner_checkpoint_v2",
                "session_date": "2026-12-14",
                "provider": "upstox_v3",
                "interrupted": False,
                "trade_count": 0,
                "cash_inr": 50000.0,
                "executed_signal_keys": [],
                "open_positions": {},
                "unresolved_eod_positions": [],
                "eod_square_off_status": "NOT_TRIGGERED",
            }
        ),
        encoding="utf-8",
    )
    runner_valid = LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=d_valid, enable_watchdogs=False)
    assert runner_valid._startup_unresolved_positions == []
    summary = runner_valid.run(["RELIANCE"])
    assert summary.session_status == "COMPLETED"


def test_remed_3_checkpoint_persistence_failure_observable_and_retry_no_duplicate_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 3: Checkpoint persistence failure transitions to EOD_CHECKPOINT_PERSISTENCE_FAILED; retry recovers with 0 duplicate exits."""

    class _NoopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            return None

        def stop(self) -> None:
            return None

    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "persist_fail",
        config=LivePaperConfig(
            initial_capital_inr=50_000.0,
            eod_max_observation_age_seconds=5.0,
            eod_persistence_max_retries=2,
        ),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_open_long(runner)
    runner._handle_tick(
        TickEvent(
            symbol="RELIANCE",
            timestamp_ist=_ist(2026, 12, 14, 15, 14, 59),
            ltp=1316.0,
            volume_delta=100,
            provider="upstox_v3",
        )
    )

    # Inject persistent disk error for all retries in first enforcement call
    persist_attempts = 0
    orig_persist = runner._persist_runner_checkpoint

    def _failing_persist() -> Path:
        nonlocal persist_attempts
        persist_attempts += 1
        raise OSError("disk full")

    monkeypatch.setattr(runner, "_persist_runner_checkpoint", _failing_persist)

    res_fail = runner.enforce_eod_square_off(
        trigger_source="INDEPENDENT_1515_WATCHDOG",
        trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0),
    )
    assert persist_attempts == 2  # Bounded retry executed
    assert res_fail["eod_square_off_status"] == "EOD_CHECKPOINT_PERSISTENCE_FAILED"
    assert res_fail["eod_checkpoint_persisted"] is False
    assert res_fail["eod_persistence_error"] == "OSError"
    assert runner._eod_entries_blocked is True
    assert len(runner._trades) == 1  # Exit happened once

    # Now restore disk persistence and retry enforce_eod_square_off -> recovers to COMPLETED with ZERO duplicate exits
    monkeypatch.setattr(runner, "_persist_runner_checkpoint", orig_persist)
    res_recover = runner.enforce_eod_square_off(
        trigger_source="INDEPENDENT_1515_WATCHDOG_RETRY",
        trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 1),
    )
    assert res_recover["eod_square_off_status"] == "COMPLETED"
    assert res_recover["eod_checkpoint_persisted"] is True
    assert res_recover["eod_persistence_error"] is None
    assert len(runner._trades) == 1  # Still exactly 1 exit (zero duplicates!)

    # Verify session summary also surfaces EOD_CHECKPOINT_PERSISTENCE_FAILED when failure persists through finally
    runner2 = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "persist_fail_summary",
        config=LivePaperConfig(initial_capital_inr=50_000.0, eod_persistence_max_retries=1),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_open_long(runner2)
    monkeypatch.setattr(runner2, "_persist_runner_checkpoint", _failing_persist)
    runner2.enforce_eod_square_off(
        trigger_source="INDEPENDENT_1515_WATCHDOG",
        trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0),
    )
    summary2 = runner2.run(["RELIANCE"])
    assert summary2.eod_square_off_status == "EOD_CHECKPOINT_PERSISTENCE_FAILED"
    assert summary2.session_status == "EOD_CHECKPOINT_PERSISTENCE_FAILED"
    assert summary2.eod_checkpoint_persisted is False
    assert summary2.eod_persistence_error == "OSError"
    assert summary2.session_interrupted is True
    assert len(summary2.trades) == 0  # Stale/missing observation never fabricated a fill
    assert runner2.portfolio.positions.get_position("RELIANCE") is not None  # Open quantity preserved


def test_remed_4_adapter_shutdown_failure_telemetry_never_claims_stopped(tmp_path: Path) -> None:
    """Finding 4: When adapter.stop() raises, adapter_stopped_at_ist stays None and STOP_FAILED is reported."""
    import threading

    clock = _FakeClock(_ist(2026, 12, 14, 15, 14, 59))
    release_stream = threading.Event()
    stop_called = threading.Event()

    class _FailingStopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            on_tick(
                TickEvent(
                    symbol=symbols[0],
                    timestamp_ist=_ist(2026, 12, 14, 15, 14, 59),
                    ltp=1319.0,
                    volume_delta=100,
                    provider=self.provider_name,
                )
            )
            clock.set(_ist(2026, 12, 14, 15, 15, 0))
            release_stream.wait(timeout=2.0)

        def stop(self) -> None:
            stop_called.set()
            raise RuntimeError("transport_close_failed")

    runner = LivePaperTradingRunner(
        adapter=_FailingStopAdapter(),
        output_dir=tmp_path / "adapter_stop_fail",
        config=LivePaperConfig(
            initial_capital_inr=50_000.0,
            eod_max_observation_age_seconds=5.0,
            watchdog_poll_interval_seconds=0.01,
        ),
        now_fn=clock.now,
        enable_watchdogs=True,
    )
    _seed_open_long(runner)

    def _drive_clock_and_release() -> None:
        for _ in range(200):
            if runner._eod_watchdog_triggered:
                clock.set(_ist(2026, 12, 14, 15, 31, 0))
                break
            __import__("time").sleep(0.005)
        stop_called.wait(timeout=1.5)
        # Wait briefly for watchdog to record STOP_FAILED before ending stream
        for _ in range(100):
            if runner._adapter_stop_status == "STOP_FAILED":
                break
            __import__("time").sleep(0.005)
        release_stream.set()

    driver = threading.Thread(target=_drive_clock_and_release, daemon=True)
    driver.start()
    summary = runner.run(["RELIANCE"])
    driver.join(timeout=1.0)

    # Independent 15:15 square-off STILL succeeded cleanly
    assert summary.eod_watchdog_triggered is True
    assert summary.eod_square_off_status == "COMPLETED"
    assert summary.eod_positions_closed == 1
    assert len(summary.trades) == 1

    # Adapter stop failure accurately reported (NEVER claims adapter stopped!)
    assert summary.adapter_stop_attempted_at_ist == _ist(2026, 12, 14, 15, 31, 0).isoformat()
    assert summary.adapter_stopped_at_ist is None
    assert summary.adapter_stop_status == "STOP_FAILED"
    assert summary.adapter_stop_error == "RuntimeError"




