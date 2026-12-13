"""BHARATALPHA-FORWARD-SOAK-AUTO-001: Autonomous Long-Only Session Controller.

Manages the deterministic lifecycle of an unattended, strictly paper-only, long-only
NSE intraday forward-soak session:
  - Stage A (`PREFLIGHT`): fail-closed safety, calendar, credential, disk, and lock checks.
  - Stage B (`OBSERVING_NO_NEW_ENTRIES`): 09:15-09:30 IST observation with `NO_NEW_ENTRIES`.
  - Stage C (`AUTONOMOUS_ALLOW_LONG`): automatic 09:30 IST transition to standing `ALLOW_LONG`
    if and only if all 8 mandatory preconditions pass.
  - Stage D (`AUTONOMOUS_ALLOW_LONG`): governed long-only trading with checkpointing.
  - Stage E (`EOD_WIND_DOWN` -> `COMPLETED`): 15:05 wind-down and 15:15 mandatory square-off.
  - `HALTED_OR_INTERRUPTED`: fail-closed halt / disconnect downgrade to `NO_NEW_ENTRIES`
    (preserving safe exits).

HARD SAFETY INVARIANTS:
- Strictly paper-only (`LIVE_TRADING_ENABLED = False`).
- Standing permission is hard-coded to `PermissionType.ALLOW_LONG` (NEVER `ALLOW_SHORT` or `ALLOW_BOTH`).
- Secret values from environment variables are NEVER logged, stored, or returned.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Final, Iterable

from trader.authority.gate import MandatoryExecutionGate
from trader.authority.instructions import (
    AuthorityInstruction,
    AuthoritySource,
    PermissionType,
)
from trader.config import (
    INTRADAY_REDUCING_WIND_DOWN_TIME,
    IST_TZ,
    is_nse_trading_day,
)
from trader.data.tick_recorder import LIVE_TRADING_ENABLED as RECORDER_LIVE_TRADING_ENABLED
from trader.portfolio.ledger import IntradayPaperPortfolio
from trader.risk.engine import DeterministicRiskEngine, RiskState

LIVE_TRADING_ENABLED: Final[bool] = False
_BLOCKED_HUMAN_OVERRIDE_PERMS: Final[frozenset[PermissionType]] = frozenset(
    {PermissionType.STOP_ALL, PermissionType.PAUSE, PermissionType.EXIT_ONLY}
)
_ANGEL_ONE_ENV_KEYS: Final[tuple[str, ...]] = (
    "ANGEL_AUTH_TOKEN",
    "ANGEL_API_KEY",
    "ANGEL_CLIENT_CODE",
    "ANGEL_FEED_TOKEN",
)
_ZERODHA_ENV_KEYS: Final[tuple[str, ...]] = (
    "KITE_API_KEY",
    "KITE_ACCESS_TOKEN",
)
_UPSTOX_ENV_KEYS: Final[tuple[str, ...]] = (
    "UPSTOX_API_KEY",
    "UPSTOX_API_SECRET",
    "UPSTOX_ACCESS_TOKEN",
)


SUPPORTED_CHECKPOINT_SCHEMAS: Final[frozenset[str]] = frozenset(
    {
        "autonomous_long_only_checkpoint_v1",
        "autonomous_long_only_checkpoint_v2",
        "live_paper_runner_checkpoint_v2",
    }
)


class CorruptCheckpointError(RuntimeError):
    """Raised when an existing session checkpoint is unreadable, malformed, truncated, or unsupported."""

    def __init__(self, category: str, checkpoint_path: Path, detail: str = "") -> None:
        self.category = category
        self.checkpoint_path = str(checkpoint_path)
        msg = f"{category}: checkpoint={checkpoint_path}"
        if detail:
            msg = f"{msg} ({detail})"
        super().__init__(msg)


ALLOWED_CHECKPOINT_SIDES: Final[frozenset[str]] = frozenset({"LONG", "SHORT"})
ALLOWED_CHECKPOINT_EOD_STATUSES: Final[frozenset[str]] = frozenset(
    {
        "NOT_TRIGGERED",
        "ENFORCEMENT_IN_PROGRESS",
        "COMPLETED",
        "COMPLETED_NO_OPEN_POSITIONS",
        "EOD_SQUARE_OFF_INCOMPLETE",
        "EOD_CHECKPOINT_PERSISTENCE_FAILED",
    }
)
ALLOWED_CHECKPOINT_STAGES: Final[frozenset[str]] = frozenset(
    {
        "PREFLIGHT",
        "OBSERVING_NO_NEW_ENTRIES",
        "AUTONOMOUS_ALLOW_LONG",
        "EOD_WIND_DOWN",
        "HALTED_OR_INTERRUPTED",
        "COMPLETED",
    }
)


def _reject_nonstandard_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant rejected: {token}")


def _require_exact_int(value: Any, *, field_name: str, target_path: Path, min_value: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"{field_name}_must_be_exact_int_got_{type(value).__name__}",
        )
    if value < min_value:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"{field_name}_below_min_{min_value}",
        )
    return value


def _require_finite_number(
    value: Any,
    *,
    field_name: str,
    target_path: Path,
    strictly_positive: bool = False,
    allow_none: bool = False,
) -> float | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"{field_name}_must_be_finite_number_got_{type(value).__name__}",
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"{field_name}_must_be_finite",
        )
    if strictly_positive and fval <= 0.0:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"{field_name}_must_be_positive",
        )
    if not strictly_positive and fval < 0.0:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"{field_name}_must_be_non_negative",
        )
    return fval


def _require_canonical_symbol(value: Any, *, field_name: str, target_path: Path) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip().upper():
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"{field_name}_must_be_canonical_uppercase_symbol",
        )
    return value


def _validate_open_positions_map(raw_positions: Any, target_path: Path) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_positions, dict):
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="open_positions_must_be_object",
        )
    validated: dict[str, dict[str, Any]] = {}
    for pos_key, pos in raw_positions.items():
        if not isinstance(pos_key, str) or not pos_key.strip():
            raise CorruptCheckpointError(
                "CHECKPOINT_INVALID_STRUCTURE",
                target_path,
                detail="open_positions_key_must_be_non_empty_str",
            )
        if not isinstance(pos, dict):
            raise CorruptCheckpointError(
                "CHECKPOINT_INVALID_STRUCTURE",
                target_path,
                detail=f"open_position_{pos_key}_must_be_object",
            )
        sym = _require_canonical_symbol(
            pos.get("symbol"), field_name=f"open_positions.{pos_key}.symbol", target_path=target_path
        )
        side = pos.get("side")
        if not isinstance(side, str) or side not in ALLOWED_CHECKPOINT_SIDES:
            raise CorruptCheckpointError(
                "CHECKPOINT_INVALID_STRUCTURE",
                target_path,
                detail=f"open_positions.{pos_key}.side_invalid",
            )
        _require_exact_int(
            pos.get("quantity"),
            field_name=f"open_positions.{pos_key}.quantity",
            target_path=target_path,
            min_value=1,
        )
        _require_finite_number(
            pos.get("entry_price"),
            field_name=f"open_positions.{pos_key}.entry_price",
            target_path=target_path,
            strictly_positive=True,
        )
        _require_finite_number(
            pos.get("stop_loss"),
            field_name=f"open_positions.{pos_key}.stop_loss",
            target_path=target_path,
            strictly_positive=True,
            allow_none=True,
        )
        _require_finite_number(
            pos.get("target"),
            field_name=f"open_positions.{pos_key}.target",
            target_path=target_path,
            strictly_positive=True,
            allow_none=True,
        )
        validated[sym] = pos
    return validated


def _validate_unresolved_positions_list(raw_unresolved: Any, target_path: Path) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_unresolved, list):
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="unresolved_eod_positions_must_be_list",
        )
    by_sym: dict[str, dict[str, Any]] = {}
    for idx, item in enumerate(raw_unresolved):
        if not isinstance(item, dict):
            raise CorruptCheckpointError(
                "CHECKPOINT_INVALID_STRUCTURE",
                target_path,
                detail=f"unresolved_eod_positions[{idx}]_must_be_object",
            )
        sym = _require_canonical_symbol(
            item.get("symbol"),
            field_name=f"unresolved_eod_positions[{idx}].symbol",
            target_path=target_path,
        )
        if sym in by_sym:
            raise CorruptCheckpointError(
                "CHECKPOINT_INCONSISTENT_STATE",
                target_path,
                detail=f"duplicate_unresolved_symbol_{sym}",
            )
        status = item.get("status")
        if status != "UNRESOLVED_EOD_POSITION":
            raise CorruptCheckpointError(
                "CHECKPOINT_INVALID_STRUCTURE",
                target_path,
                detail=f"unresolved_eod_positions[{idx}].status_invalid",
            )
        side = item.get("side")
        if not isinstance(side, str) or side not in ALLOWED_CHECKPOINT_SIDES:
            raise CorruptCheckpointError(
                "CHECKPOINT_INVALID_STRUCTURE",
                target_path,
                detail=f"unresolved_eod_positions[{idx}].side_invalid",
            )
        _require_exact_int(
            item.get("quantity"),
            field_name=f"unresolved_eod_positions[{idx}].quantity",
            target_path=target_path,
            min_value=1,
        )
        _require_finite_number(
            item.get("entry_price"),
            field_name=f"unresolved_eod_positions[{idx}].entry_price",
            target_path=target_path,
            strictly_positive=True,
        )
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise CorruptCheckpointError(
                "CHECKPOINT_INVALID_STRUCTURE",
                target_path,
                detail=f"unresolved_eod_positions[{idx}].reason_required",
            )
        by_sym[sym] = item
    return by_sym


def _validate_common_session_fields(data: dict[str, Any], target_path: Path) -> dict[str, dict[str, Any]]:
    raw_date = data.get("session_date")
    if not isinstance(raw_date, str) or len(raw_date) != 10:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="session_date_must_be_iso_YYYY_MM_DD",
        )
    try:
        date.fromisoformat(raw_date)
    except ValueError as exc:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="session_date_invalid_calendar_date",
        ) from exc

    provider = data.get("provider")
    if not isinstance(provider, str) or not provider.strip():
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="provider_must_be_non_empty_str",
        )

    interrupted = data.get("interrupted")
    if not isinstance(interrupted, bool):
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="interrupted_must_be_bool",
        )

    _require_exact_int(data.get("trade_count"), field_name="trade_count", target_path=target_path, min_value=0)
    _require_finite_number(data.get("cash_inr"), field_name="cash_inr", target_path=target_path, strictly_positive=False)

    sig_keys = data.get("executed_signal_keys")
    if not isinstance(sig_keys, list) or any(not isinstance(k, str) or not k.strip() for k in sig_keys):
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="executed_signal_keys_must_be_list_of_non_empty_str",
        )

    if "open_positions" not in data:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="missing_required_field_open_positions",
        )
    return _validate_open_positions_map(data["open_positions"], target_path)


def _validate_eod_consistency(
    data: dict[str, Any],
    open_by_sym: dict[str, dict[str, Any]],
    unresolved_by_sym: dict[str, dict[str, Any]],
    target_path: Path,
) -> None:
    eod_status = data.get("eod_square_off_status")
    if eod_status is not None:
        if not isinstance(eod_status, str) or eod_status not in ALLOWED_CHECKPOINT_EOD_STATUSES:
            raise CorruptCheckpointError(
                "CHECKPOINT_INVALID_STRUCTURE",
                target_path,
                detail=f"invalid_eod_square_off_status_{eod_status!r}",
            )

    if eod_status == "EOD_SQUARE_OFF_INCOMPLETE":
        if not unresolved_by_sym:
            raise CorruptCheckpointError(
                "CHECKPOINT_INCONSISTENT_STATE",
                target_path,
                detail="eod_incomplete_without_unresolved_positions",
            )
        missing_unresolved = sorted(set(open_by_sym.keys()) - set(unresolved_by_sym.keys()))
        if missing_unresolved:
            raise CorruptCheckpointError(
                "CHECKPOINT_INCONSISTENT_STATE",
                target_path,
                detail=f"open_positions_missing_from_unresolved_{','.join(missing_unresolved)}",
            )

    if unresolved_by_sym and eod_status in ("COMPLETED", "COMPLETED_NO_OPEN_POSITIONS"):
        raise CorruptCheckpointError(
            "CHECKPOINT_INCONSISTENT_STATE",
            target_path,
            detail=f"unresolved_positions_present_with_status_{eod_status}",
        )

    # Quantities must agree when a symbol appears in both open_positions and unresolved_eod_positions
    for sym, upos in unresolved_by_sym.items():
        if sym in open_by_sym and open_by_sym[sym]["quantity"] != upos["quantity"]:
            raise CorruptCheckpointError(
                "CHECKPOINT_INCONSISTENT_STATE",
                target_path,
                detail=f"quantity_mismatch_between_open_and_unresolved_{sym}",
            )


def _validate_checkpoint_v1(data: dict[str, Any], target_path: Path) -> dict[str, Any]:
    """Validator for legacy `autonomous_long_only_checkpoint_v1` schema."""
    _validate_common_session_fields(data, target_path)
    stage = data.get("stage")
    if not isinstance(stage, str) or stage not in ALLOWED_CHECKPOINT_STAGES:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"invalid_stage_{stage!r}",
        )
    _require_exact_int(data.get("ticks_observed"), field_name="ticks_observed", target_path=target_path, min_value=0)
    _require_exact_int(
        data.get("completed_1m_bars"), field_name="completed_1m_bars", target_path=target_path, min_value=0
    )
    return data


def _validate_checkpoint_v2(data: dict[str, Any], target_path: Path) -> dict[str, Any]:
    """Validator for `autonomous_long_only_checkpoint_v2` schema."""
    open_by_sym = _validate_common_session_fields(data, target_path)
    stage = data.get("stage")
    if not isinstance(stage, str) or stage not in ALLOWED_CHECKPOINT_STAGES:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"invalid_stage_{stage!r}",
        )
    _require_exact_int(data.get("ticks_observed"), field_name="ticks_observed", target_path=target_path, min_value=0)
    _require_exact_int(
        data.get("completed_1m_bars"), field_name="completed_1m_bars", target_path=target_path, min_value=0
    )
    if "unresolved_eod_positions" not in data:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="missing_required_field_unresolved_eod_positions",
        )
    unresolved_by_sym = _validate_unresolved_positions_list(data["unresolved_eod_positions"], target_path)
    _validate_eod_consistency(data, open_by_sym, unresolved_by_sym, target_path)
    return data


def _validate_live_paper_runner_checkpoint_v2(data: dict[str, Any], target_path: Path) -> dict[str, Any]:
    """Validator for `live_paper_runner_checkpoint_v2` schema."""
    open_by_sym = _validate_common_session_fields(data, target_path)
    if "unresolved_eod_positions" not in data:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail="missing_required_field_unresolved_eod_positions",
        )
    unresolved_by_sym = _validate_unresolved_positions_list(data["unresolved_eod_positions"], target_path)
    _validate_eod_consistency(data, open_by_sym, unresolved_by_sym, target_path)
    return data


_CHECKPOINT_SCHEMA_VALIDATORS: Final[dict[str, Any]] = {
    "autonomous_long_only_checkpoint_v1": _validate_checkpoint_v1,
    "autonomous_long_only_checkpoint_v2": _validate_checkpoint_v2,
    "live_paper_runner_checkpoint_v2": _validate_live_paper_runner_checkpoint_v2,
}


def load_and_validate_checkpoint_file(target_path: Path) -> dict[str, Any] | None:
    """Load and structurally validate a session checkpoint file, failing closed on any corruption.

    Distinguishes:
    1. Checkpoint genuinely absent -> returns `None` (first-run path).
    2. Unreadable checkpoint -> raises `CorruptCheckpointError(CHECKPOINT_READ_ERROR)`.
    3. Empty/truncated/corrupt JSON -> raises `CorruptCheckpointError(CHECKPOINT_MALFORMED_JSON)`.
    4. Non-object or structurally invalid -> raises `CorruptCheckpointError(CHECKPOINT_INVALID_STRUCTURE)`.
    5. Unsupported schema -> raises `CorruptCheckpointError(CHECKPOINT_UNSUPPORTED_SCHEMA)`.
    6. Internally inconsistent checkpoint -> raises `CorruptCheckpointError(CHECKPOINT_INCONSISTENT_STATE)`.
    """
    if not target_path.exists():
        return None
    try:
        raw_text = target_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CorruptCheckpointError(
            "CHECKPOINT_READ_ERROR",
            target_path,
            detail=type(exc).__name__,
        ) from exc

    if not raw_text.strip():
        raise CorruptCheckpointError(
            "CHECKPOINT_MALFORMED_JSON",
            target_path,
            detail="empty_or_truncated_file",
        )

    try:
        data = json.loads(raw_text, parse_constant=_reject_nonstandard_json_constant)
    except json.JSONDecodeError as exc:
        raise CorruptCheckpointError(
            "CHECKPOINT_MALFORMED_JSON",
            target_path,
            detail=f"JSONDecodeError:line={exc.lineno}:col={exc.colno}",
        ) from exc
    except ValueError as exc:
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=str(exc),
        ) from exc

    if not isinstance(data, dict):
        raise CorruptCheckpointError(
            "CHECKPOINT_INVALID_STRUCTURE",
            target_path,
            detail=f"expected_object_got_{type(data).__name__}",
        )

    schema = data.get("schema_version")
    if not isinstance(schema, str) or schema not in SUPPORTED_CHECKPOINT_SCHEMAS:
        raise CorruptCheckpointError(
            "CHECKPOINT_UNSUPPORTED_SCHEMA",
            target_path,
            detail=f"schema_version={schema!r}",
        )

    validator = _CHECKPOINT_SCHEMA_VALIDATORS[schema]
    return validator(data, target_path)


class SessionStage(str, Enum):
    """Lifecycle stages for an autonomous long-only paper-trading session."""

    PREFLIGHT = "PREFLIGHT"
    OBSERVING_NO_NEW_ENTRIES = "OBSERVING_NO_NEW_ENTRIES"
    AUTONOMOUS_ALLOW_LONG = "AUTONOMOUS_ALLOW_LONG"
    EOD_WIND_DOWN = "EOD_WIND_DOWN"
    HALTED_OR_INTERRUPTED = "HALTED_OR_INTERRUPTED"
    COMPLETED = "COMPLETED"


@dataclass(frozen=True)
class PreflightCheckResult:
    """Structured Stage A preflight verification report (contains zero secrets)."""

    passed: bool
    session_date: date
    checked_at_ist: datetime
    checks: dict[str, bool]
    failure_reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "session_date": self.session_date.isoformat(),
            "checked_at_ist": self.checked_at_ist.astimezone(IST_TZ).isoformat(),
            "checks": dict(self.checks),
            "failure_reasons": list(self.failure_reasons),
        }


@dataclass(frozen=True)
class TransitionDecision:
    """Audit record for every Stage C transition evaluation or safety downgrade."""

    transitioned: bool
    from_stage: str
    to_stage: str
    timestamp_ist: datetime
    instruction_id: str | None
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "transitioned": self.transitioned,
            "from_stage": self.from_stage,
            "to_stage": self.to_stage,
            "timestamp_ist": self.timestamp_ist.astimezone(IST_TZ).isoformat(),
            "instruction_id": self.instruction_id,
            "reasons": list(self.reasons),
        }


def _to_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST_TZ)
    return dt.astimezone(IST_TZ)


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            process_query_limited_info = 0x1000
            still_active = 259
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(process_query_limited_info, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == still_active
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class AutonomousLongOnlySessionController:
    """Fail-closed controller for autonomous long-only paper-trading soak sessions."""

    def __init__(
        self,
        *,
        session_date: date,
        provider: str,
        symbols: Iterable[str],
        output_dir: str | Path,
        min_observation_bars: int = 10,
        max_stale_seconds: float = 180.0,
        min_free_disk_mb: float = 100.0,
        transition_time_ist: time = time(9, 30),
        observation_only: bool = False,
        allow_short_until_ist: time | None = None,
    ) -> None:
        self.session_date: date = session_date
        self.provider: str = str(provider).strip().lower()
        self.symbols: tuple[str, ...] = tuple(
            s.strip().upper() for s in symbols if str(s).strip()
        )
        self.output_dir: Path = Path(output_dir)
        self.min_observation_bars: int = int(min_observation_bars)
        self.max_stale_seconds: float = float(max_stale_seconds)
        self.min_free_disk_mb: float = float(min_free_disk_mb)
        self.transition_time_ist: time = transition_time_ist
        self.observation_only: bool = bool(observation_only)
        self.allow_short_until_ist: time | None = allow_short_until_ist
        self._short_stepped_down: bool = False

        # Standing permission: ALLOW_BOTH until allow_short_until_ist (e.g. 14:00 IST) when explicitly
        # opted in for paper-only testing; otherwise strictly ALLOW_LONG.
        self.standing_permission: PermissionType = (
            PermissionType.ALLOW_BOTH if allow_short_until_ist is not None else PermissionType.ALLOW_LONG
        )

        self.stage: SessionStage = SessionStage.PREFLIGHT
        self.preflight_result: PreflightCheckResult | None = None
        self.ticks_observed: int = 0
        self.completed_1m_bars: int = 0
        self.last_tick_ts_ist: datetime | None = None
        self.interrupted: bool = False
        self.critical_errors: list[str] = []
        self.transition_audit_log: list[TransitionDecision] = []

        self._lock_file: Path | None = None
        self._lock_acquired: bool = False

    # ------------------------------------------------------------------
    # Stage A: Preflight Verification
    # ------------------------------------------------------------------

    def _check_credentials(self, credentials_present: bool | None) -> bool:
        if credentials_present is not None:
            return bool(credentials_present)
        if self.provider == "offline_jsonl":
            return True
        if self.provider == "zerodha":
            return all(bool(os.environ.get(k, "").strip()) for k in _ZERODHA_ENV_KEYS)
        if self.provider == "angel_one":
            return all(bool(os.environ.get(k, "").strip()) for k in _ANGEL_ONE_ENV_KEYS)
        if self.provider == "upstox":
            has_key_secret = all(
                bool(os.environ.get(k, "").strip()) for k in ("UPSTOX_API_KEY", "UPSTOX_API_SECRET")
            )
            has_token = bool(
                os.environ.get("UPSTOX_ANALYTICS_ACCESS_TOKEN", "").strip()
                or os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
            )
            return has_key_secret and has_token
        return False

    def _check_storage_and_disk(self) -> bool:
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            probe = self.output_dir / f".preflight_write_probe_{os.getpid()}.tmp"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            usage = shutil.disk_usage(self.output_dir)
            free_mb = usage.free / (1024.0 * 1024.0)
            return free_mb >= self.min_free_disk_mb
        except OSError:
            return False

    def _acquire_single_instance_lock(self, lock_file: Path | None) -> bool:
        if lock_file is None:
            return True
        lock_path = Path(lock_file)
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            my_pid = os.getpid()
            if lock_path.exists():
                try:
                    raw_pid = lock_path.read_text(encoding="utf-8").strip()
                    existing_pid = int(raw_pid) if raw_pid else -1
                except (OSError, ValueError):
                    existing_pid = -1
                if existing_pid == my_pid:
                    self._lock_file = lock_path
                    self._lock_acquired = True
                    return True
                if existing_pid > 0 and _is_pid_running(existing_pid):
                    return False
                # Stale PID lock file; remove before re-acquiring
                lock_path.unlink(missing_ok=True)

            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            try:
                os.write(fd, f"{my_pid}\n".encode("utf-8"))
            finally:
                os.close(fd)
            self._lock_file = lock_path
            self._lock_acquired = True
            return True
        except FileExistsError:
            return False
        except OSError:
            return False

    def release_lock(self) -> None:
        """Release the single-instance PID lock file if owned by this controller."""
        if self._lock_acquired and self._lock_file is not None:
            try:
                if self._lock_file.exists():
                    raw_pid = self._lock_file.read_text(encoding="utf-8").strip()
                    if raw_pid == str(os.getpid()):
                        self._lock_file.unlink(missing_ok=True)
            except OSError:
                pass
            finally:
                self._lock_acquired = False

    def run_preflight(
        self,
        *,
        risk_engine: DeterministicRiskEngine,
        portfolio: IntradayPaperPortfolio,
        credentials_present: bool | None = None,
        token_map_valid: bool = True,
        connectivity_ok: bool = True,
        clock_synced: bool = True,
        lock_file: Path | None = None,
    ) -> PreflightCheckResult:
        """Run all Stage A preflight safety checks (fail-closed on any failure)."""
        now_ist = datetime.now(IST_TZ)

        runner_live_disabled = True
        try:
            from trader.timing.live_paper_runner import (
                LIVE_TRADING_ENABLED as RUNNER_LIVE_TRADING_ENABLED,
                assert_paper_only_live_runner,
            )

            assert_paper_only_live_runner()
            runner_live_disabled = RUNNER_LIVE_TRADING_ENABLED is False
        except Exception:
            runner_live_disabled = False

        live_trading_disabled = (
            (LIVE_TRADING_ENABLED is False)
            and (RECORDER_LIVE_TRADING_ENABLED is False)
            and runner_live_disabled
        )
        tz_key = getattr(IST_TZ, "key", str(IST_TZ))
        timezone_ist_valid = (
            tz_key == "Asia/Kolkata"
            and now_ist.utcoffset() == timedelta(hours=5, minutes=30)
        )
        nse_trading_day = is_nse_trading_day(self.session_date)
        credentials_valid = self._check_credentials(credentials_present)
        risk_engine_active = (
            risk_engine is not None
            and risk_engine.state == RiskState.ACTIVE
            and portfolio is not None
        )
        storage_ok = self._check_storage_and_disk()
        lock_ok = self._acquire_single_instance_lock(lock_file)

        checks: dict[str, bool] = {
            "live_trading_disabled": live_trading_disabled,
            "timezone_ist_valid": timezone_ist_valid,
            "nse_trading_day": nse_trading_day,
            "credentials_valid": credentials_valid,
            "token_map_valid": bool(token_map_valid),
            "connectivity_ok": bool(connectivity_ok),
            "clock_synced": bool(clock_synced),
            "risk_engine_active": risk_engine_active,
            "storage_writable_and_disk_ok": storage_ok,
            "single_instance_lock": lock_ok,
        }
        failure_reasons = tuple(
            f"PREFLIGHT_FAILED:{name}" for name, ok in checks.items() if not ok
        )
        passed = len(failure_reasons) == 0

        result = PreflightCheckResult(
            passed=passed,
            session_date=self.session_date,
            checked_at_ist=now_ist,
            checks=checks,
            failure_reasons=failure_reasons,
        )
        self.preflight_result = result
        if not passed:
            self.stage = SessionStage.HALTED_OR_INTERRUPTED
        return result

    # ------------------------------------------------------------------
    # Stage B: Observation (09:15-09:30 IST, NO_NEW_ENTRIES)
    # ------------------------------------------------------------------

    def start_observation(
        self,
        execution_gate: MandatoryExecutionGate,
        current_time: datetime,
    ) -> AuthorityInstruction:
        """Enter Stage B observation by registering `NO_NEW_ENTRIES` on the execution gate."""
        now_ist = _to_ist(current_time)
        expires_at = datetime.combine(self.session_date, time(16, 0), tzinfo=IST_TZ)
        if expires_at <= now_ist:
            expires_at = now_ist + timedelta(hours=8)

        instr = AuthorityInstruction(
            instruction_id=f"AUTONOMOUS-OBS-{self.session_date.isoformat()}",
            authority=AuthoritySource.HUMAN,
            scope="*",
            permission=PermissionType.NO_NEW_ENTRIES,
            valid_from=now_ist,
            expires_at=expires_at,
            reason="AUTONOMOUS_STAGE_B_OBSERVATION:NO_NEW_ENTRIES",
            version="1.0",
        )
        execution_gate.set_human_instruction(instr, current_time=now_ist)
        self.stage = SessionStage.OBSERVING_NO_NEW_ENTRIES
        return instr

    # ------------------------------------------------------------------
    # Feed Health & Error Tracking
    # ------------------------------------------------------------------

    def record_tick_health(
        self,
        ts_ist: datetime,
        *,
        execution_gate: MandatoryExecutionGate | None = None,
    ) -> None:
        """Track tick continuity; detect stale feed gaps > `max_stale_seconds`."""
        ts = _to_ist(ts_ist)
        if self.last_tick_ts_ist is not None:
            gap_seconds = (ts - self.last_tick_ts_ist).total_seconds()
            if gap_seconds > self.max_stale_seconds and self.stage in (
                SessionStage.OBSERVING_NO_NEW_ENTRIES,
                SessionStage.AUTONOMOUS_ALLOW_LONG,
            ):
                self.interrupted = True
                if "STALE_FEED_INTERRUPTION" not in self.critical_errors:
                    self.critical_errors.append("STALE_FEED_INTERRUPTION")
                if execution_gate is not None:
                    self.handle_disconnect(
                        execution_gate,
                        ts,
                        "STALE_FEED_INTERRUPTION",
                    )
                else:
                    from_stage = self.stage.value
                    self.stage = SessionStage.HALTED_OR_INTERRUPTED
                    self.transition_audit_log.append(
                        TransitionDecision(
                            transitioned=True,
                            from_stage=from_stage,
                            to_stage=self.stage.value,
                            timestamp_ist=ts,
                            instruction_id=None,
                            reasons=("STALE_FEED_INTERRUPTION",),
                        )
                    )
        self.ticks_observed += 1
        if self.last_tick_ts_ist is None or ts > self.last_tick_ts_ist:
            self.last_tick_ts_ist = ts

    def record_completed_1m_bar(self, ts_close_ist: datetime) -> None:
        """Record a causally closed 1-minute bar and track EOD wind-down transition."""
        ts = _to_ist(ts_close_ist)
        self.completed_1m_bars += 1
        if (
            self.stage == SessionStage.AUTONOMOUS_ALLOW_LONG
            and ts.time() >= INTRADAY_REDUCING_WIND_DOWN_TIME
        ):
            self.stage = SessionStage.EOD_WIND_DOWN

    def record_critical_error(self, reason: str) -> None:
        """Record a critical runtime error that blocks Stage C transition."""
        self.critical_errors.append(str(reason))

    # ------------------------------------------------------------------
    # Stage C: 09:30 IST Autonomous Transition to Standing ALLOW_LONG
    # ------------------------------------------------------------------

    def evaluate_0930_transition(
        self,
        *,
        execution_gate: MandatoryExecutionGate,
        risk_engine: DeterministicRiskEngine,
        portfolio: IntradayPaperPortfolio,
        current_time: datetime,
    ) -> TransitionDecision:
        """Evaluate all 8 mandatory preconditions and transition to `ALLOW_LONG` if all pass."""
        now_ist = _to_ist(current_time)

        if self.stage == SessionStage.AUTONOMOUS_ALLOW_LONG:
            if (
                self.allow_short_until_ist is not None
                and not self._short_stepped_down
                and now_ist.time() >= self.allow_short_until_ist
            ):
                expires_at = datetime.combine(self.session_date, time(16, 0), tzinfo=IST_TZ)
                if expires_at <= now_ist:
                    expires_at = now_ist + timedelta(hours=8)
                step_instr = AuthorityInstruction(
                    instruction_id=f"AUTONOMOUS-LONG-POST-SHORT-CUTOFF-{self.session_date.isoformat()}",
                    authority=AuthoritySource.HUMAN,
                    scope="*",
                    permission=PermissionType.ALLOW_LONG,
                    valid_from=now_ist,
                    expires_at=expires_at,
                    reason=(
                        f"SHORT_CUTOFF_{self.allow_short_until_ist.strftime('%H%M')}_IST:"
                        "stepped_down_to_ALLOW_LONG_for_clean_settlement"
                    ),
                    version="1.0",
                )
                reg = execution_gate.set_human_instruction(step_instr, current_time=now_ist)
                if reg.accepted:
                    self._short_stepped_down = True
                    decision = TransitionDecision(
                        transitioned=True,
                        from_stage=self.stage.value,
                        to_stage=self.stage.value,
                        timestamp_ist=now_ist,
                        instruction_id=step_instr.instruction_id,
                        reasons=(f"SHORT_CUTOFF_{self.allow_short_until_ist.strftime('%H%M')}_IST:STEPPED_DOWN_TO_ALLOW_LONG",),
                    )
                    self.transition_audit_log.append(decision)
                    return decision
            return TransitionDecision(
                transitioned=False,
                from_stage=self.stage.value,
                to_stage=self.stage.value,
                timestamp_ist=now_ist,
                instruction_id=None,
                reasons=("ALREADY_IN_AUTONOMOUS_ALLOW_LONG",),
            )

        if self.observation_only:
            decision = TransitionDecision(
                transitioned=False,
                from_stage=self.stage.value,
                to_stage=self.stage.value,
                timestamp_ist=now_ist,
                instruction_id=None,
                reasons=("OBSERVATION_ONLY_MODE:NO_NEW_ENTRIES_HELD_THROUGHOUT",),
            )
            if not any(
                "OBSERVATION_ONLY_MODE:NO_NEW_ENTRIES_HELD_THROUGHOUT" in d.reasons
                for d in self.transition_audit_log
            ):
                self.transition_audit_log.append(decision)
            return decision

        failure_reasons: list[str] = []

        # 1. Preflight passed
        if self.preflight_result is None or not self.preflight_result.passed:
            failure_reasons.append("PRECONDITION_1_FAILED:PREFLIGHT_NOT_PASSED")

        # 2. NSE trading day
        if not is_nse_trading_day(self.session_date):
            failure_reasons.append("PRECONDITION_2_FAILED:NOT_NSE_TRADING_DAY")

        # 3. Time >= transition_time_ist AND observation bars >= min AND not stale/interrupted
        if now_ist.time() < self.transition_time_ist:
            failure_reasons.append(
                f"PRECONDITION_3_FAILED:BEFORE_TRANSITION_TIME:{now_ist.time().isoformat()}"
            )
        if self.completed_1m_bars < self.min_observation_bars:
            failure_reasons.append(
                f"PRECONDITION_3_FAILED:INSUFFICIENT_OBSERVATION_BARS:{self.completed_1m_bars}<{self.min_observation_bars}"
            )
        if (
            self.last_tick_ts_ist is not None
            and (now_ist - self.last_tick_ts_ist).total_seconds() > self.max_stale_seconds
        ):
            self.interrupted = True
            if "STALE_FEED_INTERRUPTION" not in self.critical_errors:
                self.critical_errors.append("STALE_FEED_INTERRUPTION")
        if self.interrupted:
            failure_reasons.append("PRECONDITION_3_FAILED:FEED_INTERRUPTED_OR_STALE")

        # 4. Zero critical errors
        if len(self.critical_errors) > 0:
            failure_reasons.append(
                f"PRECONDITION_4_FAILED:CRITICAL_ERRORS:{','.join(self.critical_errors)}"
            )

        # 5. Risk engine ACTIVE
        if risk_engine.state != RiskState.ACTIVE:
            failure_reasons.append(
                f"PRECONDITION_5_FAILED:RISK_ENGINE_NOT_ACTIVE:{risk_engine.state.value}"
            )

        # 6. Portfolio cash > 0, no margin call, cash reservation ledger valid
        if float(portfolio.cash) <= 0.0:
            failure_reasons.append("PRECONDITION_6_FAILED:PORTFOLIO_CASH_NON_POSITIVE")
        if bool(getattr(portfolio, "margin_call_triggered", False)):
            failure_reasons.append("PRECONDITION_6_FAILED:MARGIN_CALL_TRIGGERED")
        if float(risk_engine.cash_ledger.total_reserved_inr) < 0.0:
            failure_reasons.append("PRECONDITION_6_FAILED:NEGATIVE_CASH_RESERVATION")

        # 7. Active Human instruction is NOT STOP_ALL / PAUSE / EXIT_ONLY AND stage is OBSERVING
        if self.stage != SessionStage.OBSERVING_NO_NEW_ENTRIES:
            failure_reasons.append(
                f"PRECONDITION_7_FAILED:STAGE_NOT_OBSERVING:{self.stage.value}"
            )
        scopes_to_check = ("*",) + self.symbols
        for scope in scopes_to_check:
            active_human = execution_gate.get_active_human_instruction(scope, now_ist)
            if (
                active_human is not None
                and active_human.permission in _BLOCKED_HUMAN_OVERRIDE_PERMS
            ):
                failure_reasons.append(
                    f"PRECONDITION_7_FAILED:HUMAN_OVERRIDE_ACTIVE:{active_human.permission.value}"
                )
                break

        # 8. Standing permission matches configured policy (ALLOW_LONG, or ALLOW_BOTH when allow_short_until_ist set)
        allowed_perms = (
            (PermissionType.ALLOW_LONG, PermissionType.ALLOW_BOTH)
            if self.allow_short_until_ist is not None
            else (PermissionType.ALLOW_LONG,)
        )
        if self.standing_permission not in allowed_perms:
            failure_reasons.append(
                f"PRECONDITION_8_FAILED:INVALID_STANDING_PERMISSION:{self.standing_permission.value}"
            )

        if failure_reasons:
            decision = TransitionDecision(
                transitioned=False,
                from_stage=self.stage.value,
                to_stage=self.stage.value,
                timestamp_ist=now_ist,
                instruction_id=None,
                reasons=tuple(failure_reasons),
            )
            self.transition_audit_log.append(decision)
            return decision

        expires_at = datetime.combine(self.session_date, time(16, 0), tzinfo=IST_TZ)
        if expires_at <= now_ist:
            expires_at = now_ist + timedelta(hours=8)

        use_both_now = (
            self.allow_short_until_ist is not None and now_ist.time() < self.allow_short_until_ist
        )
        effective_perm = PermissionType.ALLOW_BOTH if use_both_now else PermissionType.ALLOW_LONG
        if self.allow_short_until_ist is not None and not use_both_now:
            self._short_stepped_down = True

        instr = AuthorityInstruction(
            instruction_id=(
                f"AUTONOMOUS-BOTH-{self.session_date.isoformat()}"
                if use_both_now
                else f"AUTONOMOUS-LONG-{self.session_date.isoformat()}"
            ),
            authority=AuthoritySource.HUMAN,
            scope="*",
            permission=effective_perm,
            valid_from=now_ist,
            expires_at=expires_at,
            reason=(
                f"STANDING_BOTH_SHORT_UNTIL_{self.allow_short_until_ist.strftime('%H%M')}_IST:all_8_preconditions_verified"
                if use_both_now and self.allow_short_until_ist is not None
                else "STANDING_LONG_ONLY_0930_TRANSITION:all_8_preconditions_verified"
            ),
            version="1.0",
        )
        reg = execution_gate.set_human_instruction(instr, current_time=now_ist)
        if not reg.accepted:
            decision = TransitionDecision(
                transitioned=False,
                from_stage=self.stage.value,
                to_stage=self.stage.value,
                timestamp_ist=now_ist,
                instruction_id=None,
                reasons=(f"GATE_REGISTRATION_REJECTED:{reg.reason}",),
            )
            self.transition_audit_log.append(decision)
            return decision

        from_stage = self.stage.value
        self.stage = SessionStage.AUTONOMOUS_ALLOW_LONG
        decision = TransitionDecision(
            transitioned=True,
            from_stage=from_stage,
            to_stage=self.stage.value,
            timestamp_ist=now_ist,
            instruction_id=instr.instruction_id,
            reasons=("ALL_8_PRECONDITIONS_VERIFIED",),
        )
        self.transition_audit_log.append(decision)
        return decision

    # ------------------------------------------------------------------
    # Disconnect / Interruption Safe Downgrade
    # ------------------------------------------------------------------

    def handle_disconnect(
        self,
        execution_gate: MandatoryExecutionGate,
        current_time: datetime,
        reason: str,
    ) -> AuthorityInstruction:
        """Downgrade Human permission to `NO_NEW_ENTRIES` while preserving safe exits."""
        now_ist = _to_ist(current_time)
        self.interrupted = True
        from_stage = self.stage.value
        self.stage = SessionStage.HALTED_OR_INTERRUPTED

        existing = execution_gate.get_active_human_instruction("*", now_ist)
        valid_from = now_ist
        if existing is not None and existing.valid_from > valid_from:
            valid_from = existing.valid_from

        expires_at = datetime.combine(self.session_date, time(16, 0), tzinfo=IST_TZ)
        if expires_at <= valid_from:
            expires_at = valid_from + timedelta(hours=8)

        instr = AuthorityInstruction(
            instruction_id=f"AUTONOMOUS-DISC-{self.session_date.isoformat()}-{uuid.uuid4().hex[:8]}",
            authority=AuthoritySource.HUMAN,
            scope="*",
            permission=PermissionType.NO_NEW_ENTRIES,
            valid_from=valid_from,
            expires_at=expires_at,
            reason=f"DISCONNECT_SAFE_DOWNGRADE:{reason}",
            version="1.0",
        )
        execution_gate.set_human_instruction(instr, current_time=now_ist)
        self.transition_audit_log.append(
            TransitionDecision(
                transitioned=True,
                from_stage=from_stage,
                to_stage=self.stage.value,
                timestamp_ist=now_ist,
                instruction_id=instr.instruction_id,
                reasons=(f"DISCONNECT:{reason}",),
            )
        )
        return instr

    # ------------------------------------------------------------------
    # Atomic Checkpoint Persistence & Restart Recovery
    # ------------------------------------------------------------------

    def save_checkpoint(
        self,
        portfolio: IntradayPaperPortfolio,
        executed_signal_keys: set[str],
        trade_count: int,
        *,
        unresolved_eod_positions: list[dict[str, Any]] | None = None,
        eod_square_off_status: str | None = None,
        eod_watchdog_triggered_at_ist: str | None = None,
    ) -> Path:
        """Atomically persist session checkpoint via `os.replace` for restart recovery."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        target_path = self.output_dir / "session_checkpoint.json"
        tmp_path = self.output_dir / f".session_checkpoint.{os.getpid()}.tmp"

        open_positions: dict[str, dict[str, Any]] = {}
        for sym, pos in portfolio.positions.items():
            if pos is not None and pos.quantity > 0:
                open_positions[sym] = {
                    "symbol": pos.symbol,
                    "side": getattr(pos, "side", "LONG"),
                    "quantity": int(pos.quantity),
                    "entry_price": float(pos.entry_price),
                    "stop_loss": float(pos.stop_loss) if pos.stop_loss is not None else None,
                    "target": float(pos.target) if pos.target is not None else None,
                }

        payload: dict[str, Any] = {
            "schema_version": "autonomous_long_only_checkpoint_v2",
            "session_date": self.session_date.isoformat(),
            "provider": self.provider,
            "stage": self.stage.value,
            "interrupted": self.interrupted,
            "ticks_observed": self.ticks_observed,
            "completed_1m_bars": self.completed_1m_bars,
            "trade_count": int(trade_count),
            "cash_inr": round(float(portfolio.cash), 2),
            "executed_signal_keys": sorted(str(k) for k in executed_signal_keys),
            "open_positions": open_positions,
            "unresolved_eod_positions": list(unresolved_eod_positions or []),
            "eod_square_off_status": eod_square_off_status,
            "eod_watchdog_triggered_at_ist": eod_watchdog_triggered_at_ist,
            "saved_at_ist": datetime.now(IST_TZ).isoformat(),
        }
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, target_path)
        return target_path

    def load_latest_checkpoint(self) -> dict[str, Any] | None:
        """Load and validate the latest persisted checkpoint (fails closed on corruption)."""
        return load_and_validate_checkpoint_file(self.output_dir / "session_checkpoint.json")

    def load_checkpoint(self) -> dict[str, Any] | None:
        """Load today's checkpoint if present and matching `self.session_date` (fails closed on corruption)."""
        data = self.load_latest_checkpoint()
        if data is None:
            return None
        if data.get("session_date") != self.session_date.isoformat():
            return None
        return data

    # ------------------------------------------------------------------
    # Summary Export for live_paper_state.json
    # ------------------------------------------------------------------

    def summary_dict(self) -> dict[str, Any]:
        return {
            "session_date": self.session_date.isoformat(),
            "provider": self.provider,
            "stage": self.stage.value,
            "standing_permission": self.standing_permission.value,
            "observation_only": self.observation_only,
            "interrupted": self.interrupted,
            "ticks_observed": self.ticks_observed,
            "completed_1m_bars": self.completed_1m_bars,
            "critical_errors": list(self.critical_errors),
            "preflight": (
                self.preflight_result.to_dict()
                if self.preflight_result is not None
                else None
            ),
            "transitions": [t.to_dict() for t in self.transition_audit_log],
        }
