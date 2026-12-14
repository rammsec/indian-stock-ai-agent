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

import hashlib
import json
import os
import shutil
import threading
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


class OperatingMode(str, Enum):
    NORMAL = "NORMAL"
    DEGRADED_SAFE_MODE = "DEGRADED_SAFE_MODE"
    HALTED = "HALTED"


class IncidentType(str, Enum):
    TRANSIENT_NETWORK_FAILURE = "TRANSIENT_NETWORK_FAILURE"
    AGENT_TIMEOUT = "AGENT_TIMEOUT"
    WORKER_CRASH = "WORKER_CRASH"
    CORRUPT_ARTEFACT = "CORRUPT_ARTEFACT"
    STALE_DATA = "STALE_DATA"
    DISK_OR_WRITE_ERROR = "DISK_OR_WRITE_ERROR"


class RecoveryAction(str, Enum):
    RETRY_WITH_BACKOFF = "RETRY_WITH_BACKOFF"
    ISOLATE_AGENT_AND_FALLBACK = "ISOLATE_AGENT_AND_FALLBACK"
    SAFE_RESTART_AFTER_CHECKS = "SAFE_RESTART_AFTER_CHECKS"
    QUARANTINE_ARTEFACT = "QUARANTINE_ARTEFACT"
    ENTER_DEGRADED_SAFE_MODE = "ENTER_DEGRADED_SAFE_MODE"
    NO_RESTART_HEALTHY_SESSION = "NO_RESTART_HEALTHY_SESSION"
    BLOCKED_SAFETY_CHECK = "BLOCKED_SAFETY_CHECK"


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
        stale_tick_threshold_sec: float = 90.0,
        min_free_disk_mb: float = 200.0,
        enforce_singleton_lock: bool = True,
    ) -> None:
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
        self._lock_acquired = False
        if enforce_singleton_lock:
            self._acquire_supervisor_lock()

        self.incidents_path = self.session_dir / "ops_incidents.jsonl"
        self.inactivity_path = self.session_dir / "inactivity_reviews.jsonl"
        self.counterfactual_path = self.session_dir / "counterfactual_recommendations.jsonl"

        self._lock = threading.Lock()
        self.operating_mode: OperatingMode = OperatingMode.NORMAL
        self._attempt_history: dict[str, list[datetime]] = defaultdict(list)
        self._isolated_agents: set[str] = set()
        self._inactivity_idempotency_keys: set[str] = set()
        self._counterfactuals: list[dict[str, Any]] = []
        self.write_errors_count: int = 0

    def _acquire_supervisor_lock(self) -> None:
        """Prevent concurrent duplicate supervisor instances for the same session directory."""
        if self.supervisor_lock_path.exists():
            raise RuntimeError(
                f"DUPLICATE_SUPERVISOR_BLOCKED: lock already exists at {self.supervisor_lock_path}"
            )
        payload = {
            "pid": os.getpid(),
            "session_id": self.session_id,
            "acquired_at_ist": datetime.now(IST_TZ).isoformat(),
        }
        self.supervisor_lock_path.write_text(json.dumps(payload), encoding="utf-8")
        self._lock_acquired = True

    def close(self) -> None:
        """Gracefully release supervisor lock without touching deterministic runner state."""
        if self._lock_acquired:
            try:
                self.supervisor_lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._lock_acquired = False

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
                return False

    def _record_attempt_and_check_limit(self, incident_key: str, now_ist: datetime) -> tuple[int, bool]:
        cutoff = now_ist - self.recovery_window
        hist = [ts for ts in self._attempt_history[incident_key] if ts >= cutoff]
        hist.append(now_ist)
        self._attempt_history[incident_key] = hist
        return len(hist), len(hist) > self.max_recovery_attempts

    # ------------------------------------------------------------------
    # C. Allowlisted Autonomous Recovery State Machine
    # ------------------------------------------------------------------

    def handle_network_failure(
        self,
        *,
        now_ist: datetime,
        reconnect_fn: Callable[[], bool],
        resubscribe_fn: Callable[[tuple[str, ...]], bool | set[str] | list[str]],
        verify_fresh_ticks_fn: Callable[[], bool],
    ) -> RecoveryOutcome:
        """Retry transient network/WS failure with exponential backoff; verify subscription completeness & fresh ticks."""
        assert_supervisor_paper_only()
        ts = now_ist.astimezone(IST_TZ)
        attempt, exceeded = self._record_attempt_and_check_limit("network_ws", ts)
        incident_id = f"INC-NET-{uuid.uuid4().hex[:8]}"

        if exceeded:
            self.operating_mode = OperatingMode.DEGRADED_SAFE_MODE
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
        reconnected = False
        resubscribed_complete = False
        fresh_ticks = False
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
        except Exception as exc:
            out = RecoveryOutcome(
                incident_id=incident_id,
                incident_type=IncidentType.TRANSIENT_NETWORK_FAILURE,
                action=RecoveryAction.RETRY_WITH_BACKOFF,
                recovered=False,
                operating_mode=self.operating_mode,
                attempt_number=attempt,
                backoff_seconds=backoff,
                details=f"Reconnect failed with {type(exc).__name__}: {exc}",
                timestamp_ist=ts.isoformat(),
            )
            self._append_jsonl(self.incidents_path, out.to_dict())
            return out

        recovered = reconnected and resubscribed_complete and fresh_ticks
        out = RecoveryOutcome(
            incident_id=incident_id,
            incident_type=IncidentType.TRANSIENT_NETWORK_FAILURE,
            action=RecoveryAction.RETRY_WITH_BACKOFF,
            recovered=recovered,
            operating_mode=self.operating_mode,
            attempt_number=attempt,
            backoff_seconds=backoff,
            details=(
                f"reconnected={reconnected}, resubscribed_complete={resubscribed_complete}, "
                f"missing_subs={missing_subs}, fresh_ticks={fresh_ticks}"
            ),
            timestamp_ist=ts.isoformat(),
        )
        self._append_jsonl(self.incidents_path, out.to_dict())
        return out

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
    # D. 30-Minute & 60-Minute Paper-Trading Inactivity Watchdog
    # ------------------------------------------------------------------

    def evaluate_inactivity_watchdog(
        self,
        *,
        now_ist: datetime,
        last_entry_ts_ist: datetime,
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
    ) -> dict[str, Any] | None:
        """Run independent diagnostic at 30m and full multi-agent review at 60m only when eligible."""
        assert_supervisor_paper_only()
        # Eligibility gate: never trigger during closed market, exit-only/wind-down, degraded/halted, or safety halt
        if (
            not market_session_active
            or not entry_window_open
            or safety_restriction_active
            or self.operating_mode != OperatingMode.NORMAL
        ):
            return None

        now = now_ist.astimezone(IST_TZ)
        last_entry = last_entry_ts_ist.astimezone(IST_TZ)
        minutes_inactive = (now - last_entry).total_seconds() / 60.0

        review_level: Literal["DIAGNOSTIC_30M", "FULL_REVIEW_60M"] | None = None
        key_60 = f"{last_entry.isoformat()}:FULL_REVIEW_60M"
        key_30 = f"{last_entry.isoformat()}:DIAGNOSTIC_30M"
        if minutes_inactive >= 60.0 and key_60 not in self._inactivity_idempotency_keys:
            review_level = "FULL_REVIEW_60M"
            self._inactivity_idempotency_keys.add(key_60)
        elif minutes_inactive >= 30.0 and key_30 not in self._inactivity_idempotency_keys:
            review_level = "DIAGNOSTIC_30M"
            self._inactivity_idempotency_keys.add(key_30)
        else:
            return None

        findings: list[str] = []
        classification = "GENUINE_ABSENCE_OF_OPPORTUNITIES"
        if not ticks_fresh or bars_1m_count == 0:
            findings.append("DATA_OR_TIMING_ISSUE: stale ticks or zero 1m bars")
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
            "minutes_since_last_entry": round(minutes_inactive, 2),
            "ticks_fresh": ticks_fresh,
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
    # E. Counterfactual Paper Research (Analytical Shadow Only)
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
        subsequent_prices: dict[str, float],
        assumed_qty: int = 10,
    ) -> dict[str, Any]:
        """Evaluate counterfactuals with realistic friction; missing future price is INCOMPLETE (never assumed profitable)."""
        evaluated = 0
        incomplete = 0
        invalidated = 0
        correct_dir = 0
        false_positives = 0
        missed_opps = 0
        details = []

        for cf in self._counterfactuals:
            sym = cf["symbol"]
            if sym not in subsequent_prices or subsequent_prices[sym] is None:
                incomplete += 1
                cf["evaluated_outcome"] = {"verdict": "INCOMPLETE_NO_FUTURE_PRICE", "net_pnl_inr": None}
                details.append({"counterfactual_id": cf["counterfactual_id"], "symbol": sym, **cf["evaluated_outcome"]})
                continue

            exit_px = float(subsequent_prices[sym])
            entry_px = float(cf["market_price"])
            inv_px = float(cf["invalidation_price"])
            side = "BUY" if cf["proposed_direction"] == "LONG" else "SELL"
            exit_side = "SELL" if side == "BUY" else "BUY"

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
        subsequent_prices: dict[str, float],
    ) -> dict[str, Any]:
        """Generate durable EOD learning report & isolated improvement proposals with SHA-256 checksums."""
        assert_supervisor_paper_only()
        cf_eval = self.evaluate_counterfactual_outcomes(subsequent_prices=subsequent_prices)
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
