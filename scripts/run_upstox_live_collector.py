#!/usr/bin/env python3
"""BharatAlpha Upstox Market Data Feed V3 Collector & Smoke-Test CLI.

Strictly PAPER / READ-ONLY (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`).
Never places orders or calls order-placement endpoints.

Modes:
  1. --validate-auth-only         Validate UPSTOX_ACCESS_TOKEN via GET /v2/user/profile.
  2. --validate-instruments-only  Resolve NSE_EQ instrument keys from official Upstox master.
  3. --smoke-test                 Run auth + instrument resolution + V3 WebSocket connect +
                                  subscribe in `full` mode + collect sample messages + exit cleanly.
  4. Default (continuous session) Stream live market data, aggregate 1m/5m/15m candles,
                                  and archive partitioned Parquet + provenance.json.

Examples:
  # Smoke test (used by .github/workflows/upstox-live-feed-smoke-test.yml)
  python scripts/run_upstox_live_collector.py --smoke-test --duration-seconds 20 --max-messages 25

  # Continuous local market-session collector (Lenovo Yoga 7i or always-on cloud host)
  python scripts/run_upstox_live_collector.py --symbols RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE --archive-dir data/ticks
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trader.config import IST_TZ
from trader.data.tick_recorder import RecordedBar, TickEvent, TickParquetArchive, TimeframeName
from trader.data.upstox import (
    BHARATALPHA_INITIAL_UNIVERSE,
    LIVE_ORDERS_ENABLED,
    TRADING_MODE,
    NormalizedUpstoxTick,
    UpstoxAuthClient,
    UpstoxAuthError,
    UpstoxCandle,
    UpstoxCollectorConfig,
    UpstoxInstrumentMaster,
    UpstoxMarketDataCollector,
    UpstoxTokenExpiredError,
    assert_upstox_paper_only,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="BharatAlpha Upstox Market Data Feed V3 Collector (PAPER / READ-ONLY ONLY)"
    )
    parser.add_argument(
        "--symbols",
        default=",".join(BHARATALPHA_INITIAL_UNIVERSE),
        help="Comma-separated NSE_EQ trading symbols (default: RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE).",
    )
    parser.add_argument(
        "--mode",
        choices=("full", "ltpc", "option_greeks", "full_d30"),
        default="full",
        help="Upstox Market Data Feed V3 subscription mode (default: full).",
    )
    parser.add_argument(
        "--duration-seconds",
        type=float,
        default=None,
        help="Maximum run duration in seconds (default: unlimited until SIGINT/SIGTERM).",
    )
    parser.add_argument(
        "--max-messages",
        type=int,
        default=None,
        help="Stop gracefully after receiving N WebSocket messages (useful for smoke tests).",
    )
    parser.add_argument(
        "--stale-timeout-seconds",
        type=float,
        default=30.0,
        help="Threshold in seconds without messages before flagging STALE connection status.",
    )
    parser.add_argument(
        "--cache-path",
        type=Path,
        default=Path(".cache/upstox_nse_instruments.json.gz"),
        help="Local cache path for official Upstox NSE.json.gz instrument master.",
    )
    parser.add_argument(
        "--archive-dir",
        type=Path,
        default=None,
        help="Optional Parquet archive root directory (e.g. data/ticks). Never commit archived ticks to Git.",
    )
    parser.add_argument(
        "--validate-auth-only",
        action="store_true",
        help="Validate Upstox credentials via /v2/user/profile and exit.",
    )
    parser.add_argument(
        "--validate-instruments-only",
        action="store_true",
        help="Download/validate official Upstox NSE instrument master and resolve symbols, then exit.",
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Short-duration end-to-end smoke test (auth + instrument master + WS V3 connect + decode).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    assert_upstox_paper_only()
    args = parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        raise ValueError("At least one NSE_EQ symbol must be specified.")

    master = UpstoxInstrumentMaster(cache_path=args.cache_path)

    if args.validate_instruments_only:
        total_eq = master.load()
        resolved = master.resolve_universe(symbols)
        report = {
            "status": "OK",
            "mode": "validate_instruments_only",
            "trading_mode": TRADING_MODE,
            "live_orders_enabled": LIVE_ORDERS_ENABLED,
            "nse_eq_master_count": total_eq,
            "resolved_instruments": {sym: rec.to_dict() for sym, rec in resolved.items()},
        }
        print(json.dumps(report, indent=2))
        return 0

    auth_client = UpstoxAuthClient()
    try:
        auth_status = auth_client.validate_token(raise_on_failure=True)
    except UpstoxTokenExpiredError as exc:
        print(
            json.dumps(
                {
                    "status": "TOKEN_EXPIRED",
                    "trading_mode": TRADING_MODE,
                    "live_orders_enabled": LIVE_ORDERS_ENABLED,
                    "error": str(exc),
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2
    except UpstoxAuthError as exc:
        print(
            json.dumps(
                {
                    "status": "AUTH_FAILED",
                    "trading_mode": TRADING_MODE,
                    "live_orders_enabled": LIVE_ORDERS_ENABLED,
                    "error": str(exc),
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    if args.validate_auth_only:
        print(
            json.dumps(
                {
                    "status": "OK",
                    "mode": "validate_auth_only",
                    "trading_mode": TRADING_MODE,
                    "live_orders_enabled": LIVE_ORDERS_ENABLED,
                    "auth": auth_status.to_dict(),
                },
                indent=2,
            )
        )
        return 0

    total_eq = master.load()
    resolved = master.resolve_universe(symbols)

    duration = args.duration_seconds
    max_msgs = args.max_messages
    if args.smoke_test:
        if duration is None:
            duration = 20.0
        if max_msgs is None:
            max_msgs = 25

    raw_ticks_by_sym_day: dict[tuple[str, date], list[TickEvent]] = defaultdict(list)
    bars_by_sym_day: dict[tuple[str, date], dict[TimeframeName, list[RecordedBar]]] = defaultdict(
        lambda: {"1m": [], "5m": [], "15m": []}
    )
    candles_collected: list[UpstoxCandle] = []

    def _on_tick(ntick: NormalizedUpstoxTick) -> None:
        if args.archive_dir is not None:
            te = ntick.to_bharatalpha_tick_event()
            day = te.timestamp_ist.astimezone(IST_TZ).date()
            raw_ticks_by_sym_day[(te.symbol, day)].append(te)

    def _on_candle(candle: UpstoxCandle) -> None:
        candles_collected.append(candle)
        if args.archive_dir is not None:
            day = candle.ts_open_ist.astimezone(IST_TZ).date()
            bars_by_sym_day[(candle.symbol, day)][candle.timeframe].append(candle.to_recorded_bar())

    cfg = UpstoxCollectorConfig(
        mode=args.mode,
        stale_data_timeout_seconds=args.stale_timeout_seconds,
        max_duration_seconds=duration,
        max_messages=max_msgs,
        max_reconnect_attempts=2 if args.smoke_test else 0,
        validate_auth_on_start=False,  # already validated above
    )

    collector = UpstoxMarketDataCollector(
        auth_client=auth_client,
        instrument_master=master,
        config=cfg,
        on_tick=_on_tick,
        on_candle=_on_candle,
    )

    def _graceful_stop(signum: int, _frame: Any) -> None:
        collector.request_stop()

    signal.signal(signal.SIGINT, _graceful_stop)
    signal.signal(signal.SIGTERM, _graceful_stop)

    metrics = collector.run_sync(symbols)

    archived_files: list[str] = []
    if args.archive_dir is not None and raw_ticks_by_sym_day:
        archive = TickParquetArchive(base_dir=args.archive_dir)
        for (sym, day), rticks in sorted(raw_ticks_by_sym_day.items()):
            day_dir, _ = archive.write_day_archive(
                symbol=sym,
                trading_date=day,
                provider="upstox_v3",
                raw_ticks=rticks,
                bars_by_timeframe=bars_by_sym_day[(sym, day)],
                out_of_order_ticks=collector.aggregator.out_of_order_ticks,
                rejected_outside_hours_ticks=collector.aggregator.rejected_outside_hours_ticks,
            )
            archived_files.append(str(day_dir / "provenance.json"))

    report = {
        "status": "OK" if metrics.successful_connections > 0 and metrics.decode_errors == 0 else "DEGRADED",
        "mode": "smoke_test" if args.smoke_test else "live_collector",
        "trading_mode": TRADING_MODE,
        "live_orders_enabled": LIVE_ORDERS_ENABLED,
        "auth": auth_status.to_dict(),
        "nse_eq_master_count": total_eq,
        "resolved_instrument_keys": {sym: rec.instrument_key for sym, rec in resolved.items()},
        "collector_metrics": metrics.to_dict(),
        "aggregator_stats": collector.aggregator.stats(),
        "candles_emitted_count": len(candles_collected),
        "archived_provenance_files": archived_files,
    }
    print(json.dumps(report, indent=2))
    return 0 if metrics.successful_connections > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
