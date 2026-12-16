"""Coordination between BEQC and the Strategy Commander (Section 9) and Actual-Behaviour Verifiers (Section 7).

Division of ownership:
* **Strategy Commander** owns trading research and strategy objectives. It may request new features
  or strategy experiments via :class:`StrategyFeatureRequest`.
* **Engineering & QA Commander (BEQC)** owns implementation quality, testing, reliability, safety
  verification and release readiness. It evaluates each request via :class:`StrategyCoordinator` and
  reports :class:`EngineeringReadinessResponse`.
* **Neither agent** may bypass mandatory execution-safety controls (``TRADING_MODE=PAPER``,
  ``LIVE_ORDERS_ENABLED=false``, ``LIVE_TRADING_ENABLED=False``, ``READ_ONLY_MODE=True``).

Also provides :func:`verify_agent_handoff`, a concrete 10-point actual-behaviour verifier for
inter-agent workflows (such as Strategy Commander -> Candle Chart Agent) so BEQC never relies solely
on unit tests or documentation claims.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Sequence

from .acceptance import AcceptanceInputs, compute_final_status
from .models import AgentRole, Evidence, EvidenceKind, FinalStatus, VerificationStatus, utc_now_iso
from .requirements import Requirement, RequirementStatus, RequirementStore, detect_safety_conflicts
from .safety import REPO_ROOT, SafetyReport, check_runtime_environment, full_safety_check
from .scope import ScopeDecision, evaluate_change_set
from .verification import LedgerStore


class ReadinessStatus(str, Enum):
    READY = "READY"
    NOT_READY = "NOT_READY"
    BLOCKED = "BLOCKED"
    SAFETY_CONFLICT = "SAFETY_CONFLICT"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"


@dataclass
class StrategyFeatureRequest:
    """Structured request sent from the Strategy Commander to BEQC."""

    request_id: str
    title: str
    objective: str
    description: str
    target_paths: list[str] = field(default_factory=list)
    instruments: list[str] = field(default_factory=list)
    timeframes: list[str] = field(default_factory=list)
    expected_behaviour: list[str] = field(default_factory=list)
    requested_by: str = "strategy_commander"
    requested_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EngineeringReadinessResponse:
    """BEQC's authoritative response back to the Strategy Commander."""

    request_id: str
    req_id: str | None
    status: ReadinessStatus
    reasons: list[str] = field(default_factory=list)
    scope_decision: dict[str, Any] | None = None
    safety_conflicts: list[dict[str, str]] = field(default_factory=list)
    required_test_suites: list[str] = field(default_factory=list)
    final_acceptance_status: str | None = None
    responded_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d


class StrategyCoordinator:
    """Intake and readiness gate for Strategy Commander requests."""

    def __init__(
        self,
        *,
        req_store: RequirementStore | None = None,
        ledger_store: LedgerStore | None = None,
        repo_root: Path = REPO_ROOT,
    ) -> None:
        self.req_store = req_store or RequirementStore()
        self.ledger_store = ledger_store or LedgerStore()
        self.repo_root = Path(repo_root)

    def intake(self, request: StrategyFeatureRequest) -> tuple[Requirement, EngineeringReadinessResponse]:
        """Receive a Strategy Commander request, screen safety & scope, and open a traceable Requirement."""
        combined_text = "\n".join(
            [
                f"Request ID: {request.request_id}",
                f"Title: {request.title}",
                f"Objective: {request.objective}",
                request.description,
            ]
        )
        req = self.req_store.create(
            title=request.title,
            original_text=combined_text,
            requested_by=request.requested_by,
        )
        req.user_visible_behaviour = list(request.expected_behaviour)
        req.affected_modules = list(request.target_paths)

        conflicts = detect_safety_conflicts(combined_text)
        if conflicts:
            req.safety_conflicts = conflicts
            self.req_store.save(req)
            return req, EngineeringReadinessResponse(
                request_id=request.request_id,
                req_id=req.req_id,
                status=ReadinessStatus.SAFETY_CONFLICT,
                reasons=[f"{c.rule}: {c.explanation}" for c in conflicts],
                safety_conflicts=[asdict(c) for c in conflicts],
            )

        scope: ScopeDecision = evaluate_change_set(
            request.target_paths,
            self.repo_root,
            approved_prefixes=req.approved_prefixes(),
        )

        if scope.blocked:
            req.status = RequirementStatus.BLOCKED
            self.req_store.save(req)
            return req, EngineeringReadinessResponse(
                request_id=request.request_id,
                req_id=req.req_id,
                status=ReadinessStatus.BLOCKED,
                reasons=[f"forbidden path {c.path}: {c.reason}" for c in scope.blocked],
                scope_decision=scope.to_dict(),
                required_test_suites=scope.required_test_suites,
            )

        if scope.needs_approval:
            req.status = RequirementStatus.AWAITING_APPROVAL
            self.req_store.save(req)
            return req, EngineeringReadinessResponse(
                request_id=request.request_id,
                req_id=req.req_id,
                status=ReadinessStatus.AWAITING_APPROVAL,
                reasons=[
                    f"safety-critical path {c.path} requires explicit user approval ({c.reason})"
                    for c in scope.needs_approval
                ],
                scope_decision=scope.to_dict(),
                required_test_suites=scope.required_test_suites,
            )

        self.req_store.save(req)
        return req, EngineeringReadinessResponse(
            request_id=request.request_id,
            req_id=req.req_id,
            status=ReadinessStatus.NOT_READY,
            reasons=[
                "requirement registered; complete Section 2 analysis, implement on a feature branch, "
                "and pass all 7 verification cycles before reporting READY"
            ],
            scope_decision=scope.to_dict(),
            required_test_suites=scope.required_test_suites,
        )

    def evaluate_readiness(
        self,
        request_id: str,
        req_id: str,
        *,
        safety_report: SafetyReport | None = None,
    ) -> EngineeringReadinessResponse:
        """Report whether an implemented Strategy Commander request is genuinely READY."""
        req = self.req_store.load(req_id)
        ledger = self.ledger_store.load(req_id, implementer_role=req.implementer_role)
        safety = safety_report if safety_report is not None else full_safety_check(
            self.repo_root, require_feature_branch=True
        )
        final_status, reasons = compute_final_status(
            AcceptanceInputs(requirement=req, ledger=ledger, safety=safety, repo_root=self.repo_root)
        )
        if req.safety_conflicts:
            status = ReadinessStatus.SAFETY_CONFLICT
        elif final_status is FinalStatus.PASS:
            status = ReadinessStatus.READY
        elif final_status is FinalStatus.BLOCKED:
            status = ReadinessStatus.BLOCKED
        else:
            status = ReadinessStatus.NOT_READY
        return EngineeringReadinessResponse(
            request_id=request_id,
            req_id=req_id,
            status=status,
            reasons=reasons,
            final_acceptance_status=final_status.value,
        )


# ---------------------------------------------------------------------------
# Actual-behaviour inter-agent contract verifier (Section 7)
# ---------------------------------------------------------------------------


@dataclass
class AgentHandoffTrace:
    """Observed trace of an inter-agent instruction handoff (e.g. Strategy Commander -> Candle Chart Agent)."""

    instruction_id: str
    source_agent: str
    expected_target_agent: str
    actual_target_agent: str
    expected_instrument: str
    actual_instrument: str
    expected_timeframe: str
    actual_timeframe: str
    instruction_timestamp: str
    prior_instruction_ids: list[str] = field(default_factory=list)
    target_processed: bool = False
    result_returned: bool = False
    result_payload: dict[str, Any] = field(default_factory=dict)
    persisted_path: Path | None = None
    commander_incorporated: bool = False
    timeout_or_failure_tested: bool = False
    timeout_or_failure_handled_safely: bool = False
    runtime_env: dict[str, str] | None = None
    is_stale_instruction: bool = False


@dataclass
class HandoffVerificationResult:
    passed: bool
    checks: dict[str, bool]
    failures: list[str]

    def to_evidence(self, *, recorded_by: AgentRole = AgentRole.INTEGRATION, description: str = "") -> Evidence:
        return Evidence(
            kind=EvidenceKind.RUNTIME_OUTPUT,
            description=description or "10-point inter-agent actual-behaviour verification",
            recorded_by=recorded_by,
            status=VerificationStatus.PASS if self.passed else VerificationStatus.FAIL,
            output_excerpt="\n".join(
                f"[{'PASS' if ok else 'FAIL'}] {name}" for name, ok in self.checks.items()
            ),
            metrics={"checks": dict(self.checks), "failures": list(self.failures)},
        )


def verify_agent_handoff(trace: AgentHandoffTrace) -> HandoffVerificationResult:
    """Verify all 10 mandatory actual-behaviour assertions from Section 7 of the BEQC charter.

    1. The source commander generated a non-empty instruction with an id & timestamp.
    2. The instruction reached the exact intended target agent.
    3. The exact instrument and timeframe were supplied without drift.
    4. The target agent processed the instruction.
    5. A non-empty result was returned.
    6. The result was actually persisted on disk (file exists and is non-empty).
    7. The commander incorporated the returned result.
    8. Timeouts and failure paths were tested and handled safely.
    9. No stale or previously-consumed instruction id was reused.
    10. All four trading safety boundaries remained intact.
    """
    persisted_ok = (
        trace.persisted_path is not None
        and Path(trace.persisted_path).is_file()
        and Path(trace.persisted_path).stat().st_size > 0
    )
    safety_ok = len(check_runtime_environment(trace.runtime_env)) == 0
    not_stale_ok = (
        not trace.is_stale_instruction
        and bool(trace.instruction_id.strip())
        and trace.instruction_id not in set(trace.prior_instruction_ids)
    )

    checks: dict[str, bool] = {
        "1_instruction_generated": bool(
            trace.instruction_id.strip() and trace.source_agent.strip() and trace.instruction_timestamp.strip()
        ),
        "2_reached_correct_agent": (
            bool(trace.expected_target_agent.strip())
            and trace.actual_target_agent == trace.expected_target_agent
        ),
        "3_instrument_and_timeframe_match": (
            bool(trace.expected_instrument.strip())
            and bool(trace.expected_timeframe.strip())
            and trace.actual_instrument == trace.expected_instrument
            and trace.actual_timeframe == trace.expected_timeframe
        ),
        "4_target_agent_processed": bool(trace.target_processed),
        "5_result_returned": bool(trace.result_returned and trace.result_payload),
        "6_result_persisted": persisted_ok,
        "7_commander_incorporated_result": bool(trace.commander_incorporated),
        "8_timeouts_and_failures_handled": bool(
            trace.timeout_or_failure_tested and trace.timeout_or_failure_handled_safely
        ),
        "9_no_stale_instruction_reused": not_stale_ok,
        "10_trading_safety_boundaries_intact": safety_ok,
    }
    failures = [name for name, ok in checks.items() if not ok]
    return HandoffVerificationResult(passed=not failures, checks=checks, failures=failures)
