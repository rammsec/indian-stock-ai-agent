"""Causal Upstox Multi-Timeframe (1m, 5m, 15m) Candle Aggregator with Completeness & Lineage.

Requirements enforced:
- Strict IST NSE regular session boundaries [09:15:00, 15:30:00) IST.
- Exact candle open/high/low/close sorted chronologically by exchange timestamp (`ltt_ist`).
- Validated volume aggregation using monotonic cumulative trade-volume changes (`vtt`),
  falling back to `ltq` only when cumulative volume is unavailable.
- Zero artificial candles generated from heartbeat / market_info / empty intervals.
- Handles duplicate ticks, out-of-order ticks, missing ticks, and WebSocket reconnects.
- Prevents duplicate candle emission for any already-closed bucket.
- Explicitly flags incomplete candles (`is_complete=False`, `incomplete_reason=...`)
  on reconnect interruptions, mid-bucket shutdown, or partial session start.
- Preserves source timestamps (`source_first_ts_ist`, `source_last_ts_ist`,
  `collector_receive_ts_ist`) and data lineage.
"""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import date, datetime, timedelta
from typing import Final, Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from trader.config import IST_TZ
from trader.data.tick_recorder import (
    RecordedBar,
    align_tick_bucket_ist,
    is_within_nse_session_ist,
)
from .normalizer import NormalizedUpstoxTick

UpstoxCandleTimeframe = Literal["1m", "5m", "15m"]
DEFAULT_UPSTOX_TIMEFRAMES: Final[tuple[UpstoxCandleTimeframe, ...]] = ("1m", "5m", "15m")


class UpstoxCandle(BaseModel):
    """Canonical aggregated OHLCV candle with completeness metadata and data lineage."""

    model_config = ConfigDict(extra="forbid")

    instrument_key: str
    symbol: str
    exchange: Literal["NSE", "BSE"] = "NSE"
    timeframe: UpstoxCandleTimeframe
    ts_open_ist: datetime
    ts_close_ist: datetime
    open: float = Field(gt=0.0, allow_inf_nan=False)
    high: float = Field(gt=0.0, allow_inf_nan=False)
    low: float = Field(gt=0.0, allow_inf_nan=False)
    close: float = Field(gt=0.0, allow_inf_nan=False)
    volume: float = Field(ge=0.0, allow_inf_nan=False)
    tick_count: int = Field(ge=1)
    is_complete: bool = True
    incomplete_reason: str | None = None
    had_reconnect_gap: bool = False
    had_out_of_order_ticks: bool = False
    source_first_ts_ist: datetime
    source_last_ts_ist: datetime
    collector_receive_ts_ist: datetime
    source_provider: Literal["upstox_v3"] = "upstox_v3"
    data_lineage: str = "upstox_ws_v3_protobuf_full"

    @field_validator("ts_open_ist", "ts_close_ist", "source_first_ts_ist", "source_last_ts_ist", "collector_receive_ts_ist")
    @classmethod
    def _require_tz_ist(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            raise ValueError("Candle timestamps must be timezone-aware")
        return v.astimezone(IST_TZ)

    def to_recorded_bar(self) -> RecordedBar:
        """Convert to BharatAlpha's `RecordedBar` schema for Parquet archival & runners."""
        return RecordedBar(
            symbol=self.symbol,
            exchange=self.exchange,
            timeframe=self.timeframe,
            ts_open_ist=self.ts_open_ist,
            ts_close_ist=self.ts_close_ist,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            tick_count=self.tick_count,
            source_provider="upstox_v3",
        )


_BucketKey = tuple[str, date, UpstoxCandleTimeframe, datetime]


class UpstoxCandleAggregator:
    """Deterministic causal 1m/5m/15m candle aggregator for Upstox Market Data Feed V3."""

    def __init__(
        self,
        timeframes: Iterable[UpstoxCandleTimeframe] = DEFAULT_UPSTOX_TIMEFRAMES,
        *,
        max_recent_signatures: int = 50_000,
    ) -> None:
        tfs = tuple(timeframes)
        if not tfs:
            raise ValueError("At least one timeframe is required")
        for tf in tfs:
            if tf not in ("1m", "5m", "15m"):
                raise ValueError(f"Unsupported Upstox candle timeframe: {tf!r}")
        self.timeframes: tuple[UpstoxCandleTimeframe, ...] = tfs
        self._max_recent_sigs = max_recent_signatures

        # Counters for observability and data-quality reporting
        self.accepted_ticks: int = 0
        self.duplicate_ticks: int = 0
        self.out_of_order_ticks: int = 0
        self.rejected_outside_hours_ticks: int = 0
        self.late_dropped_ticks: int = 0
        self.candles_emitted: int = 0
        self.incomplete_candles_emitted: int = 0

        self._last_ts_by_symbol_day: dict[tuple[str, date], datetime] = {}
        self._last_cum_vol_by_symbol_day: dict[tuple[str, date], int] = {}
        self._recent_sigs: set[tuple[str, datetime, float, int, int | None]] = set()
        self._recent_sig_order: deque[tuple[str, datetime, float, int, int | None]] = deque()

        # Open bucket state
        self._open_buckets: dict[
            _BucketKey,
            list[tuple[datetime, int, NormalizedUpstoxTick, float]],
        ] = defaultdict(list)
        self._bucket_close: dict[_BucketKey, datetime] = {}
        self._bucket_incomplete_reasons: dict[_BucketKey, list[str]] = defaultdict(list)
        self._bucket_had_reconnect: set[_BucketKey] = set()
        self._bucket_had_ooo: set[_BucketKey] = set()
        self._emitted_buckets: set[_BucketKey] = set()
        self._seq: int = 0

    def mark_reconnect_gap(self, reconnect_ts_ist: datetime, symbols: Iterable[str] | None = None) -> None:
        """Mark currently open buckets as affected by a WebSocket disconnect/reconnect gap."""
        if reconnect_ts_ist.tzinfo is None:
            raise ValueError("reconnect_ts_ist must be timezone-aware")
        target_syms = {s.strip().upper() for s in symbols} if symbols is not None else None
        for bkey in list(self._open_buckets.keys()):
            sym = bkey[0]
            if target_syms is None or sym in target_syms:
                self._bucket_had_reconnect.add(bkey)
                if "RECONNECT_GAP" not in self._bucket_incomplete_reasons[bkey]:
                    self._bucket_incomplete_reasons[bkey].append("RECONNECT_GAP")

    def ingest_tick(self, tick: NormalizedUpstoxTick) -> bool:
        """Ingest one normalized tick. Returns True if accepted, False if rejected/duplicate/late."""
        if not is_within_nse_session_ist(tick.ltt_ist):
            self.rejected_outside_hours_ticks += 1
            return False

        ts_ist = tick.ltt_ist.astimezone(IST_TZ)
        sig = (tick.instrument_key, ts_ist, tick.ltp, tick.ltq, tick.cumulative_volume)
        if sig in self._recent_sigs:
            self.duplicate_ticks += 1
            return False

        # Identify non-emitted buckets before mutating state
        eligible: list[tuple[_BucketKey, datetime]] = []
        any_already_emitted = False
        for tf in self.timeframes:
            ts_open, ts_close = align_tick_bucket_ist(ts_ist, tf)
            bkey: _BucketKey = (tick.trading_symbol, ts_ist.date(), tf, ts_open)
            if bkey in self._emitted_buckets:
                any_already_emitted = True
                continue
            eligible.append((bkey, ts_close))

        if any_already_emitted:
            self.late_dropped_ticks += 1
        if not eligible:
            return False

        self._recent_sigs.add(sig)
        self._recent_sig_order.append(sig)
        if len(self._recent_sig_order) > self._max_recent_sigs:
            oldest = self._recent_sig_order.popleft()
            self._recent_sigs.discard(oldest)

        day_key = (tick.trading_symbol, ts_ist.date())
        prev_ts = self._last_ts_by_symbol_day.get(day_key)
        is_ooo = False
        if prev_ts is not None and ts_ist < prev_ts:
            self.out_of_order_ticks += 1
            is_ooo = True
        elif prev_ts is None or ts_ist > prev_ts:
            self._last_ts_by_symbol_day[day_key] = ts_ist

        # Monotonic cumulative trade volume change (never double-counts vtt)
        if tick.cumulative_volume is not None:
            prev_cum = self._last_cum_vol_by_symbol_day.get(day_key)
            if prev_cum is None:
                # First tick observed for this symbol/day: use ltq (validated trade size), not full day vtt
                vol_delta = float(tick.ltq) if tick.ltq > 0 else 0.0
                self._last_cum_vol_by_symbol_day[day_key] = tick.cumulative_volume
            else:
                if tick.cumulative_volume >= prev_cum:
                    vol_delta = float(tick.cumulative_volume - prev_cum)
                    self._last_cum_vol_by_symbol_day[day_key] = tick.cumulative_volume
                else:
                    # Out-of-order tick with lower cumulative volume: do not subtract or double-count
                    vol_delta = 0.0
        else:
            vol_delta = float(tick.volume_delta)

        self._seq += 1
        entry = (ts_ist, self._seq, tick, vol_delta)
        for bkey, ts_close in eligible:
            self._open_buckets[bkey].append(entry)
            self._bucket_close[bkey] = ts_close
            if is_ooo:
                self._bucket_had_ooo.add(bkey)

        self.accepted_ticks += 1
        return True

    def _build_candle(
        self,
        bkey: _BucketKey,
        entries: list[tuple[datetime, int, NormalizedUpstoxTick, float]],
        *,
        forced_incomplete_reason: str | None = None,
    ) -> UpstoxCandle:
        symbol, _, tf, ts_open = bkey
        ts_close = self._bucket_close[bkey]
        ordered = sorted(entries, key=lambda x: (x[0], x[1]))
        prices = [e[2].ltp for e in ordered]
        total_vol = sum(e[3] for e in ordered)
        first_tick = ordered[0][2]
        last_tick = ordered[-1][2]

        reasons = list(self._bucket_incomplete_reasons.get(bkey, ()))
        if forced_incomplete_reason and forced_incomplete_reason not in reasons:
            reasons.append(forced_incomplete_reason)

        is_complete = len(reasons) == 0
        incomplete_reason = ";".join(reasons) if reasons else None

        candle = UpstoxCandle(
            instrument_key=last_tick.instrument_key,
            symbol=symbol,
            exchange=last_tick.exchange,
            timeframe=tf,
            ts_open_ist=ts_open,
            ts_close_ist=ts_close,
            open=prices[0],
            high=max(prices),
            low=min(prices),
            close=prices[-1],
            volume=total_vol,
            tick_count=len(ordered),
            is_complete=is_complete,
            incomplete_reason=incomplete_reason,
            had_reconnect_gap=(bkey in self._bucket_had_reconnect),
            had_out_of_order_ticks=(bkey in self._bucket_had_ooo),
            source_first_ts_ist=first_tick.ltt_ist,
            source_last_ts_ist=last_tick.ltt_ist,
            collector_receive_ts_ist=last_tick.collector_receive_ts_ist,
            data_lineage=f"upstox_ws_v3_{last_tick.request_mode}",
        )
        self.candles_emitted += 1
        if not is_complete:
            self.incomplete_candles_emitted += 1
        return candle

    def flush_closed_candles(self, watermark_ist: datetime) -> list[UpstoxCandle]:
        """Emit and finalize all buckets whose `ts_close_ist <= watermark_ist` (zero lookahead)."""
        if watermark_ist.tzinfo is None or watermark_ist.tzinfo.utcoffset(watermark_ist) is None:
            raise ValueError("watermark_ist must be timezone-aware")
        wm = watermark_ist.astimezone(IST_TZ)
        ready = [k for k, close_ts in self._bucket_close.items() if close_ts <= wm]
        ready.sort(key=lambda k: (k[0], k[2], k[3]))

        emitted: list[UpstoxCandle] = []
        for k in ready:
            entries = self._open_buckets.pop(k)
            emitted.append(self._build_candle(k, entries))
            self._bucket_close.pop(k, None)
            self._bucket_incomplete_reasons.pop(k, None)
            self._bucket_had_reconnect.discard(k)
            self._bucket_had_ooo.discard(k)
            self._emitted_buckets.add(k)
        return emitted

    def finalize_all(self, *, watermark_ist: datetime | None = None) -> list[UpstoxCandle]:
        """Flush all remaining open buckets on graceful shutdown or session end.

        Any bucket whose `ts_close_ist > watermark_ist` (if watermark is provided) is
        explicitly marked `is_complete=False` with `incomplete_reason="PARTIAL_SHUTDOWN"`.
        """
        wm = watermark_ist.astimezone(IST_TZ) if watermark_ist is not None else None
        keys = sorted(self._open_buckets.keys(), key=lambda k: (k[0], k[2], k[3]))
        emitted: list[UpstoxCandle] = []
        for k in keys:
            entries = self._open_buckets.pop(k)
            close_ts = self._bucket_close.get(k)
            forced_reason = (
                "PARTIAL_SHUTDOWN"
                if (wm is not None and close_ts is not None and wm < close_ts)
                else None
            )
            emitted.append(self._build_candle(k, entries, forced_incomplete_reason=forced_reason))
            self._bucket_close.pop(k, None)
            self._bucket_incomplete_reasons.pop(k, None)
            self._bucket_had_reconnect.discard(k)
            self._bucket_had_ooo.discard(k)
            self._emitted_buckets.add(k)
        return emitted

    def stats(self) -> dict[str, int]:
        return {
            "accepted_ticks": self.accepted_ticks,
            "duplicate_ticks": self.duplicate_ticks,
            "out_of_order_ticks": self.out_of_order_ticks,
            "rejected_outside_hours_ticks": self.rejected_outside_hours_ticks,
            "late_dropped_ticks": self.late_dropped_ticks,
            "candles_emitted": self.candles_emitted,
            "incomplete_candles_emitted": self.incomplete_candles_emitted,
            "open_buckets": len(self._open_buckets),
        }
