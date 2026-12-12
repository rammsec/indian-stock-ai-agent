"""BharatAlpha Integration Adapters for Upstox Live Market Data V3.

Exposes two strictly read-only, paper-only adapters:
1. `UpstoxReadOnlyTickAdapter(ReadOnlyTickAdapter)`:
   Plugs directly into `LivePaperTradingRunner`, `ReadOnlyNseTickRecorder`,
   `scripts/run_live_paper_session.py`, and `scripts/record_nse_ticks.py`.
2. `UpstoxReadOnlyMarketFeed(BaseMarketFeed)`:
   Plugs directly into `PaperFeedSignalSession` (Research Agent, CentralDirectionalAgent,
   CandleTimingAgent) and `CompositeMarketFeed`, returning canonical lookahead-free
   `OHLCVEvidenceFrame`s.

ZERO order-placement capability. Enforces `TRADING_MODE=PAPER` and `LIVE_ORDERS_ENABLED=false`.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import quote

import httpx
import pandas as pd

from trader.config import IST_TZ
from trader.data.market_feed import (
    BaseMarketFeed,
    BrokerFeedNotConfiguredError,
    TimeframeLiteral,
    _normalize_raw_ohlcv,
)
from trader.data.tick_recorder import (
    ProviderName,
    ReadOnlyTickAdapter,
    TickEvent,
    assert_read_only_recorder_config,
)
from trader.intelligence.data_contract import (
    OHLCVEvidenceFrame,
    ProvenanceTier,
    build_ohlcv_evidence_frame,
)
from .auth import UpstoxAuthClient, UpstoxCredentials
from .candle_aggregator import UpstoxCandle
from .collector import UpstoxCollectorConfig, UpstoxMarketDataCollector
from .instruments import UpstoxInstrumentMaster
from .normalizer import NormalizedUpstoxTick
from .safety import assert_read_only_upstox_url, assert_upstox_paper_only


class UpstoxReadOnlyTickAdapter(ReadOnlyTickAdapter):
    """Read-only Upstox V3 WebSocket adapter conforming to BharatAlpha's `ReadOnlyTickAdapter`."""

    provider_name: ProviderName = "upstox_v3"

    def __init__(
        self,
        *,
        auth_client: UpstoxAuthClient | None = None,
        instrument_master: UpstoxInstrumentMaster | None = None,
        collector_config: UpstoxCollectorConfig | None = None,
        on_normalized_tick: Callable[[NormalizedUpstoxTick], None] | None = None,
        on_candle: Callable[[UpstoxCandle], None] | None = None,
        ws_connect_fn: Callable[..., Any] | None = None,
    ) -> None:
        assert_upstox_paper_only()
        assert_read_only_recorder_config()
        self.auth_client = auth_client or UpstoxAuthClient()
        self.instrument_master = instrument_master or UpstoxInstrumentMaster()
        self.collector_config = collector_config or UpstoxCollectorConfig()
        self._on_normalized_tick = on_normalized_tick
        self._on_candle = on_candle
        self._ws_connect_fn = ws_connect_fn
        self._collector: UpstoxMarketDataCollector | None = None

    def validate_credentials(self) -> None:
        """Verify UPSTOX_API_KEY, UPSTOX_API_SECRET, UPSTOX_ACCESS_TOKEN exist without logging values."""
        assert_upstox_paper_only()
        UpstoxCredentials.from_env(require_api_key_secret=True)

    def stream(
        self,
        symbols: list[str],
        on_tick: Callable[[TickEvent], None],
    ) -> None:
        """Stream live Upstox V3 ticks as canonical BharatAlpha `TickEvent`s until stopped."""
        assert_upstox_paper_only()
        assert_read_only_recorder_config()

        def _handle_norm(ntick: NormalizedUpstoxTick) -> None:
            if self._on_normalized_tick is not None:
                self._on_normalized_tick(ntick)
            on_tick(ntick.to_bharatalpha_tick_event())

        collector = UpstoxMarketDataCollector(
            auth_client=self.auth_client,
            instrument_master=self.instrument_master,
            config=self.collector_config,
            on_tick=_handle_norm,
            on_candle=self._on_candle,
            ws_connect_fn=self._ws_connect_fn,
        )
        self._collector = collector
        collector.run_sync(symbols)

    def stop(self) -> None:
        """Gracefully stop the underlying Upstox V3 WebSocket collector."""
        if self._collector is not None:
            self._collector.request_stop()


class UpstoxReadOnlyMarketFeed(BaseMarketFeed):
    """Read-only Upstox V3 `BaseMarketFeed` for Research, Central, and Candle Timing Agents.

    Sources bars in priority order:
    1. Live/archived local Upstox Parquet bars (`archive_dir/<SYMBOL>/<DATE>/bars_<tf>.parquet`),
       if `archive_dir` is provided and contains causal bars for the requested symbol/timeframe.
    2. Official Upstox Historical / Intraday Candle Data V3 REST API (read-only GET).

    Strictly enforces `ts_close_ist <= ts_init_ist <= as_of_ist` and `TRADING_MODE=PAPER`.
    """

    _TF_V3_PARAMS: dict[TimeframeLiteral, tuple[str, int]] = {
        "1m": ("minutes", 1),
        "5m": ("minutes", 5),
        "15m": ("minutes", 15),
        "1h": ("hours", 1),
    }

    def __init__(
        self,
        *,
        credentials: UpstoxCredentials | None = None,
        instrument_master: UpstoxInstrumentMaster | None = None,
        archive_dir: str | Path | None = None,
        http_get_fn: Callable[[str, dict[str, str]], dict[str, Any]] | None = None,
        fail_to_unavailable: bool = True,
    ) -> None:
        assert_upstox_paper_only()
        self._credentials = credentials
        self.instrument_master = instrument_master or UpstoxInstrumentMaster()
        self.archive_dir = Path(archive_dir) if archive_dir is not None else None
        self._http_get_fn = http_get_fn
        self.fail_to_unavailable = fail_to_unavailable

    @property
    def provider_name(self) -> str:
        return "upstox_v3_readonly"

    @property
    def is_authoritative(self) -> bool:
        return True

    @property
    def supported_timeframes(self) -> tuple[TimeframeLiteral, ...]:
        return ("1m", "5m", "15m", "1h")

    @property
    def is_configured(self) -> bool:
        if self._credentials is not None:
            return bool(self._credentials.access_token)
        try:
            UpstoxCredentials.from_env(require_api_key_secret=False)
            return True
        except Exception:
            return False

    def _get_credentials(self) -> UpstoxCredentials:
        if self._credentials is None:
            self._credentials = UpstoxCredentials.from_env(require_api_key_secret=False)
        return self._credentials

    def _default_http_get(self, url: str, headers: dict[str, str]) -> dict[str, Any]:
        from .safety import validated_upstox_http_get

        resp = validated_upstox_http_get(url, headers=headers, timeout=15.0)
        resp.raise_for_status()
        return resp.json()

    def _load_from_archive(
        self,
        symbol: str,
        timeframe: TimeframeLiteral,
        as_of_ist: datetime,
        lookback_bars: int,
    ) -> pd.DataFrame | None:
        if self.archive_dir is None:
            return None
        sym_dir = self.archive_dir / symbol
        if not sym_dir.exists():
            return None
        files = sorted(sym_dir.glob(f"*/bars_{timeframe}.parquet"))
        if not files:
            return None
        frames = [pd.read_parquet(p) for p in files if p.is_file()]
        if not frames:
            return None
        combined = pd.concat(frames, ignore_index=True)
        norm = _normalize_raw_ohlcv(combined, timeframe, as_of_ist)
        if lookback_bars > 0 and len(norm) > lookback_bars:
            norm = norm.iloc[-lookback_bars:].reset_index(drop=True)
        return norm if not norm.empty else None

    def get_bars(
        self,
        symbol: str,
        timeframe: TimeframeLiteral,
        as_of_ist: datetime,
        lookback_bars: int = 200,
    ) -> OHLCVEvidenceFrame:
        assert_upstox_paper_only()
        if as_of_ist.tzinfo is None:
            raise ValueError("as_of_ist must be timezone-aware")
        as_of_ist = as_of_ist.astimezone(IST_TZ)
        sym = symbol.strip().upper()

        # 1. Prefer local recorded Upstox Parquet archive when available
        archived = self._load_from_archive(sym, timeframe, as_of_ist, lookback_bars)
        if archived is not None and not archived.empty:
            return build_ohlcv_evidence_frame(
                symbol=sym,
                timeframe=timeframe,
                df=archived,
                as_of_ist=as_of_ist,
                provenance_status=ProvenanceTier.VERIFIED,
                source_name=f"{self.provider_name}_archive",
            )

        # 2. Otherwise query Upstox V3 Historical Candle Data REST API (read-only GET)
        if not self.is_configured:
            if not self.fail_to_unavailable:
                raise BrokerFeedNotConfiguredError("UPSTOX_ACCESS_TOKEN not configured")
            return build_ohlcv_evidence_frame(
                symbol=sym,
                timeframe=timeframe,
                df=None,
                as_of_ist=as_of_ist,
                provenance_status=ProvenanceTier.UNAVAILABLE,
                source_name=self.provider_name,
                missing_reason="UPSTOX_CREDENTIALS_NOT_CONFIGURED",
            )

        try:
            rec = self.instrument_master.resolve_symbol(sym)
        except Exception as exc:
            return build_ohlcv_evidence_frame(
                symbol=sym,
                timeframe=timeframe,
                df=None,
                as_of_ist=as_of_ist,
                provenance_status=ProvenanceTier.UNAVAILABLE,
                source_name=self.provider_name,
                missing_reason=f"UPSTOX_INSTRUMENT_UNRESOLVED:{type(exc).__name__}",
            )

        unit, interval = self._TF_V3_PARAMS[timeframe]
        to_date = as_of_ist.strftime("%Y-%m-%d")
        lookback_days = 10 if timeframe in ("1m", "5m") else 30
        from_date = (as_of_ist - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
        encoded_key = quote(rec.instrument_key, safe="")
        url = (
            f"https://api.upstox.com/v3/historical-candle/"
            f"{encoded_key}/{unit}/{interval}/{to_date}/{from_date}"
        )

        try:
            creds = self._get_credentials()
            getter = self._http_get_fn or self._default_http_get
            payload = getter(url, creds.bearer_headers())
            candles = payload.get("data", {}).get("candles", [])
            if not candles:
                return build_ohlcv_evidence_frame(
                    symbol=sym,
                    timeframe=timeframe,
                    df=None,
                    as_of_ist=as_of_ist,
                    provenance_status=ProvenanceTier.UNAVAILABLE,
                    source_name=self.provider_name,
                    missing_reason="UPSTOX_EMPTY",
                )
            rows = [c[:6] for c in candles if isinstance(c, (list, tuple)) and len(c) >= 6]
            raw = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
            norm = _normalize_raw_ohlcv(raw, timeframe, as_of_ist)
            if lookback_bars > 0 and len(norm) > lookback_bars:
                norm = norm.iloc[-lookback_bars:].reset_index(drop=True)
        except Exception as exc:
            return build_ohlcv_evidence_frame(
                symbol=sym,
                timeframe=timeframe,
                df=None,
                as_of_ist=as_of_ist,
                provenance_status=ProvenanceTier.UNAVAILABLE,
                source_name=self.provider_name,
                missing_reason=f"UPSTOX_FETCH_ERROR:{type(exc).__name__}",
            )

        if norm.empty:
            return build_ohlcv_evidence_frame(
                symbol=sym,
                timeframe=timeframe,
                df=None,
                as_of_ist=as_of_ist,
                provenance_status=ProvenanceTier.UNAVAILABLE,
                source_name=self.provider_name,
                missing_reason="UPSTOX_NO_CAUSAL_BARS",
            )

        return build_ohlcv_evidence_frame(
            symbol=sym,
            timeframe=timeframe,
            df=norm,
            as_of_ist=as_of_ist,
            provenance_status=ProvenanceTier.VERIFIED,
            source_name=self.provider_name,
        )
