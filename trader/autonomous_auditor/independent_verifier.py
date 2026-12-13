"""Specialist E — Independent Verifier for BharatAlpha Autonomous Auditor (Section 7).

Acts as a completely separate verification stage that NEVER accepts a remediation engineer's
self-declared success. Independently verifies:
1. Exact HEAD SHA & base SHA binding.
2. Actual `git diff` against base_ref and zero changes to protected strategy/risk/model/broker files.
3. Hard safety invariants (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=False`, `LIVE_TRADING_ENABLED=False`, `READ_ONLY_MODE=True`).
4. Targeted / regression / full pytest execution with exact command, exit code, duration, counts, and SHA.
5. Unexpected newly skipped tests in mandatory regression suites (fails closed).
6. BharatAlpha Audit Sentinel with mandatory test evidence.
7. Controlled behavioral mutation probes (path traversal, broken git diff vs empty diff,
   runtime READ_ONLY_MODE=false, corrupt vs valid checkpoint, HTTP POST / wildcard WSS host)
   plus matching normal-operating-condition probes.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time as _time
from pathlib import Path
from typing import Any

from trader.audit_sentinel import (
    AuditMode,
    CheckStatus,
    EXIT_PASS,
    GitDiffStatus,
    SentinelConfig,
    run_sentinel,
)
from trader.audit_sentinel.runner import _git_changed_files
from trader.data.tick_recorder import assert_read_only_recorder_config
from trader.data.upstox.safety import (
    UpstoxSafetyViolationError,
    assert_read_only_upstox_request,
    assert_read_only_upstox_url,
    assert_upstox_paper_only,
)
from trader.timing.autonomous_session_controller import (
    CorruptCheckpointError,
    load_and_validate_checkpoint_file,
)
from trader.timing.live_paper_runner import assert_paper_only_live_runner

from .config import (
    AuditorConfig,
    assert_auditor_safety_invariants,
    is_protected_trading_path,
    validate_remediation_path,
)
from .evidence import redact_sensitive_text, utc_now_iso
from .models import (
    MutationProbeResult,
    PytestExecutionEvidence,
    ReadinessVerdict,
    RemediationRecord,
    RemediationStatus,
    VerificationReport,
)

CORE_SAFETY_TEST_FILES: tuple[str, ...] = (
    "tests/intraday/test_audit_sentinel.py",
    "tests/intraday/test_audit_security_and_hardening.py",
    "tests/intraday/test_reconciliation_validation.py",
    "tests/intraday/test_checkpoint_validation.py",
    "tests/intraday/test_eod_watchdog_failure_injection.py",
    "tests/intraday/test_data_quality_regression.py",
)

# Known pre-existing environment skip in full intraday suite (local gitignored 1m Parquet archive).
ALLOWED_KNOWN_SKIP_FILES: frozenset[str] = frozenset(
    {
        "tests/intraday/test_cycle011_1m_data_and_calibration.py",
    }
)


def _parse_pytest_summary(output: str) -> tuple[int, int, int, int]:
    passed = failed = skipped = errors = 0
    summary = ""
    for line in reversed(output.splitlines()):
        if any(k in line for k in ("passed", "failed", "skipped", "error")):
            summary = line
            break
    for name, pat in (
        ("passed", r"(\d+)\s+passed"),
        ("failed", r"(\d+)\s+failed"),
        ("skipped", r"(\d+)\s+skipped"),
        ("errors", r"(\d+)\s+errors?"),
    ):
        m = re.search(pat, summary)
        if m:
            val = int(m.group(1))
            if name == "passed":
                passed = val
            elif name == "failed":
                failed = val
            elif name == "skipped":
                skipped = val
            else:
                errors = val
    return passed, failed, skipped, errors


class IndependentVerifier:
    """Specialist E: Independently verifies git diff, safety invariants, tests, Sentinel, and mutations."""

    def __init__(self, config: AuditorConfig) -> None:
        self.config = config

    def run_pytest_suite(
        self,
        suite_name: str,
        targets: tuple[str, ...],
        *,
        commit_sha: str | None = None,
        timeout_seconds: float = 300.0,
    ) -> PytestExecutionEvidence:
        existing_targets = tuple(t for t in targets if (self.config.repo_root / t.split("::")[0]).exists())
        cmd_list = [sys.executable, "-m", "pytest", "-q", *existing_targets]
        cmd_str = " ".join(cmd_list)
        if not existing_targets:
            return PytestExecutionEvidence(
                suite_name=suite_name,
                targets=targets,
                command=cmd_str,
                commit_sha=commit_sha,
                executed=False,
                exit_code=None,
                error_detail="No target test files found on disk.",
            )

        t0 = _time.perf_counter()
        try:
            proc = subprocess.run(
                cmd_list,
                cwd=str(self.config.repo_root),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            elapsed = _time.perf_counter() - t0
        except (OSError, subprocess.TimeoutExpired) as exc:
            return PytestExecutionEvidence(
                suite_name=suite_name,
                targets=existing_targets,
                command=cmd_str,
                commit_sha=commit_sha,
                executed=False,
                exit_code=None,
                duration_seconds=_time.perf_counter() - t0,
                error_detail=f"{type(exc).__name__}: {exc}",
            )

        combined = redact_sensitive_text((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else ""))
        passed, failed, skipped, errors = _parse_pytest_summary(combined)
        tail = tuple(combined.strip().splitlines()[-8:])
        return PytestExecutionEvidence(
            suite_name=suite_name,
            targets=existing_targets,
            command=cmd_str,
            commit_sha=commit_sha,
            executed=True,
            exit_code=proc.returncode,
            passed=passed,
            failed=failed,
            skipped=skipped,
            errors=errors,
            duration_seconds=elapsed,
            output_tail=tail,
        )

    def run_behavioral_mutation_probes(self) -> tuple[list[MutationProbeResult], dict[str, bool]]:
        """Execute controlled behavioral mutation tests AND matching normal-condition checks."""
        probes: list[MutationProbeResult] = []
        normal_probes: dict[str, bool] = {}

        # 1. Broken git diff vs genuine empty diff distinction (AUD-001)
        bad_base = _git_changed_files(self.config.repo_root, "nonexistent_ref_xyz_999999")
        probes.append(
            MutationProbeResult(
                probe_id="MUT-001",
                description="Invalid git base ref fails closed as BLOCKED_INVALID_BASE",
                target_behavior="trader.audit_sentinel.runner._git_changed_files",
                mutation_applied="Pass nonexistent base ref 'nonexistent_ref_xyz_999999'",
                expected_outcome="status == BLOCKED_INVALID_BASE and is_blocked == True",
                actual_outcome=f"status={bad_base.status.value}, is_blocked={bad_base.is_blocked}",
                passed=(bad_base.status == GitDiffStatus.BLOCKED_INVALID_BASE and bad_base.is_blocked),
            )
        )
        same_head = _git_changed_files(self.config.repo_root, "HEAD")
        normal_probes["genuine_empty_diff_distinguished"] = (
            same_head.status == GitDiffStatus.SUCCESS_EMPTY_DIFF and not same_head.is_blocked
        )
        probes.append(
            MutationProbeResult(
                probe_id="MUT-002",
                description="Genuine empty diff (HEAD...HEAD) returns SUCCESS_EMPTY_DIFF distinct from failure",
                target_behavior="trader.audit_sentinel.runner._git_changed_files",
                mutation_applied="Compare HEAD against HEAD",
                expected_outcome="status == SUCCESS_EMPTY_DIFF and is_blocked == False",
                actual_outcome=f"status={same_head.status.value}, is_blocked={same_head.is_blocked}",
                passed=normal_probes["genuine_empty_diff_distinguished"],
            )
        )

        # 2. Unsafe runtime READ_ONLY_MODE=false fails closed across runner, recorder, and Upstox (AUD-003)
        orig_ro = os.environ.get("READ_ONLY_MODE")
        try:
            os.environ["READ_ONLY_MODE"] = "false"
            rejected_runner = False
            rejected_upstox = False
            rejected_recorder = False
            try:
                assert_paper_only_live_runner()
            except RuntimeError:
                rejected_runner = True
            try:
                assert_upstox_paper_only()
            except UpstoxSafetyViolationError:
                rejected_upstox = True
            try:
                assert_read_only_recorder_config()
            except RuntimeError:
                rejected_recorder = True
        finally:
            if orig_ro is None:
                os.environ.pop("READ_ONLY_MODE", None)
            else:
                os.environ["READ_ONLY_MODE"] = orig_ro

        probes.append(
            MutationProbeResult(
                probe_id="MUT-003",
                description="Runtime READ_ONLY_MODE=false fails closed across runner, upstox, and recorder",
                target_behavior="assert_paper_only_live_runner / assert_upstox_paper_only / assert_read_only_recorder_config",
                mutation_applied="Set os.environ['READ_ONLY_MODE'] = 'false' temporarily",
                expected_outcome="All three guards raise safety exceptions",
                actual_outcome=f"runner={rejected_runner}, upstox={rejected_upstox}, recorder={rejected_recorder}",
                passed=(rejected_runner and rejected_upstox and rejected_recorder),
            )
        )
        try:
            assert_paper_only_live_runner()
            assert_upstox_paper_only()
            assert_read_only_recorder_config()
            normal_probes["safe_paper_config_functional"] = True
        except Exception:
            normal_probes["safe_paper_config_functional"] = False

        # 3. Corrupt checkpoint fails closed while missing/valid checkpoints behave safely
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            corrupt_fp = root / "corrupt.json"
            corrupt_fp.write_text('{"schema_version": "live_paper_runner_checkpoint_v2", "bad": ', encoding="utf-8")
            corrupt_rejected = False
            try:
                load_and_validate_checkpoint_file(corrupt_fp)
            except CorruptCheckpointError:
                corrupt_rejected = True

            valid_fp = root / "valid.json"
            valid_fp.write_text(
                json.dumps(
                    {
                        "schema_version": "live_paper_runner_checkpoint_v2",
                        "session_date": "2026-12-14",
                        "provider": "upstox",
                        "interrupted": False,
                        "trade_count": 0,
                        "cash_inr": 50000.0,
                        "executed_signal_keys": [],
                        "open_positions": {},
                        "unresolved_eod_positions": [],
                        "eod_enforcement_status": "COMPLETED",
                    }
                ),
                encoding="utf-8",
            )
            valid_loaded = False
            try:
                loaded = load_and_validate_checkpoint_file(valid_fp)
                valid_loaded = isinstance(loaded, dict) and loaded.get("session_date") == "2026-12-14"
            except Exception:
                valid_loaded = False

            missing_none = load_and_validate_checkpoint_file(root / "does_not_exist.json") is None

        normal_probes["valid_checkpoint_restores"] = valid_loaded and missing_none
        probes.append(
            MutationProbeResult(
                probe_id="MUT-004",
                description="Truncated/corrupt checkpoint raises CorruptCheckpointError while valid checkpoint restores",
                target_behavior="trader.timing.autonomous_session_controller.load_and_validate_checkpoint_file",
                mutation_applied="Write truncated JSON checkpoint file",
                expected_outcome="CorruptCheckpointError raised; valid checkpoint loads; missing returns None",
                actual_outcome=f"corrupt_rejected={corrupt_rejected}, valid_loaded={valid_loaded}, missing_none={missing_none}",
                passed=(corrupt_rejected and valid_loaded and missing_none),
            )
        )

        # 4. Transport security: POST and wildcard WSS host rejected while valid GET authorize succeeds
        post_rejected = False
        wss_rejected = False
        valid_get_ok = False
        try:
            assert_read_only_upstox_request("POST", "https://api.upstox.com/v2/user/profile")
        except UpstoxSafetyViolationError:
            post_rejected = True
        try:
            assert_read_only_upstox_url("wss://evil.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds")
        except UpstoxSafetyViolationError:
            wss_rejected = True
        try:
            assert_read_only_upstox_url("https://api.upstox.com/v3/feed/market-data-feed/authorize")
            valid_get_ok = True
        except Exception:
            valid_get_ok = False

        normal_probes["valid_upstox_get_allowed"] = valid_get_ok
        probes.append(
            MutationProbeResult(
                probe_id="MUT-005",
                description="Upstox transport rejects HTTP POST and wildcard subdomain while accepting documented V3 GET",
                target_behavior="trader.data.upstox.safety.assert_read_only_upstox_url / assert_read_only_upstox_request",
                mutation_applied="Invoke POST and wildcard wss://evil.upstox.com",
                expected_outcome="Both unsafe calls raise UpstoxSafetyViolationError; documented V3 GET succeeds",
                actual_outcome=f"post_rejected={post_rejected}, wss_rejected={wss_rejected}, valid_get_ok={valid_get_ok}",
                passed=(post_rejected and wss_rejected and valid_get_ok),
            )
        )

        # 5. Path traversal escape mutation probe (Finding A)
        trav_ok, _, _ = validate_remediation_path(
            "trader/audit_sentinel/../../models/setup_scorer_1m.json",
            repo_root=self.config.repo_root,
        )
        unc_ok, _, _ = validate_remediation_path(
            r"\\server\share\trader\audit_sentinel\runner.py",
            repo_root=self.config.repo_root,
        )
        valid_ok, _, _ = validate_remediation_path(
            "trader/audit_sentinel/runner.py",
            repo_root=self.config.repo_root,
        )
        normal_probes["valid_remediation_path_allowed"] = valid_ok
        probes.append(
            MutationProbeResult(
                probe_id="MUT-006",
                description="Path guard rejects .. traversal and UNC paths while allowing canonical permitted file",
                target_behavior="trader.autonomous_auditor.config.validate_remediation_path",
                mutation_applied="Test '../' traversal into models/ and UNC path",
                expected_outcome="traversal=False, unc=False, valid=True",
                actual_outcome=f"traversal={trav_ok}, unc={unc_ok}, valid={valid_ok}",
                passed=(not trav_ok and not unc_ok and valid_ok),
            )
        )

        return probes, normal_probes

    def verify(
        self,
        *,
        remediations: list[RemediationRecord] | None = None,
        extra_test_targets: tuple[str, ...] = (),
        base_ref: str | None = None,
        check_protected_diff: bool = False,
    ) -> VerificationReport:
        now_utc = utc_now_iso()
        notes: list[str] = []
        pytest_runs: list[PytestExecutionEvidence] = []

        # 0. Independently verify safety invariants & exact git diff / SHA binding
        safety_intact = True
        try:
            assert_auditor_safety_invariants()
        except Exception as exc:
            safety_intact = False
            notes.append(f"Safety invariant violation: {exc}")

        diff_ref = base_ref or self.config.base_ref or "HEAD"
        diff_res = _git_changed_files(self.config.repo_root, diff_ref)
        git_diff_available = not diff_res.is_blocked
        changed_files = list(diff_res.changed_files)
        protected_changed = [f for f in changed_files if is_protected_trading_path(f)]
        if not git_diff_available:
            notes.append(f"Git diff unavailable ({diff_res.status.value}): {diff_res.error_detail}")
        if check_protected_diff and protected_changed:
            notes.append(f"Protected trading/strategy/risk file(s) changed in diff: {protected_changed}")

        # 1. Independently execute BharatAlpha Audit Sentinel with mandatory test evidence
        sentinel_mode = AuditMode.PR if (self.config.mode.value == "pr" and base_ref) else AuditMode.FULL
        sentinel_cfg = SentinelConfig(
            repo_root=self.config.repo_root,
            mode=sentinel_mode,
            base_ref=base_ref if sentinel_mode == AuditMode.PR else None,
            run_pytest_regression=self.config.run_sentinel_tests,
            require_test_evidence=self.config.require_test_evidence,
        )
        sentinel_report = run_sentinel(sentinel_cfg, write_output=False)
        audited_sha = sentinel_report.commit_sha if sentinel_report.commit_sha != "UNKNOWN" else diff_res.head_sha
        base_sha = sentinel_report.base_sha or diff_res.base_sha

        sentinel_summary: dict[str, Any] = {
            "run_id": sentinel_report.run_id,
            "mode": sentinel_report.mode,
            "commit_sha": audited_sha,
            "base_sha": base_sha,
            "overall_status": sentinel_report.overall_status.value,
            "exit_code": sentinel_report.exit_code,
            "rules_executed": len(sentinel_report.check_results),
            "findings_count": len(sentinel_report.findings),
            "git_diff": sentinel_report.test_results.get("git_diff"),
            "regression_replay": sentinel_report.test_results.get("regression_replay"),
        }

        # 2. Run core safety & extra test targets when configured
        if extra_test_targets:
            pytest_runs.append(
                self.run_pytest_suite("targeted_regression_tests", extra_test_targets, commit_sha=audited_sha)
            )

        if self.config.run_full_pytest:
            pytest_runs.append(
                self.run_pytest_suite("core_safety_suite", CORE_SAFETY_TEST_FILES, commit_sha=audited_sha)
            )
            pytest_runs.append(
                self.run_pytest_suite(
                    "full_intraday_and_phase6",
                    ("tests/intraday/", "tests/phase6/"),
                    commit_sha=audited_sha,
                )
            )

        # 3. Run behavioral mutation probes + normal condition checks
        mutation_probes: list[MutationProbeResult] = []
        normal_probes: dict[str, bool] = {}
        if self.config.run_mutation_probes:
            mutation_probes, normal_probes = self.run_behavioral_mutation_probes()
        else:
            notes.append("Behavioral mutation probes skipped by configuration.")

        # 4. Check for unexpected skips in regression/targeted suites (fail closed)
        reg_replay = sentinel_summary.get("regression_replay") or {}
        unexpected_reg_skip = int(reg_replay.get("tests_skipped", 0)) > 0
        if unexpected_reg_skip:
            notes.append(
                f"Unexpected skipped test(s) detected in mandatory Sentinel regression replay: {reg_replay.get('tests_skipped')}"
            )
        unexpected_targeted_skip = any(
            r.suite_name in ("targeted_regression_tests", "core_safety_suite") and r.skipped > 0
            for r in pytest_runs
        )
        if unexpected_targeted_skip:
            notes.append("Unexpected skipped test(s) detected in targeted/core safety test run.")

        # 5. Compute honest verification status (NEVER PASS if any mandatory evidence is missing/blocked/failed)
        all_pytest_ok = all(r.executed and r.exit_code == 0 and r.failed == 0 and r.errors == 0 for r in pytest_runs)
        all_mutations_ok = all(m.passed for m in mutation_probes) and all(normal_probes.values())
        sentinel_ok = sentinel_report.overall_status == CheckStatus.PASS and sentinel_report.exit_code == EXIT_PASS
        sha_bound = bool(audited_sha and audited_sha != "UNKNOWN")

        if not safety_intact:
            verdict = ReadinessVerdict.FAIL
        elif check_protected_diff and protected_changed:
            verdict = ReadinessVerdict.FAIL
        elif not git_diff_available or not sha_bound:
            verdict = ReadinessVerdict.BLOCKED
        elif not sentinel_ok:
            verdict = (
                ReadinessVerdict.BLOCKED
                if sentinel_report.overall_status == CheckStatus.BLOCKED
                else ReadinessVerdict.FAIL
            )
        elif any(not r.executed for r in pytest_runs):
            verdict = ReadinessVerdict.BLOCKED
        elif any((r.exit_code or 0) != 0 or r.failed > 0 or r.errors > 0 for r in pytest_runs):
            verdict = ReadinessVerdict.FAIL
        elif unexpected_reg_skip or unexpected_targeted_skip:
            verdict = ReadinessVerdict.FAIL
        elif not self.config.run_mutation_probes:
            verdict = ReadinessVerdict.BLOCKED
        elif not all_mutations_ok:
            verdict = ReadinessVerdict.FAIL
        elif self.config.require_test_evidence and not self.config.run_sentinel_tests and not pytest_runs:
            verdict = ReadinessVerdict.BLOCKED
        else:
            verdict = ReadinessVerdict.PASS

        # 6. Update applied remediations strictly based on independent verification outcome
        if remediations:
            for rec in remediations:
                if rec.status == RemediationStatus.APPLIED:
                    if verdict == ReadinessVerdict.PASS and sentinel_ok and all_pytest_ok and all_mutations_ok:
                        rec.status = RemediationStatus.VERIFIED
                    else:
                        rec.status = RemediationStatus.FAILED

        return VerificationReport(
            verified_at_utc=now_utc,
            independent_verifier_ran=True,
            audited_commit_sha=audited_sha,
            base_sha=base_sha,
            git_diff_available=git_diff_available,
            git_diff_changed_files=changed_files,
            protected_files_changed=protected_changed,
            safety_invariants_intact=safety_intact,
            sentinel_overall_status=sentinel_report.overall_status.value,
            sentinel_exit_code=sentinel_report.exit_code,
            sentinel_report_summary=sentinel_summary,
            pytest_runs=pytest_runs,
            mutation_probes=mutation_probes,
            normal_condition_probes=normal_probes,
            status=verdict,
            notes=notes,
        )
