"""Comprehensive Deterministic Test Suite for Upstox Market Data Feed V3 Integration.

Covers all Phase 9 requirements with mock market data (zero dependency on live market hours):
- Safety invariants (TRADING_MODE=PAPER, LIVE_ORDERS_ENABLED=false, read-only URL allowlist)
- Authentication success / failure / invalid & expired tokens / secret redaction
- Official NSE instrument master parsing & dynamic resolution for the 5-stock universe
- MarketDataFeedV3 protobuf encoding & decoding (fullFeed, ltpc, market_info, corrupt bytes)
- WebSocket disconnect / reconnect with exponential backoff & fresh authorize URI
- Heartbeat / stale-data detection & graceful shutdown
- Duplicate & out-of-order ticks, missing ticks (no artificial candles)
- 1m / 5m / 15m candle aggregation, monotonic volume delta, IST session boundaries
- Incomplete candle tagging (RECONNECT_GAP, PARTIAL_SHUTDOWN) & no duplicate emission
- End-to-end BharatAlpha integration (LivePaperTradingRunner, PaperFeedSignalSession, CLI)
"""

from __future__ import annotations

import asyncio
import gzip
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from trader.authority.instructions import AuthorityInstruction, AuthoritySource, PermissionType
from trader.config import IST_TZ
from trader.data.tick_recorder import ReadOnlyNseTickRecorder
from trader.data.upstox import (
    BHARATALPHA_INITIAL_UNIVERSE,
    LIVE_ORDERS_ENABLED,
    TRADING_MODE,
    NormalizedUpstoxTick,
    UpstoxAuthClient,
    UpstoxAuthError,
    UpstoxCandle,
    UpstoxCandleAggregator,
    UpstoxCollectorConfig,
    UpstoxCredentials,
    UpstoxCredentialsMissingError,
    UpstoxInstrumentMaster,
    UpstoxInstrumentResolutionError,
    UpstoxMarketDataCollector,
    UpstoxProtobufDecodeError,
    UpstoxReadOnlyMarketFeed,
    UpstoxReadOnlyTickAdapter,
    UpstoxSafetyViolationError,
    UpstoxTokenExpiredError,
    assert_read_only_upstox_url,
    assert_upstox_paper_only,
    build_subscription_payload,
    compute_backoff_delay,
    decode_feed_response_bytes,
    encode_feed_response_dict,
    normalize_feed_response,
    redact_sensitive_text,
)
from trader.intelligence.data_contract import ProvenanceTier
from trader.timing.live_paper_runner import LivePaperConfig, LivePaperTradingRunner
from trader.timing.paper_feed_session import PaperFeedSignalSession


# ---------------------------------------------------------------------------
# Fixtures & Deterministic Mock Helpers
# ---------------------------------------------------------------------------

SAMPLE_NSE_MASTER_RECORDS: list[dict[str, Any]] = [
    {
        "segment": "NSE_EQ",
        "exchange": "NSE",
        "instrument_type": "EQ",
        "trading_symbol": "RELIANCE",
        "instrument_key": "NSE_EQ|INE002A01018",
        "isin": "INE002A01018",
        "name": "RELIANCE INDUSTRIES LTD",
        "exchange_token": "2885",
        "lot_size": 1,
        "tick_size": 0.05,
        "security_type": "NORMAL",
    },
    {
        "segment": "NSE_EQ",
        "exchange": "NSE",
        "instrument_type": "EQ",
        "trading_symbol": "TCS",
        "instrument_key": "NSE_EQ|INE467B01029",
        "isin": "INE467B01029",
        "name": "TATA CONSULTANCY SERV LT",
        "exchange_token": "11536",
        "lot_size": 1,
        "tick_size": 0.05,
        "security_type": "NORMAL",
    },
    {
        "segment": "NSE_EQ",
        "exchange": "NSE",
        "instrument_type": "EQ",
        "trading_symbol": "ITC",
        "instrument_key": "NSE_EQ|INE154A01025",
        "isin": "INE154A01025",
        "name": "ITC LTD",
        "exchange_token": "1660",
        "lot_size": 1,
        "tick_size": 0.05,
        "security_type": "NORMAL",
    },
    {
        "segment": "NSE_EQ",
        "exchange": "NSE",
        "instrument_type": "EQ",
        "trading_symbol": "TATAELXSI",
        "instrument_key": "NSE_EQ|INE670A01012",
        "isin": "INE670A01012",
        "name": "TATA ELXSI LIMITED",
        "exchange_token": "3411",
        "lot_size": 1,
        "tick_size": 0.05,
        "security_type": "NORMAL",
    },
    {
        "segment": "NSE_EQ",
        "exchange": "NSE",
        "instrument_type": "EQ",
        "trading_symbol": "BIRLACABLE",
        "instrument_key": "NSE_EQ|INE800A01015",
        "isin": "INE800A01015",
        "name": "BIRLA CABLE LIMITED",
        "exchange_token": "21034",
        "lot_size": 1,
        "tick_size": 0.05,
        "security_type": "NORMAL",
    },
    # Non-EQ / F&O distractors that must be ignored by NSE_EQ EQ filter
    {
        "segment": "NSE_FO",
        "exchange": "NSE",
        "instrument_type": "FUT",
        "trading_symbol": "RELIANCE",
        "instrument_key": "NSE_FO|99999",
        "isin": "",
        "name": "RELIANCE FUT",
        "exchange_token": "99999",
    },
    {
        "segment": "NSE_EQ",
        "exchange": "NSE",
        "instrument_type": "BE",
        "trading_symbol": "RELIANCE",
        "instrument_key": "NSE_EQ|INE002A01018_BE",
        "isin": "INE002A01018",
        "name": "RELIANCE BE",
        "exchange_token": "2886",
    },
]


def _ist(y: int, m: int, d: int, hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, ss, tzinfo=IST_TZ)


def _ts_ms(dt: datetime) -> str:
    return str(int(dt.timestamp() * 1000))


def _make_full_feed_bytes(
    instrument_key: str,
    ltp: float,
    ltt_ist: datetime,
    *,
    ltq: int = 10,
    vtt: int = 1000,
    cp: float = 1200.0,
    bid_p: float = 1249.9,
    ask_p: float = 1250.1,
    feed_type: str = "live_feed",
) -> bytes:
    payload = {
        "type": feed_type,
        "currentTs": _ts_ms(ltt_ist),
        "feeds": {
            instrument_key: {
                "requestMode": "full_d5",
                "fullFeed": {
                    "marketFF": {
                        "ltpc": {
                            "ltp": ltp,
                            "ltt": _ts_ms(ltt_ist),
                            "ltq": str(ltq),
                            "cp": cp,
                        },
                        "marketLevel": {
                            "bidAskQuote": [
                                {"bidQ": "100", "bidP": bid_p, "askQ": "150", "askP": ask_p},
                                {"bidQ": "200", "bidP": bid_p - 0.1, "askQ": "250", "askP": ask_p + 0.1},
                            ]
                        },
                        "marketOHLC": {
                            "ohlc": [
                                {
                                    "interval": "1d",
                                    "open": cp + 2.0,
                                    "high": ltp + 5.0,
                                    "low": cp - 3.0,
                                    "close": ltp,
                                    "vol": str(vtt),
                                    "ts": _ts_ms(ltt_ist.replace(hour=9, minute=15, second=0)),
                                }
                            ]
                        },
                        "atp": ltp - 0.5,
                        "vtt": str(vtt),
                        "tbq": 10000.0,
                        "tsq": 9500.0,
                    }
                },
            }
        },
    }
    return encode_feed_response_dict(payload)


def _make_market_info_bytes(ts_ist: datetime) -> bytes:
    return encode_feed_response_dict(
        {
            "type": "market_info",
            "currentTs": _ts_ms(ts_ist),
            "marketInfo": {
                "segmentStatus": {
                    "NSE_EQ": "NORMAL_OPEN",
                    "BSE_EQ": "NORMAL_OPEN",
                }
            },
        }
    )


def _make_tick(
    symbol: str,
    ltt_ist: datetime,
    ltp: float,
    *,
    ltq: int = 10,
    cum_vol: int | None = None,
    instrument_key: str = "NSE_EQ|INE002A01018",
) -> NormalizedUpstoxTick:
    return NormalizedUpstoxTick(
        instrument_key=instrument_key,
        trading_symbol=symbol,
        ltp=ltp,
        ltq=ltq,
        ltt_ist=ltt_ist,
        cumulative_volume=cum_vol,
        volume_delta=ltq,
        exchange_ts_ist=ltt_ist,
        collector_receive_ts_ist=ltt_ist + timedelta(milliseconds=25),
    )


# ---------------------------------------------------------------------------
# 1. Safety Invariants & Secret Redaction
# ---------------------------------------------------------------------------


def test_safety_paper_only_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    assert TRADING_MODE == "PAPER"
    assert LIVE_ORDERS_ENABLED is False
    assert_upstox_paper_only()

    monkeypatch.setenv("TRADING_MODE", "LIVE")
    with pytest.raises(UpstoxSafetyViolationError):
        assert_upstox_paper_only()

    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("LIVE_ORDERS_ENABLED", "true")
    with pytest.raises(UpstoxSafetyViolationError):
        assert_upstox_paper_only()


def test_safety_url_allowlist_blocks_order_endpoints() -> None:
    assert_read_only_upstox_url("https://api.upstox.com/v2/user/profile")
    assert_read_only_upstox_url("https://api.upstox.com/v3/feed/market-data-feed/authorize")
    assert_read_only_upstox_url("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz")
    assert_read_only_upstox_url("wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds")

    for forbidden in (
        "https://api-hft.upstox.com/v2/order/place",
        "https://api.upstox.com/v2/order/place",
        "https://api.upstox.com/v3/order/gtt/place",
        "https://evil.example.com/v2/user/profile",
        "http://api.upstox.com/v2/user/profile",
    ):
        with pytest.raises(UpstoxSafetyViolationError):
            assert_read_only_upstox_url(forbidden)


def test_secret_redaction_and_credentials_repr() -> None:
    creds = UpstoxCredentials(
        api_key="super-secret-key-1234",
        api_secret="super-secret-value-5678",
        access_token="eyJhbGciOiJIUzI1NiJ9.secret-token-xyz",
    )
    rendered = f"{creds!r} {creds!s}"
    assert "super-secret-key-1234" not in rendered
    assert "super-secret-value-5678" not in rendered
    assert "secret-token-xyz" not in rendered

    redacted = redact_sensitive_text(
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret-token-xyz wss://x.upstox.com/feeds?code=one-time-secret",
        secrets=creds.secret_values,
    )
    assert "secret-token-xyz" not in redacted
    assert "one-time-secret" not in redacted
    assert "[REDACTED]" in redacted


# ---------------------------------------------------------------------------
# 2. Authentication Success, Failure, Invalid & Expired Tokens
# ---------------------------------------------------------------------------


def test_auth_missing_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("UPSTOX_API_KEY", "UPSTOX_API_SECRET", "UPSTOX_ACCESS_TOKEN", "UPSTOX_ANALYTICS_ACCESS_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(UpstoxCredentialsMissingError):
        UpstoxCredentials.from_env()


def test_auth_analytics_token_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UPSTOX_API_KEY", "k_test_1234")
    monkeypatch.setenv("UPSTOX_API_SECRET", "s_test_1234")
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", "daily_tok_1111")
    monkeypatch.setenv("UPSTOX_ANALYTICS_ACCESS_TOKEN", "analytics_tok_9999")
    creds = UpstoxCredentials.from_env()
    assert creds.access_token == "analytics_tok_9999"

    monkeypatch.delenv("UPSTOX_ACCESS_TOKEN", raising=False)
    creds2 = UpstoxCredentials.from_env()
    assert creds2.access_token == "analytics_tok_9999"


def test_auth_success_and_ws_authorize() -> None:
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_valid_1234")

    def fake_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        assert headers["Authorization"] == "Bearer tok_valid_1234"
        if url.endswith("/v2/user/profile"):
            return 200, {
                "status": "success",
                "data": {"user_id": "UP12345", "exchanges": ["NSE", "BSE"], "is_active": True},
            }
        if url.endswith("/v3/feed/market-data-feed/authorize"):
            return 200, {
                "status": "success",
                "data": {
                    "authorized_redirect_uri": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=1&code=abc"
                },
            }
        raise AssertionError(f"Unexpected URL: {url}")

    client = UpstoxAuthClient(credentials=creds, http_get_fn=fake_get)
    status = client.validate_token()
    assert status.authenticated is True
    assert status.user_id_masked == "UP***5"
    assert "NSE" in status.exchanges

    ws_uri = client.authorize_market_data_feed_v3()
    assert ws_uri.startswith("wss://wsfeeder-api.upstox.com/")


def test_auth_invalid_and_expired_token_handling() -> None:
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_expired_9999")

    def fake_401(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        return 401, {"status": "error", "errors": [{"errorCode": "UDAPI100050", "message": "Invalid token"}]}

    client = UpstoxAuthClient(credentials=creds, http_get_fn=fake_401)
    with pytest.raises(UpstoxTokenExpiredError) as exc_info:
        client.validate_token(raise_on_failure=True)
    assert "tok_expired_9999" not in str(exc_info.value)

    status = client.validate_token(raise_on_failure=False)
    assert status.authenticated is False
    assert status.error_code == "UDAPI100050"

    with pytest.raises(UpstoxTokenExpiredError):
        client.authorize_market_data_feed_v3()


def test_auth_server_failure() -> None:
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_valid_1234")

    def fake_500(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        return 500, {"status": "error"}

    client = UpstoxAuthClient(credentials=creds, http_get_fn=fake_500)
    with pytest.raises(UpstoxAuthError):
        client.validate_token(raise_on_failure=True)


def test_auth_analytics_token_udapi1221_fallback() -> None:
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="analytics_tok_valid")

    def fake_analytics_ok(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        if url.endswith("/v2/user/profile"):
            return 401, {"status": "error", "errors": [{"errorCode": "UDAPI1221", "message": "Not allowed"}]}
        if url.endswith("/v3/feed/market-data-feed/authorize"):
            return 200, {
                "status": "success",
                "data": {
                    "authorized_redirect_uri": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=1&code=abc"
                },
            }
        raise AssertionError(f"Unexpected URL: {url}")

    client = UpstoxAuthClient(credentials=creds, http_get_fn=fake_analytics_ok)
    status = client.validate_token(raise_on_failure=True)
    assert status.authenticated is True
    assert status.user_id_masked == "ANALYTICS_TOKEN"
    assert "NSE" in status.exchanges

    def fake_analytics_both_401(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        return 401, {"status": "error", "errors": [{"errorCode": "UDAPI1221", "message": "Invalid"}]}

    bad_client = UpstoxAuthClient(credentials=creds, http_get_fn=fake_analytics_both_401)
    with pytest.raises(UpstoxTokenExpiredError):
        bad_client.validate_token(raise_on_failure=True)
    bad_status = bad_client.validate_token(raise_on_failure=False)
    assert bad_status.authenticated is False


# ---------------------------------------------------------------------------
# 3. Official NSE Instrument Master Resolution
# ---------------------------------------------------------------------------


def test_instrument_master_dynamic_resolution_and_gzip_cache(tmp_path: Path) -> None:
    gz_payload = gzip.compress(json.dumps(SAMPLE_NSE_MASTER_RECORDS).encode("utf-8"))
    fetch_calls = 0

    def fake_fetch(url: str, timeout: float) -> bytes:
        nonlocal fetch_calls
        fetch_calls += 1
        return gz_payload

    cache_file = tmp_path / "NSE.json.gz"
    master = UpstoxInstrumentMaster(cache_path=cache_file, fetch_bytes_fn=fake_fetch)
    count = master.load()
    assert count == 5
    assert fetch_calls == 1
    assert cache_file.exists()

    resolved = master.resolve_universe(BHARATALPHA_INITIAL_UNIVERSE)
    assert set(resolved.keys()) == {"RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"}
    assert resolved["RELIANCE"].instrument_key == "NSE_EQ|INE002A01018"
    assert resolved["RELIANCE"].instrument_type == "EQ"
    assert resolved["BIRLACABLE"].instrument_key == "NSE_EQ|INE800A01015"

    # Supports NSE_EQ:SYMBOL syntax
    assert master.resolve_symbol("NSE_EQ:TCS").instrument_key == "NSE_EQ|INE467B01029"

    # Reverse lookup
    assert master.get_by_instrument_key("NSE_EQ|INE154A01025").trading_symbol == "ITC"

    # Reloading within TTL uses cache instead of network
    master2 = UpstoxInstrumentMaster(cache_path=cache_file, fetch_bytes_fn=fake_fetch)
    master2.load()
    assert fetch_calls == 1

    # Missing symbol fails closed (never guesses)
    with pytest.raises(UpstoxInstrumentResolutionError):
        master.resolve_symbol("NONEXISTENT_STOCK")

    # Non-NSE exchange prefix fails closed
    with pytest.raises(UpstoxInstrumentResolutionError):
        master.resolve_symbol("BSE_EQ:RELIANCE")


# ---------------------------------------------------------------------------
# 4. Protobuf V3 Decoding & Normalization
# ---------------------------------------------------------------------------


def test_protobuf_v3_decoding_full_market_info_and_corrupt() -> None:
    ts = _ist(2026, 12, 11, 10, 15, 30)
    raw = _make_full_feed_bytes("NSE_EQ|INE002A01018", 1285.5, ts, ltq=25, vtt=150000)
    decoded = decode_feed_response_bytes(raw)
    assert decoded["type"] == "live_feed"

    ticks = normalize_feed_response(
        decoded,
        {"NSE_EQ|INE002A01018": "RELIANCE"},
        collector_receive_ts_ist=ts + timedelta(milliseconds=50),
    )
    assert len(ticks) == 1
    t = ticks[0]
    assert t.trading_symbol == "RELIANCE"
    assert t.instrument_key == "NSE_EQ|INE002A01018"
    assert t.ltp == pytest.approx(1285.5)
    assert t.ltq == 25
    assert t.cumulative_volume == 150000
    assert len(t.market_depth) == 2
    assert t.best_bid == pytest.approx(1249.9)
    assert t.best_ask == pytest.approx(1250.1)
    assert t.day_open is not None
    assert t.collector_receive_ts_ist > t.ltt_ist

    # market_info produces zero ticks (never creates artificial candles)
    mi_raw = _make_market_info_bytes(ts)
    mi_decoded = decode_feed_response_bytes(mi_raw)
    assert mi_decoded["type"] == "market_info"
    assert normalize_feed_response(mi_decoded, {"NSE_EQ|INE002A01018": "RELIANCE"}) == []

    # Corrupt / empty bytes raise UpstoxProtobufDecodeError
    with pytest.raises(UpstoxProtobufDecodeError):
        decode_feed_response_bytes(b"")
    with pytest.raises(UpstoxProtobufDecodeError):
        decode_feed_response_bytes(b"\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff")


# ---------------------------------------------------------------------------
# 5. Candle Generation, Volume Aggregation, IST Boundaries, Dedup, OOO, Incomplete
# ---------------------------------------------------------------------------


def test_candle_aggregation_1m_5m_15m_volume_and_lineage() -> None:
    agg = UpstoxCandleAggregator(timeframes=("1m", "5m", "15m"))
    # Friday 2026-12-11 (regular NSE trading day)
    # 09:15:xx bucket: 3 ticks, cumulative_volume 100 -> 140 -> 200 (ltq=10 on first tick)
    assert agg.ingest_tick(_make_tick("RELIANCE", _ist(2026, 12, 11, 9, 15, 5), 100.0, ltq=10, cum_vol=100))
    assert agg.ingest_tick(_make_tick("RELIANCE", _ist(2026, 12, 11, 9, 15, 25), 105.0, ltq=40, cum_vol=140))
    assert agg.ingest_tick(_make_tick("RELIANCE", _ist(2026, 12, 11, 9, 15, 50), 102.0, ltq=60, cum_vol=200))

    # Flush at 09:16:00 -> only 1m closes; 5m (09:20) and 15m (09:30) remain open
    c_916 = agg.flush_closed_candles(_ist(2026, 12, 11, 9, 16, 0))
    assert len(c_916) == 1
    bar_1m = c_916[0]
    assert bar_1m.timeframe == "1m"
    assert bar_1m.ts_open_ist == _ist(2026, 12, 11, 9, 15, 0)
    assert bar_1m.ts_close_ist == _ist(2026, 12, 11, 9, 16, 0)
    assert (bar_1m.open, bar_1m.high, bar_1m.low, bar_1m.close) == (100.0, 105.0, 100.0, 102.0)
    # Volume: 10 (first tick ltq) + (140-100) + (200-140) = 110
    assert bar_1m.volume == pytest.approx(110.0)
    assert bar_1m.is_complete is True
    assert bar_1m.incomplete_reason is None
    assert bar_1m.source_first_ts_ist == _ist(2026, 12, 11, 9, 15, 5)
    assert bar_1m.source_last_ts_ist == _ist(2026, 12, 11, 9, 15, 50)

    # Second tick in 09:19:30 -> closes 5m at 09:20:00 (09:16-09:18 had missing ticks -> NO artificial candles!)
    assert agg.ingest_tick(_make_tick("RELIANCE", _ist(2026, 12, 11, 9, 19, 30), 108.0, ltq=50, cum_vol=250))
    c_920 = agg.flush_closed_candles(_ist(2026, 12, 11, 9, 20, 0))
    tfs_920 = {c.timeframe: c for c in c_920}
    assert set(tfs_920.keys()) == {"1m", "5m"}
    assert tfs_920["5m"].ts_open_ist == _ist(2026, 12, 11, 9, 15, 0)
    assert tfs_920["5m"].ts_close_ist == _ist(2026, 12, 11, 9, 20, 0)
    assert tfs_920["5m"].volume == pytest.approx(160.0)
    assert tfs_920["5m"].high == pytest.approx(108.0)

    # Flush at 09:30:00 -> 15m closes cleanly
    c_930 = agg.flush_closed_candles(_ist(2026, 12, 11, 9, 30, 0))
    assert len(c_930) == 1
    assert c_930[0].timeframe == "15m"
    assert c_930[0].ts_open_ist == _ist(2026, 12, 11, 9, 15, 0)
    assert c_930[0].ts_close_ist == _ist(2026, 12, 11, 9, 30, 0)

    # Re-flushing at 09:31:00 must emit ZERO duplicate candles
    assert agg.flush_closed_candles(_ist(2026, 12, 11, 9, 31, 0)) == []


def test_duplicate_and_out_of_order_ticks_and_ist_boundaries() -> None:
    agg = UpstoxCandleAggregator(timeframes=("1m",))

    # Outside IST market hours rejected (pre-open 09:14:59, close 15:30:00, Saturday)
    assert not agg.ingest_tick(_make_tick("TCS", _ist(2026, 12, 11, 9, 14, 59), 4000.0))
    assert not agg.ingest_tick(_make_tick("TCS", _ist(2026, 12, 11, 15, 30, 0), 4000.0))
    assert not agg.ingest_tick(_make_tick("TCS", _ist(2026, 12, 12, 10, 0, 0), 4000.0))  # Saturday
    assert agg.rejected_outside_hours_ticks == 3

    # Exact duplicate rejected
    t1 = _make_tick("TCS", _ist(2026, 12, 11, 10, 0, 20), 4010.0, ltq=5, cum_vol=500)
    assert agg.ingest_tick(t1)
    assert not agg.ingest_tick(t1)
    assert agg.duplicate_ticks == 1

    # Out-of-order earlier tick (10:00:05) arrives AFTER 10:00:20 -> becomes candle OPEN, does not double-count vol
    t_ooo = _make_tick("TCS", _ist(2026, 12, 11, 10, 0, 5), 3995.0, ltq=5, cum_vol=490)
    assert agg.ingest_tick(t_ooo)
    assert agg.out_of_order_ticks == 1

    bars = agg.flush_closed_candles(_ist(2026, 12, 11, 10, 1, 0))
    assert len(bars) == 1
    assert bars[0].open == pytest.approx(3995.0)
    assert bars[0].close == pytest.approx(4010.0)
    assert bars[0].had_out_of_order_ticks is True
    assert bars[0].volume == pytest.approx(5.0)

    # Late tick targeting already-flushed 10:00 bucket is dropped (never regenerates duplicate candle)
    assert not agg.ingest_tick(_make_tick("TCS", _ist(2026, 12, 11, 10, 0, 45), 4020.0, ltq=2, cum_vol=510))
    assert agg.late_dropped_ticks == 1


def test_incomplete_candles_on_reconnect_gap_and_partial_shutdown() -> None:
    agg = UpstoxCandleAggregator(timeframes=("1m", "5m"))
    assert agg.ingest_tick(_make_tick("ITC", _ist(2026, 12, 11, 11, 0, 10), 480.0, ltq=20, cum_vol=1000))
    agg.mark_reconnect_gap(_ist(2026, 12, 11, 11, 0, 30))
    assert agg.ingest_tick(_make_tick("ITC", _ist(2026, 12, 11, 11, 0, 50), 482.0, ltq=15, cum_vol=1015))

    # 1m closes at 11:01:00 -> tagged RECONNECT_GAP
    closed = agg.flush_closed_candles(_ist(2026, 12, 11, 11, 1, 0))
    assert len(closed) == 1
    assert closed[0].is_complete is False
    assert closed[0].had_reconnect_gap is True
    assert "RECONNECT_GAP" in (closed[0].incomplete_reason or "")

    # Partial shutdown at 11:02:00 before 5m closes at 11:05:00 -> tagged PARTIAL_SHUTDOWN + RECONNECT_GAP
    remaining = agg.finalize_all(watermark_ist=_ist(2026, 12, 11, 11, 2, 0))
    assert len(remaining) == 1
    assert remaining[0].timeframe == "5m"
    assert remaining[0].is_complete is False
    assert "RECONNECT_GAP" in (remaining[0].incomplete_reason or "")
    assert "PARTIAL_SHUTDOWN" in (remaining[0].incomplete_reason or "")


# ---------------------------------------------------------------------------
# 6. WebSocket V3 Collector: Disconnect/Reconnect, Backoff, Stale Detection
# ---------------------------------------------------------------------------


class _FakeWebSocket:
    def __init__(self, script: list[Any], sent_frames: list[bytes]) -> None:
        self._script = list(script)
        self._sent_frames = sent_frames

    async def __aenter__(self) -> "_FakeWebSocket":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    async def send(self, payload: bytes) -> None:
        assert isinstance(payload, bytes), "Upstox V3 requires binary subscription frames"
        self._sent_frames.append(payload)

    async def recv(self) -> Any:
        if not self._script:
            await asyncio.sleep(0.05)
            raise asyncio.TimeoutError()
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def test_websocket_collector_reconnect_backoff_and_subscription() -> None:
    master = UpstoxInstrumentMaster(records=SAMPLE_NSE_MASTER_RECORDS)
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_ws_1234")
    authorize_calls = 0

    def fake_http(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        nonlocal authorize_calls
        if url.endswith("/v2/user/profile"):
            return 200, {"status": "success", "data": {"user_id": "U123", "exchanges": ["NSE"]}}
        authorize_calls += 1
        return 200, {
            "status": "success",
            "data": {
                "authorized_redirect_uri": f"wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId={authorize_calls}&code=c{authorize_calls}"
            },
        }

    t0 = _ist(2026, 12, 11, 9, 15, 10)
    t1 = _ist(2026, 12, 11, 9, 15, 40)
    sent_frames: list[bytes] = []
    connection_scripts = [
        [_make_market_info_bytes(t0), _make_full_feed_bytes("NSE_EQ|INE002A01018", 1300.0, t0, vtt=500), ConnectionError("drop")],
        [_make_full_feed_bytes("NSE_EQ|INE002A01018", 1302.0, t1, vtt=550)],
    ]
    backoff_delays: list[float] = []

    def fake_ws_connect(ws_uri: str, *, ping_interval: float, ping_timeout: float) -> _FakeWebSocket:
        script = connection_scripts.pop(0) if connection_scripts else []
        return _FakeWebSocket(script, sent_frames)

    async def fake_sleep(delay: float) -> None:
        backoff_delays.append(delay)

    received_ticks: list[NormalizedUpstoxTick] = []
    emitted_candles: list[UpstoxCandle] = []

    collector = UpstoxMarketDataCollector(
        auth_client=UpstoxAuthClient(credentials=creds, http_get_fn=fake_http),
        instrument_master=master,
        config=UpstoxCollectorConfig(
            mode="full",
            max_messages=3,
            receive_timeout_seconds=0.05,
            initial_backoff_seconds=0.5,
        ),
        on_tick=received_ticks.append,
        on_candle=emitted_candles.append,
        ws_connect_fn=fake_ws_connect,
        sleep_fn=fake_sleep,
        now_fn=lambda: _ist(2026, 12, 11, 9, 16, 5),
    )

    metrics = collector.run_sync(["RELIANCE"])
    # Verified: fresh authorize URI fetched on reconnect
    assert authorize_calls == 2
    assert metrics.successful_connections == 2
    assert metrics.reconnect_count == 1
    assert metrics.market_info_messages == 1
    assert metrics.ticks_emitted == 2
    assert len(backoff_delays) == 1
    assert len(sent_frames) == 2

    # Verify binary JSON subscription payload format
    sub_msg = json.loads(sent_frames[0].decode("utf-8"))
    assert sub_msg["method"] == "sub"
    assert sub_msg["data"]["mode"] == "full"
    assert sub_msg["data"]["instrumentKeys"] == ["NSE_EQ|INE002A01018"]

    # Candle affected by reconnect gap is tagged incomplete
    assert any(c.had_reconnect_gap and not c.is_complete for c in emitted_candles)

    # Verify exponential backoff helper bounds
    d1 = compute_backoff_delay(1, initial_seconds=1.0, max_seconds=10.0, jitter_fraction=0.0)
    d3 = compute_backoff_delay(3, initial_seconds=1.0, max_seconds=10.0, jitter_fraction=0.0)
    d8 = compute_backoff_delay(8, initial_seconds=1.0, max_seconds=10.0, jitter_fraction=0.0)
    assert d1 == pytest.approx(1.0)
    assert d3 == pytest.approx(4.0)
    assert d8 == pytest.approx(10.0)


def test_stale_data_detection() -> None:
    master = UpstoxInstrumentMaster(records=SAMPLE_NSE_MASTER_RECORDS)
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_stale_1234")
    collector = UpstoxMarketDataCollector(
        auth_client=UpstoxAuthClient(credentials=creds),
        instrument_master=master,
        config=UpstoxCollectorConfig(stale_data_timeout_seconds=15.0),
    )
    t0 = _ist(2026, 12, 11, 10, 0, 0)
    collector.metrics.connection_status = "CONNECTED"
    collector.metrics.last_message_at_ist = t0

    assert collector.is_data_stale(t0 + timedelta(seconds=10)) is False
    assert collector.is_data_stale(t0 + timedelta(seconds=20)) is True


# ---------------------------------------------------------------------------
# 7. End-to-End BharatAlpha Integration (Paper Trading & Agents)
# ---------------------------------------------------------------------------


def test_upstox_adapter_integration_with_live_paper_runner_and_agents(tmp_path: Path) -> None:
    master = UpstoxInstrumentMaster(records=SAMPLE_NSE_MASTER_RECORDS)
    creds = UpstoxCredentials(api_key="k1234", api_secret="s1234", access_token="tok_paper_1234")

    def fake_http(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, Any]]:
        if url.endswith("/v2/user/profile"):
            return 200, {"status": "success", "data": {"user_id": "U1", "exchanges": ["NSE"]}}
        return 200, {
            "status": "success",
            "data": {"authorized_redirect_uri": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?code=xyz"},
        }

    # Generate 3 minutes of mock Upstox V3 protobuf ticks for RELIANCE
    frames: list[bytes] = []
    base = _ist(2026, 12, 11, 9, 15, 5)
    vol = 1000
    for minute in range(3):
        for sec, px in ((5, 1300.0 + minute), (30, 1302.0 + minute), (55, 1301.0 + minute)):
            vol += 50
            ts = base.replace(minute=15 + minute, second=sec)
            frames.append(_make_full_feed_bytes("NSE_EQ|INE002A01018", px, ts, ltq=50, vtt=vol))

    sent: list[bytes] = []

    def fake_ws(ws_uri: str, *, ping_interval: float, ping_timeout: float) -> _FakeWebSocket:
        return _FakeWebSocket(frames, sent)

    adapter = UpstoxReadOnlyTickAdapter(
        auth_client=UpstoxAuthClient(credentials=creds, http_get_fn=fake_http),
        instrument_master=master,
        collector_config=UpstoxCollectorConfig(max_messages=len(frames), receive_timeout_seconds=0.05),
        ws_connect_fn=fake_ws,
    )

    human_instr = AuthorityInstruction(
        instruction_id="HUMAN-UPSTOX-TEST-1",
        authority=AuthoritySource.HUMAN,
        scope="*",
        permission=PermissionType.NO_NEW_ENTRIES,
        valid_from=_ist(2026, 12, 11, 8, 0, 0),
        expires_at=_ist(2026, 12, 11, 17, 0, 0),
        reason="Paper-only Upstox integration test",
        version="1.0",
    )

    runner = LivePaperTradingRunner(
        adapter=adapter,
        output_dir=tmp_path / "live_paper",
        config=LivePaperConfig(initial_capital_inr=50_000.0, archive_timeframes=("1m", "5m")),
        human_instruction=human_instr,
    )
    summary = runner.run(["RELIANCE"])
    assert summary.provider == "upstox_v3"
    assert summary.live_trading_enabled is False
    assert summary.read_only_mode is True
    assert summary.ticks_accepted == len(frames)
    assert summary.bars_1m_evaluated >= 2
    assert summary.authority_audit_verified is True
    assert summary.risk_audit_verified is True
    assert summary.ledger_integrity_verified is True

    # Verify UpstoxReadOnlyMarketFeed consumes the archived Parquet bars cleanly for BharatAlpha Agents
    feed = UpstoxReadOnlyMarketFeed(
        credentials=creds,
        instrument_master=master,
        archive_dir=tmp_path / "live_paper" / "ticks",
    )
    ev = feed.get_bars("RELIANCE", "1m", as_of_ist=_ist(2026, 12, 11, 9, 20, 0))
    assert ev.provenance_status == ProvenanceTier.VERIFIED
    assert ev.bar_count == 3
    assert ev.source_name == "upstox_v3_readonly_archive"

    # Verify UpstoxReadOnlyMarketFeed also works via REST Historical V3 mock with PaperFeedSignalSession
    def fake_rest_get(url: str, headers: dict[str, str]) -> dict[str, Any]:
        assert "/v3/historical-candle/" in url
        candles = []
        for idx in range(30):
            ts_bar = _ist(2026, 12, 11, 9, 15, 0) + timedelta(minutes=5 * idx)
            candles.append([ts_bar.isoformat(), 1300.0 + idx * 0.2, 1302.0 + idx * 0.2, 1299.0 + idx * 0.2, 1301.0 + idx * 0.2, 5000, 0])
        return {"status": "success", "data": {"candles": candles}}

    rest_feed = UpstoxReadOnlyMarketFeed(
        credentials=creds,
        instrument_master=master,
        http_get_fn=fake_rest_get,
    )
    ev_5m = rest_feed.get_bars("RELIANCE", "5m", as_of_ist=_ist(2026, 12, 11, 12, 0, 0))
    assert ev_5m.provenance_status == ProvenanceTier.VERIFIED
    assert ev_5m.bar_count > 0

    session = PaperFeedSignalSession(feed=rest_feed)
    assert session.feed.provider_name == "upstox_v3_readonly"
    assert session.feed.is_authoritative is True


def test_cli_preflight_and_dry_run_support_upstox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import scripts.run_live_paper_session as live_cli

    monkeypatch.setenv("UPSTOX_API_KEY", "k_test_1234")
    monkeypatch.setenv("UPSTOX_API_SECRET", "s_test_1234")
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", "t_test_1234")
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("LIVE_ORDERS_ENABLED", "false")

    rc = live_cli.main(
        [
            "--provider",
            "upstox",
            "--symbols",
            "RELIANCE",
            "TCS",
            "ITC",
            "TATAELXSI",
            "BIRLACABLE",
            "--output-dir",
            str(tmp_path / "out"),
            "--dry-run",
        ]
    )
    assert rc == 0


def test_autonomous_both_with_1400_short_cutoff_stepdown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from datetime import date, time
    from trader.authority.gate import MandatoryExecutionGate
    from trader.portfolio.ledger import IntradayPaperPortfolio
    from trader.risk.engine import DeterministicRiskEngine
    from trader.timing.autonomous_session_controller import (
        AutonomousLongOnlySessionController,
        SessionStage,
    )

    monkeypatch.setenv("UPSTOX_API_KEY", "k_test_1234")
    monkeypatch.setenv("UPSTOX_API_SECRET", "s_test_1234")
    monkeypatch.setenv("UPSTOX_ANALYTICS_ACCESS_TOKEN", "a_test_1234")

    session_day = date(2026, 12, 14)  # Monday NSE trading day
    portfolio = IntradayPaperPortfolio(initial_capital=50_000.0)
    risk = DeterministicRiskEngine()
    gate = MandatoryExecutionGate(risk_engine=risk)

    ctrl = AutonomousLongOnlySessionController(
        session_date=session_day,
        provider="upstox",
        symbols=("RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"),
        output_dir=tmp_path / "soak",
        min_observation_bars=2,
        allow_short_until_ist=time(14, 0),
    )
    pf = ctrl.run_preflight(risk_engine=risk, portfolio=portfolio, token_map_valid=True)
    assert pf.passed is True

    ctrl.start_observation(gate, _ist(2026, 12, 14, 9, 15, 0))
    for minute in range(15, 30):
        ctrl.record_tick_health(_ist(2026, 12, 14, 9, minute, 30), execution_gate=gate)
        ctrl.record_completed_1m_bar(_ist(2026, 12, 14, 9, minute + 1 if minute < 29 else 30, 0))

    # At 09:30 IST -> transitions to ALLOW_BOTH (long + short permitted)
    dec_0930 = ctrl.evaluate_0930_transition(
        execution_gate=gate,
        risk_engine=risk,
        portfolio=portfolio,
        current_time=_ist(2026, 12, 14, 9, 30, 0),
    )
    assert dec_0930.transitioned is True
    assert ctrl.stage == SessionStage.AUTONOMOUS_ALLOW_LONG
    active_0930 = gate.get_active_human_instruction("RELIANCE", _ist(2026, 12, 14, 10, 0, 0))
    assert active_0930 is not None
    assert active_0930.permission == PermissionType.ALLOW_BOTH

    # At 14:00 IST -> automatically steps down to ALLOW_LONG (no new shorts after 2:00 PM)
    dec_1400 = ctrl.evaluate_0930_transition(
        execution_gate=gate,
        risk_engine=risk,
        portfolio=portfolio,
        current_time=_ist(2026, 12, 14, 14, 0, 0),
    )
    assert dec_1400.transitioned is True
    assert any("SHORT_CUTOFF_1400_IST" in r for r in dec_1400.reasons)
    active_1405 = gate.get_active_human_instruction("RELIANCE", _ist(2026, 12, 14, 14, 5, 0))
    assert active_1405 is not None
    assert active_1405.permission == PermissionType.ALLOW_LONG

