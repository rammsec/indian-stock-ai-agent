"""Specialist E — Independent Verifier for BharatAlpha Autonomous Auditor.

Acts as a completely separate verification stage that NEVER trusts a remediation engineer's
self-declared success. Independently runs:
1. Targeted / safety-suite pytest executions with actual exit code & pass/fail/skip capture.
2. BharatAlpha Audit Sentinel with mandatory test evidence (`--run-tests --require-test-evidence`).
3. Controlled behavioral mutation probes (real behavior mutations, never comment-only mutations)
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

from .config import AuditorConfig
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
    """Specialist E: Independently verifies tests, Sentinel, and behavioral mutation probes."""

    def __init__(self, config: AuditorConfig) -> None:
        self.config = config

    def run_pytest_suite(
        self,
        suite_name: str,
        targets: tuple[str, ...],
        *,
        timeout_seconds: float = 300.0,
    ) -> PytestExecutionEvidence:
        existing_targets = tuple(t for t in targets if (self.config.repo_root / t.split("::")[0]).exists())
        if not existing_targets:
            return PytestExecutionEvidence(
                suite_name=suite_name,
                targets=targets,
                executed=False,
                exit_code=None,
                error_detail="No target test files found on disk.",
            )

        t0 = _time.perf_counter()
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", *existing_targets],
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
        # Normal operating condition after restore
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

        return probes, normal_probes

    def verify(
        self,
        *,
        remediations: list[RemediationRecord] | None = None,
        extra_test_targets: tuple[str, ...] = (),
        base_ref: str | None = None,
    ) -> VerificationReport:
        now_utc = utc_now_iso()
        notes: list[str] = []
        pytest_runs: list[PytestExecutionEvidence] = []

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
        sentinel_summary: dict[str, Any] = {
            "run_id": sentinel_report.run_id,
            "mode": sentinel_report.mode,
            "overall_status": sentinel_report.overall_status.value,
            "exit_code": sentinel_report.exit_code,
            "rules_executed": len(sentinel_report.check_results),
            "findings_count": len(sentinel_report.findings),
            "git_diff": sentinel_report.test_results.get("git_diff"),
            "regression_replay": sentinel_report.test_results.get("regression_replay"),
        }

        # 2. Run core safety & extra test targets when configured
        if extra_test_targets:
            pytest_runs.append(self.run_pytest_suite("targeted_regression_tests", extra_test_targets))

        if self.config.run_full_pytest:
            pytest_runs.append(self.run_pytest_suite("core_safety_suite", CORE_SAFETY_TEST_FILES))
            pytest_runs.append(self.run_pytest_suite("full_intraday_and_phase6", ("tests/intraday/", "tests/phase6/")))

        # 3. Run behavioral mutation probes + normal condition checks
        mutation_probes: list[MutationProbeResult] = []
        normal_probes: dict[str, bool] = {}
        if self.config.run_mutation_probes:
            mutation_probes, normal_probes = self.run_behavioral_mutation_probes()
        else:
            notes.append("Behavioral mutation probes skipped by configuration.")

        # 4. Update applied remediations strictly based on independent evidence
        all_pytest_ok = all(r.executed and r.exit_code == 0 and r.failed == 0 and r.errors == 0 for r in pytest_runs)
        all_mutations_ok = all(m.passed for m in mutation_probes) and all(normal_probes.values())
        sentinel_ok = sentinel_report.overall_status == CheckStatus.PASS and sentinel_report.exit_code == EXIT_PASS

        if remediations:
            for rec in remediations:
                if rec.status == RemediationStatus.APPLIED:
                    if sentinel_ok and all_pytest_ok and all_mutations_ok:
                        rec.status = RemediationStatus.VERIFIED
                    else:
                        rec.status = RemediationStatus.FAILED

        # 5. Compute honest verification status (NEVER PASS if mandatory checks blocked/unexecuted)
        if not sentinel_ok:
            if sentinel_report.overall_status == CheckStatus.BLOCKED:
                verdict = ReadinessVerdict.BLOCKED
            else:
                verdict = ReadinessVerdict.FAIL
        elif any(not r.executed for r in pytest_runs):
            verdict = ReadinessVerdict.BLOCKED
        elif any((r.exit_code or 0) != 0 or r.failed > 0 or r.errors > 0 for r in pytest_runs):
            verdict = ReadinessVerdict.FAIL
        elif not self.config.run_mutation_probes:
            verdict = ReadinessVerdict.BLOCKED
        elif not all_mutations_ok:
            verdict = ReadinessVerdict.FAIL
        elif self.config.require_test_evidence and not self.config.run_sentinel_tests and not pytest_runs:
            verdict = ReadinessVerdict.BLOCKED
        else:
            verdict = ReadinessVerdict.PASS

        return VerificationReport(
            verified_at_utc=now_utc,
            independent_verifier_ran=True,
            sentinel_overall_status=sentinel_report.overall_status.value,
            sentinel_exit_code=sentinel_report.exit_code,
            sentinel_report_summary=sentinel_summary,
            pytest_runs=pytest_runs,
            mutation_probes=mutation_probes,
            normal_condition_probes=normal_probes,
            status=verdict,
            notes=notes,
        )
