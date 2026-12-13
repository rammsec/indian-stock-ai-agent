"""Official Upstox NSE Instrument Master Loader & Dynamic Key Resolver.

Fetches and caches the official Upstox BOD NSE instrument master JSON
(`https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz`)
and dynamically resolves trading symbols to validated Upstox `instrument_key`s.

NEVER guesses or hardcodes Upstox instrument keys.
"""

from __future__ import annotations

import gzip
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Final, Sequence

import httpx

from trader.config import IST_TZ
from .safety import (
    assert_read_only_upstox_url,
    get_structured_logger,
    log_structured_event,
)

UPSTOX_NSE_INSTRUMENTS_URL: Final[str] = (
    "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
)

BHARATALPHA_INITIAL_UNIVERSE: Final[tuple[str, ...]] = (
    "RELIANCE",
    "TCS",
    "ITC",
    "TATAELXSI",
    "BIRLACABLE",
)


class UpstoxInstrumentResolutionError(ValueError):
    """Raised when one or more requested symbols cannot be uniquely resolved from the master."""


@dataclass(frozen=True)
class UpstoxInstrumentRecord:
    """Validated NSE equity instrument record from the official Upstox BOD master."""

    instrument_key: str
    trading_symbol: str
    exchange: str
    segment: str
    instrument_type: str
    isin: str
    name: str
    exchange_token: str
    lot_size: int = 1
    tick_size: float = 0.05
    security_type: str = "NORMAL"

    def to_dict(self) -> dict[str, Any]:
        return {
            "instrument_key": self.instrument_key,
            "trading_symbol": self.trading_symbol,
            "exchange": self.exchange,
            "segment": self.segment,
            "instrument_type": self.instrument_type,
            "isin": self.isin,
            "name": self.name,
            "exchange_token": self.exchange_token,
            "lot_size": self.lot_size,
            "tick_size": self.tick_size,
            "security_type": self.security_type,
        }


BytesFetcherFn = Callable[[str, float], bytes]


def _default_fetch_bytes(url: str, timeout: float) -> bytes:
    from .safety import validated_upstox_http_get

    resp = validated_upstox_http_get(url, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def parse_upstox_instruments_payload(raw_bytes: bytes) -> list[dict[str, Any]]:
    """Decode either gzipped or plain UTF-8 JSON Upstox instrument master payload."""
    data = gzip.decompress(raw_bytes) if raw_bytes[:2] == b"\x1f\x8b" else raw_bytes
    parsed = json.loads(data.decode("utf-8"))
    if not isinstance(parsed, list):
        raise ValueError("Upstox instrument master payload must be a JSON array")
    return parsed


class UpstoxInstrumentMaster:
    """Dynamic resolver backed by the official Upstox NSE instrument master."""

    def __init__(
        self,
        *,
        records: Sequence[dict[str, Any]] | None = None,
        cache_path: str | Path | None = None,
        cache_ttl_hours: float = 12.0,
        master_url: str = UPSTOX_NSE_INSTRUMENTS_URL,
        fetch_bytes_fn: BytesFetcherFn | None = None,
        timeout_seconds: float = 30.0,
        logger: logging.Logger | None = None,
    ) -> None:
        self.master_url = master_url
        self.cache_path = Path(cache_path) if cache_path is not None else None
        self.cache_ttl = timedelta(hours=cache_ttl_hours)
        self._fetch_bytes_fn = fetch_bytes_fn or _default_fetch_bytes
        self.timeout_seconds = timeout_seconds
        self.logger = logger or get_structured_logger("bharatalpha.upstox.instruments")

        self._by_symbol: dict[str, UpstoxInstrumentRecord] = {}
        self._by_key: dict[str, UpstoxInstrumentRecord] = {}
        self._ambiguous_symbols: dict[str, list[str]] = {}
        self._loaded_at_ist: datetime | None = None

        if records is not None:
            self._index_records(records)

    @property
    def is_loaded(self) -> bool:
        return bool(self._by_symbol)

    @property
    def equity_count(self) -> int:
        return len(self._by_symbol)

    @property
    def loaded_at_ist(self) -> datetime | None:
        return self._loaded_at_ist

    def _index_records(self, raw_records: Sequence[dict[str, Any]]) -> None:
        by_symbol: dict[str, UpstoxInstrumentRecord] = {}
        by_key: dict[str, UpstoxInstrumentRecord] = {}
        ambiguous: dict[str, list[str]] = {}

        for row in raw_records:
            if not isinstance(row, dict):
                continue
            segment = str(row.get("segment") or "").strip().upper()
            exchange = str(row.get("exchange") or "").strip().upper()
            inst_type = str(row.get("instrument_type") or "").strip().upper()
            if segment != "NSE_EQ" or exchange != "NSE" or inst_type != "EQ":
                continue

            trading_symbol = str(row.get("trading_symbol") or "").strip().upper()
            instrument_key = str(row.get("instrument_key") or "").strip()
            isin = str(row.get("isin") or "").strip().upper()
            if not trading_symbol or not instrument_key:
                continue

            security_type = str(row.get("security_type") or "NORMAL").strip().upper()
            rec = UpstoxInstrumentRecord(
                instrument_key=instrument_key,
                trading_symbol=trading_symbol,
                exchange=exchange,
                segment=segment,
                instrument_type=inst_type,
                isin=isin,
                name=str(row.get("name") or trading_symbol).strip(),
                exchange_token=str(row.get("exchange_token") or "").strip(),
                lot_size=int(row.get("lot_size") or 1),
                tick_size=float(row.get("tick_size") or 0.05),
                security_type=security_type,
            )

            existing = by_symbol.get(trading_symbol)
            if existing is None:
                by_symbol[trading_symbol] = rec
            elif existing.security_type != "NORMAL" and rec.security_type == "NORMAL":
                by_symbol[trading_symbol] = rec
            elif (
                existing.security_type == "NORMAL"
                and rec.security_type == "NORMAL"
                and existing.instrument_key != rec.instrument_key
            ):
                keys = ambiguous.setdefault(trading_symbol, [existing.instrument_key])
                if rec.instrument_key not in keys:
                    keys.append(rec.instrument_key)
            by_key[instrument_key] = rec

        self._by_symbol = by_symbol
        self._by_key = by_key
        self._ambiguous_symbols = ambiguous
        self._loaded_at_ist = datetime.now(IST_TZ)

    def load(self, *, force_refresh: bool = False) -> int:
        """Load instrument master from local cache (if fresh) or download from Upstox."""
        raw_bytes: bytes | None = None

        if not force_refresh and self.cache_path is not None and self.cache_path.exists():
            mtime = datetime.fromtimestamp(self.cache_path.stat().st_mtime, tz=IST_TZ)
            if datetime.now(IST_TZ) - mtime <= self.cache_ttl:
                raw_bytes = self.cache_path.read_bytes()

        if raw_bytes is None:
            assert_read_only_upstox_url(self.master_url)
            raw_bytes = self._fetch_bytes_fn(self.master_url, self.timeout_seconds)
            if self.cache_path is not None:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_bytes(raw_bytes)

        records = parse_upstox_instruments_payload(raw_bytes)
        self._index_records(records)
        log_structured_event(
            self.logger,
            logging.INFO,
            "upstox_instrument_master_loaded",
            nse_eq_count=len(self._by_symbol),
            ambiguous_symbol_count=len(self._ambiguous_symbols),
            source_url=self.master_url,
        )
        return len(self._by_symbol)

    def _ensure_loaded(self) -> None:
        if not self._by_symbol:
            self.load()

    def resolve_symbol(self, symbol: str) -> UpstoxInstrumentRecord:
        """Resolve a single NSE equity trading symbol (e.g. 'RELIANCE' or 'NSE_EQ:RELIANCE')."""
        self._ensure_loaded()
        cleaned = symbol.strip().upper()
        if ":" in cleaned:
            prefix, sym = cleaned.split(":", 1)
            if prefix.strip() not in ("NSE_EQ", "NSE"):
                raise UpstoxInstrumentResolutionError(
                    f"Unsupported exchange prefix {prefix!r} in {symbol!r}; expected NSE_EQ or NSE."
                )
            cleaned = sym.strip()
        cleaned = cleaned.removesuffix(".NS")

        if cleaned in self._ambiguous_symbols:
            raise UpstoxInstrumentResolutionError(
                f"Ambiguous NSE_EQ NORMAL instrument mapping for {cleaned!r}: "
                f"{', '.join(self._ambiguous_symbols[cleaned])}"
            )

        rec = self._by_symbol.get(cleaned)
        if rec is None:
            raise UpstoxInstrumentResolutionError(
                f"Symbol {cleaned!r} not found in official Upstox NSE_EQ (EQ) instrument master."
            )
        return rec

    def resolve_universe(
        self,
        symbols: Sequence[str] = BHARATALPHA_INITIAL_UNIVERSE,
    ) -> dict[str, UpstoxInstrumentRecord]:
        """Resolve all requested symbols dynamically; raises if any symbol is missing."""
        self._ensure_loaded()
        resolved: dict[str, UpstoxInstrumentRecord] = {}
        missing: list[str] = []
        for sym in symbols:
            try:
                rec = self.resolve_symbol(sym)
                resolved[rec.trading_symbol] = rec
            except UpstoxInstrumentResolutionError:
                missing.append(sym)
        if missing:
            raise UpstoxInstrumentResolutionError(
                f"Failed to resolve NSE_EQ instrument keys for: {', '.join(missing)}"
            )
        return resolved

    def get_by_instrument_key(self, instrument_key: str) -> UpstoxInstrumentRecord | None:
        """Reverse lookup from Upstox instrument_key (e.g. 'NSE_EQ|INE002A01018') to record."""
        self._ensure_loaded()
        return self._by_key.get(instrument_key.strip())

    def symbol_to_key_map(
        self,
        symbols: Sequence[str] = BHARATALPHA_INITIAL_UNIVERSE,
    ) -> dict[str, str]:
        """Return `{trading_symbol: instrument_key}` mapping for the requested universe."""
        resolved = self.resolve_universe(symbols)
        return {sym: rec.instrument_key for sym, rec in resolved.items()}

    def key_to_symbol_map(
        self,
        symbols: Sequence[str] = BHARATALPHA_INITIAL_UNIVERSE,
    ) -> dict[str, str]:
        """Return `{instrument_key: trading_symbol}` mapping for the requested universe."""
        resolved = self.resolve_universe(symbols)
        return {rec.instrument_key: sym for sym, rec in resolved.items()}
