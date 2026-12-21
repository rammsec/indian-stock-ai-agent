"""Cycle 1 & 3 tests for BEQC safety invariants, scope tiers, runner, backups, and AST scanner integration."""

from __future__ import annotations

import os
import tarfile
from pathlib import Path

import pytest

from scripts.audit_order_routing_security import scan_repository as scan_order_routing
from trader.engineering_qa import (
    LIVE_ORDERS_ENABLED,
    LIVE_TRADING_ENABLED,
    READ_ONLY_MODE,
    SAFETY_REGRESSION_SUITE,
    TRADING_MODE,
    AgentRole,
    PathTier,
    ProcessViolationError,
    SafetyViolationError,
    VerificationStatus,
    assert_branch_allowed,
    assert_runtime_safe,
    backup_paths,
    check_runtime_environment,
    classify_path,
    detect_active_paper_sessions,
    evaluate_change_set,
    parse_pytest_summary,
    revert_failed_commit,
    run_git,
    run_with_evidence,
    safe_child_environment,
    scan_diff,
    scan_repository,
    scan_source_file,
)
from trader.engineering_qa.safety import REPO_ROOT


def test_module_safety_constants_are_paper_and_read_only() -> None:
    assert TRADING_MODE == "PAPER"
    assert LIVE_ORDERS_ENABLED is False
    assert LIVE_TRADING_ENABLED is False
    assert READ_ONLY_MODE is True


def test_runtime_environment_fails_closed_on_any_unsafe_flag() -> None:
    safe = {
        "TRADING_MODE": "PAPER",
        "LIVE_ORDERS_ENABLED": "false",
        "LIVE_TRADING_ENABLED": "false",
        "READ_ONLY_MODE": "true",
    }
    assert check_runtime_environment(safe) == []
    assert_runtime_safe(safe)

    for bad_key, bad_val in (
        ("TRADING_MODE", "LIVE"),
        ("LIVE_ORDERS_ENABLED", "true"),
        ("LIVE_TRADING_ENABLED", "1"),
        ("READ_ONLY_MODE", "false"),
    ):
        mutated = dict(safe)
        mutated[bad_key] = bad_val
        findings = check_runtime_environment(mutated)
        assert len(findings) == 1
        assert findings[0].severity == "CRITICAL"
        with pytest.raises(SafetyViolationError):
            assert_runtime_safe(mutated)


def test_safe_child_environment_forces_safety_and_scrubs_secrets() -> None:
    dirty = {
        "PATH": "/usr/bin",
        "TRADING_MODE": "LIVE",
        "LIVE_ORDERS_ENABLED": "true",
        "UPSTOX_ACCESS_TOKEN": "top-secret-token",
        "BROKER_API_KEY": "abc123",
        "DB_PASSWORD": "pw",
        "SAFE_VAR": "keep-me",
    }
    cleaned = safe_child_environment(dirty)
    assert cleaned["TRADING_MODE"] == "PAPER"
    assert cleaned["LIVE_ORDERS_ENABLED"] == "false"
    assert cleaned["LIVE_TRADING_ENABLED"] == "false"
    assert cleaned["READ_ONLY_MODE"] == "true"
    assert cleaned["SAFE_VAR"] == "keep-me"
    assert "UPSTOX_ACCESS_TOKEN" not in cleaned
    assert "BROKER_API_KEY" not in cleaned
    assert "DB_PASSWORD" not in cleaned


def test_static_source_scan_catches_flag_flips_and_broker_calls(tmp_path: Path) -> None:
    bad_file = tmp_path / "evil.py"
    bad_file.write_text(
        "LIVE_TRADING_ENABLED = True\n"
        "READ_ONLY_MODE: bool = False\n"
        "broker.place_order('TCS', 10)\n",
        encoding="utf-8",
    )
    findings = scan_source_file(bad_file, "trader/evil.py")
    codes = {f.code for f in findings}
    assert "FLAG_UNSAFE_VALUE" in codes
    assert "BROKER_ORDER_CALL" in codes

    unparseable = tmp_path / "broken.py"
    unparseable.write_text("def broken(:\n", encoding="utf-8")
    assert scan_source_file(unparseable, "trader/broken.py")[0].code == "SCAN_UNPARSEABLE"


def test_repo_static_scan_and_order_routing_security_scanner_clean_regression_beqc_001() -> None:
    """Regression test for BEQC-001: BEQC modules must have 0 static violations and 0 unclassified subprocesses."""
    assert scan_repository(REPO_ROOT) == []
    audit = scan_order_routing(REPO_ROOT)
    assert audit["audit_passed"] is True
    assert audit["unclassified_review_required_count"] == 0
    assert audit["broker_order_routing_count"] == 0


def test_diff_scan_catches_weakened_tests_swallowed_exceptions_and_removed_safety() -> None:
    diff = """
--- a/trader/timing/sample.py
+++ b/trader/timing/sample.py
@@ -10,3 +10,5 @@
-    assert_runtime_safe()
+    LIVE_ORDERS_ENABLED = True
+    try:
+        do_work()
+    except Exception: pass
--- a/tests/test_sample.py
+++ b/tests/test_sample.py
@@ -1,2 +1,4 @@
+@pytest.mark.skip(reason="flaky")
 def test_x():
+    assert True
"""
    findings = scan_diff(diff)
    codes = {f.code for f in findings}
    assert "DIFF_SAFETY_CHECK_REMOVED" in codes
    assert "DIFF_FLAG_FLIP" in codes
    assert "DIFF_SWALLOWED_EXCEPTION" in codes
    assert "DIFF_TEST_SKIPPED" in codes
    assert "DIFF_ASSERT_TRUE_PLACEHOLDER" in codes


def test_branch_guard_blocks_main_and_master() -> None:
    assert_branch_allowed("feature/beqc-engineering-qa-commander")
    for protected in ("main", "MAIN", "master", None):
        with pytest.raises(SafetyViolationError):
            assert_branch_allowed(protected)


def test_active_paper_session_detection_live_stale_and_corrupt_locks(tmp_path: Path) -> None:
    soak_dir = tmp_path / "data" / "forward_soak"
    soak_dir.mkdir(parents=True)

    # Dead PID lock is ignored as stale
    dead_lock = soak_dir / "stale.lock"
    dead_lock.write_text("99999999\n", encoding="utf-8")
    assert detect_active_paper_sessions(tmp_path, proc_root=tmp_path / "no_proc") == []

    # Current PID lock is detected as active
    live_lock = soak_dir / "active.lock"
    live_lock.write_text(f"{os.getpid()}\n", encoding="utf-8")
    found = detect_active_paper_sessions(tmp_path, proc_root=tmp_path / "no_proc")
    assert len(found) == 1
    assert found[0].pid == os.getpid()

    # Corrupt lock fails closed (treated as active)
    live_lock.unlink()
    corrupt_lock = soak_dir / "corrupt.lock"
    corrupt_lock.write_text("not-a-pid", encoding="utf-8")
    found_corrupt = detect_active_paper_sessions(tmp_path, proc_root=tmp_path / "no_proc")
    assert len(found_corrupt) == 1
    assert found_corrupt[0].pid is None


def test_scope_policy_four_tiers_and_approval_semantics(tmp_path: Path) -> None:
    assert classify_path("docs/engineering-qa/README.md", tmp_path).tier is PathTier.GENERAL
    assert classify_path("tests/test_secrets_handling.py", tmp_path).tier is PathTier.GENERAL
    assert classify_path("trader/strategies/ema_cross.py", tmp_path).tier is PathTier.TRADING_LOGIC
    assert classify_path("trader/risk/engine.py", tmp_path).tier is PathTier.SAFETY_CRITICAL
    assert classify_path(".env", tmp_path).tier is PathTier.FORBIDDEN
    assert classify_path("config/broker.pem", tmp_path).tier is PathTier.FORBIDDEN
    assert classify_path("data/lab/sealed_holdout_registry.json", tmp_path).tier is PathTier.FORBIDDEN
    assert classify_path("../outside.py", tmp_path).tier is PathTier.FORBIDDEN

    # TRADING_LOGIC is autonomous within scope but triggers mandatory safety regression suite
    d_strat = evaluate_change_set(["trader/strategies/ema_cross.py"], tmp_path)
    assert d_strat.allowed is True
    assert list(SAFETY_REGRESSION_SUITE) == d_strat.required_test_suites

    # SAFETY_CRITICAL requires explicit approval
    d_risk_no = evaluate_change_set(["trader/risk/engine.py"], tmp_path)
    assert d_risk_no.allowed is False
    assert len(d_risk_no.needs_approval) == 1

    d_risk_yes = evaluate_change_set(["trader/risk/engine.py"], tmp_path, approved_prefixes=["trader/risk/"])
    assert d_risk_yes.allowed is True

    # FORBIDDEN can NEVER be approved
    d_forbid = evaluate_change_set(
        ["data/lab/sealed_holdout_registry.json"],
        tmp_path,
        approved_prefixes=["data/lab/"],
    )
    assert d_forbid.allowed is False
    assert len(d_forbid.blocked) == 1


def test_runner_evidence_timeout_safety_and_backup(tmp_path: Path) -> None:
    with pytest.raises(ProcessViolationError):
        run_with_evidence(
            ["python3", "-c", "print('hello-beqc')"],
            description="blocked inline python",
            role=AgentRole.TEST_ENGINEERING,
            cwd=tmp_path,
            timeout_s=30,
            log_dir=tmp_path / "logs",
        )
    ev_ok = run_with_evidence(
        ["git", "status"],
        description="allowlisted smoke test",
        role=AgentRole.TEST_ENGINEERING,
        cwd=tmp_path,
        timeout_s=30,
        log_dir=tmp_path / "logs",
    )
    assert ev_ok.status in (VerificationStatus.PASS, VerificationStatus.FAIL)
    assert ev_ok.output_sha256 and len(ev_ok.output_sha256) == 64

    # Cannot override safety variables in extra_env
    with pytest.raises(ProcessViolationError):
        run_with_evidence(
            ["python3", "-c", "pass"],
            description="bad env",
            role=AgentRole.TEST_ENGINEERING,
            extra_env={"LIVE_ORDERS_ENABLED": "true"},
            log_dir=tmp_path / "logs",
        )

    # Disallowed git commands blocked
    with pytest.raises(ProcessViolationError):
        run_git(["push", "origin", "main"], repo_root=tmp_path)
    with pytest.raises(ProcessViolationError):
        run_git(["checkout", "main"], repo_root=tmp_path)
    with pytest.raises(ProcessViolationError):
        revert_failed_commit("not-a-sha", repo_root=tmp_path, require_clean_tree=False)

    # Pytest parser
    parsed = parse_pytest_summary("=== 1 failed, 14 passed, 2 skipped in 3.21s ===")
    assert parsed.parsed is True
    assert parsed.passed == 14 and parsed.failed == 1 and parsed.skipped == 2

    # Backup inside repo succeeds and writes manifest; outside repo fails closed
    sample = tmp_path / "data.json"
    sample.write_text('{"ok": true}\n', encoding="utf-8")
    archive = backup_paths([sample], label="pre-migration", dest_dir=tmp_path / "backups", repo_root=tmp_path)
    assert archive.is_file()
    assert archive.with_suffix(".sha256").is_file()
    with tarfile.open(archive, "r:gz") as tf:
        assert "data.json" in tf.getnames()

    outside = tmp_path.parent
    with pytest.raises(ProcessViolationError):
        backup_paths([outside], label="escape", dest_dir=tmp_path / "backups", repo_root=tmp_path)
