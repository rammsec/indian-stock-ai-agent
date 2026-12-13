"""Tests for Specialist E (Independent Verifier, Behavioral Mutations & Normal Condition Probes)."""

from __future__ import annotations

from pathlib import Path

from trader.autonomous_auditor import (
    AuditorConfig,
    IndependentVerifier,
    ReadinessVerdict,
    RemediationRecord,
    RemediationStatus,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_independent_verifier_behavioral_mutation_and_normal_probes_pass() -> None:
    cfg = AuditorConfig(repo_root=REPO_ROOT, run_mutation_probes=True)
    verifier = IndependentVerifier(cfg)
    probes, normal = verifier.run_behavioral_mutation_probes()

    assert len(probes) == 6
    for probe in probes:
        assert probe.is_behavioral_mutation is True
        assert probe.passed is True, f"Behavioral probe {probe.probe_id} failed: {probe.actual_outcome}"

    assert normal["genuine_empty_diff_distinguished"] is True
    assert normal["safe_paper_config_functional"] is True
    assert normal["valid_checkpoint_restores"] is True
    assert normal["valid_upstox_get_allowed"] is True
    assert normal["valid_remediation_path_allowed"] is True


def test_independent_verifier_marks_remediation_failed_if_evidence_blocked_or_failed() -> None:
    cfg = AuditorConfig(
        repo_root=REPO_ROOT,
        run_sentinel_tests=False,
        require_test_evidence=True,
        run_full_pytest=False,
        run_mutation_probes=True,
    )
    verifier = IndependentVerifier(cfg)
    self_claimed = RemediationRecord(
        finding_id="F-CLAIM",
        original_failure="test failure",
        original_implementation="trader/audit_sentinel/runner.py::fn",
        root_cause="implementation_defect",
        exact_correction="claimed fixed",
        why_correction_is_safe="minimal",
        regression_test_added="tests/intraday/test_audit_sentinel.py",
        expected_behavior_after_fix="pass",
        status=RemediationStatus.APPLIED,
        max_cycles_allowed=3,
    )
    report = verifier.verify(remediations=[self_claimed])
    # Because mandatory test evidence was NOT run, Sentinel returns BLOCKED ->
    # Independent Verifier MUST NOT accept APPLIED as VERIFIED!
    assert report.status == ReadinessVerdict.BLOCKED
    assert self_claimed.status == RemediationStatus.FAILED


def test_independent_verifier_executes_targeted_pytest_and_verifies_applied_fix() -> None:
    cfg = AuditorConfig(
        repo_root=REPO_ROOT,
        base_ref="HEAD",
        run_sentinel_tests=False,
        require_test_evidence=False,
        run_full_pytest=False,
        run_mutation_probes=True,
    )
    verifier = IndependentVerifier(cfg)
    applied = RemediationRecord(
        finding_id="F-REAL",
        original_failure="data quality mismatch",
        original_implementation="trader/lab/data_service.py::_classify_stock_quality",
        root_cause="implementation_defect",
        exact_correction="unique timestamp counting",
        why_correction_is_safe="minimal",
        regression_test_added="tests/intraday/test_data_quality_regression.py",
        expected_behavior_after_fix="passes deterministically",
        status=RemediationStatus.APPLIED,
        max_cycles_allowed=3,
    )
    report = verifier.verify(
        remediations=[applied],
        extra_test_targets=("tests/intraday/test_data_quality_regression.py",),
    )
    assert report.status == ReadinessVerdict.PASS
    assert applied.status == RemediationStatus.VERIFIED
    assert len(report.pytest_runs) == 1
    assert report.pytest_runs[0].executed is True
    assert report.pytest_runs[0].exit_code == 0
    assert report.pytest_runs[0].passed >= 9
