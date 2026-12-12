"""Normalized Upstox Market Data Feed V3 Tick Model & BharatAlpha Converter.

Captures all required Phase 5 fields:
- instrument_key
- trading_symbol
- last traded price (ltp)
- last traded quantity (ltq)
- last traded timestamp (ltt_ist)
- open/high/low/close where supplied (day & 1m OHLC)
- cumulative volume (vtt) and validated volume_delta
- market depth (bid/ask levels) where available
- exchange timestamp (exchange_ts_ist)
- collector receive timestamp (collector_receive_ts_ist)
- connection status
- feed message type and data lineage
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from trader.config import IST_TZ
from trader.data.tick_recorder import TickEvent

ConnectionStatusLiteral = Literal[
    "CONNECTED",
    "RECONNECTING",
    "STALE",
    "DISCONNECTED",
    "CLOSED",
]


class DepthLevel(BaseModel):
    """Single level of L2 market depth (bid/ask price and quantity)."""

    model_config = ConfigDict(extra="forbid")

    bid_price: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    bid_qty: int = Field(default=0, ge=0)
    ask_price: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    ask_qty: int = Field(default=0, ge=0)


class SuppliedOHLC(BaseModel):
    """Exchange-supplied OHLC snapshot embedded in Upstox V3 fullFeed."""

    model_config = ConfigDict(extra="forbid")

    interval: str
    open: float = Field(gt=0.0, allow_inf_nan=False)
    high: float = Field(gt=0.0, allow_inf_nan=False)
    low: float = Field(gt=0.0, allow_inf_nan=False)
    close: float = Field(gt=0.0, allow_inf_nan=False)
    volume: int = Field(default=0, ge=0)
    ts_ist: datetime | None = None


class NormalizedUpstoxTick(BaseModel):
    """Canonical normalized tick extracted from an Upstox Market Data Feed V3 message."""

    model_config = ConfigDict(extra="forbid")

    instrument_key: str
    trading_symbol: str
    exchange: Literal["NSE", "BSE"] = "NSE"
    ltp: float = Field(gt=0.0, allow_inf_nan=False)
    ltq: int = Field(default=0, ge=0)
    ltt_ist: datetime
    close_price_prev: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    day_open: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    day_high: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    day_low: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    day_close: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    supplied_ohlc: tuple[SuppliedOHLC, ...] = ()
    cumulative_volume: int | None = Field(default=None, ge=0)
    volume_delta: int = Field(default=0, ge=0)
    atp: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    total_buy_qty: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    total_sell_qty: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    market_depth: tuple[DepthLevel, ...] = ()
    exchange_ts_ist: datetime
    collector_receive_ts_ist: datetime
    connection_status: ConnectionStatusLiteral = "CONNECTED"
    feed_type: str = "live_feed"
    request_mode: str = "full"
    provider: Literal["upstox_v3"] = "upstox_v3"

    @field_validator("trading_symbol")
    @classmethod
    def _clean_symbol(cls, v: str) -> str:
        s = v.strip().upper()
        if not s:
            raise ValueError("trading_symbol must be non-empty")
        return s

    @field_validator("ltt_ist", "exchange_ts_ist", "collector_receive_ts_ist")
    @classmethod
    def _require_tz_ist(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            raise ValueError("Timestamps must be timezone-aware")
        return v.astimezone(IST_TZ)

    @property
    def best_bid(self) -> float | None:
        if self.market_depth and self.market_depth[0].bid_price and self.market_depth[0].bid_price > 0:
            return self.market_depth[0].bid_price
        return None

    @property
    def best_ask(self) -> float | None:
        if self.market_depth and self.market_depth[0].ask_price and self.market_depth[0].ask_price > 0:
            return self.market_depth[0].ask_price
        return None

    def to_bharatalpha_tick_event(self) -> TickEvent:
        """Convert into BharatAlpha's canonical `TickEvent` consumed by CausalTickAggregator."""
        return TickEvent(
            symbol=self.trading_symbol,
            exchange=self.exchange,
            timestamp_ist=self.ltt_ist,
            ltp=self.ltp,
            volume_delta=float(self.volume_delta),
            cumulative_volume=float(self.cumulative_volume) if self.cumulative_volume is not None else None,
            bid=self.best_bid,
            ask=self.best_ask,
            provider="upstox_v3",
        )


def _ms_to_ist(raw_ms: Any) -> datetime | None:
    if raw_ms is None or isinstance(raw_ms, bool):
        return None
    try:
        ms_val = int(raw_ms)
    except (TypeError, ValueError):
        return None
    if ms_val <= 0:
        return None
    try:
        return datetime.fromtimestamp(ms_val / 1000.0, tz=IST_TZ)
    except (OverflowError, OSError, ValueError):
        return None


def _safe_pos_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0.0:
        return None
    return f


def _safe_nonneg_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f < 0.0:
        return None
    return f


def _safe_nonneg_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        iv = int(val)
    except (TypeError, ValueError):
        return None
    if iv < 0:
        return None
    return iv


def normalize_feed_response(
    decoded: dict[str, Any],
    key_to_symbol: dict[str, str],
    *,
    collector_receive_ts_ist: datetime | None = None,
    connection_status: ConnectionStatusLiteral = "CONNECTED",
) -> list[NormalizedUpstoxTick]:
    """Normalize a decoded Upstox V3 FeedResponse dict into `NormalizedUpstoxTick` records.

    - Ignores `market_info` and heartbeat/non-tick frames (returns empty list; never creates artificial ticks).
    - Preserves exchange timestamps (`ltt`, `currentTs`) and collector receive timestamps separately.
    """
    feed_type = str(decoded.get("type") or "").strip().lower()
    if feed_type == "market_info":
        return []

    feeds = decoded.get("feeds")
    if not isinstance(feeds, dict) or not feeds:
        return []

    recv_ts = (collector_receive_ts_ist or datetime.now(IST_TZ)).astimezone(IST_TZ)
    feed_current_ts = _ms_to_ist(decoded.get("currentTs"))

    ticks: list[NormalizedUpstoxTick] = []
    for inst_key, feed_obj in feeds.items():
        if not isinstance(feed_obj, dict):
            continue
        symbol = key_to_symbol.get(inst_key)
        if not symbol:
            continue

        request_mode = str(feed_obj.get("requestMode") or "full")
        ltpc: dict[str, Any] | None = None
        depth_levels: list[DepthLevel] = []
        ohlc_items: list[SuppliedOHLC] = []
        cum_vol: int | None = None
        atp: float | None = None
        tbq: float | None = None
        tsq: float | None = None

        if "fullFeed" in feed_obj and isinstance(feed_obj["fullFeed"], dict):
            ff = feed_obj["fullFeed"]
            if "marketFF" in ff and isinstance(ff["marketFF"], dict):
                mff = ff["marketFF"]
                ltpc = mff.get("ltpc") if isinstance(mff.get("ltpc"), dict) else None
                cum_vol = _safe_nonneg_int(mff.get("vtt"))
                atp = _safe_pos_float(mff.get("atp"))
                tbq = _safe_nonneg_float(mff.get("tbq"))
                tsq = _safe_nonneg_float(mff.get("tsq"))

                ml = mff.get("marketLevel")
                if isinstance(ml, dict) and isinstance(ml.get("bidAskQuote"), list):
                    for q in ml["bidAskQuote"]:
                        if not isinstance(q, dict):
                            continue
                        depth_levels.append(
                            DepthLevel(
                                bid_price=_safe_nonneg_float(q.get("bidP")),
                                bid_qty=_safe_nonneg_int(q.get("bidQ")) or 0,
                                ask_price=_safe_nonneg_float(q.get("askP")),
                                ask_qty=_safe_nonneg_int(q.get("askQ")) or 0,
                            )
                        )

                mohlc = mff.get("marketOHLC")
                if isinstance(mohlc, dict) and isinstance(mohlc.get("ohlc"), list):
                    for o in mohlc["ohlc"]:
                        if not isinstance(o, dict):
                            continue
                        o_open = _safe_pos_float(o.get("open"))
                        o_high = _safe_pos_float(o.get("high"))
                        o_low = _safe_pos_float(o.get("low"))
                        o_close = _safe_pos_float(o.get("close"))
                        if None in (o_open, o_high, o_low, o_close):
                            continue
                        ohlc_items.append(
                            SuppliedOHLC(
                                interval=str(o.get("interval") or ""),
                                open=o_open,  # type: ignore[arg-type]
                                high=o_high,  # type: ignore[arg-type]
                                low=o_low,  # type: ignore[arg-type]
                                close=o_close,  # type: ignore[arg-type]
                                volume=_safe_nonneg_int(o.get("vol")) or 0,
                                ts_ist=_ms_to_ist(o.get("ts")),
                            )
                        )
            elif "indexFF" in ff and isinstance(ff["indexFF"], dict):
                iff = ff["indexFF"]
                ltpc = iff.get("ltpc") if isinstance(iff.get("ltpc"), dict) else None
        elif "firstLevelWithGreeks" in feed_obj and isinstance(feed_obj["firstLevelWithGreeks"], dict):
            fl = feed_obj["firstLevelWithGreeks"]
            ltpc = fl.get("ltpc") if isinstance(fl.get("ltpc"), dict) else None
            cum_vol = _safe_nonneg_int(fl.get("vtt"))
            q = fl.get("firstDepth")
            if isinstance(q, dict):
                depth_levels.append(
                    DepthLevel(
                        bid_price=_safe_nonneg_float(q.get("bidP")),
                        bid_qty=_safe_nonneg_int(q.get("bidQ")) or 0,
                        ask_price=_safe_nonneg_float(q.get("askP")),
                        ask_qty=_safe_nonneg_int(q.get("askQ")) or 0,
                    )
                )
        elif "ltpc" in feed_obj and isinstance(feed_obj["ltpc"], dict):
            ltpc = feed_obj["ltpc"]

        if not ltpc:
            continue

        ltp = _safe_pos_float(ltpc.get("ltp"))
        if ltp is None:
            continue

        ltt_ist = _ms_to_ist(ltpc.get("ltt")) or feed_current_ts
        if ltt_ist is None:
            continue

        exchange_ts = feed_current_ts or ltt_ist
        ltq = _safe_nonneg_int(ltpc.get("ltq")) or 0
        cp = _safe_pos_float(ltpc.get("cp"))

        day_bar = next((x for x in ohlc_items if x.interval.lower() in ("1d", "d1")), None)
        exchange_name: Literal["NSE", "BSE"] = "BSE" if inst_key.upper().startswith("BSE_") else "NSE"

        ticks.append(
            NormalizedUpstoxTick(
                instrument_key=inst_key,
                trading_symbol=symbol,
                exchange=exchange_name,
                ltp=ltp,
                ltq=ltq,
                ltt_ist=ltt_ist,
                close_price_prev=cp,
                day_open=day_bar.open if day_bar else None,
                day_high=day_bar.high if day_bar else None,
                day_low=day_bar.low if day_bar else None,
                day_close=day_bar.close if day_bar else None,
                supplied_ohlc=tuple(ohlc_items),
                cumulative_volume=cum_vol,
                volume_delta=ltq,
                atp=atp,
                total_buy_qty=tbq,
                total_sell_qty=tsq,
                market_depth=tuple(depth_levels),
                exchange_ts_ist=exchange_ts,
                collector_receive_ts_ist=recv_ts,
                connection_status=connection_status,
                feed_type=feed_type or "live_feed",
                request_mode=request_mode,
            )
        )

    return ticks
