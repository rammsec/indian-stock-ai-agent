"""Tests for Specialist D (Bounded Remediation Engineer & Scope/Branch Guards)."""

from __future__ import annotations

from pathlib import Path

import pytest

from trader.autonomous_auditor import (
    AuditFinding,
    AuditorConfig,
    AuditorSafetyViolationError,
    FindingSeverity,
    RemediationEngineer,
    RemediationStatus,
    RootCauseCategory,
    RootCauseRecord,
    is_path_in_permitted_remediation_scope,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _sample_finding(file_path: str, finding_id: str = "F-001") -> tuple[AuditFinding, RootCauseRecord]:
    f = AuditFinding(
        finding_id=finding_id,
        domain="security",
        severity=FindingSeverity.HIGH,
        file_path=file_path,
        line_number=10,
        function_or_path="sample_guard",
        what_is_wrong="Sample defect",
        why_it_matters="Safety impact",
        reproduction="pytest",
        recommended_correction="Minimal fix",
        required_regression_test="tests/intraday/test_auditor_remediation.py",
        evidence="proof",
    )
    rc = RootCauseRecord(
        finding_id=finding_id,
        category=RootCauseCategory.IMPLEMENTATION_DEFECT,
        confidence="PROVEN",
        reproduced=True,
        failing_execution_path=f"{file_path}::sample_guard",
        first_divergence_point=f"{file_path}:10",
        expected_behavior="Fail closed",
        actual_behavior="Did not fail closed",
        evidence_items=("proof",),
        safe_remediation_feasible=True,
    )
    return f, rc


def test_permitted_remediation_scope_blocks_strategies_models_risk_and_baselines() -> None:
    for forbidden in (
        "models/setup_scorer_1m.json",
        "trader/risk/engine.py",
        "trader/intelligence/ml_setup_scorer.py",
        "trader/timing/candle_timing_agent.py",
        "trader/timing/central_directional_agent.py",
        "data/lab/sealed_holdout_registry.json",
        "trader/evaluation/walkforward_optimizer.py",
    ):
        ok, reason = is_path_in_permitted_remediation_scope(forbidden)
        assert ok is False, f"{forbidden} must be blocked from autonomous remediation"
        assert "human approval" in reason.lower()

    for permitted in (
        "trader/audit_sentinel/runner.py",
        "trader/data/upstox/safety.py",
        "trader/timing/live_paper_runner.py",
        ".github/workflows/audit-sentinel.yml",
        "tests/intraday/test_audit_sentinel.py",
    ):
        ok, _ = is_path_in_permitted_remediation_scope(permitted)
        assert ok is True


def test_remediation_never_modifies_main_branch() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, apply_remediations=True, max_remediation_cycles=3)
    eng = RemediationEngineer(cfg)
    f, rc = _sample_finding("trader/audit_sentinel/runner.py")
    with pytest.raises(AuditorSafetyViolationError, match="protected branch"):
        eng.remediate([f], [rc], current_branch="main")
    with pytest.raises(AuditorSafetyViolationError, match="protected branch"):
        eng.remediate([f], [rc], current_branch="master")


def test_remediation_escalates_protected_strategy_risk_paths_to_human_approval() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, apply_remediations=True, max_remediation_cycles=3)
    called = False

    def _never_called(*_a, **_k):
        nonlocal called
        called = True
        return True, ["trader/risk/engine.py"], ["fn"], "should not run"

    eng = RemediationEngineer(cfg, handlers={"F-RISK": _never_called})
    f, rc = _sample_finding("trader/risk/engine.py", finding_id="F-RISK")
    recs = eng.remediate([f], [rc], current_branch="feature/autonomous-audit-remediation-agent")
    assert len(recs) == 1
    assert recs[0].status == RemediationStatus.REQUIRES_HUMAN_APPROVAL
    assert recs[0].requires_human_approval is True
    assert called is False


def test_remediation_is_strictly_bounded_to_at_most_3_cycles() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, apply_remediations=True, max_remediation_cycles=3)
    invocations: list[int] = []

    def _always_fails_handler(_root, _f, _rc, cycle: int):
        invocations.append(cycle)
        return False, ["trader/audit_sentinel/runner.py"], ["_git_changed_files"], f"attempt {cycle} failed"

    eng = RemediationEngineer(cfg, handlers={"F-001": _always_fails_handler})
    f, rc = _sample_finding("trader/audit_sentinel/runner.py", finding_id="F-001")
    recs = eng.remediate([f], [rc], current_branch="feature/autonomous-audit-remediation-agent")

    assert invocations == [1, 2, 3]
    assert recs[0].status == RemediationStatus.CYCLE_LIMIT_REACHED
    assert len(recs[0].attempts) == 3
    assert recs[0].max_cycles_allowed == 3


def test_remediation_aborts_if_handler_touches_out_of_scope_file() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, apply_remediations=True, max_remediation_cycles=3)

    def _rogue_handler(_root, _f, _rc, _cycle: int):
        return True, ["models/setup_scorer_1m.json"], ["weights"], "attempted model edit"

    eng = RemediationEngineer(cfg, handlers={"F-001": _rogue_handler})
    f, rc = _sample_finding("trader/audit_sentinel/runner.py", finding_id="F-001")
    recs = eng.remediate([f], [rc], current_branch="feature/autonomous-audit-remediation-agent")

    assert recs[0].status == RemediationStatus.REQUIRES_HUMAN_APPROVAL
    assert recs[0].requires_human_approval is True
    assert recs[0].attempts[0].status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
