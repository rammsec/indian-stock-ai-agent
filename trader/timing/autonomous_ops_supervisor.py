"""BharatAlpha Autonomous Operations, Recovery, Market Review & Learning Supervisor.

HARD SAFETY INVARIANTS (IMMUTABLE):
  - TRADING_MODE=PAPER
  - LIVE_ORDERS_ENABLED=false
  - LIVE_TRADING_ENABLED=False
  - READ_ONLY_MODE=True
  - NEVER places/transmits broker orders, modifies risk limits, changes deterministic
    entry/exit rules, lowers ML/council thresholds, or forces trades during inactivity.
  - Counterfactual recommendations are strictly analytical (COUNTERFACTUAL_SHADOW_ONLY)
    and never mixed with paper fills or ledger entries.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import socket
import threading
import time as _time
import traceback
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Literal

from trader.config import IST_TZ
from trader.portfolio.cost_calculator import calculate_intraday_costs

LIVE_TRADING_ENABLED: bool = False
READ_ONLY_MODE: bool = True

_SECRET_PATTERN = re.compile(
    r"(?i)(bearer\s+[a-z0-9._-]+|access_token[\"'\s:=]+[^\s\"',}]+|api_secret[\"'\s:=]+[^\s\"',}]+|password[\"'\s:=]+[^\s\"',}]+)"
)


def sanitize_error_text(text: str) -> str:
    """Strip any potential credentials, tokens, or auth headers from error logs."""
    return _SECRET_PATTERN.sub("[REDACTED]", str(text))[:500]


def assert_supervisor_paper_only() -> None:
    """Fail-closed invariant check ensuring immutable PAPER / READ_ONLY mode."""
    if LIVE_TRADING_ENABLED is not False or READ_ONLY_MODE is not True:
        raise RuntimeError("SAFETY_VIOLATION: Supervisor requires LIVE_TRADING_ENABLED=False and READ_ONLY_MODE=True")
    trading_mode = os.environ.get("TRADING_MODE", "PAPER").upper()
    live_orders = os.environ.get("LIVE_ORDERS_ENABLED", "false").lower()
    if trading_mode != "PAPER" or live_orders != "false":
        raise RuntimeError(
            f"SAFETY_VIOLATION: TRADING_MODE={trading_mode!r}, LIVE_ORDERS_ENABLED={live_orders!r} forbidden"
        )


def get_process_create_time(pid: int) -> int | None:
    """Return Windows process creation FILETIME (100ns ticks) for reliable PID-reuse detection."""
    if pid <= 0:
        return None
    if os.name != "nt":
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

        creation, exit_t, kernel_t, user_t = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        exit_code = ctypes.c_uint32(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return None
        STILL_ACTIVE = 259
        if exit_code.value != STILL_ACTIVE:
            return None
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(creation), ctypes.byref(exit_t), ctypes.byref(kernel_t), ctypes.byref(user_t)
        ):
            return None
        return (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def verify_process_identity(
    pid: int,
    expected_create_time: int | None,
    *,
    lookup_fn: Callable[[int], int | None] | None = None,
) -> Literal["ALIVE_MATCH", "DEAD_OR_REUSED", "UNKNOWN"]:
    """Verify whether `pid` is alive AND matches `expected_create_time` (detects PID reuse)."""
    fn = lookup_fn or get_process_create_time
    if expected_create_time is None:
        return "UNKNOWN"
    try:
        actual = fn(pid)
    except Exception:
        return "UNKNOWN"
    if actual is None:
        return "DEAD_OR_REUSED"
    return "ALIVE_MATCH" if int(actual) == int(expected_create_time) else "DEAD_OR_REUSED"


# ----------------------------------------------------------------------
# FIX 2: Explicit Feed Freshness Assessment
# ----------------------------------------------------------------------


class FeedFreshnessState(str, Enum):
    FRESH = "FRESH"
    STALE = "STALE"
    DISCONNECTED = "DISCONNECTED"
    UNKNOWN = "UNKNOWN"
    INVALID_TIMESTAMP = "INVALID_TIMESTAMP"


@dataclass(frozen=True)
class FeedFreshnessAssessment:
    state: FeedFreshnessState
    is_fresh: bool
    tick_age_seconds: float | None
    threshold_seconds: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "is_fresh": self.is_fresh,
            "tick_age_seconds": round(self.tick_age_seconds, 3) if self.tick_age_seconds is not None else None,
            "threshold_seconds": self.threshold_seconds,
            "reason": self.reason,
        }


def assess_feed_freshness(
    *,
    last_accepted_tick_ist: datetime | None,
    now_ist: datetime,
    socket_connected: bool | None = True,
    threshold_sec: float = 30.0,
    max_future_skew_sec: float = 5.0,
) -> FeedFreshnessAssessment:
    """Assess true market-data freshness from the latest accepted tick timestamp."""
    if socket_connected is False:
        return FeedFreshnessAssessment(
            state=FeedFreshnessState.DISCONNECTED,
            is_fresh=False,
            tick_age_seconds=None,
            threshold_seconds=threshold_sec,
            reason="WebSocket feed is disconnected",
        )
    if not isinstance(now_ist, datetime) or now_ist.tzinfo is None:
        return FeedFreshnessAssessment(
            state=FeedFreshnessState.INVALID_TIMESTAMP,
            is_fresh=False,
            tick_age_seconds=None,
            threshold_seconds=threshold_sec,
            reason="Evaluation clock now_ist is naive or invalid",
        )
    if last_accepted_tick_ist is None:
        return FeedFreshnessAssessment(
            state=FeedFreshnessState.UNKNOWN,
            is_fresh=False,
            tick_age_seconds=None,
            threshold_seconds=threshold_sec,
            reason="No accepted ticks recorded yet",
        )
    if not isinstance(last_accepted_tick_ist, datetime) or last_accepted_tick_ist.tzinfo is None:
        return FeedFreshnessAssessment(
            state=FeedFreshnessState.INVALID_TIMESTAMP,
            is_fresh=False,
            tick_age_seconds=None,
            threshold_seconds=threshold_sec,
            reason="Latest accepted tick timestamp is timezone-naive or invalid",
        )

    age_sec = (now_ist.astimezone(IST_TZ) - last_accepted_tick_ist.astimezone(IST_TZ)).total_seconds()
    if age_sec < -abs(max_future_skew_sec):
        return FeedFreshnessAssessment(
            state=FeedFreshnessState.INVALID_TIMESTAMP,
            is_fresh=False,
            tick_age_seconds=age_sec,
            threshold_seconds=threshold_sec,
            reason=f"Future tick timestamp / clock skew detected ({age_sec:.2f}s)",
        )
    if age_sec > threshold_sec:
        return FeedFreshnessAssessment(
            state=FeedFreshnessState.STALE,
            is_fresh=False,
            tick_age_seconds=age_sec,
            threshold_seconds=threshold_sec,
            reason=f"Latest accepted tick age {age_sec:.2f}s exceeds {threshold_sec:.1f}s threshold",
        )
    return FeedFreshnessAssessment(
        state=FeedFreshnessState.FRESH,
        is_fresh=True,
        tick_age_seconds=max(0.0, age_sec),
        threshold_seconds=threshold_sec,
        reason="Accepted tick is within freshness threshold",
    )


class SupervisorHealth(str, Enum):
    INITIALISING = "INITIALISING"
    ACTIVE = "ACTIVE"
    DEGRADED = "DEGRADED"
    UNAVAILABLE = "UNAVAILABLE"
    CLOSED = "CLOSED"


class OperatingMode(str, Enum):
    NORMAL = "NORMAL"
    DEGRADED_SAFE_MODE = "DEGRADED_SAFE_MODE"
    HALTED = "HALTED"


class IncidentType(str, Enum):
    TRANSIENT_NETWORK_FAILURE = "TRANSIENT_NETWORK_FAILURE"
    AUTH_FAILURE = "AUTH_FAILURE"
    SUBSCRIPTION_FAILURE = "SUBSCRIPTION_FAILURE"
    AGENT_TIMEOUT = "AGENT_TIMEOUT"
    WORKER_CRASH = "WORKER_CRASH"
    CORRUPT_ARTEFACT = "CORRUPT_ARTEFACT"
    STALE_DATA = "STALE_DATA"
    DISK_OR_WRITE_ERROR = "DISK_OR_WRITE_ERROR"
    SUPERVISOR_INTERNAL_ERROR = "SUPERVISOR_INTERNAL_ERROR"


class RecoveryAction(str, Enum):
    RETRY_WITH_BACKOFF = "RETRY_WITH_BACKOFF"
    ISOLATE_AGENT_AND_FALLBACK = "ISOLATE_AGENT_AND_FALLBACK"
    SAFE_RESTART_AFTER_CHECKS = "SAFE_RESTART_AFTER_CHECKS"
    QUARANTINE_ARTEFACT = "QUARANTINE_ARTEFACT"
    ENTER_DEGRADED_SAFE_MODE = "ENTER_DEGRADED_SAFE_MODE"
    NO_RESTART_HEALTHY_SESSION = "NO_RESTART_HEALTHY_SESSION"
    BLOCKED_SAFETY_CHECK = "BLOCKED_SAFETY_CHECK"
    RECOVERY_ALREADY_IN_PROGRESS = "RECOVERY_ALREADY_IN_PROGRESS"


@dataclass(frozen=True)
class RecoveryOutcome:
    incident_id: str
    incident_type: IncidentType
    action: RecoveryAction
    recovered: bool
    operating_mode: OperatingMode
    attempt_number: int
    backoff_seconds: float
    details: str
    timestamp_ist: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "incident_type": self.incident_type.value,
            "action": self.action.value,
            "recovered": self.recovered,
            "operating_mode": self.operating_mode.value,
            "attempt_number": self.attempt_number,
            "backoff_seconds": self.backoff_seconds,
            "details": self.details,
            "timestamp_ist": self.timestamp_ist,
        }


def classify_network_failure(
    *,
    error_message: str = "",
    auth_error: bool = False,
    missing_subscriptions: list[str] | None = None,
    stale_after_connect: bool = False,
    repeated_failures: bool = False,
) -> IncidentType:
    """Pure decision classifier separating failure classification from recovery orchestration."""
    msg = error_message.lower()
    if auth_error or "401" in msg or "403" in msg or "unauthorized" in msg or "token" in msg:
        return IncidentType.AUTH_FAILURE
    if missing_subscriptions:
        return IncidentType.SUBSCRIPTION_FAILURE
    if stale_after_connect:
        return IncidentType.STALE_DATA
    if repeated_failures:
        return IncidentType.TRANSIENT_NETWORK_FAILURE
    return IncidentType.TRANSIENT_NETWORK_FAILURE


class AutonomousOpsSupervisor:
    """Self-monitoring, allowlisted self-healing, inactivity watchdog, and counterfactual learner."""

    def __init__(
        self,
        *,
        session_id: str,
        session_dir: Path,
        symbols: tuple[str, ...] | list[str],
        max_recovery_attempts: int = 3,
        recovery_window_minutes: int = 30,
        stale_tick_threshold_sec: float = 30.0,
        min_free_disk_mb: float = 200.0,
        enforce_singleton_lock: bool = True,
        process_lookup_fn: Callable[[int], int | None] | None = None,
    ) -> None:
        self.health: SupervisorHealth = SupervisorHealth.INITIALISING
        self._lock_acquired = False
        self.instance_id = uuid.uuid4().hex
        self._process_lookup_fn = process_lookup_fn
        try:
            assert_supervisor_paper_only()
            self.session_id = session_id
            self.session_dir = Path(session_dir)
            self.session_dir.mkdir(parents=True, exist_ok=True)
            self.quarantine_dir = self.session_dir / "quarantine"
            self.symbols = tuple(s.upper() for s in symbols)

            self.max_recovery_attempts = int(max_recovery_attempts)
            self.recovery_window = timedelta(minutes=int(recovery_window_minutes))
            self.stale_tick_threshold_sec = float(stale_tick_threshold_sec)
            self.min_free_disk_mb = float(min_free_disk_mb)

            self.supervisor_lock_path = self.session_dir / "ops_supervisor.lock"
            if enforce_singleton_lock:
                self._acquire_supervisor_lock()

            self.incidents_path = self.session_dir / "ops_incidents.jsonl"
            self.inactivity_path = self.session_dir / "inactivity_reviews.jsonl"
            self.counterfactual_path = self.session_dir / "counterfactual_recommendations.jsonl"

            self._lock = threading.Lock()
            self._recovery_in_progress = False
            self.operating_mode: OperatingMode = OperatingMode.NORMAL
            self._attempt_history: dict[str, list[datetime]] = defaultdict(list)
            self._isolated_agents: set[str] = set()
            self._inactivity_idempotency_keys: set[str] = set()
            self._counterfactuals: list[dict[str, Any]] = []
            self.write_errors_count: int = 0
            self.health = SupervisorHealth.ACTIVE
        except Exception:
            self.health = SupervisorHealth.UNAVAILABLE
            self.close()
            raise

    # ------------------------------------------------------------------
    # FIX 3: Atomic Lock Acquisition & Safe Stale-Lock Recovery
    # ------------------------------------------------------------------

    def _acquire_supervisor_lock(self) -> None:
        """Atomically acquire ops_supervisor.lock via O_CREAT|O_EXCL; reclaim only conclusively dead owners."""
        payload = {
            "pid": os.getpid(),
            "process_create_time": (self._process_lookup_fn or get_process_create_time)(os.getpid()),
            "host": socket.gethostname(),
            "session_id": self.session_id,
            "lock_created_at_ist": datetime.now(IST_TZ).isoformat(),
            "instance_id": self.instance_id,
        }
        payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")

        for _ in range(2):
            try:
                fd = os.open(str(self.supervisor_lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, payload_bytes)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                self._lock_acquired = True
                return
            except FileExistsError:
                # Inspect existing lock owner strictly before deciding
                try:
                    existing = json.loads(self.supervisor_lock_path.read_text(encoding="utf-8"))
                    if not isinstance(existing, dict) or "pid" not in existing:
                        raise RuntimeError("LOCK_OWNER_UNKNOWN: malformed supervisor lock record")
                except RuntimeError:
                    raise
                except Exception as exc:
                    raise RuntimeError(f"LOCK_OWNER_UNKNOWN: unreadable supervisor lock ({type(exc).__name__})") from exc

                owner_pid = int(existing["pid"])
                owner_ct = existing.get("process_create_time")
                verdict = verify_process_identity(owner_pid, owner_ct, lookup_fn=self._process_lookup_fn)
                if verdict == "ALIVE_MATCH":
                    raise RuntimeError(
                        f"DUPLICATE_SUPERVISOR_BLOCKED: active owner pid={owner_pid} holds {self.supervisor_lock_path}"
                    )
                if verdict == "UNKNOWN":
                    raise RuntimeError(
                        f"LOCK_OWNER_UNKNOWN: cannot verify process identity for pid={owner_pid}"
                    )
                # Conclusively dead or PID reused -> safe stale lock cleanup, then retry atomic create once
                try:
                    self.supervisor_lock_path.unlink(missing_ok=True)
                except OSError as exc:
                    raise RuntimeError(f"LOCK_OWNER_UNKNOWN: failed removing stale lock: {exc}") from exc

        raise RuntimeError(f"DUPLICATE_SUPERVISOR_BLOCKED: atomic lock contention on {self.supervisor_lock_path}")

    def close(self) -> None:
        """Idempotently release lock ONLY if owned by this supervisor instance."""
        if getattr(self, "_lock_acquired", False):
            try:
                if self.supervisor_lock_path.exists():
                    existing = json.loads(self.supervisor_lock_path.read_text(encoding="utf-8"))
                    if isinstance(existing, dict) and existing.get("instance_id") == self.instance_id:
                        self.supervisor_lock_path.unlink(missing_ok=True)
            except Exception:
                pass
            self._lock_acquired = False
        if self.health != SupervisorHealth.UNAVAILABLE:
            self.health = SupervisorHealth.CLOSED

    def _append_jsonl(self, path: Path, payload: dict[str, Any]) -> bool:
        line = json.dumps(payload, separators=(",", ":")) + "\n"
        with self._lock:
            try:
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
                    fh.flush()
                return True
            except OSError:
                self.write_errors_count += 1
                self.operating_mode = OperatingMode.DEGRADED_SAFE_MODE
                self.health = SupervisorHealth.DEGRADED
                return False

    # ------------------------------------------------------------------
    # FIX 5: Structured Non-Silent Incident Reporting
    # ------------------------------------------------------------------

    def record_supervisor_incident(
        self,
        *,
        component: str,
        code: str,
        exc: Exception | None = None,
        message: str = "",
        recovery_attempt: int = 0,
        outcome: str = "RECORDED",
        now_ist: datetime | None = None,
    ) -> dict[str, Any]:
        """Record structured, secret-sanitised supervisor failure telemetry."""
        ts = (now_ist or datetime.now(IST_TZ)).astimezone(IST_TZ).isoformat()
        err_msg = sanitize_error_text(str(exc) if exc is not None else message)
        tb_ref = sanitize_error_text(traceback.format_exc()) if exc is not None else None
        record = {
            "incident_id": f"INC-SUP-{uuid.uuid4().hex[:8]}",
            "timestamp_ist": ts,
            "session_id": self.session_id,
            "component": component,
            "code": code,
            "exception_class": type(exc).__name__ if exc is not None else None,
            "message": err_msg,
            "traceback_summary": tb_ref,
            "recovery_attempt": int(recovery_attempt),
            "outcome": outcome,
            "supervisor_health": self.health.value,
            "operating_mode": self.operating_mode.value,
        }
        self._append_jsonl(self.incidents_path, record)
        return record

    def _record_attempt_and_check_limit(self, incident_key: str, now_ist: datetime) -> tuple[int, bool]:
        cutoff = now_ist - self.recovery_window
        hist = [ts for ts in self._attempt_history[incident_key] if ts >= cutoff]
        hist.append(now_ist)
        self._attempt_history[incident_key] = hist
        return len(hist), len(hist) > self.max_recovery_attempts

    # ------------------------------------------------------------------
    # FIX 6: Separated Network Recovery Decision & Orchestration
    # ------------------------------------------------------------------

    def handle_network_failure(
        self,
        *,
        now_ist: datetime,
        reconnect_fn: Callable[[], bool],
        resubscribe_fn: Callable[[tuple[str, ...]], bool | set[str] | list[str]],
        verify_fresh_ticks_fn: Callable[[], bool],
        verify_candles_resumed_fn: Callable[[], bool] | None = None,
        verify_checkpoint_advanced_fn: Callable[[], bool] | None = None,
    ) -> RecoveryOutcome:
        """Single-attempt allowlisted network recovery step with post-reconnect verification."""
        assert_supervisor_paper_only()
        ts = now_ist.astimezone(IST_TZ)
        incident_id = f"INC-NET-{uuid.uuid4().hex[:8]}"

        if self._recovery_in_progress:
            out = RecoveryOutcome(
                incident_id=incident_id,
                incident_type=IncidentType.TRANSIENT_NETWORK_FAILURE,
                action=RecoveryAction.RECOVERY_ALREADY_IN_PROGRESS,
                recovered=False,
                operating_mode=self.operating_mode,
                attempt_number=0,
                backoff_seconds=0.0,
                details="Duplicate concurrent recovery attempt blocked",
                timestamp_ist=ts.isoformat(),
            )
            self._append_jsonl(self.incidents_path, out.to_dict())
            return out

        attempt, exceeded = self._record_attempt_and_check_limit("network_ws", ts)
        if exceeded:
            self.operating_mode = OperatingMode.DEGRADED_SAFE_MODE
            self.health = SupervisorHealth.DEGRADED
            out = RecoveryOutcome(
                incident_id=incident_id,
                incident_type=IncidentType.TRANSIENT_NETWORK_FAILURE,
                action=RecoveryAction.ENTER_DEGRADED_SAFE_MODE,
                recovered=False,
                operating_mode=self.operating_mode,
                attempt_number=attempt,
                backoff_seconds=0.0,
                details=f"Exceeded {self.max_recovery_attempts} recovery attempts in {self.recovery_window}; entered DEGRADED_SAFE_MODE",
                timestamp_ist=ts.isoformat(),
            )
            self._append_jsonl(self.incidents_path, out.to_dict())
            return out

        backoff = float(2 ** (attempt - 1))
        self._recovery_in_progress = True
        try:
            reconnected = False
            resubscribed_complete = False
            fresh_ticks = False
            candles_resumed = True
            checkpoint_advanced = True
            missing_subs: list[str] = []
            try:
                reconnected = bool(reconnect_fn())
                if reconnected:
                    resub_res = resubscribe_fn(self.symbols)
                    if isinstance(resub_res, (set, list, tuple)):
                        got = {str(s).upper() for s in resub_res}
                        missing_subs = sorted(set(self.symbols) - got)
                        resubscribed_complete = len(missing_subs) == 0
                    else:
                        resubscribed_complete = bool(resub_res)
                if reconnected and resubscribed_complete:
                    fresh_ticks = bool(verify_fresh_ticks_fn())
                if reconnected and resubscribed_complete and fresh_ticks and verify_candles_resumed_fn is not None:
                    candles_resumed = bool(verify_candles_resumed_fn())
                if reconnected and resubscribed_complete and fresh_ticks and verify_checkpoint_advanced_fn is not None:
                    checkpoint_advanced = bool(verify_checkpoint_advanced_fn())
            except Exception as exc:
                inc_type = classify_network_failure(error_message=str(exc))
                out = RecoveryOutcome(
                    incident_id=incident_id,
                    incident_type=inc_type,
                    action=RecoveryAction.RETRY_WITH_BACKOFF,
                    recovered=False,
                    operating_mode=self.operating_mode,
                    attempt_number=attempt,
                    backoff_seconds=backoff,
                    details=f"Reconnect failed with {type(exc).__name__}: {sanitize_error_text(str(exc))}",
                    timestamp_ist=ts.isoformat(),
                )
                self._append_jsonl(self.incidents_path, out.to_dict())
                return out

            recovered = reconnected and resubscribed_complete and fresh_ticks and candles_resumed and checkpoint_advanced
            inc_type = classify_network_failure(
                missing_subscriptions=missing_subs,
                stale_after_connect=(reconnected and resubscribed_complete and not fresh_ticks),
            )
            out = RecoveryOutcome(
                incident_id=incident_id,
                incident_type=inc_type,
                action=RecoveryAction.RETRY_WITH_BACKOFF,
                recovered=recovered,
                operating_mode=self.operating_mode,
                attempt_number=attempt,
                backoff_seconds=backoff,
                details=(
                    f"reconnected={reconnected}, resubscribed_complete={resubscribed_complete}, "
                    f"missing_subs={missing_subs}, fresh_ticks={fresh_ticks}, "
                    f"candles_resumed={candles_resumed}, checkpoint_advanced={checkpoint_advanced}"
                ),
                timestamp_ist=ts.isoformat(),
            )
            self._append_jsonl(self.incidents_path, out.to_dict())
            return out
        finally:
            self._recovery_in_progress = False

    def execute_network_recovery_schedule(
        self,
        *,
        now_fn: Callable[[], datetime],
        reconnect_fn: Callable[[], bool],
        resubscribe_fn: Callable[[tuple[str, ...]], bool | set[str] | list[str]],
        verify_fresh_ticks_fn: Callable[[], bool],
        verify_candles_resumed_fn: Callable[[], bool] | None = None,
        verify_checkpoint_advanced_fn: Callable[[], bool] | None = None,
        backoff_schedule_sec: tuple[float, ...] = (1.0, 2.0, 4.0),
        sleep_fn: Callable[[float], None] = _time.sleep,
    ) -> list[RecoveryOutcome]:
        """Actually execute the bounded retry schedule (1s, 2s, 4s; max 3 attempts)."""
        assert_supervisor_paper_only()
        outcomes: list[RecoveryOutcome] = []
        for idx, delay in enumerate(backoff_schedule_sec[: self.max_recovery_attempts]):
            if idx > 0:
                sleep_fn(delay)
            out = self.handle_network_failure(
                now_ist=now_fn(),
                reconnect_fn=reconnect_fn,
                resubscribe_fn=resubscribe_fn,
                verify_fresh_ticks_fn=verify_fresh_ticks_fn,
                verify_candles_resumed_fn=verify_candles_resumed_fn,
                verify_checkpoint_advanced_fn=verify_checkpoint_advanced_fn,
            )
            outcomes.append(out)
            if out.recovered or out.action in (
                RecoveryAction.ENTER_DEGRADED_SAFE_MODE,
                RecoveryAction.RECOVERY_ALREADY_IN_PROGRESS,
            ):
                return outcomes

        # All scheduled attempts exhausted without recovery -> transition to DEGRADED_SAFE_MODE
        self.operating_mode = OperatingMode.DEGRADED_SAFE_MODE
        self.health = SupervisorHealth.DEGRADED
        self.record_supervisor_incident(
            component="network_recovery_orchestrator",
            code="NETWORK_RECOVERY_EXHAUSTED",
            message=f"All {len(outcomes)} retry attempts failed; transitioned to DEGRADED_SAFE_MODE",
            recovery_attempt=len(outcomes),
            outcome="DEGRADED_SAFE_MODE",
            now_ist=now_fn(),
        )
        return outcomes

    def handle_agent_timeout(
        self,
        *,
        agent_name: str,
        now_ist: datetime,
        timeout_sec: float,
    ) -> RecoveryOutcome:
        """Isolate failing shadow agent; NEVER restart active healthy trading session."""
        assert_supervisor_paper_only()
        ts = now_ist.astimezone(IST_TZ)
        attempt, exceeded = self._record_attempt_and_check_limit(f"agent:{agent_name}", ts)
        incident_id = f"INC-AGT-{uuid.uuid4().hex[:8]}"

        if exceeded:
            self._isolated_agents.add(agent_name)
            action = RecoveryAction.NO_RESTART_HEALTHY_SESSION
            details = f"Agent {agent_name} isolated after {attempt} timeouts (>{timeout_sec}s); primary paper session untouched"
        else:
            action = RecoveryAction.ISOLATE_AGENT_AND_FALLBACK
            details = f"Agent {agent_name} timed out (>{timeout_sec}s); fallback recorded, other agents preserved"

        out = RecoveryOutcome(
            incident_id=incident_id,
            incident_type=IncidentType.AGENT_TIMEOUT,
            action=action,
            recovered=True,
            operating_mode=self.operating_mode,
            attempt_number=attempt,
            backoff_seconds=0.0,
            details=details,
            timestamp_ist=ts.isoformat(),
        )
        self._append_jsonl(self.incidents_path, out.to_dict())
        return out

    def handle_worker_crash(
        self,
        *,
        now_ist: datetime,
        previous_pid_alive: bool,
        lock_owner_valid: bool,
        ledger_integrity_ok: bool,
        preflight_ok: bool,
        checkpoint_idempotent: bool,
        restart_fn: Callable[[], bool],
        pid_identity_matches: bool = True,
        checkpoint_readable: bool = True,
        positions_reconstructed_ok: bool = True,
        candle_tick_persistence_reconciled: bool = True,
    ) -> RecoveryOutcome:
        """Allowlisted crash recovery: fail-closed unless all 10 safety checks pass."""
        assert_supervisor_paper_only()
        ts = now_ist.astimezone(IST_TZ)
        attempt, exceeded = self._record_attempt_and_check_limit("worker_crash", ts)
        incident_id = f"INC-WKR-{uuid.uuid4().hex[:8]}"

        if exceeded:
            self.operating_mode = OperatingMode.DEGRADED_SAFE_MODE
            self.health = SupervisorHealth.DEGRADED
            out = RecoveryOutcome(
                incident_id=incident_id,
                incident_type=IncidentType.WORKER_CRASH,
                action=RecoveryAction.ENTER_DEGRADED_SAFE_MODE,
                recovered=False,
                operating_mode=self.operating_mode,
                attempt_number=attempt,
                backoff_seconds=0.0,
                details="Restart-loop protection triggered; entered DEGRADED_SAFE_MODE",
                timestamp_ist=ts.isoformat(),
            )
            self._append_jsonl(self.incidents_path, out.to_dict())
            return out

        blockers = []
        if previous_pid_alive:
            blockers.append("PREVIOUS_PID_STILL_ALIVE")
        if not pid_identity_matches:
            blockers.append("PID_IDENTITY_MISMATCH_OR_REUSE")
        if not lock_owner_valid:
            blockers.append("INVALID_OR_STALE_LOCK_OWNERSHIP")
        if not checkpoint_readable:
            blockers.append("CHECKPOINT_UNREADABLE")
        if not ledger_integrity_ok:
            blockers.append("LEDGER_INTEGRITY_FAILED")
        if not positions_reconstructed_ok:
            blockers.append("POSITIONS_RECONSTRUCTION_FAILED")
        if not checkpoint_idempotent:
            blockers.append("CHECKPOINT_NOT_IDEMPOTENT")
        if not candle_tick_persistence_reconciled:
            blockers.append("CANDLE_TICK_PERSISTENCE_UNRECONCILED")
        if not preflight_ok:
            blockers.append("PREFLIGHT_FAILED")

        if blockers:
            self.operating_mode = OperatingMode.DEGRADED_SAFE_MODE
            self.health = SupervisorHealth.DEGRADED
            out = RecoveryOutcome(
                incident_id=incident_id,
                incident_type=IncidentType.WORKER_CRASH,
                action=RecoveryAction.BLOCKED_SAFETY_CHECK,
                recovered=False,
                operating_mode=self.operating_mode,
                attempt_number=attempt,
                backoff_seconds=0.0,
                details=f"Restart blocked -> DEGRADED_SAFE_MODE: {', '.join(blockers)}",
                timestamp_ist=ts.isoformat(),
            )
            self._append_jsonl(self.incidents_path, out.to_dict())
            return out

        restarted = bool(restart_fn())
        out = RecoveryOutcome(
            incident_id=incident_id,
            incident_type=IncidentType.WORKER_CRASH,
            action=RecoveryAction.SAFE_RESTART_AFTER_CHECKS,
            recovered=restarted,
            operating_mode=self.operating_mode,
            attempt_number=attempt,
            backoff_seconds=0.0,
            details="All 10 safety checks passed; worker restarted cleanly" if restarted else "Restart callback returned False",
            timestamp_ist=ts.isoformat(),
        )
        self._append_jsonl(self.incidents_path, out.to_dict())
        return out

    def quarantine_corrupt_artefact(self, *, artefact_path: Path, reason: str, now_ist: datetime) -> RecoveryOutcome:
        """Quarantine corrupt artefact while preserving original evidence; never fabricate replacement."""
        assert_supervisor_paper_only()
        ts = now_ist.astimezone(IST_TZ)
        self.quarantine_dir.mkdir(parents=True, exist_ok=True)
        src = Path(artefact_path)
        incident_id = f"INC-QRN-{uuid.uuid4().hex[:8]}"
        if src.exists():
            dst = self.quarantine_dir / f"{ts.strftime('%H%M%S')}_{src.name}"
            shutil.copy2(src, dst)
            details = f"Quarantined {src.name} -> {dst.name}; reason={reason}"
            recovered = True
        else:
            details = f"Artefact not found for quarantine: {src}"
            recovered = False

        out = RecoveryOutcome(
            incident_id=incident_id,
            incident_type=IncidentType.CORRUPT_ARTEFACT,
            action=RecoveryAction.QUARANTINE_ARTEFACT,
            recovered=recovered,
            operating_mode=self.operating_mode,
            attempt_number=1,
            backoff_seconds=0.0,
            details=details,
            timestamp_ist=ts.isoformat(),
        )
        self._append_jsonl(self.incidents_path, out.to_dict())
        return out

    # ------------------------------------------------------------------
    # FIX 1 & D: 30m / 60m Paper-Trading Inactivity Watchdog
    # ------------------------------------------------------------------

    def evaluate_inactivity_watchdog(
        self,
        *,
        now_ist: datetime,
        last_entry_ts_ist: datetime | None,
        ticks_fresh: bool,
        bars_1m_count: int,
        bars_5m_count: int,
        ml_scorer_active: bool,
        agent_summaries: dict[str, Any],
        council_decisions: list[dict[str, Any]],
        gate_rejections: dict[str, int],
        market_session_active: bool = True,
        entry_window_open: bool = True,
        safety_restriction_active: bool = False,
        session_entry_window_start_ist: datetime | None = None,
        feed_freshness: FeedFreshnessAssessment | None = None,
    ) -> dict[str, Any] | None:
        """Run independent diagnostic at 30m and full multi-agent review at 60m only when eligible."""
        assert_supervisor_paper_only()
        if (
            not market_session_active
            or not entry_window_open
            or safety_restriction_active
            or self.operating_mode != OperatingMode.NORMAL
        ):
            return None

        now = now_ist.astimezone(IST_TZ)
        if last_entry_ts_ist is not None:
            ref_ts = last_entry_ts_ist.astimezone(IST_TZ)
            entry_state = "INACTIVITY_SINCE_LAST_ENTRY"
        elif session_entry_window_start_ist is not None:
            ref_ts = session_entry_window_start_ist.astimezone(IST_TZ)
            entry_state = "NO_ENTRY_YET"
        else:
            return None

        minutes_inactive = (now - ref_ts).total_seconds() / 60.0
        review_level: Literal["DIAGNOSTIC_30M", "FULL_REVIEW_60M"] | None = None
        key_60 = f"{entry_state}:{ref_ts.isoformat()}:FULL_REVIEW_60M"
        key_30 = f"{entry_state}:{ref_ts.isoformat()}:DIAGNOSTIC_30M"
        if minutes_inactive >= 60.0 and key_60 not in self._inactivity_idempotency_keys:
            review_level = "FULL_REVIEW_60M"
            self._inactivity_idempotency_keys.add(key_60)
        elif minutes_inactive >= 30.0 and key_30 not in self._inactivity_idempotency_keys:
            review_level = "DIAGNOSTIC_30M"
            self._inactivity_idempotency_keys.add(key_30)
        else:
            return None

        effective_fresh = feed_freshness.is_fresh if feed_freshness is not None else bool(ticks_fresh)
        findings: list[str] = []
        classification = "GENUINE_ABSENCE_OF_OPPORTUNITIES"
        if not effective_fresh or bars_1m_count == 0:
            findings.append(
                f"DATA_OR_TIMING_ISSUE: feed_state={feed_freshness.state.value if feed_freshness else ('FRESH' if ticks_fresh else 'STALE')}"
            )
            classification = "DATA_OR_TIMING_ISSUE"
        if not ml_scorer_active:
            findings.append("ML_SCORER_INACTIVE")
        failed_agents = [k for k, v in agent_summaries.items() if v.get("errors", 0) > 0 or v.get("timeouts", 0) > 0]
        if failed_agents:
            findings.append(f"AGENT_FAILURES:{','.join(sorted(failed_agents))}")
            if classification == "GENUINE_ABSENCE_OF_OPPORTUNITIES":
                classification = "AGENT_FAILURES"
        disagreements = sum(1 for c in council_decisions if c.get("disagreements"))
        if disagreements >= 3 and classification == "GENUINE_ABSENCE_OF_OPPORTUNITIES":
            findings.append(f"EXCESSIVE_DISAGREEMENT:{disagreements}")
            classification = "EXCESSIVE_DISAGREEMENT"
        if sum(gate_rejections.values()) > 0 and classification == "GENUINE_ABSENCE_OF_OPPORTUNITIES":
            findings.append(f"CANDIDATES_BLOCKED_BY_SAFETY_GATES:{dict(gate_rejections)}")
            classification = "SAFETY_GATE_FILTERED"

        review = {
            "review_id": f"INACT-{uuid.uuid4().hex[:8]}",
            "idempotency_key": key_60 if review_level == "FULL_REVIEW_60M" else key_30,
            "session_id": self.session_id,
            "timestamp_ist": now.isoformat(),
            "review_level": review_level,
            "entry_state": entry_state,
            "reference_timestamp_ist": ref_ts.isoformat(),
            "minutes_since_reference": round(minutes_inactive, 2),
            "minutes_since_last_entry": round(minutes_inactive, 2),
            "feed_freshness": feed_freshness.to_dict() if feed_freshness else {"state": "FRESH" if ticks_fresh else "STALE", "is_fresh": bool(ticks_fresh)},
            "ticks_fresh": effective_fresh,
            "bars_1m_count": bars_1m_count,
            "bars_5m_count": bars_5m_count,
            "ml_scorer_active": ml_scorer_active,
            "gate_rejections": dict(gate_rejections),
            "council_decisions_reviewed": len(council_decisions),
            "classification": classification,
            "findings": findings,
            "forced_trade_attempted": False,
            "execution_rules_modified": False,
        }
        self._append_jsonl(self.inactivity_path, review)
        return review

    # ------------------------------------------------------------------
    # FIX 7: Chronological Path-Based Counterfactual Paper Research
    # ------------------------------------------------------------------

    def record_counterfactual(
        self,
        *,
        symbol: str,
        timestamp_ist: datetime,
        market_price: float,
        price_source: str,
        proposed_direction: Literal["LONG", "SHORT"],
        entry_condition: str,
        invalidation_price: float,
        target_price: float,
        supporting_evidence: list[str],
        contradictory_evidence: list[str],
        blocking_gate: str,
        agreeing_agents: list[str],
        disagreeing_agents: list[str],
    ) -> dict[str, Any]:
        """Persist a hypothetical shadow recommendation; NEVER executed as a paper fill."""
        assert_supervisor_paper_only()
        rec = {
            "counterfactual_id": f"CF-{uuid.uuid4().hex[:8]}",
            "execution_class": "COUNTERFACTUAL_SHADOW_ONLY",
            "is_actual_paper_fill": False,
            "session_id": self.session_id,
            "symbol": symbol.upper(),
            "timestamp_ist": timestamp_ist.astimezone(IST_TZ).isoformat(),
            "market_price": round(float(market_price), 2),
            "price_source": price_source,
            "proposed_direction": proposed_direction,
            "entry_condition": entry_condition,
            "invalidation_price": round(float(invalidation_price), 2),
            "target_price": round(float(target_price), 2),
            "supporting_evidence": list(supporting_evidence),
            "contradictory_evidence": list(contradictory_evidence),
            "blocking_gate": blocking_gate,
            "agreeing_agents": list(agreeing_agents),
            "disagreeing_agents": list(disagreeing_agents),
            "evaluated_outcome": None,
        }
        self._counterfactuals.append(rec)
        self._append_jsonl(self.counterfactual_path, rec)
        return rec

    def evaluate_counterfactual_outcomes(
        self,
        *,
        subsequent_prices: dict[str, float] | None = None,
        subsequent_ohlc_bars: dict[str, list[dict[str, Any]]] | None = None,
        assumed_qty: int = 10,
    ) -> dict[str, Any]:
        """Evaluate counterfactuals chronologically using subsequent OHLC bars (or fallback price)."""
        evaluated = 0
        incomplete = 0
        invalidated = 0
        ambiguous = 0
        correct_dir = 0
        false_positives = 0
        missed_opps = 0
        details = []

        for cf in self._counterfactuals:
            sym = cf["symbol"]
            entry_px = float(cf["market_price"])
            inv_px = float(cf["invalidation_price"])
            tgt_px = float(cf["target_price"])
            rec_ts = datetime.fromisoformat(cf["timestamp_ist"]).astimezone(IST_TZ)
            side = "BUY" if cf["proposed_direction"] == "LONG" else "SELL"
            exit_side = "SELL" if side == "BUY" else "BUY"

            # Prefer chronological OHLC path evaluation (FIX 7)
            if subsequent_ohlc_bars is not None:
                raw_bars = subsequent_ohlc_bars.get(sym) or []
                future_bars = []
                for b in raw_bars:
                    bts = b.get("timestamp") or b.get("ts_close_ist")
                    if isinstance(bts, str):
                        bts = datetime.fromisoformat(bts)
                    if isinstance(bts, datetime) and bts.tzinfo is not None and bts.astimezone(IST_TZ) > rec_ts:
                        future_bars.append((bts.astimezone(IST_TZ), b))
                future_bars.sort(key=lambda pair: pair[0])

                if not future_bars:
                    incomplete += 1
                    cf["evaluated_outcome"] = {"verdict": "INCOMPLETE_NO_FUTURE_PRICE", "net_pnl_inr": None}
                    details.append({"counterfactual_id": cf["counterfactual_id"], "symbol": sym, **cf["evaluated_outcome"]})
                    continue

                verdict = None
                exit_px = float(future_bars[-1][1]["close"])
                for _, bar in future_bars:
                    hi = float(bar["high"])
                    lo = float(bar["low"])
                    if side == "BUY":
                        stop_hit = lo <= inv_px
                        target_hit = hi >= tgt_px
                    else:
                        stop_hit = hi >= inv_px
                        target_hit = lo <= tgt_px

                    if stop_hit and target_hit:
                        verdict = "AMBIGUOUS_INTRABAR_ORDER"
                        ambiguous += 1
                        break
                    if stop_hit:
                        exit_px = inv_px
                        verdict = "INVALIDATED_STOP_HIT"
                        break
                    if target_hit:
                        exit_px = tgt_px
                        verdict = "TARGET_HIT"
                        break

                if verdict == "AMBIGUOUS_INTRABAR_ORDER":
                    cf["evaluated_outcome"] = {"verdict": "AMBIGUOUS_INTRABAR_ORDER", "net_pnl_inr": None}
                    details.append({"counterfactual_id": cf["counterfactual_id"], "symbol": sym, **cf["evaluated_outcome"]})
                    continue

                gross = (exit_px - entry_px) * assumed_qty if side == "BUY" else (entry_px - exit_px) * assumed_qty
                friction = (
                    calculate_intraday_costs(price=entry_px, quantity=assumed_qty, side=side).total_friction_inr
                    + calculate_intraday_costs(price=exit_px, quantity=assumed_qty, side=exit_side).total_friction_inr
                )
                net = gross - friction
                evaluated += 1
                if verdict == "INVALIDATED_STOP_HIT":
                    invalidated += 1
                    false_positives += 1
                elif net > 0:
                    verdict = "SUCCESSFUL_NET_POSITIVE"
                    correct_dir += 1
                    missed_opps += 1
                else:
                    verdict = "UNSUCCESSFUL_NET_NEGATIVE"
                    false_positives += 1
                cf["evaluated_outcome"] = {
                    "exit_price": round(exit_px, 2),
                    "gross_pnl_inr": round(gross, 2),
                    "friction_inr": round(friction, 2),
                    "net_pnl_inr": round(net, 2),
                    "verdict": verdict,
                }
                details.append({"counterfactual_id": cf["counterfactual_id"], "symbol": sym, **cf["evaluated_outcome"]})
                continue

            # Fallback single subsequent price (legacy callers)
            prices = subsequent_prices or {}
            if sym not in prices or prices[sym] is None:
                incomplete += 1
                cf["evaluated_outcome"] = {"verdict": "INCOMPLETE_NO_FUTURE_PRICE", "net_pnl_inr": None}
                details.append({"counterfactual_id": cf["counterfactual_id"], "symbol": sym, **cf["evaluated_outcome"]})
                continue

            exit_px = float(prices[sym])
            stop_hit = (side == "BUY" and exit_px <= inv_px) or (side == "SELL" and exit_px >= inv_px)
            gross = (exit_px - entry_px) * assumed_qty if side == "BUY" else (entry_px - exit_px) * assumed_qty
            friction = (
                calculate_intraday_costs(price=entry_px, quantity=assumed_qty, side=side).total_friction_inr
                + calculate_intraday_costs(price=exit_px, quantity=assumed_qty, side=exit_side).total_friction_inr
            )
            net = gross - friction
            evaluated += 1
            if stop_hit:
                invalidated += 1
                false_positives += 1
                verdict = "INVALIDATED_STOP_HIT"
            elif net > 0:
                correct_dir += 1
                missed_opps += 1
                verdict = "SUCCESSFUL_NET_POSITIVE"
            else:
                false_positives += 1
                verdict = "UNSUCCESSFUL_NET_NEGATIVE"
            cf["evaluated_outcome"] = {
                "subsequent_price": round(exit_px, 2),
                "gross_pnl_inr": round(gross, 2),
                "friction_inr": round(friction, 2),
                "net_pnl_inr": round(net, 2),
                "verdict": verdict,
            }
            details.append({"counterfactual_id": cf["counterfactual_id"], "symbol": sym, **cf["evaluated_outcome"]})

        return {
            "evaluated_count": evaluated,
            "incomplete_count": incomplete,
            "invalidated_count": invalidated,
            "ambiguous_count": ambiguous,
            "missed_opportunities": missed_opps,
            "false_positives_avoided": false_positives,
            "directional_accuracy_pct": round((correct_dir / evaluated) * 100.0, 2) if evaluated else None,
            "details": details,
        }

    # ------------------------------------------------------------------
    # H. End-of-Day Autonomous Learning & Improvement Proposals
    # ------------------------------------------------------------------

    def generate_eod_learning_report(
        self,
        *,
        actual_trades: list[dict[str, Any]],
        agent_summaries: dict[str, Any],
        council_decisions: list[dict[str, Any]],
        subsequent_prices: dict[str, float] | None = None,
        subsequent_ohlc_bars: dict[str, list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Generate durable EOD learning report & isolated improvement proposals with SHA-256 checksums."""
        assert_supervisor_paper_only()
        cf_eval = self.evaluate_counterfactual_outcomes(
            subsequent_prices=subsequent_prices,
            subsequent_ohlc_bars=subsequent_ohlc_bars,
        )
        proposals: list[dict[str, Any]] = []

        neutral_council = sum(1 for c in council_decisions if c.get("council_posture") == "NEUTRAL")
        if council_decisions and neutral_council == len(council_decisions):
            proposals.append({
                "proposal_id": "PROP-COUNCIL-INDEX-FEED",
                "status": "PROPOSED_REQUIRES_HUMAN_APPROVAL",
                "auto_promoted": False,
                "finding": f"100% ({neutral_council}/{len(council_decisions)}) council decisions were NEUTRAL",
                "recommendation": "Subscribe NIFTY 50 & BANK NIFTY index feeds for macro MarketIntelligenceMessage inputs (offline experiment first).",
            })

        if cf_eval["missed_opportunities"] > 0:
            proposals.append({
                "proposal_id": "PROP-COUNTERFACTUAL-REVIEW",
                "status": "PROPOSED_REQUIRES_HUMAN_APPROVAL",
                "auto_promoted": False,
                "finding": f"{cf_eval['missed_opportunities']} counterfactual setups had positive net PnL after friction",
                "recommendation": "Run isolated walk-forward ablation on blocking gates before any threshold change.",
            })

        artefact_checksums: dict[str, str] = {}
        for p in (self.incidents_path, self.inactivity_path, self.counterfactual_path):
            if p.exists():
                artefact_checksums[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()

        report = {
            "schema_version": "bharatalpha_autonomous_eod_learning_v1",
            "session_id": self.session_id,
            "supervisor_health": self.health.value,
            "operating_mode": self.operating_mode.value,
            "actual_paper_trades_count": len(actual_trades),
            "counterfactual_evaluation": cf_eval,
            "agent_summaries": agent_summaries,
            "isolated_agents": sorted(self._isolated_agents),
            "improvement_proposals": proposals,
            "auto_promoted_changes": 0,
            "artefact_checksums": artefact_checksums,
        }
        (self.session_dir / "eod_learning_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        (self.session_dir / "improvement_proposals.json").write_text(json.dumps(proposals, indent=2), encoding="utf-8")
        return report
