"""Production Upstox Market Data Feed V3 WebSocket Collector.

Implements:
1. Authentication & single-use V3 WebSocket authorization (fresh authorize URL on every reconnect).
2. Binary JSON subscription management (`sub`, `unsub`, `change_mode`; default `full` mode).
3. Official MarketDataFeedV3 protobuf decoding.
4. Automatic reconnection with bounded exponential backoff + jitter.
5. Ping/pong heartbeat & connection health monitoring.
6. Stale-data detection (configurable threshold).
7. Duplicate & out-of-order tick handling via `UpstoxCandleAggregator`.
8. Graceful shutdown (stop event, max duration, or max messages for smoke tests).
9. Structured JSON logging with automatic secret redaction.
10. Hard paper-only / read-only safety enforcement (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Final, Literal, Sequence

from trader.config import IST_TZ
from .auth import UpstoxAuthClient, UpstoxTokenExpiredError
from .candle_aggregator import (
    DEFAULT_UPSTOX_TIMEFRAMES,
    UpstoxCandle,
    UpstoxCandleAggregator,
    UpstoxCandleTimeframe,
)
from .instruments import BHARATALPHA_INITIAL_UNIVERSE, UpstoxInstrumentMaster
from .normalizer import (
    ConnectionStatusLiteral,
    NormalizedUpstoxTick,
    normalize_feed_response,
)
from .proto_decoder import UpstoxProtobufDecodeError, decode_feed_response_bytes
from .safety import (
    LIVE_ORDERS_ENABLED,
    TRADING_MODE,
    UpstoxSafetyViolationError,
    assert_read_only_upstox_url,
    assert_upstox_paper_only,
    get_structured_logger,
    log_structured_event,
)

UpstoxSubscriptionMode = Literal["ltpc", "option_greeks", "full", "full_d30"]


@dataclass(frozen=True)
class UpstoxCollectorConfig:
    """Runtime configuration for UpstoxMarketDataCollector."""

    mode: UpstoxSubscriptionMode = "full"
    timeframes: tuple[UpstoxCandleTimeframe, ...] = DEFAULT_UPSTOX_TIMEFRAMES
    initial_backoff_seconds: float = 1.0
    max_backoff_seconds: float = 60.0
    backoff_multiplier: float = 2.0
    max_reconnect_attempts: int = 0  # 0 = unlimited until stopped
    ping_interval_seconds: float = 20.0
    ping_timeout_seconds: float = 10.0
    stale_data_timeout_seconds: float = 30.0
    receive_timeout_seconds: float = 5.0
    max_duration_seconds: float | None = None
    max_messages: int | None = None
    validate_auth_on_start: bool = True


@dataclass
class UpstoxCollectorMetrics:
    """Live health and message metrics for a collector session."""

    connection_status: ConnectionStatusLiteral = "DISCONNECTED"
    started_at_ist: datetime | None = None
    stopped_at_ist: datetime | None = None
    last_message_at_ist: datetime | None = None
    last_tick_at_ist: datetime | None = None
    connect_attempts: int = 0
    successful_connections: int = 0
    reconnect_count: int = 0
    raw_messages_received: int = 0
    market_info_messages: int = 0
    feed_messages_decoded: int = 0
    decode_errors: int = 0
    ticks_emitted: int = 0
    stale_events_detected: int = 0
    last_market_status: dict[str, str] = field(default_factory=dict)
    subscribed_instrument_keys: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trading_mode": TRADING_MODE,
            "live_orders_enabled": LIVE_ORDERS_ENABLED,
            "connection_status": self.connection_status,
            "started_at_ist": self.started_at_ist.isoformat() if self.started_at_ist else None,
            "stopped_at_ist": self.stopped_at_ist.isoformat() if self.stopped_at_ist else None,
            "last_message_at_ist": self.last_message_at_ist.isoformat() if self.last_message_at_ist else None,
            "last_tick_at_ist": self.last_tick_at_ist.isoformat() if self.last_tick_at_ist else None,
            "connect_attempts": self.connect_attempts,
            "successful_connections": self.successful_connections,
            "reconnect_count": self.reconnect_count,
            "raw_messages_received": self.raw_messages_received,
            "market_info_messages": self.market_info_messages,
            "feed_messages_decoded": self.feed_messages_decoded,
            "decode_errors": self.decode_errors,
            "ticks_emitted": self.ticks_emitted,
            "stale_events_detected": self.stale_events_detected,
            "last_market_status": dict(self.last_market_status),
            "subscribed_instrument_keys": list(self.subscribed_instrument_keys),
            "errors": list(self.errors),
        }


def build_subscription_payload(
    instrument_keys: Sequence[str],
    *,
    method: Literal["sub", "unsub", "change_mode"] = "sub",
    mode: UpstoxSubscriptionMode = "full",
    guid: str | None = None,
) -> bytes:
    """Build Upstox V3 binary WebSocket subscription frame (UTF-8 JSON encoded as bytes)."""
    keys = [k.strip() for k in instrument_keys if k.strip()]
    if not keys:
        raise ValueError("instrument_keys must be non-empty")
    payload = {
        "guid": guid or uuid.uuid4().hex,
        "method": method,
        "data": {
            "mode": mode,
            "instrumentKeys": keys,
        },
    }
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def compute_backoff_delay(
    attempt: int,
    *,
    initial_seconds: float = 1.0,
    max_seconds: float = 60.0,
    multiplier: float = 2.0,
    jitter_fraction: float = 0.15,
    rng: Callable[[], float] = random.random,
) -> float:
    """Compute bounded exponential backoff delay with symmetric jitter."""
    exp = min(max_seconds, initial_seconds * (multiplier ** max(0, attempt - 1)))
    if jitter_fraction <= 0:
        return exp
    jitter = exp * jitter_fraction * (2.0 * rng() - 1.0)
    return max(0.05, min(max_seconds, exp + jitter))


WsConnectFactory = Callable[..., Any]


def _default_ws_connect(ws_uri: str, *, ping_interval: float, ping_timeout: float) -> Any:
    import websockets

    assert_read_only_upstox_url(ws_uri)
    return websockets.connect(
        ws_uri,
        ping_interval=ping_interval,
        ping_timeout=ping_timeout,
        max_size=16 * 1024 * 1024,
    )


class UpstoxMarketDataCollector:
    """Async Upstox Market Data Feed V3 WebSocket collector."""

    def __init__(
        self,
        *,
        auth_client: UpstoxAuthClient | None = None,
        instrument_master: UpstoxInstrumentMaster | None = None,
        config: UpstoxCollectorConfig | None = None,
        on_tick: Callable[[NormalizedUpstoxTick], None] | None = None,
        on_candle: Callable[[UpstoxCandle], None] | None = None,
        on_market_info: Callable[[dict[str, Any]], None] | None = None,
        ws_connect_fn: WsConnectFactory | None = None,
        sleep_fn: Callable[[float], Any] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        assert_upstox_paper_only()
        self.auth_client = auth_client or UpstoxAuthClient()
        self.instrument_master = instrument_master or UpstoxInstrumentMaster()
        self.config = config or UpstoxCollectorConfig()
        self.on_tick = on_tick
        self.on_candle = on_candle
        self.on_market_info = on_market_info
        self._ws_connect_fn = ws_connect_fn or _default_ws_connect
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._now_fn = now_fn or (lambda: datetime.now(IST_TZ))
        self.logger = logger or get_structured_logger("bharatalpha.upstox.collector")

        self.aggregator = UpstoxCandleAggregator(timeframes=self.config.timeframes)
        self.metrics = UpstoxCollectorMetrics()
        self._stop_requested = False
        self._active_ws: Any = None
        self._key_to_symbol: dict[str, str] = {}
        self._instrument_keys: list[str] = []

    def request_stop(self) -> None:
        """Signal graceful shutdown."""
        self._stop_requested = True

    def is_data_stale(self, now_ist: datetime | None = None) -> bool:
        """Return True if no message has arrived within `stale_data_timeout_seconds` while connected."""
        if self.metrics.connection_status not in ("CONNECTED", "STALE"):
            return False
        ref_ts = self.metrics.last_message_at_ist or self.metrics.started_at_ist
        if ref_ts is None:
            return False
        now = (now_ist or self._now_fn()).astimezone(IST_TZ)
        return (now - ref_ts).total_seconds() > self.config.stale_data_timeout_seconds

    def _resolve_keys(self, symbols: Sequence[str]) -> tuple[list[str], dict[str, str]]:
        resolved = self.instrument_master.resolve_universe(symbols)
        keys = [rec.instrument_key for rec in resolved.values()]
        k2s = {rec.instrument_key: sym for sym, rec in resolved.items()}
        return keys, k2s

    def _process_binary_frame(self, raw_frame: bytes) -> int:
        """Decode one binary protobuf frame, emit normalized ticks & closed candles."""
        recv_ts = self._now_fn().astimezone(IST_TZ)
        self.metrics.raw_messages_received += 1
        self.metrics.last_message_at_ist = recv_ts
        if self.metrics.connection_status == "STALE":
            self.metrics.connection_status = "CONNECTED"

        try:
            decoded = decode_feed_response_bytes(raw_frame)
        except UpstoxProtobufDecodeError as exc:
            self.metrics.decode_errors += 1
            log_structured_event(
                self.logger,
                logging.WARNING,
                "upstox_protobuf_decode_error",
                error=str(exc),
                frame_bytes=len(raw_frame),
            )
            return 0

        msg_type = str(decoded.get("type") or "").lower()
        if msg_type == "market_info":
            self.metrics.market_info_messages += 1
            mi = decoded.get("marketInfo") or {}
            seg_status = mi.get("segmentStatus") or {}
            if isinstance(seg_status, dict):
                self.metrics.last_market_status = {str(k): str(v) for k, v in seg_status.items()}
            if self.on_market_info is not None:
                self.on_market_info(decoded)
            log_structured_event(
                self.logger,
                logging.INFO,
                "upstox_market_info",
                segment_status=self.metrics.last_market_status,
            )
            return 0

        self.metrics.feed_messages_decoded += 1
        ticks = normalize_feed_response(
            decoded,
            self._key_to_symbol,
            collector_receive_ts_ist=recv_ts,
            connection_status=self.metrics.connection_status,
        )

        emitted = 0
        latest_watermark: datetime | None = None
        for tick in ticks:
            self.metrics.last_tick_at_ist = tick.ltt_ist
            self.metrics.ticks_emitted += 1
            emitted += 1
            if self.on_tick is not None:
                self.on_tick(tick)
            self.aggregator.ingest_tick(tick)
            if latest_watermark is None or tick.ltt_ist > latest_watermark:
                latest_watermark = tick.ltt_ist

        if latest_watermark is not None:
            closed_candles = self.aggregator.flush_closed_candles(latest_watermark)
            for candle in closed_candles:
                if self.on_candle is not None:
                    self.on_candle(candle)

        return emitted

    async def subscribe(
        self,
        instrument_keys: Sequence[str],
        *,
        mode: UpstoxSubscriptionMode | None = None,
    ) -> None:
        """Send a binary `sub` frame on the active WebSocket connection."""
        if self._active_ws is None:
            raise RuntimeError("WebSocket is not connected")
        frame = build_subscription_payload(instrument_keys, method="sub", mode=mode or self.config.mode)
        await self._active_ws.send(frame)
        log_structured_event(
            self.logger,
            logging.INFO,
            "upstox_ws_subscribed",
            mode=mode or self.config.mode,
            instrument_count=len(instrument_keys),
            instrument_keys=list(instrument_keys),
        )

    async def unsubscribe(self, instrument_keys: Sequence[str]) -> None:
        """Send a binary `unsub` frame on the active WebSocket connection."""
        if self._active_ws is None:
            raise RuntimeError("WebSocket is not connected")
        frame = build_subscription_payload(instrument_keys, method="unsub", mode=self.config.mode)
        await self._active_ws.send(frame)

    async def change_mode(
        self,
        instrument_keys: Sequence[str],
        mode: UpstoxSubscriptionMode,
    ) -> None:
        """Send a binary `change_mode` frame on the active WebSocket connection."""
        if self._active_ws is None:
            raise RuntimeError("WebSocket is not connected")
        frame = build_subscription_payload(instrument_keys, method="change_mode", mode=mode)
        await self._active_ws.send(frame)

    async def run(
        self,
        symbols: Sequence[str] = BHARATALPHA_INITIAL_UNIVERSE,
    ) -> UpstoxCollectorMetrics:
        """Run the collector until stopped, max_duration_seconds, or max_messages is reached."""
        assert_upstox_paper_only()
        self._stop_requested = False
        self.metrics.started_at_ist = self._now_fn().astimezone(IST_TZ)

        if self.config.validate_auth_on_start:
            self.auth_client.validate_token(raise_on_failure=True)

        self._instrument_keys, self._key_to_symbol = self._resolve_keys(symbols)
        self.metrics.subscribed_instrument_keys = list(self._instrument_keys)

        backoff_attempt = 0
        try:
            while not self._stop_requested:
                assert_upstox_paper_only()
                if self._has_exceeded_limits():
                    break

                backoff_attempt += 1
                self.metrics.connect_attempts += 1
                if self.metrics.connect_attempts > 1:
                    self.metrics.reconnect_count += 1
                    self.metrics.connection_status = "RECONNECTING"
                    self.aggregator.mark_reconnect_gap(self._now_fn().astimezone(IST_TZ))

                try:
                    ws_uri = self.auth_client.authorize_market_data_feed_v3()
                except (UpstoxTokenExpiredError, UpstoxSafetyViolationError) as exc:
                    self.metrics.errors.append(str(exc))
                    self.metrics.connection_status = "DISCONNECTED"
                    raise
                except Exception as exc:
                    self.metrics.errors.append(f"authorize_error:{type(exc).__name__}")
                    if self._should_abort_reconnect():
                        raise
                    delay = compute_backoff_delay(
                        backoff_attempt,
                        initial_seconds=self.config.initial_backoff_seconds,
                        max_seconds=self.config.max_backoff_seconds,
                        multiplier=self.config.backoff_multiplier,
                    )
                    log_structured_event(
                        self.logger,
                        logging.WARNING,
                        "upstox_ws_reconnect_backoff",
                        attempt=self.metrics.connect_attempts,
                        delay_seconds=round(delay, 2),
                        reason=type(exc).__name__,
                    )
                    await self._sleep_fn(delay)
                    continue

                try:
                    async with self._ws_connect_fn(
                        ws_uri,
                        ping_interval=self.config.ping_interval_seconds,
                        ping_timeout=self.config.ping_timeout_seconds,
                    ) as ws:
                        self._active_ws = ws
                        self.metrics.connection_status = "CONNECTED"
                        self.metrics.successful_connections += 1
                        log_structured_event(
                            self.logger,
                            logging.INFO,
                            "upstox_ws_connected",
                            attempt=self.metrics.connect_attempts,
                            symbols=list(self._key_to_symbol.values()),
                        )

                        await self.subscribe(self._instrument_keys, mode=self.config.mode)
                        # Reset exponential backoff on healthy connect, while preserving total reconnect_count
                        backoff_attempt = 0

                        while not self._stop_requested and not self._has_exceeded_limits():
                            try:
                                raw_msg = await asyncio.wait_for(
                                    ws.recv(),
                                    timeout=self.config.receive_timeout_seconds,
                                )
                            except asyncio.TimeoutError:
                                if self.is_data_stale():
                                    self.metrics.connection_status = "STALE"
                                    self.metrics.stale_events_detected += 1
                                    log_structured_event(
                                        self.logger,
                                        logging.WARNING,
                                        "upstox_feed_stale",
                                        stale_threshold_sec=self.config.stale_data_timeout_seconds,
                                    )
                                continue

                            if isinstance(raw_msg, (bytes, bytearray)):
                                self._process_binary_frame(bytes(raw_msg))
                            elif isinstance(raw_msg, str):
                                # Non-binary control text frame: log count without creating artificial candles
                                self.metrics.raw_messages_received += 1
                                self.metrics.last_message_at_ist = self._now_fn().astimezone(IST_TZ)

                        # Clean exit from inner loop (stop or limit reached)
                        break

                except (UpstoxTokenExpiredError, UpstoxSafetyViolationError):
                    raise
                except asyncio.CancelledError:
                    self._stop_requested = True
                    break
                except Exception as exc:
                    self._active_ws = None
                    self.metrics.connection_status = "DISCONNECTED"
                    self.metrics.errors.append(f"ws_error:{type(exc).__name__}")
                    log_structured_event(
                        self.logger,
                        logging.WARNING,
                        "upstox_ws_disconnected",
                        error_type=type(exc).__name__,
                        attempt=self.metrics.connect_attempts,
                    )
                    if self._stop_requested or self._has_exceeded_limits():
                        break
                    if self._should_abort_reconnect():
                        break
                    delay = compute_backoff_delay(
                        max(1, backoff_attempt),
                        initial_seconds=self.config.initial_backoff_seconds,
                        max_seconds=self.config.max_backoff_seconds,
                        multiplier=self.config.backoff_multiplier,
                    )
                    await self._sleep_fn(delay)
        finally:
            self._active_ws = None
            stop_ts = self._now_fn().astimezone(IST_TZ)
            self.metrics.stopped_at_ist = stop_ts
            self.metrics.connection_status = "CLOSED"
            remaining = self.aggregator.finalize_all(watermark_ist=stop_ts)
            for candle in remaining:
                if self.on_candle is not None:
                    self.on_candle(candle)
            log_structured_event(
                self.logger,
                logging.INFO,
                "upstox_collector_stopped",
                raw_messages=self.metrics.raw_messages_received,
                ticks_emitted=self.metrics.ticks_emitted,
                candles_emitted=self.aggregator.candles_emitted,
            )

        return self.metrics

    def _has_exceeded_limits(self) -> bool:
        if self.config.max_messages is not None and self.metrics.raw_messages_received >= self.config.max_messages:
            return True
        if self.config.max_duration_seconds is not None and self.metrics.started_at_ist is not None:
            elapsed = (self._now_fn().astimezone(IST_TZ) - self.metrics.started_at_ist).total_seconds()
            if elapsed >= self.config.max_duration_seconds:
                return True
        return False

    def _should_abort_reconnect(self) -> bool:
        if (
            self.config.max_reconnect_attempts > 0
            and self.metrics.connect_attempts >= self.config.max_reconnect_attempts
        ):
            return True
        return False

    def run_sync(self, symbols: Sequence[str] = BHARATALPHA_INITIAL_UNIVERSE) -> UpstoxCollectorMetrics:
        """Blocking convenience wrapper around `asyncio.run(self.run(symbols))`."""
        return asyncio.run(self.run(symbols))
