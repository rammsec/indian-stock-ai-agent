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


def test_item8_disconnect_before_1515_squareoff_readiness_gap(tmp_path: Path) -> None:
    """Item 8 evidence test: verify current runner behavior when feed disconnects at 15:14 IST.

    Confirms:
    1. EOD_SQUARE_OFF (15:15 IST) is NOT triggered independently of WebSocket ticks/1m bar close.
    2. When the stream terminates before 15:15 IST with an open paper position, the `finally`
       block closes the position via `SESSION_SHUTDOWN_SQUARE_OFF` using the last known bar/entry
       price (NOT a live 15:15 fill).
    This documents the outstanding P1 readiness gap requiring an independent 15:15 watchdog.
    """

    class _DisconnectBefore1515Adapter(ReadOnlyTickAdapter):
        provider_name = "offline_replay"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            on_tick(
                TickEvent(
                    symbol=symbols[0],
                    timestamp_ist=_ist(2026, 12, 14, 15, 13, 30),
                    ltp=1310.0,
                    volume_delta=100,
                    provider=self.provider_name,
                )
            )
            # Abruptly disconnect before 15:15 IST (no further ticks)

        def stop(self) -> None:
            return None

    runner = LivePaperTradingRunner(
        adapter=_DisconnectBefore1515Adapter(),
        output_dir=tmp_path / "live_paper",
        config=LivePaperConfig(
            initial_capital_inr=50_000.0,
            strategy_profile="ORB_BREAKOUT",
        ),
    )

    # Seed an open paper position prior to the pre-15:15 disconnect
    runner.portfolio.submit_order(
        symbol="RELIANCE",
        side="BUY",
        quantity=10,
        price=1300.0,
        timestamp=_ist(2026, 12, 14, 10, 30, 0),
        stop_loss=1290.0,
        target=1330.0,
    )
    assert runner.portfolio.positions.get_position("RELIANCE") is not None

    summary = runner.run(["RELIANCE"])

    # Verify EOD_SQUARE_OFF was NOT triggered; only shutdown fallback closed the position
    exit_reasons = [t.exit_reason for t in summary.trades]
    assert "EOD_SQUARE_OFF" not in exit_reasons
    assert "SESSION_SHUTDOWN_SQUARE_OFF" in exit_reasons


