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
    Finding,
    GitDiffResult,
    GitDiffStatus,
    SentinelConfigError,
    SentinelReportError,
    Severity,
)
from .reporting import write_reports

_DEFAULT_GIT_TIMEOUT_SECONDS = 15.0


def _run_git_cmd(
    repo_root: Path,
    args: list[str],
    *,
    timeout_seconds: float = _DEFAULT_GIT_TIMEOUT_SECONDS,
) -> tuple[int | None, str, str, str | None]:
    """Run a read-only git command and return (returncode, stdout, stderr, exec_error)."""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or "", None
    except subprocess.TimeoutExpired:
        return None, "", "", f"git {' '.join(args)} timed out after {timeout_seconds}s"
    except FileNotFoundError:
        return None, "", "", "git executable not found"
    except OSError as exc:
        return None, "", "", f"git execution failed: {type(exc).__name__}"


def _git_rev_parse(
    repo_root: Path,
    ref: str,
    *,
    timeout_seconds: float = _DEFAULT_GIT_TIMEOUT_SECONDS,
) -> tuple[str | None, str | None, str | None]:
    """Resolve a git ref strictly. Returns (sha, failure_kind, error_detail)."""
    if not ref or not ref.strip() or ref.strip().startswith("-"):
        return None, "invalid_ref", f"Invalid git reference: {ref!r}"
    rc, out, err, exec_err = _run_git_cmd(
        repo_root,
        ["rev-parse", "--verify", "--quiet", ref.strip()],
        timeout_seconds=timeout_seconds,
    )
    if exec_err is not None:
        return None, "exec_error", exec_err
    sha = out.strip()
    if rc != 0 or not sha or len(sha.splitlines()) != 1 or any(ch.isspace() for ch in sha):
        detail = err.strip() or f"rev-parse failed for {ref!r} (exit={rc})"
        return None, "unresolved_ref", detail
    return sha, None, None


def _git_changed_files(
    repo_root: Path,
    base_ref: str | None,
    *,
    timeout_seconds: float = _DEFAULT_GIT_TIMEOUT_SECONDS,
) -> GitDiffResult:
    """Resolve PR changed files fail-closed with explicit GitDiffStatus states (AUD-001)."""
    if base_ref is None or not str(base_ref).strip() or str(base_ref).strip().startswith("-"):
        return GitDiffResult(
            status=GitDiffStatus.BLOCKED_INVALID_BASE,
            base_ref=base_ref,
            error_detail=f"Invalid or missing base reference: {base_ref!r}",
        )

    clean_base = str(base_ref).strip()
    head_sha, head_err_kind, head_err_detail = _git_rev_parse(
        repo_root, "HEAD", timeout_seconds=timeout_seconds
    )
    if head_err_kind == "exec_error":
        return GitDiffResult(
            status=GitDiffStatus.BLOCKED_GIT_EXECUTION,
            base_ref=clean_base,
            error_detail=head_err_detail,
        )
    if head_sha is None:
        return GitDiffResult(
            status=GitDiffStatus.BLOCKED_MISSING_HEAD,
            base_ref=clean_base,
            error_detail=head_err_detail or "HEAD could not be resolved",
        )

    base_sha, base_err_kind, base_err_detail = _git_rev_parse(
        repo_root, clean_base, timeout_seconds=timeout_seconds
    )
    if base_err_kind == "exec_error":
        return GitDiffResult(
            status=GitDiffStatus.BLOCKED_GIT_EXECUTION,
            base_ref=clean_base,
            head_sha=head_sha,
            error_detail=base_err_detail,
        )
    if base_sha is None:
        return GitDiffResult(
            status=GitDiffStatus.BLOCKED_INVALID_BASE,
            base_ref=clean_base,
            head_sha=head_sha,
            error_detail=base_err_detail or f"Base ref {clean_base!r} could not be resolved",
        )

    rc, stdout, stderr, exec_err = _run_git_cmd(
        repo_root,
        ["diff", "--name-only", f"{base_sha}...{head_sha}"],
        timeout_seconds=timeout_seconds,
    )
    if exec_err is not None:
        return GitDiffResult(
            status=GitDiffStatus.BLOCKED_GIT_EXECUTION,
            base_ref=clean_base,
            base_sha=base_sha,
            head_sha=head_sha,
            error_detail=exec_err,
        )
    if rc != 0:
        return GitDiffResult(
            status=GitDiffStatus.BLOCKED_DIFF_FAILURE,
            base_ref=clean_base,
            base_sha=base_sha,
            head_sha=head_sha,
            error_detail=stderr.strip() or f"git diff exited with code {rc}",
            exit_code=rc,
        )

    # Guard against malformed git output (NUL bytes, control characters, fatal/error prefixes)
    if "\x00" in stdout:
        return GitDiffResult(
            status=GitDiffStatus.BLOCKED_DIFF_FAILURE,
            base_ref=clean_base,
            base_sha=base_sha,
            head_sha=head_sha,
            error_detail="Malformed git diff output containing NUL byte",
            exit_code=rc,
        )
    parsed_lines: list[str] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(("fatal:", "error:")) or any(ord(c) < 32 for c in line):
            return GitDiffResult(
                status=GitDiffStatus.BLOCKED_DIFF_FAILURE,
                base_ref=clean_base,
                base_sha=base_sha,
                head_sha=head_sha,
                error_detail=f"Malformed git diff line: {line!r}",
                exit_code=rc,
            )
        parsed_lines.append(line)

    if not parsed_lines:
        return GitDiffResult(
            status=GitDiffStatus.SUCCESS_EMPTY_DIFF,
            changed_files=(),
            base_ref=clean_base,
            base_sha=base_sha,
            head_sha=head_sha,
            exit_code=0,
        )
    return GitDiffResult(
        status=GitDiffStatus.SUCCESS_WITH_CHANGES,
        changed_files=tuple(parsed_lines),
        base_ref=clean_base,
        base_sha=base_sha,
        head_sha=head_sha,
        exit_code=0,
    )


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

    head_sha, _, _ = _git_rev_parse(config.repo_root, "HEAD")
    commit_sha = head_sha or "UNKNOWN"
    base_sha = None
    if config.base_ref:
        base_sha, _, _ = _git_rev_parse(config.repo_root, config.base_ref)

    git_diff_result: GitDiffResult | None = None
    if config.changed_files_override is not None:
        override_files = tuple(config.changed_files_override)
        changed_files = list(override_files)
        git_diff_result = GitDiffResult(
            status=(
                GitDiffStatus.SUCCESS_WITH_CHANGES
                if override_files
                else GitDiffStatus.SUCCESS_EMPTY_DIFF
            ),
            changed_files=override_files,
            base_ref=config.base_ref,
            base_sha=base_sha,
            head_sha=head_sha,
            exit_code=0,
        )
    elif config.mode == AuditMode.PR:
        git_diff_result = _git_changed_files(config.repo_root, config.base_ref)
        changed_files = list(git_diff_result.changed_files)
        if git_diff_result.base_sha:
            base_sha = git_diff_result.base_sha
        if git_diff_result.head_sha:
            commit_sha = git_diff_result.head_sha
    else:
        changed_files = []

    executor = checks_executor or execute_all_checks
    check_results = list(executor(config))

    if git_diff_result is not None and git_diff_result.is_blocked:
        check_results.insert(
            0,
            CheckResult(
                check_id="SENT-CHK-00",
                check_name="git_diff_integrity_check",
                status=CheckStatus.BLOCKED,
                mandatory=True,
                findings=[
                    Finding(
                        rule_id="AUD-001",
                        rule_name="git_diff_blocked",
                        severity=Severity.MEDIUM,
                        file_path=".git",
                        line_number=None,
                        description=(
                            f"PR git diff failed closed with status {git_diff_result.status.value}: "
                            f"{git_diff_result.error_detail}"
                        ),
                        evidence=git_diff_result.status.value,
                        remediation="Verify git binary, HEAD, and --base-ref before running PR audit.",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                        is_known_historical=True,
                    )
                ],
                summary=f"BLOCKED ({git_diff_result.status.value}): {git_diff_result.error_detail}",
                evidence=git_diff_result.to_dict(),
            ),
        )

    overall_status, exit_code = evaluate_overall_outcome(check_results)

    safety_sensitive_changed = identify_safety_sensitive_changes(changed_files)
    test_results: dict[str, object] = {
        "safety_sensitive_changed_files": safety_sensitive_changed,
    }
    if git_diff_result is not None:
        test_results["git_diff"] = git_diff_result.to_dict()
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
        import os

        args = parser.parse_args(argv)
        mode = AuditMode(args.mode)
        run_tests = bool(args.run_tests or mode == AuditMode.REGRESSION)
        in_ci = (
            os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"
            or os.environ.get("CI", "").strip().lower() == "true"
        )
        require_evidence = bool(
            args.require_test_evidence
            or (in_ci and mode in (AuditMode.PR, AuditMode.SCHEDULED, AuditMode.REGRESSION))
        )
        cfg = SentinelConfig(
            repo_root=args.repo_root.resolve(),
            mode=mode,
            base_ref=args.base_ref if mode == AuditMode.PR else None,
            output_dir=args.output_dir,
            run_pytest_regression=run_tests,
            require_test_evidence=require_evidence,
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
