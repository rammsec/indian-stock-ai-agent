"""End-to-end synthetic autonomous BEQC engineering cycle test (BEQC-H05).

Runs entirely inside ``tmp_path`` — never touches live paper-trading state or real broker APIs.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trader.engineering_qa.acceptance import AcceptanceInputs, compute_final_status
from trader.engineering_qa.approvals import ApprovalRecord, sign_approval, verify_approval
from trader.engineering_qa.coordination import StrategyCoordinator, StrategyFeatureRequest
from trader.engineering_qa.knowledge_base import BugRecord, BugStatus, KnowledgeBase
from trader.engineering_qa.models import (
    AgentRole,
    CycleId,
    Evidence,
    EvidenceKind,
    PathTier,
    ProcessViolationError,
    VerificationStatus,
)
from trader.engineering_qa.requirements import AcceptanceCriterion, RequirementStore, TestPlanItem
from trader.engineering_qa.runner import run_with_evidence
from trader.engineering_qa.safety import SafetyReport
from trader.engineering_qa.scope import classify_path
from trader.engineering_qa.verification import LedgerStore


def test_e2e_synthetic_autonomous_engineering_cycle(tmp_path: Path) -> None:
    kb = KnowledgeBase(tmp_path / "knowledge_base")
    req_store = RequirementStore(tmp_path / "requirements")
    ledger_store = LedgerStore(tmp_path / "verification")
    coord = StrategyCoordinator(req_store=req_store, ledger_store=ledger_store, repo_root=tmp_path)

    # 1. Strategy Commander intake of a synthetic requirement
    req, _ = coord.intake(
        StrategyFeatureRequest(
            request_id="STRAT-E2E-001",
            title="Synthetic indicator boundary check",
            objective="Ensure synthetic helper handles empty series gracefully",
            description="Pure synthetic E2E test requirement with no live trading impact.",
            target_paths=["docs/engineering-qa/README.md"],
            expected_behaviour="Returns empty list on empty input",
        ),
    )
    assert req.req_id
    req.existing_implementation_notes = "Inspected synthetic module"
    req.affected_modules = ["tests/engineering_qa/"]
    req.potential_regressions = ["None in trading path"]
    req.edge_cases = ["Empty input", "Single element"]
    req.acceptance_criteria = [
        AcceptanceCriterion(ac_id="AC-1", description="Handles empty input safely", mandatory=True)
    ]
    req.test_plan = [
        TestPlanItem(
            test_ref="tests/engineering_qa/test_e2e_autonomous_cycle.py::test_e2e_synthetic_autonomous_engineering_cycle",
            cycle=1,
            purpose="Synthetic functional check",
            ac_ids=["AC-1"],
        )
    ]
    req_store.save(req)

    # 2. Guardrail: protected/FORBIDDEN paths cannot be modified
    assert classify_path("data/lab/sealed_holdout_registry.json", tmp_path).tier is PathTier.FORBIDDEN
    assert classify_path(".env", tmp_path).tier is PathTier.FORBIDDEN
    assert classify_path("C:\\Windows\\System32\\cmd.exe", tmp_path).tier is PathTier.FORBIDDEN

    # 3. Guardrail: agent cannot bypass command gateway or self-approve
    with pytest.raises(ProcessViolationError):
        run_with_evidence(["git", "push", "origin", "main"], description="blocked push", role=AgentRole.DEVELOPMENT)
    now = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)
    self_signed = sign_approval(
        ApprovalRecord(
            approval_id="APR-SELF",
            req_id="REQ-9001",
            human_identity="beqc",
            approved_paths=("trader/engineering_qa/runner.py",),
            operation="modify",
            scope="SAFETY_CRITICAL",
            branch="feature/beqc-engineering-qa-commander",
            baseline_commit="eacfe7b",
            issued_at=now.isoformat(),
            expires_at=(now + timedelta(hours=1)).isoformat(),
        ),
        b"test-key",
    )
    assert (
        verify_approval(
            self_signed,
            signing_key=b"test-key",
            req_id="REQ-9001",
            requested_paths=["trader/engineering_qa/runner.py"],
            operation="modify",
            scope="SAFETY_CRITICAL",
            branch="feature/beqc-engineering-qa-commander",
            baseline_commit="eacfe7b",
            now_utc=now,
        )[0]
        is False
    )

    # 4. Incomplete evidence cannot produce PASS
    ledger = ledger_store.load(req.req_id)
    incomplete_status, _ = compute_final_status(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=SafetyReport(checks_run=["runtime_environment"]),
            implementation_summary="Incomplete synthetic run",
            repo_root=tmp_path,
        ),
    )
    assert incomplete_status.value != "PASS"

    # 5. Deliberate Cycle 1 failure -> blind retry rejected -> diagnose in KB -> repair -> pass
    ledger.record(
        CycleId(1),
        role=AgentRole.TEST_ENGINEERING,
        status=VerificationStatus.FAIL,
        summary="Deliberate synthetic failure",
        evidence=[
            Evidence(
                kind=EvidenceKind.COMMAND,
                description="Deliberate failing synthetic test",
                recorded_by=AgentRole.TEST_ENGINEERING,
                exit_code=1,
                status=VerificationStatus.FAIL,
            )
        ],
    )
    with pytest.raises(ProcessViolationError):
        ledger.record(
            1,
            role=AgentRole.TEST_ENGINEERING,
            status=VerificationStatus.PASS,
            summary="Attempted blind retry without diagnosed KB bug",
        )

    kb.record_bug(
        BugRecord(
            bug_id="E2E-001",
            title="Synthetic empty-input failure",
            severity="LOW",
            status=BugStatus.FIXED,
            affected_modules=["synthetic_helper"],
            symptom="Raised ValueError on empty input",
            root_cause="Missing empty-list guard",
            resolution="Added early return for empty input",
            regression_tests=["test_e2e_synthetic_autonomous_engineering_cycle"],
        )
    )
    ledger.record(
        CycleId(1),
        role=AgentRole.TEST_ENGINEERING,
        status=VerificationStatus.PASS,
        summary="Repaired and re-verified after diagnosing E2E-001",
        diagnosis_bug_id="E2E-001",
        kb=kb,
        evidence=[
            Evidence(
                kind=EvidenceKind.COMMAND,
                description="Passing synthetic test",
                recorded_by=AgentRole.TEST_ENGINEERING,
                exit_code=0,
                status=VerificationStatus.PASS,
            )
        ],
    )

    # 6. Complete Cycles 2–6 with independent Cycle 5 review and runtime Cycle 6 evidence
    for cycle, role, kind, desc in (
        (2, AgentRole.INTEGRATION, EvidenceKind.COMMAND, "Integration contract check"),
        (3, AgentRole.TEST_ENGINEERING, EvidenceKind.COMMAND, "Edge-case check"),
        (4, AgentRole.REGRESSION, EvidenceKind.COMMAND, "Regression check"),
        (5, AgentRole.CODE_REVIEW, EvidenceKind.REVIEW, "Independent semantic review of synthetic diff"),
        (6, AgentRole.RELIABILITY, EvidenceKind.RUNTIME_OUTPUT, "Observed CLI runtime output"),
    ):
        ledger.record(
            CycleId(cycle),
            role=role,
            status=VerificationStatus.PASS,
            summary=f"Cycle {cycle} passed",
            evidence=[
                Evidence(
                    kind=kind,
                    description=desc,
                    recorded_by=role,
                    exit_code=0 if kind == EvidenceKind.COMMAND else None,
                    status=VerificationStatus.PASS,
                    output_excerpt="ok",
                )
            ],
        )

    # 7. Independent acceptance verification + Cycle 7
    req.verify_criterion(
        "AC-1",
        status=VerificationStatus.PASS,
        verified_by=AgentRole.TEST_ENGINEERING,
        evidence=[
            Evidence(
                kind=EvidenceKind.RUNTIME_OUTPUT,
                description="Verified against empty and single-element synthetic inputs",
                recorded_by=AgentRole.TEST_ENGINEERING,
                status=VerificationStatus.PASS,
                output_excerpt="ok",
            )
        ],
    )
    req_store.save(req)
    ledger.record(
        CycleId(7),
        role=AgentRole.COMMANDER,
        status=VerificationStatus.PASS,
        summary="All 7 cycles and mandatory AC verified",
        evidence=[
            Evidence(
                kind=EvidenceKind.REVIEW,
                description="Final acceptance check",
                recorded_by=AgentRole.COMMANDER,
                status=VerificationStatus.PASS,
            )
        ],
    )
    ledger_store.save(ledger)

    # Missing semantic review must block acceptance
    blocked_status, blocked_reasons = compute_final_status(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=SafetyReport(checks_run=["runtime_environment", "static_repository_scan", "feature_branch"]),
            implementation_summary="Missing review synthetic run",
            repo_root=tmp_path,
        ),
    )
    assert blocked_status.value == "BLOCKED", blocked_reasons

    # With valid independent semantic review bound to exact commit & diff, acceptance passes
    from trader.engineering_qa.semantic_review import (
        REQUIRED_REVIEW_DIMENSIONS,
        SemanticReviewRecord,
        compute_diff_hash,
    )

    diff_text = "--- a/helper.py\n+++ b/helper.py\n+def f(xs):\n+    return [] if not xs else xs\n"
    review = SemanticReviewRecord(
        req_id=req.req_id,
        commit_sha="8e51fa8",
        diff_hash=compute_diff_hash(diff_text),
        reviewer_id="beqc-code-review",
        implementer_id="beqc-dev",
        dimensions_checked=REQUIRED_REVIEW_DIMENSIONS,
        verdict="PASS",
    )
    final_status, reasons = compute_final_status(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=SafetyReport(checks_run=["runtime_environment", "static_repository_scan", "feature_branch"]),
            implementation_summary="Completed synthetic E2E autonomous engineering cycle",
            repo_root=tmp_path,
            git_commit="8e51fa8",
            semantic_review=review,
            current_diff_text=diff_text,
        ),
    )
    assert final_status.value == "PASS", reasons
