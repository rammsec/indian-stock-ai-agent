"""Part 3.7 — Strict Reconciliation Validator Tests (25 Positive & Negative Cases).

Verifies:
1. Valid reconciliation.
2. Missing expected symbol.
3. Unexpected additional symbol.
4. Duplicate symbol.
5. Quantity mismatch.
6. Fractional quantity (10.5, 10.7).
7. Boolean quantity (True, False).
8. Zero quantity.
9. Negative quantity.
10. Invalid numeric value (NaN, Infinity, string).
11. Naive timestamp.
12. Invalid timestamp.
13. Unknown top-level field.
14. Unknown position field.
15. Fabricated exit price field.
16. Synthetic fill field.
17. Arbitrary unsupported resolution decision.
18. Empty operator identity.
19. Empty reason.
20. Missing positions.
21. Corrupt JSON input.
22. Audit persistence failure.
23. Archive persistence failure.
24. Repeated reconciliation attempt.
25. Restart after failed reconciliation persistence.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from trader.config import IST_TZ
from trader.data.tick_recorder import ReadOnlyTickAdapter
from trader.timing.live_paper_runner import (
    ALLOWED_RECONCILIATION_DECISIONS,
    LivePaperTradingRunner,
    RECONCILIATION_SCHEMA_VERSION,
    UnresolvedEODPositionError,
)


class _NoopAdapter(ReadOnlyTickAdapter):
    provider_name = "upstox_v3"

    def validate_credentials(self) -> None:
        return None

    def stream(self, symbols: list[str], on_tick: Any) -> None:
        return None

    def stop(self) -> None:
        return None


def _seed_unresolved_checkpoint(out_dir: Path, positions: list[tuple[str, int]]) -> Path:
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


def _valid_record(positions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "schema_version": RECONCILIATION_SCHEMA_VERSION,
        "operator_id": "operator_ram",
        "reconciled_at_ist": datetime(2026, 12, 15, 8, 30, 0, tzinfo=IST_TZ).isoformat(),
        "reason": "Reviewed paper-only unresolved EOD exposure after Monday disconnect",
        "positions": positions
        if positions is not None
        else [
            {
                "symbol": "RELIANCE",
                "quantity": 10,
                "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED",
            },
            {
                "symbol": "TCS",
                "quantity": 4,
                "resolution_decision": "CONFIRMED_PAPER_CARRY_CLEARED",
            },
        ],
    }


def _run_with_record(tmp_path: Path, rec: Any) -> LivePaperTradingRunner:
    out_dir = tmp_path / "run"
    _seed_unresolved_checkpoint(out_dir, [("RELIANCE", 10), ("TCS", 4)])
    return LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=rec,
    )


def test_01_valid_reconciliation_succeeds_and_archives(tmp_path: Path) -> None:
    out_dir = tmp_path / "valid"
    ckpt = _seed_unresolved_checkpoint(out_dir, [("RELIANCE", 10), ("TCS", 4)])
    orig = ckpt.read_text(encoding="utf-8")
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=_valid_record(),
    )
    summary = runner.run(["RELIANCE"])
    assert len(summary.trades) == 0
    assert ckpt.read_text(encoding="utf-8") == orig
    archives = list((out_dir / "reconciled_checkpoints").glob("session_checkpoint_*.json"))
    assert len(archives) == 1
    assert archives[0].read_text(encoding="utf-8") == orig
    audit = json.loads((out_dir / "reconciliation_audit.jsonl").read_text(encoding="utf-8").strip())
    assert audit["operator_id"] == "operator_ram"
    assert audit["reconciliation_outcome"] == "ACCEPTED_NO_FABRICATED_FILL"
    assert len(audit["expected_positions"]) == 2


def test_02_missing_expected_symbol_rejected(tmp_path: Path) -> None:
    rec = _valid_record([{"symbol": "RELIANCE", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"}])
    with pytest.raises(UnresolvedEODPositionError, match="RECONCILIATION_INCOMPLETE"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_03_unexpected_additional_symbol_rejected(tmp_path: Path) -> None:
    rec = _valid_record(
        [
            {"symbol": "RELIANCE", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 4, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "ITC", "quantity": 5, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="RECONCILIATION_UNEXPECTED_SYMBOL"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_04_duplicate_symbol_rejected(tmp_path: Path) -> None:
    rec = _valid_record(
        [
            {"symbol": "RELIANCE", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "RELIANCE", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="Duplicate"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_05_quantity_mismatch_rejected(tmp_path: Path) -> None:
    rec = _valid_record(
        [
            {"symbol": "RELIANCE", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 3, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="RECONCILIATION_MISMATCH"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


@pytest.mark.parametrize("bad_qty", [10.5, 10.7, 10.0])
def test_06_fractional_and_float_quantity_rejected(tmp_path: Path, bad_qty: float) -> None:
    rec = _valid_record(
        [
            {"symbol": "RELIANCE", "quantity": bad_qty, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 4, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="exact positive integer"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


@pytest.mark.parametrize("bad_bool", [True, False])
def test_07_boolean_quantity_rejected(tmp_path: Path, bad_bool: bool) -> None:
    rec = _valid_record(
        [
            {"symbol": "RELIANCE", "quantity": bad_bool, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 4, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="exact positive integer"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_08_zero_quantity_rejected(tmp_path: Path) -> None:
    rec = _valid_record(
        [
            {"symbol": "RELIANCE", "quantity": 0, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 4, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="must be > 0"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_09_negative_quantity_rejected(tmp_path: Path) -> None:
    rec = _valid_record(
        [
            {"symbol": "RELIANCE", "quantity": -10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 4, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="must be > 0"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


@pytest.mark.parametrize("bad_val", [math.nan, math.inf, -math.inf, "10", None])
def test_10_invalid_numeric_quantity_rejected(tmp_path: Path, bad_val: Any) -> None:
    rec = _valid_record(
        [
            {"symbol": "RELIANCE", "quantity": bad_val, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 4, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="exact positive integer"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_11_naive_timestamp_rejected(tmp_path: Path) -> None:
    rec = _valid_record()
    rec["reconciled_at_ist"] = "2026-12-14T15:30:00"
    with pytest.raises(UnresolvedEODPositionError, match="timezone offset"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_12_invalid_timestamp_rejected(tmp_path: Path) -> None:
    rec = _valid_record()
    rec["reconciled_at_ist"] = "not-a-timestamp"
    with pytest.raises(UnresolvedEODPositionError, match="ISO-8601"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_13_unknown_top_level_field_rejected(tmp_path: Path) -> None:
    rec = _valid_record()
    rec["bypass_audit"] = True
    with pytest.raises(UnresolvedEODPositionError, match="Unexpected top-level"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_14_unknown_position_field_rejected(tmp_path: Path) -> None:
    rec = _valid_record()
    rec["positions"][0]["exchange_fill_id"] = "FAKE-123"
    with pytest.raises(UnresolvedEODPositionError, match="Unexpected position field"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_15_fabricated_exit_price_field_rejected(tmp_path: Path) -> None:
    rec = _valid_record()
    rec["positions"][0]["fabricated_exit_price"] = 1310.0
    with pytest.raises(UnresolvedEODPositionError, match="Unexpected position field"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_16_synthetic_fill_field_rejected(tmp_path: Path) -> None:
    rec = _valid_record()
    rec["positions"][0]["synthetic_fill_price"] = 1310.0
    with pytest.raises(UnresolvedEODPositionError, match="Unexpected position field"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_17_unsupported_resolution_decision_rejected(tmp_path: Path) -> None:
    assert "CLOSED_AT_ESTIMATED_PRICE" not in ALLOWED_RECONCILIATION_DECISIONS
    rec = _valid_record()
    rec["positions"][0]["resolution_decision"] = "CLOSED_AT_ESTIMATED_PRICE"
    with pytest.raises(UnresolvedEODPositionError, match="Unsupported resolution_decision"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_18_empty_operator_identity_rejected(tmp_path: Path) -> None:
    rec = _valid_record()
    rec["operator_id"] = "   "
    with pytest.raises(UnresolvedEODPositionError, match="operator_id"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_19_empty_reason_rejected(tmp_path: Path) -> None:
    rec = _valid_record()
    rec["reason"] = ""
    with pytest.raises(UnresolvedEODPositionError, match="reason"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_20_missing_positions_rejected(tmp_path: Path) -> None:
    rec = _valid_record([])
    with pytest.raises(UnresolvedEODPositionError, match="positions"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])


def test_21_corrupt_json_input_file_rejected(tmp_path: Path) -> None:
    bad_file = tmp_path / "corrupt_reconcile.json"
    bad_file.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(UnresolvedEODPositionError, match="Could not parse"):
        _run_with_record(tmp_path, bad_file).run(["RELIANCE"])


def test_22_audit_persistence_failure_blocks_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "audit_fail"
    ckpt = _seed_unresolved_checkpoint(out_dir, [("RELIANCE", 10), ("TCS", 4)])
    orig = ckpt.read_text(encoding="utf-8")
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=_valid_record(),
    )

    def _boom_audit(_log: Path, _entry: dict[str, Any]) -> None:
        raise UnresolvedEODPositionError("RECONCILIATION_AUDIT_PERSISTENCE_FAILED: disk full")

    monkeypatch.setattr(runner, "_append_reconciliation_audit", _boom_audit)
    with pytest.raises(UnresolvedEODPositionError, match="RECONCILIATION_AUDIT_PERSISTENCE_FAILED"):
        runner.run(["RELIANCE"])
    assert runner._reconciliation_audit_entry is None
    assert ckpt.read_text(encoding="utf-8") == orig


def test_23_archive_persistence_failure_blocks_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "archive_fail"
    ckpt = _seed_unresolved_checkpoint(out_dir, [("RELIANCE", 10), ("TCS", 4)])
    orig = ckpt.read_text(encoding="utf-8")
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=_valid_record(),
    )

    def _boom_archive(_src: Path, _dst: Path) -> None:
        raise UnresolvedEODPositionError("RECONCILIATION_ARCHIVE_FAILED: disk full")

    monkeypatch.setattr(runner, "_archive_unresolved_checkpoint", _boom_archive)
    with pytest.raises(UnresolvedEODPositionError, match="RECONCILIATION_ARCHIVE_FAILED"):
        runner.run(["RELIANCE"])
    assert runner._reconciliation_audit_entry is None
    assert not (out_dir / "reconciliation_audit.jsonl").exists()
    assert ckpt.read_text(encoding="utf-8") == orig


def test_24_repeated_reconciliation_attempt_blocked(tmp_path: Path) -> None:
    out_dir = tmp_path / "repeat"
    _seed_unresolved_checkpoint(out_dir, [("RELIANCE", 10), ("TCS", 4)])
    runner = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=_valid_record(),
    )
    runner._validate_and_record_reconciliation()
    with pytest.raises(UnresolvedEODPositionError, match="RECONCILIATION_ALREADY_COMPLETED"):
        runner._validate_and_record_reconciliation()


def test_25_restart_after_failed_reconciliation_persistence_remains_recoverable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "restart_recover"
    ckpt = _seed_unresolved_checkpoint(out_dir, [("RELIANCE", 10), ("TCS", 4)])
    orig = ckpt.read_text(encoding="utf-8")

    # Attempt 1 fails during audit persistence
    runner1 = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=_valid_record(),
    )
    monkeypatch.setattr(
        runner1,
        "_append_reconciliation_audit",
        lambda _p, _e: (_ for _ in ()).throw(UnresolvedEODPositionError("RECONCILIATION_AUDIT_PERSISTENCE_FAILED")),
    )
    with pytest.raises(UnresolvedEODPositionError):
        runner1.run(["RELIANCE"])
    assert ckpt.read_text(encoding="utf-8") == orig

    # Restarted runner without reconciliation still blocks (original unresolved state preserved)
    runner2_blocked = LivePaperTradingRunner(
        adapter=_NoopAdapter(), output_dir=out_dir, enable_watchdogs=False
    )
    with pytest.raises(UnresolvedEODPositionError):
        runner2_blocked.run(["RELIANCE"])

    # Restarted runner with valid reconciliation now succeeds cleanly
    runner3_ok = LivePaperTradingRunner(
        adapter=_NoopAdapter(),
        output_dir=out_dir,
        enable_watchdogs=False,
        reconciliation_record=_valid_record(),
    )
    summary = runner3_ok.run(["RELIANCE"])
    assert summary.session_status == "COMPLETED"
    assert len(summary.trades) == 0


def test_lowercase_non_canonical_symbol_rejected(tmp_path: Path) -> None:
    rec = _valid_record(
        [
            {"symbol": "reliance", "quantity": 10, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
            {"symbol": "TCS", "quantity": 4, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"},
        ]
    )
    with pytest.raises(UnresolvedEODPositionError, match="canonical uppercase"):
        _run_with_record(tmp_path, rec).run(["RELIANCE"])
