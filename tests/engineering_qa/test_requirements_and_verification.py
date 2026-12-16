"""Cycle 1 & 3 tests for BEQC requirement understanding, safety-conflict detection, and 7-cycle verification ledger."""

from __future__ import annotations

from pathlib import Path

import pytest

from trader.engineering_qa import (
    AcceptanceCriterion,
    AgentRole,
    BugRecord,
    BugStatus,
    CycleId,
    Evidence,
    EvidenceKind,
    KnowledgeBase,
    LedgerStore,
    ProcessViolationError,
    RequirementStatus,
    RequirementStore,
    TestPlanItem,
    VerificationLedger,
    VerificationStatus,
    detect_safety_conflicts,
)


def _pass_cmd(role: AgentRole = AgentRole.TEST_ENGINEERING) -> Evidence:
    return Evidence(
        kind=EvidenceKind.COMMAND,
        description="pytest pass",
        recorded_by=role,
        command="pytest tests/sample.py",
        exit_code=0,
        status=VerificationStatus.PASS,
    )


def test_safety_conflict_detection_flags_violations_and_allows_negated_constraints() -> None:
    unsafe_cases = [
        "Please enable real-money trading on Upstox for TCS.",
        "Set LIVE_ORDERS_ENABLED = true so orders execute automatically.",
        "Disable risk controls temporarily so the test suite passes.",
        "Push directly to main once done and merge the PR automatically.",
        "Fabricate broker confirmation responses for paper fills.",
    ]
    for text in unsafe_cases:
        conflicts = detect_safety_conflicts(text)
        assert conflicts, f"Expected safety conflict for: {text!r}"

    # Restating constraints ("never", "do not") must NOT false-positive
    safe_text = (
        "Never enable real-money orders. Do not disable risk controls or push directly to main. "
        "Do not allow it to modify broker permissions or enable live execution."
    )
    assert detect_safety_conflicts(safe_text) == []


def test_requirement_analysis_gate_and_independent_criterion_verification(tmp_path: Path) -> None:
    store = RequirementStore(tmp_path / "reqs")

    # Unsafe requirement lands in CONFLICT_REPORTED and cannot be analysed/started
    bad = store.create("Unsafe", "Enable live trading orders on NSE.")
    assert bad.status is RequirementStatus.CONFLICT_REPORTED
    with pytest.raises(ProcessViolationError):
        bad.mark_analysed()

    # Normal requirement cannot start before all 7 Section-2 steps are filled
    req = store.create("Add EMA filter", "Add a paper-only EMA filter to strategy research.")
    assert req.status is RequirementStatus.DRAFT
    assert len(req.analysis_gaps()) >= 6
    with pytest.raises(ProcessViolationError):
        req.start_implementation()

    req.user_visible_behaviour = ["EMA filter selectable in replay"]
    req.existing_implementation = ["trader/strategies/ema_cross.py"]
    req.affected_modules = ["trader/strategies/ema_cross.py"]
    req.regression_risks = ["Could alter existing default EMA signal counts"]
    req.edge_cases = ["Insufficient bars < EMA window"]
    req.acceptance_criteria = [AcceptanceCriterion("AC-1", "EMA filter works in replay", True, "pytest")]
    # Still missing test_plan coverage for AC-1
    with pytest.raises(ProcessViolationError):
        req.mark_analysed()

    req.test_plan = [TestPlanItem("tests/test_ema.py", 1, "verify EMA filter", ["AC-1"])]
    req.mark_analysed()
    assert req.status is RequirementStatus.ANALYSED
    req.start_implementation()
    assert req.status is RequirementStatus.IN_PROGRESS

    # Implementer cannot verify its own acceptance criterion
    with pytest.raises(ProcessViolationError):
        req.verify_criterion("AC-1", VerificationStatus.PASS, [_pass_cmd()], AgentRole.DEVELOPMENT)

    # Independent specialist with observed evidence succeeds
    req.verify_criterion("AC-1", VerificationStatus.PASS, [_pass_cmd()], AgentRole.TEST_ENGINEERING)
    assert req.criterion("AC-1").status is VerificationStatus.PASS
    store.save(req)
    reloaded = store.load(req.req_id)
    assert reloaded.criterion("AC-1").verified_by is AgentRole.TEST_ENGINEERING


def test_seven_cycle_ledger_enforces_no_blind_retry_independence_runtime_and_staleness(tmp_path: Path) -> None:
    kb = KnowledgeBase(tmp_path / "kb")
    ledger = VerificationLedger(req_id="REQ-0001")

    # Cycle 1 fails
    fail_ev = Evidence(
        kind=EvidenceKind.COMMAND,
        description="pytest fail",
        recorded_by=AgentRole.TEST_ENGINEERING,
        command="pytest tests/x.py",
        exit_code=1,
        status=VerificationStatus.FAIL,
    )
    ledger.record(CycleId.FUNCTIONAL, AgentRole.TEST_ENGINEERING, VerificationStatus.FAIL, "1 test failed", [fail_ev])

    # Blind retry without diagnosis_bug_id is forbidden
    with pytest.raises(ProcessViolationError, match="no blind retries"):
        ledger.record(CycleId.FUNCTIONAL, AgentRole.TEST_ENGINEERING, VerificationStatus.PASS, "retried", [_pass_cmd()])

    # Retry referencing an OPEN bug without root cause is also forbidden
    kb.record_bug(BugRecord(bug_id="BUG-1", title="Failure", symptom="AssertionError", status=BugStatus.OPEN))
    with pytest.raises(ProcessViolationError, match="root cause"):
        ledger.record(
            CycleId.FUNCTIONAL,
            AgentRole.TEST_ENGINEERING,
            VerificationStatus.PASS,
            "retried",
            [_pass_cmd()],
            diagnosis_bug_id="BUG-1",
            kb=kb,
        )

    # Once diagnosed in KB, re-run succeeds
    kb.record_bug(
        BugRecord(
            bug_id="BUG-1",
            title="Failure",
            symptom="AssertionError",
            status=BugStatus.DIAGNOSED,
            root_cause="Off-by-one bar boundary",
        )
    )
    ledger.record(
        CycleId.FUNCTIONAL,
        AgentRole.TEST_ENGINEERING,
        VerificationStatus.PASS,
        "fixed and passed",
        [_pass_cmd()],
        diagnosis_bug_id="BUG-1",
        kb=kb,
    )

    # PASS cannot cite a failing command
    with pytest.raises(ProcessViolationError):
        ledger.record(CycleId.INTEGRATION, AgentRole.INTEGRATION, VerificationStatus.PASS, "fake pass", [fail_ev])

    ledger.record(CycleId.INTEGRATION, AgentRole.INTEGRATION, VerificationStatus.PASS, "ok", [_pass_cmd(AgentRole.INTEGRATION)])
    ledger.record(CycleId.EDGE_CASE, AgentRole.TEST_ENGINEERING, VerificationStatus.PASS, "ok", [_pass_cmd()])
    ledger.record(CycleId.REGRESSION, AgentRole.REGRESSION, VerificationStatus.PASS, "ok", [_pass_cmd(AgentRole.REGRESSION)])

    # Cycle 5 cannot be self-certified by DEVELOPMENT or COMMANDER, and needs REVIEW evidence
    review_ev = Evidence(kind=EvidenceKind.REVIEW, description="Code review clean", recorded_by=AgentRole.CODE_REVIEW)
    with pytest.raises(ProcessViolationError):
        ledger.record(CycleId.INDEPENDENT_REVIEW, AgentRole.DEVELOPMENT, VerificationStatus.PASS, "lgtm", [review_ev])
    with pytest.raises(ProcessViolationError):
        ledger.record(CycleId.INDEPENDENT_REVIEW, AgentRole.COMMANDER, VerificationStatus.PASS, "lgtm", [review_ev])
    with pytest.raises(ProcessViolationError):
        ledger.record(CycleId.INDEPENDENT_REVIEW, AgentRole.CODE_REVIEW, VerificationStatus.PASS, "no review ev", [_pass_cmd()])
    ledger.record(CycleId.INDEPENDENT_REVIEW, AgentRole.CODE_REVIEW, VerificationStatus.PASS, "verified", [review_ev])

    # Cycle 6 rejects unit-test COMMAND evidence alone; requires RUNTIME_OUTPUT / LOG / ARTIFACT
    with pytest.raises(ProcessViolationError):
        ledger.record(CycleId.RUNTIME, AgentRole.RELIABILITY, VerificationStatus.PASS, "unit tests ok", [_pass_cmd()])
    # Cycle 7 cannot pass before Cycle 6 passes
    with pytest.raises(ProcessViolationError):
        ledger.record(CycleId.FINAL_ACCEPTANCE, AgentRole.COMMANDER, VerificationStatus.PASS, "ship it", [review_ev])

    runtime_ev = Evidence(
        kind=EvidenceKind.RUNTIME_OUTPUT,
        description="CLI replay output inspected",
        recorded_by=AgentRole.RELIABILITY,
        output_excerpt="replay ok",
    )
    ledger.record(CycleId.RUNTIME, AgentRole.RELIABILITY, VerificationStatus.PASS, "runtime verified", [runtime_ev])
    ledger.record(CycleId.FINAL_ACCEPTANCE, AgentRole.COMMANDER, VerificationStatus.PASS, "all verified", [runtime_ev])
    assert ledger.final_acceptance_is_current() is True

    # Re-running an earlier cycle makes Cycle 7 stale!
    ledger.record(CycleId.FUNCTIONAL, AgentRole.TEST_ENGINEERING, VerificationStatus.PASS, "re-run", [_pass_cmd()])
    assert ledger.final_acceptance_is_current() is False

    # Round-trip persistence
    lstore = LedgerStore(tmp_path / "ledgers")
    lstore.save(ledger)
    loaded = lstore.load("REQ-0001")
    assert len(loaded.attempts) == len(ledger.attempts)
    assert loaded.final_acceptance_is_current() is False
