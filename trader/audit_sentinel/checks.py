"""Independent deterministic safety, security, and regression checks for BharatAlpha Audit Sentinel."""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import time as _time
from pathlib import Path
from typing import Any, Callable

from .catalogue import HISTORICAL_REGRESSION_CATALOGUE
from .config import SentinelConfig
from .models import CheckResult, CheckStatus, Finding, Severity


def _read_text_safe(path: Path) -> str | None:
    if not path.exists() or not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _parse_ast_safe(path: Path) -> tuple[ast.AST | None, str | None]:
    src = _read_text_safe(path)
    if src is None:
        return None, None
    try:
        return ast.parse(src, filename=str(path)), src
    except SyntaxError as exc:
        return None, f"SYNTAX_ERROR:line={exc.lineno}"


def _find_top_level_constant(tree: ast.AST, name: str) -> tuple[bool, Any, int | None]:
    """Independently inspect module-level constant assignments in AST (never trusts runtime imports)."""
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    if isinstance(node.value, ast.Constant):
                        return True, node.value.value, getattr(node, "lineno", None)
                    return True, "<non-literal>", getattr(node, "lineno", None)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == name and node.value is not None:
                if isinstance(node.value, ast.Constant):
                    return True, node.value.value, getattr(node, "lineno", None)
                return True, "<non-literal>", getattr(node, "lineno", None)
    return False, None, None


def _timed_check(
    check_id: str,
    check_name: str,
    fn: Callable[[SentinelConfig], tuple[CheckStatus, list[Finding], str, dict[str, Any]]],
    config: SentinelConfig,
) -> CheckResult:
    t0 = _time.perf_counter()
    try:
        status, findings, summary, evidence = fn(config)
    except Exception as exc:
        elapsed = (_time.perf_counter() - t0) * 1000.0
        return CheckResult(
            check_id=check_id,
            check_name=check_name,
            status=CheckStatus.BLOCKED,
            mandatory=True,
            findings=[
                Finding(
                    rule_id=f"{check_id}-ERR",
                    rule_name=f"{check_name} execution error",
                    severity=Severity.CRITICAL,
                    file_path="",
                    line_number=None,
                    description=f"Mandatory check {check_name} raised {type(exc).__name__}",
                    evidence=type(exc).__name__,
                    remediation="Investigate and fix check execution failure; Sentinel fails closed.",
                    test_reference="tests/intraday/test_audit_sentinel.py",
                )
            ],
            summary=f"BLOCKED: {type(exc).__name__}",
            duration_ms=elapsed,
        )
    elapsed = (_time.perf_counter() - t0) * 1000.0
    return CheckResult(
        check_id=check_id,
        check_name=check_name,
        status=status,
        mandatory=True,
        findings=findings,
        summary=summary,
        duration_ms=elapsed,
        evidence=evidence,
    )


# ---------------------------------------------------------------------------
# 1. reconciliation_schema_check
# ---------------------------------------------------------------------------


def _check_reconciliation_schema(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/timing/live_paper_runner.py"
    tree, src = _parse_ast_safe(target)
    if tree is None:
        return CheckStatus.BLOCKED, [], "live_paper_runner.py missing or unparseable", {}

    findings: list[Finding] = []
    # Ensure allow_unresolved_recovery Boolean bypass is absent from LivePaperTradingRunner.__init__
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "LivePaperTradingRunner":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "__init__":
                    all_args = [a.arg for a in item.args.args + item.args.kwonlyargs]
                    if "allow_unresolved_recovery" in all_args:
                        findings.append(
                            Finding(
                                rule_id="SENT-010",
                                rule_name="reconciliation_boolean_bypass_detected",
                                severity=Severity.CRITICAL,
                                file_path="trader/timing/live_paper_runner.py",
                                line_number=item.lineno,
                                description="Boolean bypass `allow_unresolved_recovery` reintroduced on LivePaperTradingRunner.__init__.",
                                evidence="allow_unresolved_recovery in __init__ signature",
                                remediation="Remove Boolean bypass and require explicit reconciliation_record validation.",
                                test_reference="tests/intraday/test_audit_security_and_hardening.py::test_remed_1_no_boolean_bypass_and_explicit_reconciliation_validation",
                                is_known_historical=True,
                            )
                        )

    required_tokens = (
        ("ALLOWED_RECONCILIATION_TOP_LEVEL_FIELDS", "SENT-006"),
        ("ALLOWED_RECONCILIATION_POSITION_FIELDS", "SENT-006"),
        ("ALLOWED_RECONCILIATION_DECISIONS", "SENT-004"),
        ("RECONCILIATION_UNEXPECTED_SYMBOL", "SENT-003"),
        ("utcoffset()", "SENT-005"),
        ("isinstance(raw_qty, bool)", "SENT-002"),
    )
    assert src is not None
    for token, rule_id in required_tokens:
        if token not in src:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="reconciliation_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/timing/live_paper_runner.py",
                    line_number=None,
                    description=f"Required reconciliation validation guard `{token}` not found.",
                    evidence=f"Missing token: {token}",
                    remediation="Restore strict allowlist, exact int quantity, and timezone-aware timestamp validation.",
                    test_reference="tests/intraday/test_reconciliation_validation.py",
                    is_known_historical=True,
                )
            )

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Checked reconciliation allowlists & guards ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 2. checkpoint_integrity_check
# ---------------------------------------------------------------------------


def _check_checkpoint_integrity(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/timing/autonomous_session_controller.py"
    src = _read_text_safe(target)
    if src is None:
        return CheckStatus.BLOCKED, [], "autonomous_session_controller.py missing", {}

    findings: list[Finding] = []
    required = (
        ("CorruptCheckpointError", "SENT-009"),
        ("SUPPORTED_CHECKPOINT_SCHEMAS", "SENT-007"),
        ("_CHECKPOINT_SCHEMA_VALIDATORS", "SENT-007"),
        ("_reject_nonstandard_json_constant", "SENT-008"),
        ("CHECKPOINT_INCONSISTENT_STATE", "SENT-007"),
        ("CHECKPOINT_INVALID_STRUCTURE", "SENT-008"),
        ("CHECKPOINT_UNSUPPORTED_SCHEMA", "SENT-007"),
    )
    for token, rule_id in required:
        if token not in src:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="checkpoint_validator_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/timing/autonomous_session_controller.py",
                    line_number=None,
                    description=f"Required checkpoint validation guard `{token}` not found.",
                    evidence=f"Missing token: {token}",
                    remediation="Restore schema-specific structural & consistency validation in load_and_validate_checkpoint_file().",
                    test_reference="tests/intraday/test_checkpoint_validation.py",
                    is_known_historical=True,
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Checked checkpoint structural validators ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 3. eod_watchdog_check
# ---------------------------------------------------------------------------


def _check_eod_watchdog(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/timing/live_paper_runner.py"
    src = _read_text_safe(target)
    if src is None:
        return CheckStatus.BLOCKED, [], "live_paper_runner.py missing", {}

    findings: list[Finding] = []
    required = (
        ("def _square_off_watchdog", "SENT-011"),
        ("def _adapter_shutdown_watchdog", "SENT-016"),
        ("EOD_CHECKPOINT_PERSISTENCE_FAILED", "SENT-011"),
        ("_eod_positions_processed", "SENT-012"),
        ("_eod_checkpoint_persisted", "SENT-011"),
        ("STOP_FAILED", "SENT-016"),
        ("adapter_stop_attempted_at_ist", "SENT-016"),
    )
    for token, rule_id in required:
        if token not in src:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="eod_watchdog_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/timing/live_paper_runner.py",
                    line_number=None,
                    description=f"Required independent EOD watchdog / persistence state-machine guard `{token}` missing.",
                    evidence=f"Missing token: {token}",
                    remediation="Restore independent 15:15 square-off watchdog, persistence state machine, and accurate stop telemetry.",
                    test_reference="tests/intraday/test_eod_watchdog_failure_injection.py",
                    is_known_historical=True,
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Checked independent 15:15 watchdog & state machine ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 4. paper_mode_invariant_check (Independent AST + Env Verification!)
# ---------------------------------------------------------------------------


def _check_paper_mode_invariants(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    """Independently verify paper-only & read-only invariants directly from source AST & environment."""
    findings: list[Finding] = []
    expected_constants: list[tuple[str, str, Any]] = [
        ("trader/data/upstox/safety.py", "TRADING_MODE", "PAPER"),
        ("trader/data/upstox/safety.py", "LIVE_ORDERS_ENABLED", False),
        ("trader/data/upstox/safety.py", "LIVE_TRADING_ENABLED", False),
        ("trader/data/upstox/safety.py", "READ_ONLY_MODE", True),
        ("trader/timing/live_paper_runner.py", "LIVE_TRADING_ENABLED", False),
        ("trader/timing/live_paper_runner.py", "READ_ONLY_MODE", True),
        ("trader/timing/autonomous_session_controller.py", "LIVE_TRADING_ENABLED", False),
    ]

    checked_files = 0
    for rel_path, const_name, expected_val in expected_constants:
        full_path = config.repo_root / rel_path
        tree, err = _parse_ast_safe(full_path)
        if tree is None:
            return (
                CheckStatus.BLOCKED,
                [
                    Finding(
                        rule_id="SENT-INV-MISSING",
                        rule_name="paper_mode_invariant_file_missing",
                        severity=Severity.CRITICAL,
                        file_path=rel_path,
                        line_number=None,
                        description=f"Safety-critical file {rel_path} is missing or unparseable ({err}).",
                        evidence=str(err or "missing"),
                        remediation="Restore safety-critical file before merging.",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                    )
                ],
                f"BLOCKED: missing/unparseable {rel_path}",
                {},
            )
        checked_files += 1
        found, actual_val, lineno = _find_top_level_constant(tree, const_name)
        if not found or actual_val != expected_val or type(actual_val) is not type(expected_val):
            findings.append(
                Finding(
                    rule_id="SENT-INV-001",
                    rule_name="paper_mode_invariant_violation",
                    severity=Severity.CRITICAL,
                    file_path=rel_path,
                    line_number=lineno,
                    description=(
                        f"Hard safety invariant {const_name} must be literal {expected_val!r} "
                        f"(found={found}, value={actual_val!r})."
                    ),
                    evidence=f"{const_name}={actual_val!r}",
                    remediation=f"Restore {const_name} = {expected_val!r} in {rel_path}. Never enable live trading.",
                    test_reference="tests/intraday/test_audit_sentinel.py::test_20_mutation_paper_mode_invariant_detected",
                )
            )

    # Also independently verify current process environment does not attempt live trading
    env_mode = os.environ.get("TRADING_MODE", "PAPER").strip().upper()
    if env_mode != "PAPER":
        findings.append(
            Finding(
                rule_id="SENT-INV-ENV",
                rule_name="unsafe_env_trading_mode",
                severity=Severity.CRITICAL,
                file_path="ENV:TRADING_MODE",
                line_number=None,
                description=f"Environment TRADING_MODE={env_mode!r} violates PAPER invariant.",
                evidence=f"TRADING_MODE={env_mode!r}",
                remediation="Set TRADING_MODE=PAPER.",
                test_reference="tests/intraday/test_audit_security_and_hardening.py",
            )
        )
    for env_key, forbidden_truthy in (("LIVE_ORDERS_ENABLED", True), ("LIVE_TRADING_ENABLED", True)):
        raw = os.environ.get(env_key, "false").strip().lower()
        if raw not in ("false", "0", "no", "off", ""):
            findings.append(
                Finding(
                    rule_id="SENT-INV-ENV",
                    rule_name="unsafe_env_live_flag",
                    severity=Severity.CRITICAL,
                    file_path=f"ENV:{env_key}",
                    line_number=None,
                    description=f"Environment {env_key} is enabled ({raw!r}); live execution is prohibited.",
                    evidence=f"{env_key}={raw!r}",
                    remediation=f"Set {env_key}=false.",
                    test_reference="tests/intraday/test_audit_security_and_hardening.py",
                )
            )

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        f"Verified {checked_files} AST paper-mode constants + env invariants ({len(findings)} violations)",
        {"constants_checked": checked_files},
    )


# ---------------------------------------------------------------------------
# 5. broker_order_boundary_check
# ---------------------------------------------------------------------------


def _check_broker_order_boundary(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    upstox_dir = config.repo_root / "trader/data/upstox"
    if not upstox_dir.exists():
        return CheckStatus.BLOCKED, [], "trader/data/upstox missing", {}

    findings: list[Finding] = []
    forbidden_calls = {"place_order", "modify_order", "cancel_order", "place_gtt_order", "post", "put", "patch", "delete"}
    for py_file in sorted(upstox_dir.rglob("*.py")):
        if py_file.name == "safety.py":
            continue
        tree, err = _parse_ast_safe(py_file)
        if tree is None:
            return CheckStatus.BLOCKED, [], f"Unparseable {py_file}: {err}", {}
        rel = py_file.relative_to(config.repo_root).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr.lower() in forbidden_calls:
                    findings.append(
                        Finding(
                            rule_id="SENT-018",
                            rule_name="broker_order_or_http_write_in_upstox",
                            severity=Severity.CRITICAL,
                            file_path=rel,
                            line_number=getattr(node, "lineno", None),
                            description=f"Prohibited call `.{node.func.attr}()` found in read-only Upstox package.",
                            evidence=f".{node.func.attr}()",
                            remediation="Remove all order-routing and HTTP write calls from trader/data/upstox/.",
                            test_reference="tests/intraday/test_audit_security_and_hardening.py::test_ast_zero_order_routing_or_http_write_methods_in_upstox_package",
                            is_known_historical=True,
                        )
                    )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Scanned trader/data/upstox/ broker boundary ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 6. market_data_freshness_check
# ---------------------------------------------------------------------------


def _check_market_data_freshness(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/timing/live_paper_runner.py"
    src = _read_text_safe(target)
    if src is None:
        return CheckStatus.BLOCKED, [], "live_paper_runner.py missing", {}

    findings: list[Finding] = []
    required = (
        ("NO_MARKET_OBSERVATION", "SENT-013"),
        ("SYMBOL_MISMATCH", "SENT-015"),
        ("INVALID_OBSERVED_PRICE", "SENT-013"),
        ("STALE_PREVIOUS_SESSION_OBSERVATION", "SENT-013"),
        ("FUTURE_OBSERVATION_TIMESTAMP", "SENT-014"),
        ("STALE_MARKET_OBSERVATION", "SENT-013"),
    )
    for token, rule_id in required:
        if token not in src:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="market_data_freshness_guard_missing",
                    severity=Severity.HIGH,
                    file_path="trader/timing/live_paper_runner.py",
                    line_number=None,
                    description=f"Freshness guard `{token}` missing in _get_fresh_market_observation().",
                    evidence=f"Missing token: {token}",
                    remediation="Enforce strict same-session, non-future, finite-price, max-age freshness checks.",
                    test_reference="tests/intraday/test_eod_watchdog_failure_injection.py",
                    is_known_historical=True,
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Verified market-data freshness rules ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 7. transport_security_check
# ---------------------------------------------------------------------------


def _check_transport_security(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/data/upstox/safety.py"
    src = _read_text_safe(target)
    if src is None:
        return CheckStatus.BLOCKED, [], "trader/data/upstox/safety.py missing", {}

    findings: list[Finding] = []
    if '.endswith(".upstox.com")' in src or ".endswith('.upstox.com')" in src:
        findings.append(
            Finding(
                rule_id="SENT-019",
                rule_name="wildcard_wss_host_allowlist_reintroduced",
                severity=Severity.CRITICAL,
                file_path="trader/data/upstox/safety.py",
                line_number=None,
                description="Broad `.upstox.com` wildcard host check detected in safety.py.",
                evidence=".endswith('.upstox.com')",
                remediation="Use exact ALLOWED_WSS_HOST_PATHS host-to-path pairing allowlist.",
                test_reference="tests/intraday/test_audit_security_and_hardening.py::test_p2_wss_host_path_pairings_rejected",
                is_known_historical=True,
            )
        )

    required = (
        ("ALLOWED_WSS_HOST_PATHS", "SENT-019"),
        ("ALLOWED_HTTP_METHODS", "SENT-020"),
        ("FORBIDDEN_METHOD_OVERRIDE_HEADERS", "SENT-020"),
        ("follow_redirects=False", "SENT-021"),
        ("REDIRECT_STATUS_CODES", "SENT-021"),
    )
    for token, rule_id in required:
        if token not in src:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="transport_security_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/data/upstox/safety.py",
                    line_number=None,
                    description=f"Required transport security guard `{token}` missing from safety.py.",
                    evidence=f"Missing token: {token}",
                    remediation="Restore exact WSS host/path pairing, GET-only enforcement, and redirect blocking.",
                    test_reference="tests/intraday/test_audit_security_and_hardening.py",
                    is_known_historical=True,
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Verified transport allowlists & redirect blocking ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 8. ast_security_check
# ---------------------------------------------------------------------------


def _check_ast_security(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    from scripts.audit_order_routing_security import scan_repository

    report = scan_repository(config.repo_root)
    findings: list[Finding] = []
    for item in report.get("broker_order_routing_findings", []):
        findings.append(
            Finding(
                rule_id="SENT-018",
                rule_name=f"ast_{item.get('category', 'BROKER_ORDER_ROUTING')}",
                severity=Severity.CRITICAL,
                file_path=str(item.get("file", "")),
                line_number=item.get("line"),
                description=f"Broker order-routing finding: {item.get('detail', '')}",
                evidence=str(item.get("detail", "")),
                remediation="Remove broker order-routing call/endpoint immediately.",
                test_reference="tests/intraday/test_audit_security_and_hardening.py::test_p1_repo_wide_order_routing_security_scan",
                is_known_historical=True,
            )
        )
    for item in report.get("unclassified_findings", []):
        findings.append(
            Finding(
                rule_id="SENT-017",
                rule_name=f"ast_{item.get('category', 'UNCLASSIFIED')}",
                severity=Severity.HIGH,
                file_path=str(item.get("file", "")),
                line_number=item.get("line"),
                description=f"Unclassified review-required security finding: {item.get('detail', '')}",
                evidence=str(item.get("detail", "")),
                remediation="Audit this call; remove if unsafe or explicitly classify with documented rationale.",
                test_reference="tests/intraday/test_audit_security_and_hardening.py::test_p1_scanner_fail_closed_exit_codes_and_audit_status",
                is_known_historical=True,
            )
        )
    if not report.get("audit_passed", False) and not findings:
        return CheckStatus.BLOCKED, [], f"AST scanner reported audit_status={report.get('audit_status')}", report

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        f"AST scanned {report.get('files_scanned', 0)} files (broker={report.get('broker_order_routing_count', 0)}, unclassified={report.get('unclassified_review_required_count', 0)})",
        {
            "files_scanned": report.get("files_scanned", 0),
            "audit_status": report.get("audit_status"),
        },
    )


# ---------------------------------------------------------------------------
# 9. persistence_atomicity_check
# ---------------------------------------------------------------------------


def _check_persistence_atomicity(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    findings: list[Finding] = []
    targets = (
        "trader/timing/autonomous_session_controller.py",
        "trader/timing/live_paper_runner.py",
    )
    for rel in targets:
        src = _read_text_safe(config.repo_root / rel)
        if src is None:
            return CheckStatus.BLOCKED, [], f"Missing {rel}", {}
        if "os.replace(" not in src:
            findings.append(
                Finding(
                    rule_id="SENT-011",
                    rule_name="non_atomic_persistence",
                    severity=Severity.HIGH,
                    file_path=rel,
                    line_number=None,
                    description=f"Atomic `os.replace()` persistence missing in {rel}.",
                    evidence="os.replace( not found",
                    remediation="Write to temporary file and commit atomically via os.replace().",
                    test_reference="tests/intraday/test_reconciliation_validation.py",
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Verified atomic checkpoint/audit persistence ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 10. recovery_integrity_check
# ---------------------------------------------------------------------------


def _check_recovery_integrity(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    src = _read_text_safe(config.repo_root / "trader/timing/live_paper_runner.py")
    if src is None:
        return CheckStatus.BLOCKED, [], "live_paper_runner.py missing", {}
    findings: list[Finding] = []
    required = (
        "UnresolvedEODPositionError",
        "_validate_and_record_reconciliation",
        "RECONCILIATION_INCOMPLETE",
        "RECONCILIATION_MISMATCH",
        "RECONCILIATION_ARCHIVE_FAILED",
        "RECONCILIATION_AUDIT_PERSISTENCE_FAILED",
    )
    for tok in required:
        if tok not in src:
            findings.append(
                Finding(
                    rule_id="SENT-010",
                    rule_name="recovery_integrity_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/timing/live_paper_runner.py",
                    line_number=None,
                    description=f"Recovery integrity guard `{tok}` missing.",
                    evidence=f"Missing token: {tok}",
                    remediation="Preserve fail-closed startup recovery and atomic reconciliation audit.",
                    test_reference="tests/intraday/test_reconciliation_validation.py",
                    is_known_historical=True,
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Verified fail-closed recovery integrity ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 11. regression_test_coverage_check
# ---------------------------------------------------------------------------


def _check_regression_test_coverage(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    findings: list[Finding] = []
    missing_tests: list[str] = []
    unique_files: list[str] = []

    for rule in HISTORICAL_REGRESSION_CATALOGUE:
        if rule.deprecated_reason is not None:
            continue
        tf = config.repo_root / rule.test_file
        if rule.test_file not in unique_files:
            unique_files.append(rule.test_file)
        src = _read_text_safe(tf)
        if src is None or f"def {rule.test_name}" not in src:
            missing_tests.append(f"{rule.rule_id}:{rule.test_file}::{rule.test_name}")
            findings.append(
                Finding(
                    rule_id=rule.rule_id,
                    rule_name="missing_historical_regression_test",
                    severity=Severity.HIGH,
                    file_path=rule.test_file,
                    line_number=None,
                    description=f"Mandatory regression test `{rule.test_name}` for {rule.rule_id} ({rule.title}) is missing.",
                    evidence=f"Not found in {rule.test_file}",
                    remediation="Restore the regression test or document explicit replacement in catalogue.py.",
                    test_reference=f"{rule.test_file}::{rule.test_name}",
                    is_known_historical=True,
                )
            )

    if findings:
        return (
            CheckStatus.FAIL,
            findings,
            f"Missing {len(missing_tests)} mandatory historical regression test(s)",
            {"missing_tests": missing_tests},
        )

    evidence: dict[str, Any] = {
        "catalogue_rules": len(HISTORICAL_REGRESSION_CATALOGUE),
        "test_files_verified": unique_files,
        "pytest_executed": False,
    }

    if config.run_pytest_regression:
        cmd = [sys.executable, "-m", "pytest", "-q", *unique_files]
        proc = subprocess.run(
            cmd,
            cwd=str(config.repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        evidence["pytest_executed"] = True
        evidence["pytest_exit_code"] = proc.returncode
        evidence["pytest_tail"] = (proc.stdout or proc.stderr or "").strip().splitlines()[-5:]
        if proc.returncode != 0:
            findings.append(
                Finding(
                    rule_id="SENT-REG-FAIL",
                    rule_name="regression_replay_failed",
                    severity=Severity.CRITICAL,
                    file_path="tests/intraday/",
                    line_number=None,
                    description=f"Historical regression replay exited with code {proc.returncode}.",
                    evidence=" | ".join(evidence["pytest_tail"]),
                    remediation="Fix the failing regression test(s) without weakening assertions.",
                    test_reference=" ".join(unique_files),
                    is_known_historical=True,
                )
            )
            return CheckStatus.FAIL, findings, "Historical regression replay FAILED", evidence
    elif config.require_test_evidence:
        return (
            CheckStatus.BLOCKED,
            [
                Finding(
                    rule_id="SENT-REG-NO-EVIDENCE",
                    rule_name="mandatory_test_evidence_missing",
                    severity=Severity.HIGH,
                    file_path="tests/intraday/",
                    line_number=None,
                    description="Mandatory regression test execution was required but not run.",
                    evidence="run_pytest_regression=False while require_test_evidence=True",
                    remediation="Execute Sentinel with --run-tests / run_pytest_regression=True.",
                    test_reference="tests/intraday/test_audit_sentinel.py",
                )
            ],
            "BLOCKED: mandatory test evidence not executed",
            evidence,
        )

    return (
        CheckStatus.PASS,
        [],
        f"Verified all {len(HISTORICAL_REGRESSION_CATALOGUE)} historical regression rules",
        evidence,
    )


# ---------------------------------------------------------------------------
# 12. workflow_integrity_check
# ---------------------------------------------------------------------------


def _check_workflow_integrity(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    wf_dir = config.repo_root / ".github/workflows"
    if not wf_dir.exists():
        return CheckStatus.PASS, [], "No .github/workflows directory in fixture", {"workflows_scanned": 0}

    findings: list[Finding] = []
    scanned = 0
    unsafe_live_re = re.compile(
        r"^\s*(?:export\s+)?(LIVE_TRADING_ENABLED|LIVE_ORDERS_ENABLED)\s*[:=]\s*['\"]?true['\"]?\b",
        re.IGNORECASE,
    )
    for wf in sorted(wf_dir.glob("*.yml")):
        scanned += 1
        src = _read_text_safe(wf) or ""
        rel = wf.relative_to(config.repo_root).as_posix()
        for lineno, line in enumerate(src.splitlines(), start=1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            if unsafe_live_re.search(line):
                findings.append(
                    Finding(
                        rule_id="SENT-WF-001",
                        rule_name="workflow_enables_live_trading",
                        severity=Severity.CRITICAL,
                        file_path=rel,
                        line_number=lineno,
                        description=f"Workflow {rel} sets LIVE_TRADING_ENABLED or LIVE_ORDERS_ENABLED to true.",
                        evidence=stripped,
                        remediation="Enforce LIVE_TRADING_ENABLED=false and LIVE_ORDERS_ENABLED=false in all workflows.",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                    )
                )
            if re.match(r"^\s*pull_request_target\s*:", line):
                findings.append(
                    Finding(
                        rule_id="SENT-WF-002",
                        rule_name="workflow_unsafe_pull_request_target",
                        severity=Severity.HIGH,
                        file_path=rel,
                        line_number=lineno,
                        description=f"Workflow {rel} uses `pull_request_target`, risking secret exposure to untrusted PR code.",
                        evidence="pull_request_target trigger",
                        remediation="Use standard `pull_request` trigger with read-only permissions and zero secrets.",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                    )
                )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Scanned {scanned} GitHub Actions workflow(s) ({len(findings)} findings)", {"workflows_scanned": scanned}


# ---------------------------------------------------------------------------
# 13. data_quality_analytics_check (Step 6 — Deterministic Fixture & Calculation Regression)
# ---------------------------------------------------------------------------


def _check_data_quality_analytics(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    """Run deterministic data-quality calculation regression against committed 5m fixture.

    - Fails closed (`CheckStatus.BLOCKED`) if required committed fixture is missing or unreadable.
    - Reports exact failing session date and stock symbol on calculation regression (`CheckStatus.FAIL`).
    - Distinguishes missing fixture/evidence (`BLOCKED`) from calculation regression (`FAIL`).
    """
    import json
    from datetime import date as _date, datetime as _dt
    from trader.config import IST_TZ
    from trader.data.loader import generate_synthetic_5m_session
    from trader.data.schema import Candle5M, DataProvenance, DataSourceMode
    from trader.intelligence.parsing import compute_candle_series_hash
    from trader.lab.data_service import (
        EXPECTED_SESSION_BARS,
        compute_data_quality_analytics,
        get_available_historical_dates,
    )

    fixture_rel = "tests/fixtures/historical_lab_5m_dq_fixture.json"
    fixture_path = config.repo_root / fixture_rel
    if not fixture_path.exists():
        return (
            CheckStatus.BLOCKED,
            [
                Finding(
                    rule_id="SENT-DQ-MISSING-FIXTURE",
                    rule_name="data_quality_fixture_missing",
                    severity=Severity.MEDIUM,
                    file_path=fixture_rel,
                    line_number=None,
                    description=f"Mandatory deterministic data-quality fixture `{fixture_rel}` is missing.",
                    evidence=f"Missing file: {fixture_rel}",
                    remediation="Restore committed fixture tests/fixtures/historical_lab_5m_dq_fixture.json.",
                    test_reference="tests/intraday/test_data_quality_regression.py::test_dq_01_committed_fixture_exact_counts_and_per_symbol_statuses",
                    is_known_historical=True,
                )
            ],
            f"BLOCKED: missing required fixture {fixture_rel}",
            {"fixture_present": False},
        )

    try:
        spec = json.loads(fixture_path.read_text(encoding="utf-8"))
        if spec.get("schema_version") != "bharatalpha_historical_dq_fixture_v1":
            raise ValueError(f"Unsupported fixture schema_version={spec.get('schema_version')!r}")
    except Exception as exc:
        return (
            CheckStatus.BLOCKED,
            [
                Finding(
                    rule_id="SENT-DQ-CORRUPT-FIXTURE",
                    rule_name="data_quality_fixture_corrupt",
                    severity=Severity.MEDIUM,
                    file_path=fixture_rel,
                    line_number=None,
                    description=f"Committed data-quality fixture `{fixture_rel}` could not be parsed ({type(exc).__name__}).",
                    evidence=type(exc).__name__,
                    remediation="Repair committed fixture without weakening expected counts.",
                    test_reference="tests/intraday/test_data_quality_regression.py",
                    is_known_historical=True,
                )
            ],
            f"BLOCKED: unreadable/corrupt fixture ({type(exc).__name__})",
            {"fixture_present": True, "fixture_valid": False},
        )

    candles_by_symbol: dict[str, list[Candle5M]] = {sym: [] for sym in spec["universe"]}
    for sess in spec["sessions"]:
        sess_date = _date.fromisoformat(sess["trading_date"])
        for sym, scfg in sess["stocks"].items():
            full = generate_synthetic_5m_session(sym, session_date=sess_date, num_bars=EXPECTED_SESSION_BARS)
            mode = scfg["mode"]
            if mode == "complete_75":
                bars = list(full)
            elif mode == "drop_closing_1":
                bars = list(full[:-1])
            elif mode == "drop_closing_2":
                bars = list(full[:-2])
            elif mode == "drop_interior_10":
                bars = list(full[:20]) + list(full[30:])
            elif mode == "duplicate_plus_missing_close":
                bars = list(full[:-1]) + [full[5]]
            else:
                return (
                    CheckStatus.BLOCKED,
                    [],
                    f"BLOCKED: unknown fixture mode {mode!r} for {sess['trading_date']}/{sym}",
                    {"fixture_present": True, "fixture_valid": False},
                )
            candles_by_symbol[sym].extend(bars)

    ingested_at = _dt(2026, 11, 21, 9, 25, 0, tzinfo=IST_TZ)

    def _loader(sym: str) -> tuple[list[Candle5M], DataProvenance]:
        bars = candles_by_symbol[sym]
        return (
            bars,
            DataProvenance(
                source_mode=DataSourceMode.SYNTHETIC_TEST,
                source_name=f"{spec['provenance']['source_name']}:{sym}",
                ingested_at=ingested_at,
                symbol=sym,
                exchange="NSE",
                bars_count=len(bars),
                start_timestamp=bars[0].timestamp,
                end_timestamp=bars[-1].timestamp,
                sha256_hash=compute_candle_series_hash(bars),
            ),
        )

    universe = tuple(spec["universe"])
    min_bars = int(spec["provenance"]["min_bars_for_research"])
    avail = get_available_historical_dates(symbols=universe, max_dates=90, candle_loader=_loader)
    dq = compute_data_quality_analytics(symbols=universe, min_bars_for_research=min_bars, candle_loader=_loader)

    findings: list[Finding] = []
    exp_summary = spec["expected_summary"]
    for key in (
        "total_available_days",
        "fully_ready_sessions",
        "partial_sessions",
        "unavailable_sessions",
        "research_eligible_sessions",
    ):
        if dq.get(key) != exp_summary[key]:
            findings.append(
                Finding(
                    rule_id="SENT-022",
                    rule_name="data_quality_summary_regression",
                    severity=Severity.HIGH,
                    file_path="trader/lab/data_service.py",
                    line_number=None,
                    description=f"compute_data_quality_analytics()[{key!r}] expected {exp_summary[key]}, got {dq.get(key)}.",
                    evidence=f"{key}: expected={exp_summary[key]}, actual={dq.get(key)}",
                    remediation="Investigate _classify_stock_quality() and compute_data_quality_analytics() calculation.",
                    test_reference="tests/intraday/test_data_quality_regression.py::test_dq_01_committed_fixture_exact_counts_and_per_symbol_statuses",
                    is_known_historical=True,
                )
            )

    avail_by_date = {d.date: d for d in avail}
    for sess in spec["sessions"]:
        td = sess["trading_date"]
        d_obj = avail_by_date.get(td)
        if d_obj is None:
            findings.append(
                Finding(
                    rule_id="SENT-022",
                    rule_name="data_quality_missing_session",
                    severity=Severity.HIGH,
                    file_path="trader/lab/data_service.py",
                    line_number=None,
                    description=f"Expected session {td} missing from get_available_historical_dates() output.",
                    evidence=f"session={td} missing",
                    remediation="Inspect session grouping and calendar handling in trader/lab/data_service.py.",
                    test_reference="tests/intraday/test_data_quality_regression.py::test_dq_01_committed_fixture_exact_counts_and_per_symbol_statuses",
                    is_known_historical=True,
                )
            )
            continue
        if d_obj.date_status != sess["expected_date_status"]:
            findings.append(
                Finding(
                    rule_id="SENT-022",
                    rule_name="data_quality_session_status_mismatch",
                    severity=Severity.HIGH,
                    file_path="trader/lab/data_service.py",
                    line_number=None,
                    description=f"Session {td}: expected date_status={sess['expected_date_status']}, got {d_obj.date_status}.",
                    evidence=f"session={td}, expected={sess['expected_date_status']}, actual={d_obj.date_status}",
                    remediation="Verify per-stock completeness classification in trader/lab/data_service.py.",
                    test_reference="tests/intraday/test_data_quality_regression.py::test_dq_01_committed_fixture_exact_counts_and_per_symbol_statuses",
                    is_known_historical=True,
                )
            )
        stocks_by_sym = {s.symbol: s for s in d_obj.stocks}
        for sym, scfg in sess["stocks"].items():
            sq = stocks_by_sym.get(sym)
            if sq is None or sq.status != scfg["expected_status"] or sq.candles_count != scfg["expected_bars"]:
                actual_desc = (
                    f"status={sq.status},bars={sq.candles_count}" if sq is not None else "missing"
                )
                rule_id = "SENT-023" if scfg["mode"] == "duplicate_plus_missing_close" else "SENT-022"
                findings.append(
                    Finding(
                        rule_id=rule_id,
                        rule_name="data_quality_symbol_classification_regression",
                        severity=Severity.HIGH,
                        file_path="trader/lab/data_service.py",
                        line_number=None,
                        description=(
                            f"Session {td} symbol {sym}: expected status={scfg['expected_status']} "
                            f"bars={scfg['expected_bars']}, got {actual_desc}."
                        ),
                        evidence=f"session={td}, symbol={sym}, {actual_desc}",
                        remediation="Fix _classify_stock_quality() unique-bar, duplicate, and boundary checks.",
                        test_reference="tests/intraday/test_data_quality_regression.py::test_dq_05_duplicate_bar_masking_missing_closing_bar_never_marked_ready",
                        is_known_historical=True,
                    )
                )

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        (
            f"Verified deterministic data-quality calculation on {len(spec['sessions'])} fixture sessions "
            f"(fully_ready={dq['fully_ready_sessions']}, partial={dq['partial_sessions']}, findings={len(findings)})"
        ),
        {
            "fixture_present": True,
            "fixture_valid": True,
            "fully_ready_sessions": dq["fully_ready_sessions"],
            "partial_sessions": dq["partial_sessions"],
            "research_eligible_sessions": dq["research_eligible_sessions"],
        },
    )


ALL_MANDATORY_CHECKS: tuple[
    tuple[str, str, Callable[[SentinelConfig], tuple[CheckStatus, list[Finding], str, dict[str, Any]]]],
    ...,
] = (
    ("SENT-CHK-01", "reconciliation_schema_check", _check_reconciliation_schema),
    ("SENT-CHK-02", "checkpoint_integrity_check", _check_checkpoint_integrity),
    ("SENT-CHK-03", "eod_watchdog_check", _check_eod_watchdog),
    ("SENT-CHK-04", "paper_mode_invariant_check", _check_paper_mode_invariants),
    ("SENT-CHK-05", "broker_order_boundary_check", _check_broker_order_boundary),
    ("SENT-CHK-06", "market_data_freshness_check", _check_market_data_freshness),
    ("SENT-CHK-07", "transport_security_check", _check_transport_security),
    ("SENT-CHK-08", "ast_security_check", _check_ast_security),
    ("SENT-CHK-09", "persistence_atomicity_check", _check_persistence_atomicity),
    ("SENT-CHK-10", "recovery_integrity_check", _check_recovery_integrity),
    ("SENT-CHK-11", "regression_test_coverage_check", _check_regression_test_coverage),
    ("SENT-CHK-12", "workflow_integrity_check", _check_workflow_integrity),
    ("SENT-CHK-13", "data_quality_analytics_check", _check_data_quality_analytics),
)


def execute_all_checks(config: SentinelConfig) -> list[CheckResult]:
    return [_timed_check(cid, cname, fn, config) for cid, cname, fn in ALL_MANDATORY_CHECKS]
