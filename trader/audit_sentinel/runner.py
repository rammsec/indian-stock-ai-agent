"""Executable runner and CLI entrypoint for BharatAlpha Audit Sentinel.

Usage:
    python -m trader.audit_sentinel.runner --mode pr
    python -m trader.audit_sentinel.runner --mode full
    python -m trader.audit_sentinel.runner --mode regression
    python -m trader.audit_sentinel.runner --mode scheduled
    python -m trader.audit_sentinel.runner --mode local

Exit codes:
    0: All mandatory checks passed.
    1: One or more mandatory checks failed (or CRITICAL/HIGH finding).
    2: Audit blocked or mandatory evidence missing / NOT_RUN.
    3: Invalid Sentinel configuration or execution error.
"""

from __future__ import annotations

import argparse
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from trader.config import IST_TZ

from .checks import execute_all_checks
from .config import SAFETY_SENSITIVE_PREFIXES, SentinelConfig
from .models import (
    AuditMode,
    AuditReport,
    CheckResult,
    CheckStatus,
    EXIT_BLOCKED,
    EXIT_CONFIG_OR_EXEC_ERROR,
    EXIT_FAIL,
    EXIT_PASS,
    SentinelConfigError,
    SentinelReportError,
    Severity,
)
from .reporting import write_reports


def _git_rev_parse(repo_root: Path, ref: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", ref],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except OSError:
        pass
    return None


def _git_changed_files(repo_root: Path, base_ref: str) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "diff", "--name-only", f"{base_ref}...HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    except OSError:
        pass
    return []


def identify_safety_sensitive_changes(changed_files: list[str]) -> list[str]:
    return [
        f
        for f in changed_files
        if any(f == p or f.startswith(p) for p in SAFETY_SENSITIVE_PREFIXES)
    ]


def evaluate_overall_outcome(check_results: list[CheckResult]) -> tuple[CheckStatus, int]:
    """Compute overall status and strict exit code (NEVER returns 0 if any mandatory check is FAIL/BLOCKED/NOT_RUN)."""
    if not check_results:
        return CheckStatus.BLOCKED, EXIT_BLOCKED

    has_fail = False
    has_blocked_or_not_run = False

    for cr in check_results:
        if cr.mandatory:
            if cr.status == CheckStatus.FAIL:
                has_fail = True
            elif cr.status in (CheckStatus.BLOCKED, CheckStatus.NOT_RUN):
                has_blocked_or_not_run = True
        for finding in cr.findings:
            if finding.severity in (Severity.CRITICAL, Severity.HIGH):
                has_fail = True

    if has_fail:
        return CheckStatus.FAIL, EXIT_FAIL
    if has_blocked_or_not_run:
        return CheckStatus.BLOCKED, EXIT_BLOCKED
    return CheckStatus.PASS, EXIT_PASS


def run_sentinel(
    config: SentinelConfig,
    *,
    checks_executor: Callable[[SentinelConfig], list[CheckResult]] | None = None,
    write_output: bool = True,
) -> AuditReport:
    """Execute BharatAlpha Audit Sentinel and optionally write redacted JSON/Markdown reports."""
    config.validate()

    commit_sha = _git_rev_parse(config.repo_root, "HEAD") or "UNKNOWN"
    base_sha = _git_rev_parse(config.repo_root, config.base_ref) if config.base_ref else None

    if config.changed_files_override is not None:
        changed_files = list(config.changed_files_override)
    elif config.mode == AuditMode.PR and config.base_ref:
        changed_files = _git_changed_files(config.repo_root, config.base_ref)
    else:
        changed_files = []

    executor = checks_executor or execute_all_checks
    check_results = executor(config)
    overall_status, exit_code = evaluate_overall_outcome(check_results)

    safety_sensitive_changed = identify_safety_sensitive_changes(changed_files)
    test_results: dict[str, object] = {
        "safety_sensitive_changed_files": safety_sensitive_changed,
    }
    for cr in check_results:
        if cr.check_name == "regression_test_coverage_check":
            test_results["regression_replay"] = cr.evidence

    report = AuditReport(
        run_id=f"sentinel-{uuid.uuid4().hex[:12]}",
        commit_sha=commit_sha,
        base_sha=base_sha,
        timestamp_ist=datetime.now(IST_TZ).isoformat(),
        mode=config.mode.value,
        overall_status=overall_status,
        exit_code=exit_code,
        check_results=check_results,
        test_results=test_results,
        changed_files=changed_files,
    )

    if write_output:
        write_reports(report, config.resolved_output_dir)

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BharatAlpha Audit Sentinel — Independent Regression-Prevention Agent")
    parser.add_argument(
        "--mode",
        required=True,
        choices=[m.value for m in AuditMode],
        help="Execution mode: pr, full, regression, scheduled, or local",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Repository root directory (defaults to current working directory)",
    )
    parser.add_argument(
        "--base-ref",
        type=str,
        default="origin/main",
        help="Base Git ref for PR mode diff inspection",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory for latest_report.json and latest_report.md",
    )
    parser.add_argument(
        "--run-tests",
        action="store_true",
        help="Execute historical regression pytest suite inside Sentinel",
    )
    parser.add_argument(
        "--require-test-evidence",
        action="store_true",
        help="Fail closed (BLOCKED, exit 2) if regression test execution was not performed",
    )

    try:
        args = parser.parse_args(argv)
        mode = AuditMode(args.mode)
        run_tests = bool(args.run_tests or mode == AuditMode.REGRESSION)
        cfg = SentinelConfig(
            repo_root=args.repo_root.resolve(),
            mode=mode,
            base_ref=args.base_ref if mode == AuditMode.PR else None,
            output_dir=args.output_dir,
            run_pytest_regression=run_tests,
            require_test_evidence=bool(args.require_test_evidence),
        )
        report = run_sentinel(cfg, write_output=True)
    except (SentinelConfigError, SentinelReportError, SystemExit) as exc:
        if isinstance(exc, SystemExit):
            return int(exc.code) if isinstance(exc.code, int) else EXIT_CONFIG_OR_EXEC_ERROR
        print(f"AUDIT_SENTINEL_ERROR: {exc}")
        return EXIT_CONFIG_OR_EXEC_ERROR
    except Exception as exc:
        print(f"AUDIT_SENTINEL_EXECUTION_ERROR: {type(exc).__name__}: {exc}")
        return EXIT_CONFIG_OR_EXEC_ERROR

    print(
        f"BharatAlpha Audit Sentinel [{report.mode}] -> {report.overall_status.value} "
        f"(exit={report.exit_code}, checks={len(report.check_results)}, findings={len(report.findings)})"
    )
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
