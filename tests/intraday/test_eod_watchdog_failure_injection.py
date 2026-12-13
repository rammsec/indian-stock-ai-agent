"""Part 5 — Independent 15:15 IST EOD Watchdog Failure-Injection Suite (12 Scenarios).

Covers:
1. Missing observation.
2. Stale observation.
3. Future timestamp.
4. Wrong symbol.
5. Invalid price (0, negative, NaN, Infinity).
6. Market-data disconnect.
7. Persistence failure.
8. Partial persistence failure (transient write error recovers within bounded retry, 0 duplicate exits).
9. Repeated watchdog invocation.
10. Process restart during enforcement.
11. Adapter shutdown failure.
12. Multiple unresolved positions (mixed fresh + stale/missing).
"""

from __future__ import annotations

import json
import math
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from trader.config import IST_TZ
from trader.data.tick_recorder import ReadOnlyTickAdapter, TickEvent
from trader.timing.live_paper_runner import (
    LivePaperConfig,
    LivePaperTradingRunner,
    UnresolvedEODPositionError,
)


def _ist(y: int, m: int, d: int, hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, ss, tzinfo=IST_TZ)


class _NoopAdapter(ReadOnlyTickAdapter):
    provider_name = "upstox_v3"

    def validate_credentials(self) -> None:
        return None

    def stream(self, symbols: list[str], on_tick: Any) -> None:
        return None

    def stop(self) -> None:
        return None


def _seed_pos(runner: LivePaperTradingRunner, symbol: str, qty: int = 10, price: float = 1300.0) -> None:
    runner.portfolio.submit_order(
        symbol=symbol,
        side="BUY",
        quantity=qty,
        price=price,
        timestamp=_ist(2026, 12, 14, 10, 30, 0),
        stop_loss=price * 0.98,
        target=price * 1.04,
    )


def test_fi01_missing_observation_marks_unresolved(tmp_path: Path) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi01",
        config=LivePaperConfig(initial_capital_inr=50_000.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    res = runner.enforce_eod_square_off(trigger_source="TEST", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    assert res["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"
    assert res["eod_positions_unresolved"] == 1
    assert runner._unresolved_eod_positions["RELIANCE"]["reason"] == "NO_MARKET_OBSERVATION"
    assert len(runner._trades) == 0


def test_fi02_stale_observation_marks_unresolved(tmp_path: Path) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi02",
        config=LivePaperConfig(initial_capital_inr=50_000.0, eod_max_observation_age_seconds=5.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    runner._handle_tick(
        TickEvent(symbol="RELIANCE", timestamp_ist=_ist(2026, 12, 14, 15, 14, 50), ltp=1310.0, volume_delta=10, provider="upstox_v3")
    )
    res = runner.enforce_eod_square_off(trigger_source="TEST", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    assert res["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"
    assert runner._unresolved_eod_positions["RELIANCE"]["reason"].startswith("STALE_MARKET_OBSERVATION")
    assert len(runner._trades) == 0


def test_fi03_future_timestamp_observation_rejected(tmp_path: Path) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi03",
        config=LivePaperConfig(initial_capital_inr=50_000.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    runner._active_session_date = _ist(2026, 12, 14, 15, 15, 0).date()
    runner._last_market_observation["RELIANCE"] = {
        "symbol": "RELIANCE",
        "price": 1315.0,
        "timestamp_ist": _ist(2026, 12, 14, 15, 15, 10),  # 10s in the future
    }
    res = runner.enforce_eod_square_off(trigger_source="TEST", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    assert res["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"
    assert runner._unresolved_eod_positions["RELIANCE"]["reason"] == "FUTURE_OBSERVATION_TIMESTAMP"
    assert len(runner._trades) == 0


def test_fi04_wrong_symbol_observation_rejected(tmp_path: Path) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi04",
        config=LivePaperConfig(initial_capital_inr=50_000.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    runner._active_session_date = _ist(2026, 12, 14, 15, 15, 0).date()
    runner._last_market_observation["RELIANCE"] = {
        "symbol": "TCS",  # Mismatched symbol stored under RELIANCE key
        "price": 3500.0,
        "timestamp_ist": _ist(2026, 12, 14, 15, 14, 59),
    }
    res = runner.enforce_eod_square_off(trigger_source="TEST", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    assert res["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"
    assert runner._unresolved_eod_positions["RELIANCE"]["reason"] == "SYMBOL_MISMATCH"
    assert len(runner._trades) == 0


@pytest.mark.parametrize("bad_price", [0.0, -50.0, math.nan, math.inf, -math.inf])
def test_fi05_invalid_price_observation_rejected(tmp_path: Path, bad_price: float) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi05",
        config=LivePaperConfig(initial_capital_inr=50_000.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    runner._active_session_date = _ist(2026, 12, 14, 15, 15, 0).date()
    runner._last_market_observation["RELIANCE"] = {
        "symbol": "RELIANCE",
        "price": bad_price,
        "timestamp_ist": _ist(2026, 12, 14, 15, 14, 59),
    }
    res = runner.enforce_eod_square_off(trigger_source="TEST", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    assert res["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"
    assert runner._unresolved_eod_positions["RELIANCE"]["reason"] == "INVALID_OBSERVED_PRICE"
    assert len(runner._trades) == 0


def test_fi06_market_data_disconnect_exception_preserves_unresolved(tmp_path: Path) -> None:
    class _CrashAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            on_tick(
                TickEvent(
                    symbol=symbols[0],
                    timestamp_ist=_ist(2026, 12, 14, 15, 14, 0),
                    ltp=1308.0,
                    volume_delta=10,
                    provider="upstox_v3",
                )
            )
            raise ConnectionError("ws_dropped_at_1514")

        def stop(self) -> None:
            return None

    out_dir = tmp_path / "fi06"
    runner = LivePaperTradingRunner(
        adapter=_CrashAdapter(),
        output_dir=out_dir,
        config=LivePaperConfig(initial_capital_inr=50_000.0, eod_max_observation_age_seconds=5.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    with pytest.raises(ConnectionError, match="ws_dropped_at_1514"):
        runner.run(["RELIANCE"])
    # Position must remain open/unresolved in persisted checkpoint (zero fabricated fill!)
    assert runner.portfolio.positions.get_position("RELIANCE") is not None
    assert len(runner._trades) == 0
    ckpt = json.loads((out_dir / "session_checkpoint.json").read_text(encoding="utf-8"))
    assert ckpt["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"
    assert len(ckpt["unresolved_eod_positions"]) == 1


def test_fi07_persistence_failure_blocks_false_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi07",
        config=LivePaperConfig(initial_capital_inr=50_000.0, eod_persistence_max_retries=2),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    monkeypatch.setattr(runner, "_persist_runner_checkpoint", lambda: (_ for _ in ()).throw(OSError("io_error")))
    res = runner.enforce_eod_square_off(trigger_source="TEST", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    assert res["eod_square_off_status"] == "EOD_CHECKPOINT_PERSISTENCE_FAILED"
    assert res["eod_checkpoint_persisted"] is False
    assert res["eod_persistence_error"] == "OSError"
    assert runner._eod_entries_blocked is True


def test_fi08_partial_persistence_failure_recovers_within_bounded_retry_zero_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi08",
        config=LivePaperConfig(initial_capital_inr=50_000.0, eod_persistence_max_retries=3),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    runner._handle_tick(
        TickEvent(symbol="RELIANCE", timestamp_ist=_ist(2026, 12, 14, 15, 14, 59), ltp=1315.0, volume_delta=50, provider="upstox_v3")
    )

    attempts = 0
    orig_persist = runner._persist_runner_checkpoint

    def _flaky_persist() -> Path:
        nonlocal attempts
        attempts += 1
        if attempts < 2:
            raise OSError("transient_io_blip")
        return orig_persist()

    monkeypatch.setattr(runner, "_persist_runner_checkpoint", _flaky_persist)
    res = runner.enforce_eod_square_off(trigger_source="TEST", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    assert attempts == 2
    assert res["eod_square_off_status"] == "COMPLETED"
    assert res["eod_checkpoint_persisted"] is True
    assert len(runner._trades) == 1


def test_fi09_repeated_watchdog_invocation_idempotent(tmp_path: Path) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi09",
        config=LivePaperConfig(initial_capital_inr=50_000.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE")
    runner._handle_tick(
        TickEvent(symbol="RELIANCE", timestamp_ist=_ist(2026, 12, 14, 15, 14, 59), ltp=1315.0, volume_delta=50, provider="upstox_v3")
    )
    r1 = runner.enforce_eod_square_off(trigger_source="W1", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    r2 = runner.enforce_eod_square_off(trigger_source="W2", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 1))
    assert r1["already_enforced"] is False
    assert r2["already_enforced"] is True
    assert len(runner._trades) == 1


def test_fi10_process_restart_during_enforcement_blocks_without_reconciliation(tmp_path: Path) -> None:
    out_dir = tmp_path / "fi10"
    runner1 = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        config=LivePaperConfig(initial_capital_inr=50_000.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner1, "RELIANCE")
    runner1.enforce_eod_square_off(trigger_source="W1", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))

    runner2 = LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=out_dir, enable_watchdogs=False)
    with pytest.raises(UnresolvedEODPositionError, match="RELIANCE"):
        runner2.run(["RELIANCE"])


def test_fi11_adapter_shutdown_failure_does_not_claim_stopped(tmp_path: Path) -> None:
    done = threading.Event()

    class _FailStopAdapter(ReadOnlyTickAdapter):
        provider_name = "upstox_v3"

        def validate_credentials(self) -> None:
            return None

        def stream(self, symbols: list[str], on_tick: Any) -> None:
            done.wait(timeout=1.5)

        def stop(self) -> None:
            done.set()
            raise OSError("socket_close_error")

    runner = LivePaperTradingRunner(
        adapter=_FailStopAdapter(),
        output_dir=tmp_path / "fi11",
        config=LivePaperConfig(initial_capital_inr=50_000.0, watchdog_poll_interval_seconds=0.01),
        now_fn=lambda: _ist(2026, 12, 14, 15, 31, 0),
        enable_watchdogs=True,
    )
    summary = runner.run(["RELIANCE"])
    assert summary.adapter_stop_attempted_at_ist is not None
    assert summary.adapter_stopped_at_ist is None
    assert summary.adapter_stop_status == "STOP_FAILED"
    assert summary.adapter_stop_error == "OSError"


def test_fi12_multiple_unresolved_positions_mixed_with_fresh_position(tmp_path: Path) -> None:
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=tmp_path / "fi12",
        config=LivePaperConfig(initial_capital_inr=200_000.0, eod_max_observation_age_seconds=5.0),
        now_fn=lambda: _ist(2026, 12, 14, 15, 15, 0),
        enable_watchdogs=False,
    )
    _seed_pos(runner, "RELIANCE", qty=10, price=1300.0)  # Will have fresh tick
    _seed_pos(runner, "TCS", qty=4, price=3500.0)        # Will have stale tick
    _seed_pos(runner, "ITC", qty=20, price=450.0)        # Will have NO tick

    runner._handle_tick(
        TickEvent(symbol="RELIANCE", timestamp_ist=_ist(2026, 12, 14, 15, 14, 59), ltp=1312.0, volume_delta=50, provider="upstox_v3")
    )
    runner._handle_tick(
        TickEvent(symbol="TCS", timestamp_ist=_ist(2026, 12, 14, 15, 14, 10), ltp=3520.0, volume_delta=20, provider="upstox_v3")
    )

    res = runner.enforce_eod_square_off(trigger_source="TEST", trigger_ts_ist=_ist(2026, 12, 14, 15, 15, 0))
    assert res["eod_square_off_status"] == "EOD_SQUARE_OFF_INCOMPLETE"
    assert res["eod_positions_closed"] == 1
    assert res["eod_positions_unresolved"] == 2
    assert len(runner._trades) == 1
    assert runner._trades[0].symbol == "RELIANCE"
    assert runner.portfolio.positions.get_position("RELIANCE") is None
    assert runner.portfolio.positions.get_position("TCS") is not None
    assert runner.portfolio.positions.get_position("ITC") is not None
    assert set(runner._unresolved_eod_positions.keys()) == {"TCS", "ITC"}
