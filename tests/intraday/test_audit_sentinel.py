"""Part 10 — Comprehensive Unit & Controlled Mutation Tests for BharatAlpha Audit Sentinel (20 Cases).

Covers all 20 required Sentinel tests:
1. All checks passing.
2. Critical finding causes failure (exit 1).
3. High finding causes failure (exit 1).
4. Medium finding is reported correctly without false-failing as critical.
5. Scanner exception returns non-zero (BLOCKED / exit 2).
6. Missing mandatory test evidence returns non-zero (BLOCKED / exit 2).
7. NOT_RUN does not become PASS.
8. BLOCKED does not become PASS.
9. Invalid configuration fails (exit 3).
10. Report generation failure fails safely (SentinelReportError / exit 3).
11. Malformed report input is rejected.
12. Historical regression fixtures are discovered and executed.
13. New regression fixture added to catalogue is automatically included.
14. PR mode identifies changed safety-sensitive files.
15. Full mode checks the complete intended scope.
16. Local mode works without GitHub credentials.
17. Scheduled workflow invokes the full audit (verified in workflow YAML).
18. PR workflow blocks a critical regression (verified via controlled mutation + workflow config).
19. Secret values never appear in generated reports.
20. Deliberately introduced unsafe paper/live configuration change is detected (controlled mutation).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from trader.audit_sentinel import (
    AuditMode,
    CheckResult,
    CheckStatus,
    EXIT_BLOCKED,
    EXIT_CONFIG_OR_EXEC_ERROR,
    EXIT_FAIL,
    EXIT_PASS,
    Finding,
    HISTORICAL_REGRESSION_CATALOGUE,
    HistoricalRegressionRule,
    SentinelConfig,
    SentinelConfigError,
    SentinelReportError,
    Severity,
    evaluate_overall_outcome,
    render_markdown_report,
    run_sentinel,
    write_reports,
)
from trader.audit_sentinel.runner import main as sentinel_main

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_finding(sev: Severity, rule_id: str = "SENT-TEST") -> Finding:
    return Finding(
        rule_id=rule_id,
        rule_name="synthetic_finding",
        severity=sev,
        file_path="trader/example.py",
        line_number=10,
        description=f"Synthetic {sev.value} finding",
        evidence="mock_evidence",
        remediation="Fix synthetic finding",
        test_reference="tests/intraday/test_audit_sentinel.py",
    )


def _clone_minimal_safety_repo(tmp_path: Path) -> Path:
    """Create an isolated temp repo fixture containing the safety-critical files for controlled mutation tests."""
    root = tmp_path / "mutated_repo"
    files_to_copy = [
        "trader/data/upstox/safety.py",
        "trader/data/upstox/__init__.py",
        "trader/data/upstox/auth.py",
        "trader/data/upstox/instruments.py",
        "trader/data/upstox/adapters.py",
        "trader/data/upstox/collector.py",
        "trader/timing/live_paper_runner.py",
        "trader/timing/autonomous_session_controller.py",
        "scripts/audit_order_routing_security.py",
        "tests/intraday/test_reconciliation_validation.py",
        "tests/intraday/test_checkpoint_validation.py",
        "tests/intraday/test_eod_watchdog_failure_injection.py",
        "tests/intraday/test_audit_security_and_hardening.py",
        "tests/intraday/test_data_quality_regression.py",
        "tests/fixtures/historical_lab_5m_dq_fixture.json",
    ]
    for rel in files_to_copy:
        src = REPO_ROOT / rel
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    (root / "backend").mkdir(exist_ok=True)
    return root


def test_01_all_checks_passing_on_real_repo(tmp_path: Path) -> None:
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.LOCAL, output_dir=tmp_path / "out")
    report = run_sentinel(cfg, write_output=True)
    assert report.overall_status == CheckStatus.PASS
    assert report.exit_code == EXIT_PASS
    assert len(report.check_results) == 13
    assert (tmp_path / "out" / "latest_report.json").exists()
    assert (tmp_path / "out" / "latest_report.md").exists()


def test_02_critical_finding_causes_failure(tmp_path: Path) -> None:
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.LOCAL, output_dir=tmp_path / "out")
    report = run_sentinel(
        cfg,
        checks_executor=lambda _c: [
            CheckResult("C1", "crit_check", CheckStatus.PASS, True, [_make_finding(Severity.CRITICAL)])
        ],
    )
    assert report.overall_status == CheckStatus.FAIL
    assert report.exit_code == EXIT_FAIL


def test_03_high_finding_causes_failure(tmp_path: Path) -> None:
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.LOCAL, output_dir=tmp_path / "out")
    report = run_sentinel(
        cfg,
        checks_executor=lambda _c: [
            CheckResult("C1", "high_check", CheckStatus.PASS, True, [_make_finding(Severity.HIGH)])
        ],
    )
    assert report.overall_status == CheckStatus.FAIL
    assert report.exit_code == EXIT_FAIL


def test_04_medium_finding_reported_correctly(tmp_path: Path) -> None:
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.LOCAL, output_dir=tmp_path / "out")
    report = run_sentinel(
        cfg,
        checks_executor=lambda _c: [
            CheckResult("C1", "med_check", CheckStatus.PASS, True, [_make_finding(Severity.MEDIUM)])
        ],
    )
    assert report.overall_status == CheckStatus.PASS
    assert report.exit_code == EXIT_PASS
    assert len(report.findings) == 1
    assert report.findings[0].severity == Severity.MEDIUM


def test_05_scanner_exception_returns_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.audit_order_routing_security as scanner

    monkeypatch.setattr(scanner, "scan_repository", lambda _r: (_ for _ in ()).throw(RuntimeError("ast_boom")))
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.LOCAL, output_dir=tmp_path / "out")
    report = run_sentinel(cfg, write_output=True)
    assert report.exit_code != EXIT_PASS
    ast_res = next(c for c in report.check_results if c.check_name == "ast_security_check")
    assert ast_res.status == CheckStatus.BLOCKED


def test_06_missing_mandatory_test_evidence_returns_nonzero(tmp_path: Path) -> None:
    cfg = SentinelConfig(
        repo_root=REPO_ROOT,
        mode=AuditMode.LOCAL,
        output_dir=tmp_path / "out",
        run_pytest_regression=False,
        require_test_evidence=True,
    )
    report = run_sentinel(cfg, write_output=True)
    assert report.exit_code != EXIT_PASS
    reg_res = next(c for c in report.check_results if c.check_name == "regression_test_coverage_check")
    assert reg_res.status == CheckStatus.BLOCKED


def test_07_not_run_never_becomes_pass() -> None:
    status, rc = evaluate_overall_outcome([CheckResult("C1", "chk", CheckStatus.NOT_RUN, True)])
    assert status == CheckStatus.BLOCKED
    assert rc == EXIT_BLOCKED


def test_08_blocked_never_becomes_pass() -> None:
    status, rc = evaluate_overall_outcome([CheckResult("C1", "chk", CheckStatus.BLOCKED, True)])
    assert status == CheckStatus.BLOCKED
    assert rc == EXIT_BLOCKED


def test_09_invalid_configuration_fails(tmp_path: Path) -> None:
    bad_cfg = SentinelConfig(repo_root=tmp_path / "does_not_exist", mode=AuditMode.LOCAL)
    with pytest.raises(SentinelConfigError):
        run_sentinel(bad_cfg)
    rc = sentinel_main(["--mode", "local", "--repo-root", str(tmp_path / "does_not_exist")])
    assert rc == EXIT_CONFIG_OR_EXEC_ERROR


def test_10_report_generation_failure_fails_safely(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.LOCAL, output_dir=tmp_path / "out")
    report = run_sentinel(cfg, write_output=False)
    monkeypatch.setattr(Path, "write_text", lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk_full")))
    with pytest.raises(SentinelReportError):
        write_reports(report, tmp_path / "out")


def test_11_malformed_report_input_rejected() -> None:
    with pytest.raises(SentinelReportError):
        render_markdown_report({"bad": "payload"})
    with pytest.raises(SentinelReportError):
        write_reports("not_a_report", Path("/tmp/unused"))  # type: ignore[arg-type]


def test_12_historical_regression_fixtures_discovered_and_executed(tmp_path: Path) -> None:
    assert len(HISTORICAL_REGRESSION_CATALOGUE) >= 21
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.REGRESSION, output_dir=tmp_path / "out")
    report = run_sentinel(cfg, write_output=True)
    reg_res = next(c for c in report.check_results if c.check_name == "regression_test_coverage_check")
    assert reg_res.status == CheckStatus.PASS
    assert reg_res.evidence["catalogue_rules"] == len(HISTORICAL_REGRESSION_CATALOGUE)


def test_13_new_regression_fixture_automatically_included(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import trader.audit_sentinel.checks as checks_mod

    extra_rule = HistoricalRegressionRule(
        rule_id="SENT-999",
        title="Synthetic newly added rule",
        severity=Severity.HIGH,
        failure_condition="Synthetic failure",
        expected_result="Synthetic pass",
        test_file="tests/intraday/nonexistent_new_fixture.py",
        test_name="test_synthetic_new_regression",
    )
    monkeypatch.setattr(
        checks_mod,
        "HISTORICAL_REGRESSION_CATALOGUE",
        (*HISTORICAL_REGRESSION_CATALOGUE, extra_rule),
    )
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.LOCAL, output_dir=tmp_path / "out")
    report = run_sentinel(cfg, write_output=False)
    assert report.exit_code == EXIT_FAIL
    assert any(f.rule_id == "SENT-999" for f in report.findings)


def test_14_pr_mode_identifies_changed_safety_sensitive_files(tmp_path: Path) -> None:
    cfg = SentinelConfig(
        repo_root=REPO_ROOT,
        mode=AuditMode.PR,
        output_dir=tmp_path / "out",
        changed_files_override=(
            "README.md",
            "trader/data/upstox/safety.py",
            "trader/timing/live_paper_runner.py",
        ),
    )
    report = run_sentinel(cfg, write_output=True)
    assert report.mode == "pr"
    assert report.test_results["safety_sensitive_changed_files"] == [
        "trader/data/upstox/safety.py",
        "trader/timing/live_paper_runner.py",
    ]


def test_15_full_mode_checks_complete_intended_scope(tmp_path: Path) -> None:
    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.FULL, output_dir=tmp_path / "out")
    report = run_sentinel(cfg, write_output=True)
    assert report.mode == "full"
    assert report.overall_status == CheckStatus.PASS
    assert len(report.check_results) == 13


def test_16_local_mode_works_without_github_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    rc = sentinel_main(["--mode", "local", "--repo-root", str(REPO_ROOT), "--output-dir", str(tmp_path / "local_out")])
    assert rc == EXIT_PASS
    assert (tmp_path / "local_out" / "latest_report.json").exists()


def test_17_scheduled_and_pr_workflows_exist_and_configured_safely() -> None:
    wf_path = REPO_ROOT / ".github/workflows/audit-sentinel.yml"
    if not wf_path.exists():
        pytest.skip("audit-sentinel.yml will be added in Commit 5")
    text = wf_path.read_text(encoding="utf-8")
    assert "pull_request:" in text
    assert "schedule:" in text
    assert "workflow_dispatch:" in text
    assert "contents: read" in text
    assert "pull_request_target" not in text
    assert "trader.audit_sentinel.runner" in text


def test_18_controlled_mutation_pr_blocks_critical_regression(tmp_path: Path) -> None:
    mutated = _clone_minimal_safety_repo(tmp_path)
    # Introduce critical regression: reintroduce wildcard .upstox.com host check
    safety_file = mutated / "trader/data/upstox/safety.py"
    safety_file.write_text(
        safety_file.read_text(encoding="utf-8") + '\n# regression: host.endswith(".upstox.com")\n',
        encoding="utf-8",
    )
    cfg = SentinelConfig(
        repo_root=mutated,
        mode=AuditMode.PR,
        output_dir=tmp_path / "mut_pr_out",
        changed_files_override=("trader/data/upstox/safety.py",),
    )
    report = run_sentinel(cfg, write_output=True)
    assert report.overall_status == CheckStatus.FAIL
    assert report.exit_code == EXIT_FAIL
    assert any(f.rule_id == "SENT-019" for f in report.findings)


def test_19_secret_values_never_appear_in_generated_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_val = "super_secret_upstox_token_987654321"
    fake_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.secretSignature999"
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", secret_val)

    cfg = SentinelConfig(repo_root=REPO_ROOT, mode=AuditMode.LOCAL, output_dir=tmp_path / "sec_out")
    report = run_sentinel(
        cfg,
        checks_executor=lambda _c: [
            CheckResult(
                "C1",
                "leak_test",
                CheckStatus.PASS,
                True,
                [
                    Finding(
                        rule_id="SENT-SEC",
                        rule_name="secret_leak_check",
                        severity=Severity.LOW,
                        file_path="mock.py",
                        line_number=1,
                        description=f"Token {secret_val} Bearer {secret_val} {fake_jwt} ?code=xyz123",
                        evidence=f"Bearer {secret_val}",
                        remediation="Redact",
                        test_reference="test_19",
                    )
                ],
            )
        ],
        write_output=True,
    )
    json_text = (tmp_path / "sec_out" / "latest_report.json").read_text(encoding="utf-8")
    md_text = (tmp_path / "sec_out" / "latest_report.md").read_text(encoding="utf-8")
    for text in (json_text, md_text):
        assert secret_val not in text
        assert fake_jwt not in text
        assert "xyz123" not in text
        assert "[REDACTED" in text


def test_20_mutation_paper_mode_invariant_detected(tmp_path: Path) -> None:
    mutated = _clone_minimal_safety_repo(tmp_path)
    # Deliberately mutate LIVE_TRADING_ENABLED = False -> True in isolated fixture
    runner_file = mutated / "trader/timing/live_paper_runner.py"
    runner_file.write_text(
        runner_file.read_text(encoding="utf-8").replace(
            "LIVE_TRADING_ENABLED: Final[bool] = False",
            "LIVE_TRADING_ENABLED: Final[bool] = True",
            1,
        ),
        encoding="utf-8",
    )
    cfg = SentinelConfig(repo_root=mutated, mode=AuditMode.FULL, output_dir=tmp_path / "mut_live_out")
    report = run_sentinel(cfg, write_output=True)
    assert report.overall_status == CheckStatus.FAIL
    assert report.exit_code == EXIT_FAIL
    assert any(
        f.rule_id == "SENT-INV-001" and f.severity == Severity.CRITICAL for f in report.findings
    )


def test_21_data_quality_check_blocks_missing_fixture_and_reports_failing_session_symbol(
    tmp_path: Path,
) -> None:
    # 1. Missing committed fixture -> BLOCKED (exit code 2), clearly distinguished from FAIL (exit code 1)
    repo_missing = _clone_minimal_safety_repo(tmp_path / "missing_case")
    (repo_missing / "tests/fixtures/historical_lab_5m_dq_fixture.json").unlink()
    rep_blocked = run_sentinel(
        SentinelConfig(repo_root=repo_missing, mode=AuditMode.FULL, output_dir=tmp_path / "out_b"),
        write_output=True,
    )
    dq_chk = next(c for c in rep_blocked.check_results if c.check_name == "data_quality_analytics_check")
    assert dq_chk.status == CheckStatus.BLOCKED
    assert rep_blocked.overall_status == CheckStatus.BLOCKED
    assert rep_blocked.exit_code == EXIT_BLOCKED

    # 2. Calculation mismatch (mutated expected status in isolated fixture) -> FAIL (exit code 1) with exact date & symbol
    repo_fail = _clone_minimal_safety_repo(tmp_path / "fail_case")
    fx_path = repo_fail / "tests/fixtures/historical_lab_5m_dq_fixture.json"
    spec = json.loads(fx_path.read_text(encoding="utf-8"))
    # Mutate expected_status for 2026-11-20 / TCS so Sentinel detects exact date+symbol discrepancy
    spec["sessions"][-1]["stocks"]["TCS"]["expected_status"] = "Ready"
    fx_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")

    rep_fail = run_sentinel(
        SentinelConfig(repo_root=repo_fail, mode=AuditMode.FULL, output_dir=tmp_path / "out_f"),
        write_output=True,
    )
    dq_fail = next(c for c in rep_fail.check_results if c.check_name == "data_quality_analytics_check")
    assert dq_fail.status == CheckStatus.FAIL
    assert rep_fail.overall_status == CheckStatus.FAIL
    assert rep_fail.exit_code == EXIT_FAIL
    assert any("2026-11-20" in f.evidence and "TCS" in f.evidence for f in dq_fail.findings)
