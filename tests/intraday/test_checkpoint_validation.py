"""Part 4.6 — Strict Checkpoint Structural & Schema Validation Tests (25 Cases).

Covers all 25 required checkpoint validation cases:
1. Valid v1 checkpoint (`autonomous_long_only_checkpoint_v1`).
2. Valid v2 checkpoint (`autonomous_long_only_checkpoint_v2`).
3. Valid live-paper-runner checkpoint (`live_paper_runner_checkpoint_v2`).
4. Missing required field.
5. Incorrect field type.
6. Missing positions array/map.
7. Malformed position.
8. Invalid quantity (zero/negative/string).
9. Boolean quantity (True/False).
10. Fractional quantity (10.5).
11. NaN.
12. Infinity.
13. Invalid session date.
14. Invalid EOD state.
15. Invalid trade counter.
16. Invalid cash.
17. Malformed executed signal keys.
18. Unsupported schema.
19. Empty JSON.
20. Truncated JSON.
21. Corrupt JSON.
22. Permission/read error.
23. Structurally valid but internally inconsistent checkpoint.
24. Unresolved position accidentally omitted.
25. Restart after checkpoint validation failure.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from trader.data.tick_recorder import ReadOnlyTickAdapter
from trader.timing.autonomous_session_controller import (
    CorruptCheckpointError,
    load_and_validate_checkpoint_file,
)
from trader.timing.live_paper_runner import LivePaperTradingRunner


class _NoopAdapter(ReadOnlyTickAdapter):
    provider_name = "upstox_v3"

    def validate_credentials(self) -> None:
        return None

    def stream(self, symbols: list[str], on_tick: Any) -> None:
        return None

    def stop(self) -> None:
        return None


def _v1_payload() -> dict[str, Any]:
    return {
        "schema_version": "autonomous_long_only_checkpoint_v1",
        "session_date": "2026-12-14",
        "provider": "upstox",
        "stage": "AUTONOMOUS_ALLOW_LONG",
        "interrupted": False,
        "ticks_observed": 120,
        "completed_1m_bars": 20,
        "trade_count": 1,
        "cash_inr": 37000.0,
        "executed_signal_keys": ["RELIANCE|2026-12-14T09:35:00+05:30|BUY"],
        "open_positions": {
            "NSE:RELIANCE": {
                "symbol": "RELIANCE",
                "side": "LONG",
                "quantity": 10,
                "entry_price": 1300.0,
                "stop_loss": 1280.0,
                "target": 1350.0,
            }
        },
        "saved_at_ist": "2026-12-14T10:00:00+05:30",
    }


def _v2_payload() -> dict[str, Any]:
    return {
        **_v1_payload(),
        "schema_version": "autonomous_long_only_checkpoint_v2",
        "unresolved_eod_positions": [],
        "eod_square_off_status": "NOT_TRIGGERED",
        "eod_watchdog_triggered_at_ist": None,
    }


def _runner_v2_payload() -> dict[str, Any]:
    return {
        "schema_version": "live_paper_runner_checkpoint_v2",
        "session_date": "2026-12-14",
        "provider": "upstox_v3",
        "interrupted": False,
        "trade_count": 0,
        "cash_inr": 50000.0,
        "executed_signal_keys": [],
        "open_positions": {},
        "unresolved_eod_positions": [],
        "eod_square_off_status": "NOT_TRIGGERED",
        "eod_watchdog_triggered_at_ist": None,
        "saved_at_ist": "2026-12-14T10:00:00+05:30",
    }


def _write(tmp_path: Path, payload: dict[str, Any] | str, name: str = "session_checkpoint.json") -> Path:
    p = tmp_path / name
    if isinstance(payload, str):
        p.write_text(payload, encoding="utf-8")
    else:
        p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return p


def test_01_valid_v1_checkpoint_loads(tmp_path: Path) -> None:
    p = _write(tmp_path, _v1_payload())
    loaded = load_and_validate_checkpoint_file(p)
    assert loaded is not None
    assert loaded["schema_version"] == "autonomous_long_only_checkpoint_v1"
    assert loaded["open_positions"]["NSE:RELIANCE"]["quantity"] == 10


def test_02_valid_v2_checkpoint_loads(tmp_path: Path) -> None:
    p = _write(tmp_path, _v2_payload())
    loaded = load_and_validate_checkpoint_file(p)
    assert loaded is not None
    assert loaded["schema_version"] == "autonomous_long_only_checkpoint_v2"


def test_03_valid_live_paper_runner_checkpoint_loads(tmp_path: Path) -> None:
    p = _write(tmp_path, _runner_v2_payload())
    loaded = load_and_validate_checkpoint_file(p)
    assert loaded is not None
    assert loaded["schema_version"] == "live_paper_runner_checkpoint_v2"


def test_04_missing_required_field_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    del d["provider"]
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_05_incorrect_field_type_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["interrupted"] = "false"
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_06_missing_positions_field_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    del d["unresolved_eod_positions"]
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_07_malformed_position_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["open_positions"]["NSE:RELIANCE"] = "not-a-dict"
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


@pytest.mark.parametrize("bad_qty", [0, -5, "10", None])
def test_08_invalid_quantity_rejected(tmp_path: Path, bad_qty: Any) -> None:
    d = _v2_payload()
    d["open_positions"]["NSE:RELIANCE"]["quantity"] = bad_qty
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


@pytest.mark.parametrize("bad_bool", [True, False])
def test_09_boolean_quantity_rejected(tmp_path: Path, bad_bool: bool) -> None:
    d = _v2_payload()
    d["open_positions"]["NSE:RELIANCE"]["quantity"] = bad_bool
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_10_fractional_quantity_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["open_positions"]["NSE:RELIANCE"]["quantity"] = 10.5
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_11_nan_rejected(tmp_path: Path) -> None:
    raw = json.dumps(_runner_v2_payload()).replace("50000.0", "NaN")
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, raw))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_12_infinity_rejected(tmp_path: Path) -> None:
    raw = json.dumps(_runner_v2_payload()).replace("50000.0", "Infinity")
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, raw))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_13_invalid_session_date_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["session_date"] = "2026-02-30"
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_14_invalid_eod_state_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["eod_square_off_status"] = "MAGICALLY_CLOSED"
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_15_invalid_trade_counter_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["trade_count"] = -1
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_16_invalid_cash_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["cash_inr"] = -100.0
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_17_malformed_executed_signal_keys_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["executed_signal_keys"] = [123, ""]
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INVALID_STRUCTURE"


def test_18_unsupported_schema_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["schema_version"] = "legacy_unknown_v0"
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_UNSUPPORTED_SCHEMA"


def test_19_empty_json_rejected(tmp_path: Path) -> None:
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, "   "))
    assert exc.value.category == "CHECKPOINT_MALFORMED_JSON"


def test_20_truncated_json_rejected(tmp_path: Path) -> None:
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, '{"schema_version": "live_paper_runner'))
    assert exc.value.category == "CHECKPOINT_MALFORMED_JSON"


def test_21_corrupt_json_rejected(tmp_path: Path) -> None:
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, "NOT JSON AT ALL"))
    assert exc.value.category == "CHECKPOINT_MALFORMED_JSON"


def test_22_permission_read_error_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = _write(tmp_path, _runner_v2_payload())
    orig = Path.read_text

    def _fail_read(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == p:
            raise PermissionError("denied")
        return orig(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _fail_read)
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(p)
    assert exc.value.category == "CHECKPOINT_READ_ERROR"


def test_23_structurally_valid_but_inconsistent_checkpoint_rejected(tmp_path: Path) -> None:
    d = _runner_v2_payload()
    d["eod_square_off_status"] = "COMPLETED"
    d["unresolved_eod_positions"] = [
        {
            "symbol": "RELIANCE",
            "status": "UNRESOLVED_EOD_POSITION",
            "side": "LONG",
            "quantity": 10,
            "entry_price": 1300.0,
            "reason": "STALE_MARKET_OBSERVATION",
        }
    ]
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INCONSISTENT_STATE"


def test_24_unresolved_position_accidentally_omitted_rejected(tmp_path: Path) -> None:
    d = _v2_payload()
    d["eod_square_off_status"] = "EOD_SQUARE_OFF_INCOMPLETE"
    d["unresolved_eod_positions"] = []  # Omitted while RELIANCE is open under EOD_SQUARE_OFF_INCOMPLETE
    with pytest.raises(CorruptCheckpointError) as exc:
        load_and_validate_checkpoint_file(_write(tmp_path, d))
    assert exc.value.category == "CHECKPOINT_INCONSISTENT_STATE"


def test_25_restart_after_checkpoint_validation_failure_preserves_file_and_blocks(tmp_path: Path) -> None:
    d = _v2_payload()
    d["cash_inr"] = -999.0
    p = _write(tmp_path, d)
    orig_text = p.read_text(encoding="utf-8")

    # Startup 1 fails closed and leaves file untouched
    with pytest.raises(CorruptCheckpointError):
        LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=tmp_path, enable_watchdogs=False)
    assert p.read_text(encoding="utf-8") == orig_text

    # Startup 2 STILL fails closed (never silently recreated a clean session)
    with pytest.raises(CorruptCheckpointError):
        LivePaperTradingRunner(adapter=_NoopAdapter(), output_dir=tmp_path, enable_watchdogs=False)
    assert p.read_text(encoding="utf-8") == orig_text
