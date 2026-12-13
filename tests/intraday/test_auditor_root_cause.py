"""Tests for Specialist B (Log Investigator) & Specialist C (Finding C — Calibrated Confidence & Reproduction Model)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from trader.autonomous_auditor import (
    AuditFinding,
    AuditorConfig,
    ConfidenceLevel,
    EvidenceBasis,
    FindingSeverity,
    LogInvestigator,
    ReadOnlyGitHubClient,
    ReadinessVerdict,
    RemediationAttempt,
    RemediationRecord,
    RemediationStatus,
    ReproductionEvidence,
    RootCauseAnalyst,
    RootCauseCategory,
)
from trader.autonomous_auditor.log_investigator import extract_primary_and_downstream_errors

REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakeLogGH(ReadOnlyGitHubClient):
    def __init__(
        self,
        repo_root: Path,
        *,
        gh_ok: bool,
        runs: list[dict[str, Any]] | None = None,
        jobs: dict[str, dict[str, Any]] | None = None,
        logs: dict[str, tuple[list[str], str, str | None]] | None = None,
    ) -> None:
        super().__init__(repo_root)
        self._gh_ok = gh_ok
        self._runs = runs or []
        self._jobs = jobs or {}
        self._logs = logs or {}

    def is_gh_available(self) -> bool:
        return self._gh_ok

    def current_branch(self) -> str | None:
        return "feature/auditor-remediation-security-hardening"

    def list_workflow_runs(self, *, branch: str | None = None, limit: int = 10):
        if not self._gh_ok:
            return None, "gh unauthenticated"
        return self._runs, None

    def get_run_jobs(self, run_id: str | int):
        return self._jobs.get(str(run_id), {"jobs": []}), None

    def get_run_failure_logs(self, run_id: str | int, *, max_lines: int = 1500):
        return self._logs.get(str(run_id), ([], "UNAVAILABLE", "Log unavailable"))


def _base_finding(**overrides) -> AuditFinding:
    defaults = dict(
        finding_id="F-TEST",
        domain="security",
        severity=FindingSeverity.HIGH,
        file_path="trader/audit_sentinel/runner.py",
        line_number=10,
        function_or_path="_git_changed_files",
        what_is_wrong="Potential defect",
        why_it_matters="Safety impact",
        reproduction="pytest -q tests/intraday/test_audit_sentinel.py",
        recommended_correction="Fix guard",
        required_regression_test="tests/intraday/test_audit_sentinel.py",
        evidence="static trace line",
        evidence_basis=EvidenceBasis.STATIC_EVIDENCE,
        reproduction_evidence=None,
    )
    defaults.update(overrides)
    return AuditFinding(**defaults)


def test_extract_primary_and_downstream_errors_separates_first_error_and_redacts() -> None:
    lines = [
        "INFO Starting pytest...",
        "E   assert 4 == 0  # Bearer topsecret_token_999",
        "AssertionError: assert dq['fully_ready_sessions'] == 0",
        "FAILED tests/intraday/test_historical_lab.py::test_phase8_data_quality_analytics_and_slippage_sensitivity",
    ]
    primary, downstream = extract_primary_and_downstream_errors(lines)
    assert primary is not None
    assert "assert 4 == 0" in primary
    assert "topsecret_token_999" not in primary
    assert "[REDACTED]" in primary
    assert len(downstream) >= 1


def test_missing_github_log_evidence_is_marked_blocked() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, inspect_github=True)
    inv = LogInvestigator(cfg, github_client=_FakeLogGH(REPO_ROOT, gh_ok=False))
    rep = inv.investigate(pr_number=43)
    assert rep.status == ReadinessVerdict.BLOCKED
    assert rep.github_cli_available is False
    assert any("github_actions_runs" in s for s in rep.blocked_sources)


def test_finding_c_static_finding_is_low_confidence_and_not_reproduced() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, inspect_github=False)
    log_rep = LogInvestigator(cfg, github_client=_FakeLogGH(REPO_ROOT, gh_ok=False)).investigate()
    rec = RootCauseAnalyst(cfg).analyze([_base_finding()], log_rep)[0]

    assert rec.evidence_basis == EvidenceBasis.STATIC_EVIDENCE
    assert rec.confidence == ConfidenceLevel.LOW
    assert rec.reproduced is False
    assert any("Static inspection only" in u for u in rec.unavailable_evidence)


def test_finding_c_ci_log_error_without_reproduction_is_medium_not_reproduced() -> None:
    runs = [
        {
            "databaseId": 300,
            "workflowName": "Intraday Tests",
            "status": "completed",
            "conclusion": "failure",
            "headSha": "deadbeef",
            "createdAt": "2026-12-12T22:00:00Z",
            "event": "pull_request",
            "url": "https://example.invalid/300",
        }
    ]
    jobs = {"300": {"jobs": [{"name": "test", "conclusion": "failure", "steps": [{"name": "pytest", "conclusion": "failure"}]}]}}
    logs = {"300": (["AssertionError: assert 4 == 0"], "FAILED_STEPS_ONLY", None)}

    cfg = AuditorConfig(repo_root=REPO_ROOT, inspect_github=True)
    log_rep = LogInvestigator(cfg, github_client=_FakeLogGH(REPO_ROOT, gh_ok=True, runs=runs, jobs=jobs, logs=logs)).investigate()
    recs = RootCauseAnalyst(cfg).analyze([], log_rep)
    assert len(recs) == 1
    assert recs[0].evidence_basis == EvidenceBasis.LOG_EVIDENCE
    assert recs[0].confidence == ConfidenceLevel.MEDIUM
    assert recs[0].reproduced is False


def test_finding_c_complete_reproduction_is_high_and_incomplete_reproduction_is_downgraded() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, inspect_github=False)
    log_rep = LogInvestigator(cfg, github_client=_FakeLogGH(REPO_ROOT, gh_ok=False)).investigate()
    analyst = RootCauseAnalyst(cfg)

    complete_repro = ReproductionEvidence(
        command="pytest -q tests/intraday/test_audit_sentinel.py",
        environment="python 3.12 / ubuntu 24.04",
        commit_sha="dbf4b9accea7987a67799ce7f79c7083894219bc",
        exit_code=1,
        output_excerpt="AssertionError: path traversal returned True",
    )
    incomplete_repro = ReproductionEvidence(
        command="pytest -q tests/intraday/test_audit_sentinel.py",
        environment="",  # Missing environment!
        commit_sha="dbf4b9accea7987a67799ce7f79c7083894219bc",
        exit_code=1,
        output_excerpt="AssertionError",
    )

    recs = analyst.analyze(
        [
            _base_finding(finding_id="F-COMPLETE", reproduction_evidence=complete_repro),
            _base_finding(finding_id="F-INCOMPLETE", reproduction_evidence=incomplete_repro),
        ],
        log_rep,
    )
    by_id = {r.finding_id: r for r in recs}

    assert by_id["F-COMPLETE"].evidence_basis == EvidenceBasis.REPRODUCED
    assert by_id["F-COMPLETE"].confidence == ConfidenceLevel.HIGH
    assert by_id["F-COMPLETE"].reproduced is True

    assert by_id["F-INCOMPLETE"].reproduced is False
    assert by_id["F-INCOMPLETE"].confidence == ConfidenceLevel.LOW
    assert any("environment" in u for u in by_id["F-INCOMPLETE"].unavailable_evidence)


def test_finding_c_empty_evidence_false_positive_and_conflicting_ci_logs() -> None:
    # Latest CI passed, yet static finding exists -> conflicting_evidence recorded
    runs = [
        {
            "databaseId": 400,
            "workflowName": "CI",
            "status": "completed",
            "conclusion": "success",
            "headSha": "abc123",
            "createdAt": "2026-12-12T23:00:00Z",
            "event": "pull_request",
            "url": "https://example.invalid/400",
        }
    ]
    cfg = AuditorConfig(repo_root=REPO_ROOT, inspect_github=True)
    log_rep = LogInvestigator(cfg, github_client=_FakeLogGH(REPO_ROOT, gh_ok=True, runs=runs)).investigate()
    analyst = RootCauseAnalyst(cfg)

    false_positive_repro = ReproductionEvidence(
        command="pytest -q tests/intraday/test_audit_sentinel.py",
        environment="python 3.12",
        commit_sha="dbf4b9accea7987a67799ce7f79c7083894219bc",
        exit_code=0,  # Exited 0 -> no failure reproduced!
        output_excerpt="26 passed",
    )
    recs = analyst.analyze(
        [
            _base_finding(finding_id="F-EMPTY", evidence=""),
            _base_finding(finding_id="F-FP", reproduction_evidence=false_positive_repro),
            _base_finding(finding_id="F-CONFLICT", evidence="static warning"),
        ],
        log_rep,
    )
    by_id = {r.finding_id: r for r in recs}

    assert by_id["F-EMPTY"].evidence_basis == EvidenceBasis.UNKNOWN_INSUFFICIENT_EVIDENCE
    assert by_id["F-EMPTY"].confidence == ConfidenceLevel.UNKNOWN
    assert by_id["F-EMPTY"].reproduced is False

    assert by_id["F-FP"].confidence == ConfidenceLevel.UNKNOWN
    assert by_id["F-FP"].reproduced is False
    assert any("exited 0" in c for c in by_id["F-FP"].conflicting_evidence)

    assert any("conclusion=success" in c for c in by_id["F-CONFLICT"].conflicting_evidence)


def test_finding_c_independent_verification_promotion_vs_unverified_remediation_claim() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, inspect_github=False)
    log_rep = LogInvestigator(cfg, github_client=_FakeLogGH(REPO_ROOT, gh_ok=False)).investigate()
    analyst = RootCauseAnalyst(cfg)

    repro = ReproductionEvidence(
        command="pytest -q",
        environment="python 3.12",
        commit_sha="dbf4b9accea7987a67799ce7f79c7083894219bc",
        exit_code=1,
        output_excerpt="failed",
    )
    recs = analyst.analyze(
        [
            _base_finding(finding_id="F-VERIFIED", reproduction_evidence=repro),
            _base_finding(finding_id="F-UNVERIFIED", reproduction_evidence=repro),
        ],
        log_rep,
    )

    rem_verified = RemediationRecord(
        finding_id="F-VERIFIED",
        original_failure="fail",
        original_implementation="fn",
        root_cause="implementation_defect",
        exact_correction="fix",
        why_correction_is_safe="safe",
        regression_test_added="t.py",
        expected_behavior_after_fix="pass",
        status=RemediationStatus.VERIFIED,
        max_cycles_allowed=3,
    )
    rem_failed_claim = RemediationRecord(
        finding_id="F-UNVERIFIED",
        original_failure="fail",
        original_implementation="fn",
        root_cause="implementation_defect",
        exact_correction="fix",
        why_correction_is_safe="safe",
        regression_test_added="t.py",
        expected_behavior_after_fix="pass",
        status=RemediationStatus.FAILED,
        max_cycles_allowed=3,
        attempts=[
            RemediationAttempt(
                cycle_number=1,
                timestamp_utc="2026-12-13T00:00:00Z",
                action_taken="applied",
                files_modified=("trader/audit_sentinel/runner.py",),
                functions_modified=("fn",),
                status=RemediationStatus.APPLIED,
                detail="claimed fixed",
            )
        ],
    )

    analyst.reconcile_with_verification(recs, [rem_verified, rem_failed_claim], independent_verification_passed=True)
    by_id = {r.finding_id: r for r in recs}

    assert by_id["F-VERIFIED"].evidence_basis == EvidenceBasis.INDEPENDENTLY_VERIFIED
    assert by_id["F-VERIFIED"].confidence == ConfidenceLevel.VERIFIED

    assert by_id["F-UNVERIFIED"].confidence != ConfidenceLevel.VERIFIED
    assert any("did NOT confirm" in c for c in by_id["F-UNVERIFIED"].conflicting_evidence)
