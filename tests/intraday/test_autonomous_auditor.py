"""Comprehensive unit & integration tests for BharatAlpha Autonomous Auditor (Core, Modes, Evidence, Redaction, Readiness)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from trader.autonomous_auditor import (
    AuditFinding,
    AuditorConfig,
    AuditorConfigError,
    AuditorMode,
    AuditorSafetyViolationError,
    AutonomousAuditOrchestrator,
    FindingSeverity,
    LocalLogSourceEvidence,
    LogInvestigationReport,
    MutationProbeResult,
    PytestExecutionEvidence,
    REQUIRED_EVIDENCE_FILES,
    ReadOnlyGitHubClient,
    ReadinessAssessor,
    ReadinessVerdict,
    VerificationReport,
    WorkflowRunEvidence,
    assert_auditor_safety_invariants,
    main as auditor_cli_main,
    redact_sensitive_text,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class _StubGitHubClient(ReadOnlyGitHubClient):
    """Deterministic read-only GitHub client stub for offline unit testing."""

    def __init__(
        self,
        repo_root: Path,
        *,
        gh_ok: bool = True,
        runs: list[dict[str, Any]] | None = None,
        jobs_by_run: dict[str, dict[str, Any]] | None = None,
        logs_by_run: dict[str, tuple[list[str], str, str | None]] | None = None,
        branch: str = "feature/autonomous-audit-remediation-agent",
    ) -> None:
        super().__init__(repo_root)
        self._gh_ok = gh_ok
        self._runs = runs if runs is not None else []
        self._jobs_by_run = jobs_by_run or {}
        self._logs_by_run = logs_by_run or {}
        self._branch = branch

    def current_branch(self) -> str | None:
        return self._branch

    def is_gh_available(self) -> bool:
        return self._gh_ok

    def get_pr_metadata(self, pr_number: int) -> dict[str, Any] | None:
        return {"number": pr_number, "headRefName": self._branch, "state": "OPEN"}

    def list_workflow_runs(self, *, branch: str | None = None, limit: int = 10):
        if not self._gh_ok:
            return None, "gh unavailable"
        return list(self._runs), None

    def get_run_jobs(self, run_id: str | int):
        return self._jobs_by_run.get(str(run_id), {"jobs": []}), None

    def get_run_failure_logs(self, run_id: str | int, *, max_lines: int = 300):
        return self._logs_by_run.get(str(run_id), ([], "UNAVAILABLE", "No logs"))


def test_auditor_safety_invariants_reject_unsafe_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert assert_auditor_safety_invariants()["verified"] is True

    for key, bad_val in (
        ("TRADING_MODE", "LIVE"),
        ("LIVE_ORDERS_ENABLED", "true"),
        ("LIVE_TRADING_ENABLED", "1"),
        ("READ_ONLY_MODE", "false"),
    ):
        monkeypatch.setenv(key, bad_val)
        with pytest.raises(AuditorSafetyViolationError):
            assert_auditor_safety_invariants()
        monkeypatch.delenv(key, raising=False)


def test_auditor_config_validation_rejects_invalid_cycle_limit_and_path(tmp_path: Path) -> None:
    with pytest.raises(AuditorConfigError):
        AuditorConfig(repo_root=tmp_path / "missing").validate()
    with pytest.raises(AuditorConfigError):
        AuditorConfig(repo_root=REPO_ROOT, max_remediation_cycles=4).validate()
    with pytest.raises(AuditorConfigError):
        AuditorConfig(repo_root=REPO_ROOT, max_remediation_cycles=0).validate()
    with pytest.raises(AuditorConfigError):
        AuditorConfig(repo_root=REPO_ROOT, max_remediation_cycles=True).validate()  # type: ignore[arg-type]


def test_readonly_github_client_blocks_mutating_git_and_gh_commands() -> None:
    gh = ReadOnlyGitHubClient(REPO_ROOT)
    for forbidden in (
        ["git", "push", "origin", "main"],
        ["git", "commit", "-m", "bad"],
        ["git", "checkout", "main"],
        ["gh", "pr", "merge", "43"],
        ["gh", "secret", "list"],
        ["bash", "-c", "echo nope"],
    ):
        with pytest.raises(RuntimeError, match="SAFETY VIOLATION"):
            gh._run_readonly(forbidden)


def test_secret_redaction_scrubs_tokens_jwts_passwords_cookies_and_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_val = "upstox_live_secret_xyz_123456789"
    jwt_val = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.sig1234567890"
    gh_tok = "ghp_1234567890abcdef1234567890abcdef"
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", secret_val)

    raw = (
        f"Authorization: Bearer {secret_val}\n"
        f"Cookie: session=abc987654321; password=MySecretPass99\n"
        f"JWT={jwt_val} GH={gh_tok} url=https://api.upstox.com/v2?code=authcode999&token=tok888"
    )
    redacted = redact_sensitive_text(raw)
    for leaked in (secret_val, jwt_val, gh_tok, "MySecretPass99", "authcode999", "tok888"):
        assert leaked not in redacted
    assert "[REDACTED" in redacted


def test_readiness_never_reports_pass_when_mandatory_checks_skipped_or_blocked() -> None:
    assessor = ReadinessAssessor()

    # Case 1: Independent verifier did NOT run -> engineering & overall MUST be BLOCKED, never PASS
    log_ok = LogInvestigationReport(
        investigated_at_utc="2026-12-12T23:00:00+00:00",
        pr_number=43,
        branch="feature/test",
        github_cli_available=True,
        workflow_runs=[
            WorkflowRunEvidence(
                run_id="1",
                workflow_name="CI",
                head_sha="abc",
                status="completed",
                conclusion="success",
                event="pull_request",
                created_at_utc="2026-12-12T23:00:00Z",
            )
        ],
        status=ReadinessVerdict.PASS,
    )
    ver_not_run = VerificationReport(
        verified_at_utc="2026-12-12T23:00:00+00:00",
        independent_verifier_ran=False,
        sentinel_overall_status="PASS",
        sentinel_exit_code=0,
        status=ReadinessVerdict.BLOCKED,
    )
    dec = assessor.assess(findings=[], remediations=[], log_report=log_ok, verification=ver_not_run)
    assert dec.engineering_readiness == ReadinessVerdict.BLOCKED
    assert dec.overall_verdict != ReadinessVerdict.PASS

    # Case 2: Engineering checks PASS, but Windows scheduler & market-hours smoke logs unavailable ->
    # engineering_readiness == PASS, unattended_session_readiness == BLOCKED, overall != PASS!
    ver_ok = VerificationReport(
        verified_at_utc="2026-12-12T23:00:00+00:00",
        independent_verifier_ran=True,
        audited_commit_sha="dbf4b9accea7987a67799ce7f79c7083894219bc",
        git_diff_available=True,
        safety_invariants_intact=True,
        sentinel_overall_status="PASS",
        sentinel_exit_code=0,
        sentinel_report_summary={"regression_replay": {"pytest_executed": True, "tests_passed": 40, "tests_skipped": 0}},
        pytest_runs=[PytestExecutionEvidence("core", ("t.py",), True, 0, passed=10)],
        mutation_probes=[
            MutationProbeResult("MUT-001", "desc", "fn", "mut", "exp", "act", True),
            MutationProbeResult("MUT-006", "path guard", "fn", "mut", "exp", "act", True),
        ],
        normal_condition_probes={"normal": True},
        status=ReadinessVerdict.PASS,
    )
    log_with_local_blocked = LogInvestigationReport(
        investigated_at_utc="2026-12-12T23:00:00+00:00",
        pr_number=43,
        branch="feature/test",
        github_cli_available=True,
        workflow_runs=log_ok.workflow_runs,
        local_log_sources=[
            LocalLogSourceEvidence("local_forward_soak_logs", "soak", False, "BLOCKED_UNAVAILABLE"),
            LocalLogSourceEvidence("windows_task_scheduler_logs", "Yoga7i", False, "BLOCKED_UNAVAILABLE"),
            LocalLogSourceEvidence("market_hours_upstox_live_feed_logs", "Upstox", False, "BLOCKED_UNAVAILABLE"),
        ],
        status=ReadinessVerdict.PASS,
    )
    dec2 = assessor.assess(findings=[], remediations=[], log_report=log_with_local_blocked, verification=ver_ok)
    assert len(dec2.domains) == 9
    assert dec2.engineering_readiness == ReadinessVerdict.PASS
    assert dec2.unattended_session_readiness == ReadinessVerdict.BLOCKED
    assert dec2.overall_verdict == ReadinessVerdict.BLOCKED


def test_orchestrator_writes_complete_11_file_redacted_evidence_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_tok = "super_secret_token_for_evidence_test_999"
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", secret_tok)

    stub_gh = _StubGitHubClient(
        REPO_ROOT,
        gh_ok=True,
        runs=[
            {
                "databaseId": 9001,
                "workflowName": "BharatAlpha Audit Sentinel",
                "status": "completed",
                "conclusion": "success",
                "headSha": "05b2ed720ae1e3da7129c5ac72683518b2b03720",
                "createdAt": "2026-12-12T23:00:53Z",
                "event": "pull_request",
                "url": "https://github.com/rammsec/indian-stock-ai-agent/actions/runs/9001",
            }
        ],
    )
    cfg = AuditorConfig(
        repo_root=REPO_ROOT,
        mode=AuditorMode.PR,
        base_ref="origin/main",
        pr_number=43,
        output_root=tmp_path / "evidence",
        run_sentinel_tests=False,
        require_test_evidence=False,
        run_full_pytest=False,
        run_mutation_probes=True,
        inspect_github=True,
    )
    orch = AutonomousAuditOrchestrator(cfg, github_client=stub_gh)
    bundle, written = orch.run(write_evidence=True)

    assert set(written.keys()) == set(REQUIRED_EVIDENCE_FILES)
    assert len(written) == 11
    for fname, fpath in written.items():
        assert fpath.exists(), f"Missing evidence artifact {fname}"
        content = fpath.read_text(encoding="utf-8")
        assert secret_tok not in content
        if fname.endswith(".json"):
            parsed = json.loads(content)
            assert parsed.get("repository") == "rammsec/indian-stock-ai-agent"
            assert "commit_sha" in parsed
            assert "timestamp_utc" in parsed

    auto_test_domain = next(d for d in bundle.readiness.domains if d.domain == "automated_test_readiness")
    assert auto_test_domain.verdict == ReadinessVerdict.BLOCKED
    assert bundle.readiness.engineering_readiness == ReadinessVerdict.BLOCKED


def test_cli_list_handlers_and_nonzero_on_missing_test_evidence(tmp_path: Path) -> None:
    rc_list = auditor_cli_main(["--repo-root", str(REPO_ROOT), "--list-handlers"])
    assert rc_list == 0

    rc = auditor_cli_main(
        [
            "--mode",
            "verify",
            "--repo-root",
            str(REPO_ROOT),
            "--output-dir",
            str(tmp_path / "cli_out"),
            "--skip-github",
            "--no-sentinel-tests",
        ]
    )
    assert rc == 2  # BLOCKED because mandatory test evidence was not executed
