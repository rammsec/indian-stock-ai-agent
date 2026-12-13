"""Tests for Specialist B (Log Investigator) & Specialist C (Root Cause Analyst)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from trader.autonomous_auditor import (
    AuditFinding,
    AuditorConfig,
    FindingSeverity,
    LogInvestigator,
    ReadOnlyGitHubClient,
    ReadinessVerdict,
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
        return "feature/audit-hardening-monday-readiness"

    def list_workflow_runs(self, *, branch: str | None = None, limit: int = 10):
        if not self._gh_ok:
            return None, "gh unauthenticated"
        return self._runs, None

    def get_run_jobs(self, run_id: str | int):
        return self._jobs.get(str(run_id), {"jobs": []}), None

    def get_run_failure_logs(self, run_id: str | int, *, max_lines: int = 300):
        return self._logs.get(str(run_id), ([], "UNAVAILABLE", "Log unavailable"))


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


def test_log_investigator_detects_recurring_failures_and_retry_concealment() -> None:
    runs = [
        {
            "databaseId": 200,
            "workflowName": "Intraday Tests",
            "status": "completed",
            "conclusion": "success",
            "headSha": "sha_same",
            "createdAt": "2026-12-12T22:00:00Z",
            "event": "pull_request",
            "url": "https://example.invalid/200",
        },
        {
            "databaseId": 199,
            "workflowName": "Intraday Tests",
            "status": "completed",
            "conclusion": "failure",
            "headSha": "sha_same",
            "createdAt": "2026-12-12T21:50:00Z",
            "event": "pull_request",
            "url": "https://example.invalid/199",
        },
        {
            "databaseId": 198,
            "workflowName": "Intraday Tests",
            "status": "completed",
            "conclusion": "failure",
            "headSha": "sha_older",
            "createdAt": "2026-12-12T21:00:00Z",
            "event": "pull_request",
            "url": "https://example.invalid/198",
        },
    ]
    jobs = {
        "199": {"jobs": [{"name": "test", "conclusion": "failure", "steps": [{"name": "Run pytest", "conclusion": "failure"}]}]},
        "198": {"jobs": [{"name": "test", "conclusion": "failure", "steps": [{"name": "Run pytest", "conclusion": "failure"}]}]},
    }
    logs = {
        "199": (["AssertionError: assert dq['fully_ready_sessions'] == 0"], "FAILED_STEPS_ONLY", None),
        "198": (["AssertionError: assert dq['fully_ready_sessions'] == 0"], "FAILED_STEPS_ONLY", None),
    }
    cfg = AuditorConfig(repo_root=REPO_ROOT, inspect_github=True)
    inv = LogInvestigator(cfg, github_client=_FakeLogGH(REPO_ROOT, gh_ok=True, runs=runs, jobs=jobs, logs=logs))
    rep = inv.investigate(pr_number=43)

    assert rep.status == ReadinessVerdict.PASS
    assert len(rep.recurring_failures) == 1
    run_199 = next(r for r in rep.workflow_runs if r.run_id == "199")
    assert run_199.later_retry_succeeded is True
    assert run_199.retry_concealed_issue is True
    assert run_199.failed_steps == ("test:Run pytest",)


def test_root_cause_analyst_classifies_known_domains_and_unknown_honestly() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, inspect_github=False)
    analyst = RootCauseAnalyst(cfg)
    log_rep = LogInvestigator(cfg, github_client=_FakeLogGH(REPO_ROOT, gh_ok=False)).investigate()

    findings = [
        AuditFinding(
            finding_id="F-SEC",
            domain="security",
            severity=FindingSeverity.CRITICAL,
            file_path="trader/data/upstox/safety.py",
            line_number=45,
            function_or_path="assert_read_only_upstox_url",
            what_is_wrong="Wildcard .upstox.com host check allowed arbitrary subdomain",
            why_it_matters="Transport allowlist bypass",
            reproduction="assert_read_only_upstox_url('wss://evil.upstox.com/feeds')",
            recommended_correction="Use exact host-path allowlist",
            required_regression_test="tests/intraday/test_audit_security_and_hardening.py",
            evidence=".endswith('.upstox.com')",
        ),
        AuditFinding(
            finding_id="F-STRAT",
            domain="strategy",
            severity=FindingSeverity.HIGH,
            file_path="trader/risk/engine.py",
            line_number=100,
            function_or_path="evaluate_cap",
            what_is_wrong="Suspected risk limit anomaly",
            why_it_matters="Risk engine boundary",
            reproduction="N/A",
            recommended_correction="Requires human review",
            required_regression_test="tests/intraday/test_remed01_authority_risk_capital.py",
            evidence="",
        ),
    ]
    records = analyst.analyze(findings, log_rep)
    by_id = {r.finding_id: r for r in records}

    assert by_id["F-SEC"].category == RootCauseCategory.SECURITY_DEFECT
    assert by_id["F-SEC"].confidence == "PROVEN"
    assert by_id["F-SEC"].safe_remediation_feasible is True
    assert by_id["F-SEC"].requires_human_approval is False

    # Protected path with empty evidence -> UNKNOWN + requires human approval!
    assert by_id["F-STRAT"].category == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE
    assert by_id["F-STRAT"].confidence == "UNKNOWN"
    assert by_id["F-STRAT"].requires_human_approval is True
    assert by_id["F-STRAT"].safe_remediation_feasible is False
