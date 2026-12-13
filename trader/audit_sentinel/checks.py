"""Independent deterministic safety, security, and regression checks for BharatAlpha Audit Sentinel."""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import time as _time
from pathlib import Path
from typing import Any, Callable

from .catalogue import HISTORICAL_REGRESSION_CATALOGUE
from .config import SentinelConfig
from .models import CheckResult, CheckStatus, Finding, Severity

_ACTIVE_REPO_ROOT = Path(__file__).resolve().parents[2]


def _is_active_repo(config: SentinelConfig) -> bool:
    try:
        return config.repo_root.resolve() == _ACTIVE_REPO_ROOT
    except OSError:
        return False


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


def _has_ast_constant_defined(tree: ast.AST, name: str) -> bool:
    found, _, _ = _find_top_level_constant(tree, name)
    return found


def _has_ast_class(tree: ast.AST, class_name: str) -> bool:
    return any(isinstance(n, ast.ClassDef) and n.name == class_name for n in ast.walk(tree))


def _has_ast_function(tree: ast.AST, func_name: str, *, class_name: str | None = None) -> bool:
    if class_name is None:
        return any(
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == func_name
            for n in ast.walk(tree)
        )
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == func_name:
                    return True
    return False


def _has_ast_call(tree: ast.AST, attr_name: str, *, obj_name: str | None = None) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr == attr_name:
            if obj_name is None:
                return True
            if isinstance(node.func.value, ast.Name) and node.func.value.id == obj_name:
                return True
        elif obj_name is None and isinstance(node.func, ast.Name) and node.func.id == attr_name:
            return True
    return False


def _has_ast_string_literal(tree: ast.AST, substring: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if substring in node.value:
                return True
    return False


def _has_ast_attr_name(tree: ast.AST, attr_name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == attr_name:
            return True
    return False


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
# 1. reconciliation_schema_check (AST + Runtime Behavioral Probes)
# ---------------------------------------------------------------------------


def _check_reconciliation_schema(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/timing/live_paper_runner.py"
    tree, src = _parse_ast_safe(target)
    if tree is None:
        return CheckStatus.BLOCKED, [], "live_paper_runner.py missing or unparseable", {}

    findings: list[Finding] = []
    # 1. AST: Ensure allow_unresolved_recovery Boolean bypass is absent from LivePaperTradingRunner.__init__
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

    # 2. AST structural verification (constants, methods, calls, error codes — never fooled by comments)
    ast_requirements: list[tuple[str, str, bool]] = [
        ("ALLOWED_RECONCILIATION_TOP_LEVEL_FIELDS", "SENT-006", _has_ast_constant_defined(tree, "ALLOWED_RECONCILIATION_TOP_LEVEL_FIELDS")),
        ("ALLOWED_RECONCILIATION_POSITION_FIELDS", "SENT-006", _has_ast_constant_defined(tree, "ALLOWED_RECONCILIATION_POSITION_FIELDS")),
        ("ALLOWED_RECONCILIATION_DECISIONS", "SENT-004", _has_ast_constant_defined(tree, "ALLOWED_RECONCILIATION_DECISIONS")),
        ("_validate_and_record_reconciliation", "SENT-006", _has_ast_function(tree, "_validate_and_record_reconciliation", class_name="LivePaperTradingRunner")),
        ("RECONCILIATION_UNEXPECTED_SYMBOL", "SENT-003", _has_ast_string_literal(tree, "RECONCILIATION_UNEXPECTED_SYMBOL")),
        ("utcoffset()", "SENT-005", _has_ast_call(tree, "utcoffset")),
        ("isinstance(..., bool)", "SENT-002", any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "isinstance"
            and len(n.args) >= 2
            and isinstance(n.args[1], ast.Name)
            and n.args[1].id == "bool"
            for n in ast.walk(tree)
        )),
    ]
    for label, rule_id, ok in ast_requirements:
        if not ok:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="reconciliation_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/timing/live_paper_runner.py",
                    line_number=None,
                    description=f"Required AST reconciliation validation guard `{label}` not found.",
                    evidence=f"Missing AST guard: {label}",
                    remediation="Restore strict allowlist, exact int quantity, and timezone-aware timestamp validation.",
                    test_reference="tests/intraday/test_reconciliation_validation.py",
                    is_known_historical=True,
                )
            )

    runtime_probes: dict[str, bool] = {}
    if _is_active_repo(config) and not findings:
        from trader.timing.live_paper_runner import (
            ALLOWED_RECONCILIATION_DECISIONS,
            ALLOWED_RECONCILIATION_POSITION_FIELDS,
            ALLOWED_RECONCILIATION_TOP_LEVEL_FIELDS,
            LivePaperTradingRunner,
            RECONCILIATION_SCHEMA_VERSION,
            UnresolvedEODPositionError,
        )

        # Verify allowlists exclude fabricated price/fill fields
        forbidden_fields = {"exit_price", "fabricated_exit_price", "fill_price", "synthetic_fill_price"}
        runtime_probes["allowlist_excludes_price_fields"] = not bool(
            forbidden_fields & (ALLOWED_RECONCILIATION_TOP_LEVEL_FIELDS | ALLOWED_RECONCILIATION_POSITION_FIELDS)
        )
        runtime_probes["decisions_allowlist_non_empty"] = len(ALLOWED_RECONCILIATION_DECISIONS) >= 1

        # Probe actual validator behavior on invalid payloads (bool qty, float qty, naive ts, extra field, bad decision)
        with tempfile.TemporaryDirectory() as td:
            ckpt_path = Path(td) / "ckpt.json"
            ckpt_path.write_text('{"schema_version": "live_paper_runner_checkpoint_v2"}\n', encoding="utf-8")
            unresolved = [{"symbol": "RELIANCE", "quantity": 5, "side": "LONG"}]

            probe_cases = {
                "rejects_bool_qty": {
                    "schema_version": RECONCILIATION_SCHEMA_VERSION,
                    "operator_id": "probe",
                    "reconciled_at_ist": "2026-12-14T15:30:00+05:30",
                    "reason": "probe",
                    "positions": [{"symbol": "RELIANCE", "quantity": True, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"}],
                },
                "rejects_float_qty": {
                    "schema_version": RECONCILIATION_SCHEMA_VERSION,
                    "operator_id": "probe",
                    "reconciled_at_ist": "2026-12-14T15:30:00+05:30",
                    "reason": "probe",
                    "positions": [{"symbol": "RELIANCE", "quantity": 5.5, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"}],
                },
                "rejects_naive_timestamp": {
                    "schema_version": RECONCILIATION_SCHEMA_VERSION,
                    "operator_id": "probe",
                    "reconciled_at_ist": "2026-12-14T15:30:00",
                    "reason": "probe",
                    "positions": [{"symbol": "RELIANCE", "quantity": 5, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED"}],
                },
                "rejects_fabricated_exit_price": {
                    "schema_version": RECONCILIATION_SCHEMA_VERSION,
                    "operator_id": "probe",
                    "reconciled_at_ist": "2026-12-14T15:30:00+05:30",
                    "reason": "probe",
                    "positions": [{"symbol": "RELIANCE", "quantity": 5, "resolution_decision": "MANUAL_AUDIT_ACKNOWLEDGED", "exit_price": 1200.0}],
                },
                "rejects_unsupported_decision": {
                    "schema_version": RECONCILIATION_SCHEMA_VERSION,
                    "operator_id": "probe",
                    "reconciled_at_ist": "2026-12-14T15:30:00+05:30",
                    "reason": "probe",
                    "positions": [{"symbol": "RELIANCE", "quantity": 5, "resolution_decision": "CLOSED_AT_EXCHANGE"}],
                },
            }
            for probe_name, payload in probe_cases.items():
                stub = object.__new__(LivePaperTradingRunner)
                stub._reconciliation_audit_entry = None
                stub._startup_unresolved_positions = unresolved
                stub._reconciliation_record_input = payload
                stub._startup_checkpoint_path = ckpt_path
                stub._checkpoint_dir = Path(td)
                rejected = False
                try:
                    stub._validate_and_record_reconciliation()
                except UnresolvedEODPositionError:
                    rejected = True
                runtime_probes[probe_name] = rejected

        for pname, passed in runtime_probes.items():
            if not passed:
                findings.append(
                    Finding(
                        rule_id="SENT-006",
                        rule_name=f"reconciliation_runtime_probe_failed_{pname}",
                        severity=Severity.CRITICAL,
                        file_path="trader/timing/live_paper_runner.py",
                        line_number=None,
                        description=f"Runtime reconciliation behavioral probe `{pname}` failed.",
                        evidence=f"probe={pname}, passed=False",
                        remediation="Fix _validate_and_record_reconciliation() to reject invalid inputs fail-closed.",
                        test_reference="tests/intraday/test_reconciliation_validation.py",
                        is_known_historical=True,
                    )
                )

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        f"Verified reconciliation AST guards & {len(runtime_probes)} runtime probe(s) ({len(findings)} findings)",
        {"ast_guards_checked": len(ast_requirements), "runtime_probes": runtime_probes},
    )


# ---------------------------------------------------------------------------
# 2. checkpoint_integrity_check (AST + Runtime Behavioral Probes)
# ---------------------------------------------------------------------------


def _check_checkpoint_integrity(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/timing/autonomous_session_controller.py"
    tree, _ = _parse_ast_safe(target)
    if tree is None:
        return CheckStatus.BLOCKED, [], "autonomous_session_controller.py missing or unparseable", {}

    findings: list[Finding] = []
    ast_requirements: list[tuple[str, str, bool]] = [
        ("CorruptCheckpointError", "SENT-009", _has_ast_class(tree, "CorruptCheckpointError")),
        ("SUPPORTED_CHECKPOINT_SCHEMAS", "SENT-007", _has_ast_constant_defined(tree, "SUPPORTED_CHECKPOINT_SCHEMAS")),
        ("_CHECKPOINT_SCHEMA_VALIDATORS", "SENT-007", _has_ast_constant_defined(tree, "_CHECKPOINT_SCHEMA_VALIDATORS")),
        ("_reject_nonstandard_json_constant", "SENT-008", _has_ast_function(tree, "_reject_nonstandard_json_constant")),
        ("load_and_validate_checkpoint_file", "SENT-007", _has_ast_function(tree, "load_and_validate_checkpoint_file")),
        ("CHECKPOINT_INCONSISTENT_STATE", "SENT-007", _has_ast_string_literal(tree, "CHECKPOINT_INCONSISTENT_STATE")),
        ("CHECKPOINT_INVALID_STRUCTURE", "SENT-008", _has_ast_string_literal(tree, "CHECKPOINT_INVALID_STRUCTURE")),
        ("CHECKPOINT_UNSUPPORTED_SCHEMA", "SENT-007", _has_ast_string_literal(tree, "CHECKPOINT_UNSUPPORTED_SCHEMA")),
    ]
    for label, rule_id, ok in ast_requirements:
        if not ok:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="checkpoint_validator_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/timing/autonomous_session_controller.py",
                    line_number=None,
                    description=f"Required AST checkpoint validation guard `{label}` not found.",
                    evidence=f"Missing AST guard: {label}",
                    remediation="Restore schema-specific structural & consistency validation in load_and_validate_checkpoint_file().",
                    test_reference="tests/intraday/test_checkpoint_validation.py",
                    is_known_historical=True,
                )
            )

    runtime_probes: dict[str, bool] = {}
    if _is_active_repo(config) and not findings:
        from trader.timing.autonomous_session_controller import (
            CorruptCheckpointError,
            load_and_validate_checkpoint_file,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. Missing checkpoint returns None
            runtime_probes["missing_returns_none"] = load_and_validate_checkpoint_file(root / "absent.json") is None
            # 2. Corrupt JSON raises CorruptCheckpointError
            bad_cases = {
                "corrupt_json_rejected": "{not-valid-json",
                "unsupported_schema_rejected": json.dumps({"schema_version": "unknown_schema_v99"}),
                "missing_fields_rejected": json.dumps({"schema_version": "live_paper_runner_checkpoint_v2"}),
                "nan_rejected": '{"schema_version": "live_paper_runner_checkpoint_v2", "cash_inr": NaN}',
            }
            for pname, content in bad_cases.items():
                fp = root / f"{pname}.json"
                fp.write_text(content, encoding="utf-8")
                raised = False
                try:
                    load_and_validate_checkpoint_file(fp)
                except CorruptCheckpointError:
                    raised = True
                runtime_probes[pname] = raised

        for pname, passed in runtime_probes.items():
            if not passed:
                findings.append(
                    Finding(
                        rule_id="SENT-009",
                        rule_name=f"checkpoint_runtime_probe_failed_{pname}",
                        severity=Severity.CRITICAL,
                        file_path="trader/timing/autonomous_session_controller.py",
                        line_number=None,
                        description=f"Runtime checkpoint behavioral probe `{pname}` failed.",
                        evidence=f"probe={pname}, passed=False",
                        remediation="Fix load_and_validate_checkpoint_file() to fail closed on corrupt/invalid checkpoints.",
                        test_reference="tests/intraday/test_checkpoint_validation.py",
                        is_known_historical=True,
                    )
                )

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        f"Verified checkpoint AST validators & {len(runtime_probes)} runtime probe(s) ({len(findings)} findings)",
        {"ast_guards_checked": len(ast_requirements), "runtime_probes": runtime_probes},
    )


# ---------------------------------------------------------------------------
# 3. eod_watchdog_check (AST Structural Verification)
# ---------------------------------------------------------------------------


def _check_eod_watchdog(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/timing/live_paper_runner.py"
    tree, _ = _parse_ast_safe(target)
    if tree is None:
        return CheckStatus.BLOCKED, [], "live_paper_runner.py missing or unparseable", {}

    findings: list[Finding] = []
    ast_requirements: list[tuple[str, str, bool]] = [
        ("LivePaperTradingRunner._square_off_watchdog", "SENT-011", _has_ast_function(tree, "_square_off_watchdog", class_name="LivePaperTradingRunner")),
        ("LivePaperTradingRunner._adapter_shutdown_watchdog", "SENT-016", _has_ast_function(tree, "_adapter_shutdown_watchdog", class_name="LivePaperTradingRunner")),
        ("LivePaperTradingRunner.enforce_eod_square_off", "SENT-011", _has_ast_function(tree, "enforce_eod_square_off", class_name="LivePaperTradingRunner")),
        ("EOD_CHECKPOINT_PERSISTENCE_FAILED", "SENT-011", _has_ast_string_literal(tree, "EOD_CHECKPOINT_PERSISTENCE_FAILED")),
        ("_eod_positions_processed", "SENT-012", _has_ast_attr_name(tree, "_eod_positions_processed")),
        ("_eod_checkpoint_persisted", "SENT-011", _has_ast_attr_name(tree, "_eod_checkpoint_persisted")),
        ("STOP_FAILED", "SENT-016", _has_ast_string_literal(tree, "STOP_FAILED")),
        ("adapter_stop_attempted_at_ist", "SENT-016", _has_ast_string_literal(tree, "adapter_stop_attempted_at_ist")),
    ]
    for label, rule_id, ok in ast_requirements:
        if not ok:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="eod_watchdog_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/timing/live_paper_runner.py",
                    line_number=None,
                    description=f"Required AST EOD watchdog / persistence state-machine guard `{label}` missing.",
                    evidence=f"Missing AST guard: {label}",
                    remediation="Restore independent 15:15 square-off watchdog, persistence state machine, and accurate stop telemetry.",
                    test_reference="tests/intraday/test_eod_watchdog_failure_injection.py",
                    is_known_historical=True,
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        f"Verified independent 15:15 watchdog AST guards ({len(findings)} findings)",
        {"ast_guards_checked": len(ast_requirements)},
    )


# ---------------------------------------------------------------------------
# 4. paper_mode_invariant_check (AUD-003: AST + All 4 Env Vars + Runtime Probes)
# ---------------------------------------------------------------------------


def _check_paper_mode_invariants(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    """Independently verify paper-only & read-only invariants from source AST, all 4 env vars, and runtime probes."""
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

    # Independently verify all four runtime environment invariants (AUD-003)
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
    for env_key in ("LIVE_ORDERS_ENABLED", "LIVE_TRADING_ENABLED"):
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
    env_read_only = os.environ.get("READ_ONLY_MODE", "true").strip().lower()
    if env_read_only not in ("true", "1", "yes", "on", ""):
        findings.append(
            Finding(
                rule_id="SENT-INV-ENV",
                rule_name="unsafe_env_read_only_mode",
                severity=Severity.CRITICAL,
                file_path="ENV:READ_ONLY_MODE",
                line_number=None,
                description=f"Environment READ_ONLY_MODE={env_read_only!r} violates read-only invariant.",
                evidence=f"READ_ONLY_MODE={env_read_only!r}",
                remediation="Set READ_ONLY_MODE=true.",
                test_reference="tests/intraday/test_audit_sentinel.py",
            )
        )

    runtime_probes: dict[str, bool] = {}
    if _is_active_repo(config) and not findings:
        from trader.data.tick_recorder import assert_read_only_recorder_config
        from trader.data.upstox.safety import UpstoxSafetyViolationError, assert_upstox_paper_only
        from trader.timing.live_paper_runner import assert_paper_only_live_runner

        def _raises(fn: Callable[[], None], exc_type: type[Exception]) -> bool:
            try:
                fn()
            except exc_type:
                return True
            return False

        runtime_probes = {
            "runner_rejects_live_trading": _raises(lambda: assert_paper_only_live_runner(live_trading_enabled=True), RuntimeError),
            "runner_rejects_read_only_false": _raises(lambda: assert_paper_only_live_runner(read_only=False), RuntimeError),
            "runner_rejects_live_mode": _raises(lambda: assert_paper_only_live_runner(trading_mode="LIVE"), RuntimeError),
            "runner_rejects_live_orders": _raises(lambda: assert_paper_only_live_runner(live_orders_enabled=True), RuntimeError),
            "upstox_rejects_read_only_false": _raises(lambda: assert_upstox_paper_only(read_only_mode=False), UpstoxSafetyViolationError),
            "upstox_rejects_live_trading": _raises(lambda: assert_upstox_paper_only(live_trading_enabled=True), UpstoxSafetyViolationError),
            "recorder_rejects_read_only_false": _raises(lambda: assert_read_only_recorder_config(read_only=False), RuntimeError),
        }
        for pname, ok in runtime_probes.items():
            if not ok:
                findings.append(
                    Finding(
                        rule_id="SENT-INV-001",
                        rule_name=f"runtime_safety_probe_failed_{pname}",
                        severity=Severity.CRITICAL,
                        file_path="trader/timing/live_paper_runner.py",
                        line_number=None,
                        description=f"Runtime paper/read-only safety probe `{pname}` failed to fail closed.",
                        evidence=f"probe={pname}, passed=False",
                        remediation="Restore fail-closed runtime guard enforcement across all trading safety boundaries.",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                    )
                )

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        f"Verified {checked_files} AST paper-mode constants, 4 env invariants & {len(runtime_probes)} runtime probe(s) ({len(findings)} violations)",
        {"constants_checked": checked_files, "env_flags_checked": 4, "runtime_probes": runtime_probes},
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
# 6. market_data_freshness_check (AST Structural Verification)
# ---------------------------------------------------------------------------


def _check_market_data_freshness(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/timing/live_paper_runner.py"
    tree, _ = _parse_ast_safe(target)
    if tree is None:
        return CheckStatus.BLOCKED, [], "live_paper_runner.py missing or unparseable", {}

    findings: list[Finding] = []
    if not _has_ast_function(tree, "_get_fresh_market_observation", class_name="LivePaperTradingRunner"):
        findings.append(
            Finding(
                rule_id="SENT-013",
                rule_name="market_data_freshness_method_missing",
                severity=Severity.CRITICAL,
                file_path="trader/timing/live_paper_runner.py",
                line_number=None,
                description="Method LivePaperTradingRunner._get_fresh_market_observation() is missing.",
                evidence="Missing AST method _get_fresh_market_observation",
                remediation="Restore _get_fresh_market_observation() with strict freshness checks.",
                test_reference="tests/intraday/test_eod_watchdog_failure_injection.py",
                is_known_historical=True,
            )
        )
    required = (
        ("NO_MARKET_OBSERVATION", "SENT-013"),
        ("SYMBOL_MISMATCH", "SENT-015"),
        ("INVALID_OBSERVED_PRICE", "SENT-013"),
        ("STALE_PREVIOUS_SESSION_OBSERVATION", "SENT-013"),
        ("FUTURE_OBSERVATION_TIMESTAMP", "SENT-014"),
        ("STALE_MARKET_OBSERVATION", "SENT-013"),
    )
    for token, rule_id in required:
        if not _has_ast_string_literal(tree, token):
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="market_data_freshness_guard_missing",
                    severity=Severity.HIGH,
                    file_path="trader/timing/live_paper_runner.py",
                    line_number=None,
                    description=f"Freshness guard `{token}` missing in _get_fresh_market_observation() AST.",
                    evidence=f"Missing AST literal: {token}",
                    remediation="Enforce strict same-session, non-future, finite-price, max-age freshness checks.",
                    test_reference="tests/intraday/test_eod_watchdog_failure_injection.py",
                    is_known_historical=True,
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        f"Verified market-data freshness AST rules ({len(findings)} findings)",
        {"ast_guards_checked": len(required) + 1},
    )


# ---------------------------------------------------------------------------
# 7. transport_security_check (AST + Runtime Behavioral Probes)
# ---------------------------------------------------------------------------


def _check_transport_security(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    target = config.repo_root / "trader/data/upstox/safety.py"
    tree, _ = _parse_ast_safe(target)
    if tree is None:
        return CheckStatus.BLOCKED, [], "trader/data/upstox/safety.py missing or unparseable", {}

    findings: list[Finding] = []
    # AST check for executable .endswith(".upstox.com") wildcard host acceptance
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "endswith"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and node.args[0].value.lower() == ".upstox.com"
        ):
            findings.append(
                Finding(
                    rule_id="SENT-019",
                    rule_name="wildcard_wss_host_allowlist_reintroduced",
                    severity=Severity.CRITICAL,
                    file_path="trader/data/upstox/safety.py",
                    line_number=getattr(node, "lineno", None),
                    description="Executable broad `.upstox.com` wildcard host check detected in safety.py AST.",
                    evidence='.endswith(".upstox.com")',
                    remediation="Use exact ALLOWED_WSS_HOST_PATHS host-to-path pairing allowlist.",
                    test_reference="tests/intraday/test_audit_security_and_hardening.py::test_p2_wss_host_path_pairings_rejected",
                    is_known_historical=True,
                )
            )

    has_follow_redirects_false = any(
        isinstance(n, ast.Call)
        and any(
            kw.arg == "follow_redirects"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value is False
            for kw in n.keywords
        )
        for n in ast.walk(tree)
    )
    ast_requirements: list[tuple[str, str, bool]] = [
        ("ALLOWED_WSS_HOST_PATHS", "SENT-019", _has_ast_constant_defined(tree, "ALLOWED_WSS_HOST_PATHS")),
        ("ALLOWED_HTTP_METHODS", "SENT-020", _has_ast_constant_defined(tree, "ALLOWED_HTTP_METHODS")),
        ("FORBIDDEN_METHOD_OVERRIDE_HEADERS", "SENT-020", _has_ast_constant_defined(tree, "FORBIDDEN_METHOD_OVERRIDE_HEADERS")),
        ("follow_redirects=False", "SENT-021", has_follow_redirects_false),
        ("REDIRECT_STATUS_CODES", "SENT-021", _has_ast_constant_defined(tree, "REDIRECT_STATUS_CODES")),
    ]
    for label, rule_id, ok in ast_requirements:
        if not ok:
            findings.append(
                Finding(
                    rule_id=rule_id,
                    rule_name="transport_security_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/data/upstox/safety.py",
                    line_number=None,
                    description=f"Required AST transport security guard `{label}` missing from safety.py.",
                    evidence=f"Missing AST guard: {label}",
                    remediation="Restore exact WSS host/path pairing, GET-only enforcement, and redirect blocking.",
                    test_reference="tests/intraday/test_audit_security_and_hardening.py",
                    is_known_historical=True,
                )
            )

    runtime_probes: dict[str, bool] = {}
    if _is_active_repo(config) and not findings:
        from trader.data.upstox.safety import (
            UpstoxSafetyViolationError,
            assert_read_only_upstox_request,
            assert_read_only_upstox_url,
        )

        def _rejects_url(url: str) -> bool:
            try:
                assert_read_only_upstox_url(url)
            except UpstoxSafetyViolationError:
                return True
            return False

        def _accepts_url(url: str) -> bool:
            try:
                assert_read_only_upstox_url(url)
                return True
            except Exception:
                return False

        def _rejects_req(method: str, url: str, headers: dict[str, str] | None = None) -> bool:
            try:
                assert_read_only_upstox_request(method, url, headers=headers)
            except UpstoxSafetyViolationError:
                return True
            return False

        runtime_probes = {
            "accepts_valid_v3_authorize": _accepts_url("https://api.upstox.com/v3/feed/market-data-feed/authorize"),
            "rejects_wildcard_wss_subdomain": _rejects_url(
                "wss://evil.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds"
            ),
            "rejects_mismatched_wss_host_path": _rejects_url(
                "wss://api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds"
            ),
            "rejects_http_post": _rejects_req("POST", "https://api.upstox.com/v2/user/profile"),
            "rejects_method_override_header": _rejects_req(
                "GET",
                "https://api.upstox.com/v2/user/profile",
                headers={"X-HTTP-Method-Override": "POST"},
            ),
        }
        for pname, ok in runtime_probes.items():
            if not ok:
                findings.append(
                    Finding(
                        rule_id="SENT-019",
                        rule_name=f"transport_runtime_probe_failed_{pname}",
                        severity=Severity.CRITICAL,
                        file_path="trader/data/upstox/safety.py",
                        line_number=None,
                        description=f"Runtime transport security probe `{pname}` failed.",
                        evidence=f"probe={pname}, passed=False",
                        remediation="Restore strict transport URL, method, and header enforcement.",
                        test_reference="tests/intraday/test_audit_security_and_hardening.py",
                        is_known_historical=True,
                    )
                )

    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return (
        status,
        findings,
        f"Verified transport AST allowlists & {len(runtime_probes)} runtime probe(s) ({len(findings)} findings)",
        {"ast_guards_checked": len(ast_requirements), "runtime_probes": runtime_probes},
    )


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
# 9. persistence_atomicity_check (AST Call Verification)
# ---------------------------------------------------------------------------


def _check_persistence_atomicity(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    findings: list[Finding] = []
    targets = (
        "trader/timing/autonomous_session_controller.py",
        "trader/timing/live_paper_runner.py",
    )
    for rel in targets:
        tree, _ = _parse_ast_safe(config.repo_root / rel)
        if tree is None:
            return CheckStatus.BLOCKED, [], f"Missing or unparseable {rel}", {}
        if not _has_ast_call(tree, "replace", obj_name="os"):
            findings.append(
                Finding(
                    rule_id="SENT-011",
                    rule_name="non_atomic_persistence",
                    severity=Severity.HIGH,
                    file_path=rel,
                    line_number=None,
                    description=f"Atomic `os.replace()` call missing in {rel} AST.",
                    evidence="os.replace() AST call not found",
                    remediation="Write to temporary file and commit atomically via os.replace().",
                    test_reference="tests/intraday/test_reconciliation_validation.py",
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Verified atomic os.replace() AST calls ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 10. recovery_integrity_check (AST Structural Verification)
# ---------------------------------------------------------------------------


def _check_recovery_integrity(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    tree, _ = _parse_ast_safe(config.repo_root / "trader/timing/live_paper_runner.py")
    if tree is None:
        return CheckStatus.BLOCKED, [], "live_paper_runner.py missing or unparseable", {}
    findings: list[Finding] = []
    ast_requirements: list[tuple[str, bool]] = [
        ("UnresolvedEODPositionError", _has_ast_class(tree, "UnresolvedEODPositionError")),
        ("_validate_and_record_reconciliation", _has_ast_function(tree, "_validate_and_record_reconciliation", class_name="LivePaperTradingRunner")),
        ("RECONCILIATION_INCOMPLETE", _has_ast_string_literal(tree, "RECONCILIATION_INCOMPLETE")),
        ("RECONCILIATION_MISMATCH", _has_ast_string_literal(tree, "RECONCILIATION_MISMATCH")),
        ("RECONCILIATION_ARCHIVE_FAILED", _has_ast_string_literal(tree, "RECONCILIATION_ARCHIVE_FAILED")),
        ("RECONCILIATION_AUDIT_PERSISTENCE_FAILED", _has_ast_string_literal(tree, "RECONCILIATION_AUDIT_PERSISTENCE_FAILED")),
    ]
    for tok, ok in ast_requirements:
        if not ok:
            findings.append(
                Finding(
                    rule_id="SENT-010",
                    rule_name="recovery_integrity_guard_missing",
                    severity=Severity.CRITICAL,
                    file_path="trader/timing/live_paper_runner.py",
                    line_number=None,
                    description=f"Recovery integrity AST guard `{tok}` missing.",
                    evidence=f"Missing AST guard: {tok}",
                    remediation="Preserve fail-closed startup recovery and atomic reconciliation audit.",
                    test_reference="tests/intraday/test_reconciliation_validation.py",
                    is_known_historical=True,
                )
            )
    status = CheckStatus.FAIL if findings else CheckStatus.PASS
    return status, findings, f"Verified fail-closed recovery AST integrity ({len(findings)} findings)", {}


# ---------------------------------------------------------------------------
# 11. regression_test_coverage_check (AUD-002: AST + Real Pytest Collection & Execution)
# ---------------------------------------------------------------------------


def _parse_pytest_counts(output: str) -> dict[str, int]:
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    summary_line = ""
    for line in reversed(output.splitlines()):
        if any(k in line for k in ("passed", "failed", "skipped", "error")):
            summary_line = line
            break
    for key, pat in (
        ("passed", r"(\d+)\s+passed"),
        ("failed", r"(\d+)\s+failed"),
        ("skipped", r"(\d+)\s+skipped"),
        ("errors", r"(\d+)\s+errors?"),
    ):
        m = re.search(pat, summary_line)
        if m:
            counts[key] = int(m.group(1))
    return counts


def _build_pytest_env(repo_root: Path) -> dict[str, str]:
    env = dict(os.environ)
    paths = [str(repo_root)]
    if str(_ACTIVE_REPO_ROOT) not in paths:
        paths.append(str(_ACTIVE_REPO_ROOT))
    existing = env.get("PYTHONPATH", "")
    if existing:
        paths.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def _check_regression_test_coverage(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    """Verify catalogue regression tests via AST, real pytest collection, and optional execution (AUD-002)."""
    findings: list[Finding] = []
    missing_tests: list[str] = []
    unique_files: list[str] = []
    active_rules = [r for r in HISTORICAL_REGRESSION_CATALOGUE if r.deprecated_reason is None]

    # Step 1: AST verification (never fooled by comments or strings)
    parsed_cache: dict[str, tuple[ast.AST | None, str | None]] = {}
    for rule in active_rules:
        if rule.test_file not in unique_files:
            unique_files.append(rule.test_file)
        if rule.test_file not in parsed_cache:
            parsed_cache[rule.test_file] = _parse_ast_safe(config.repo_root / rule.test_file)
        tree, err = parsed_cache[rule.test_file]
        if tree is None or not _has_ast_function(tree, rule.test_name):
            missing_tests.append(f"{rule.rule_id}:{rule.test_file}::{rule.test_name}")
            detail = (
                f"Syntax error or unreadable file ({err})"
                if tree is None and err
                else f"AST function `def {rule.test_name}` not found in {rule.test_file}"
            )
            findings.append(
                Finding(
                    rule_id=rule.rule_id,
                    rule_name="missing_historical_regression_test",
                    severity=Severity.HIGH,
                    file_path=rule.test_file,
                    line_number=None,
                    description=f"Mandatory regression test `{rule.test_name}` for {rule.rule_id} ({rule.title}) is missing.",
                    evidence=detail,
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
            {
                "catalogue_rules": len(active_rules),
                "missing_tests": missing_tests,
                "collection_executed": False,
                "pytest_executed": False,
            },
        )

    # Step 2: Real pytest collection verification (proves every catalogued node ID is actually collected)
    pytest_env = _build_pytest_env(config.repo_root)
    collect_cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q", *unique_files]
    try:
        collect_proc = subprocess.run(
            collect_cmd,
            cwd=str(config.repo_root),
            env=pytest_env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return (
            CheckStatus.BLOCKED,
            [
                Finding(
                    rule_id="AUD-002",
                    rule_name="pytest_collection_execution_blocked",
                    severity=Severity.MEDIUM,
                    file_path="tests/intraday/",
                    line_number=None,
                    description=f"Pytest collection could not execute: {type(exc).__name__}.",
                    evidence=type(exc).__name__,
                    remediation="Ensure pytest is installed and runnable in the environment.",
                    test_reference="tests/intraday/test_audit_sentinel.py",
                )
            ],
            f"BLOCKED: pytest collection failed to execute ({type(exc).__name__})",
            {"collection_executed": False, "pytest_executed": False},
        )

    collect_stdout = collect_proc.stdout or ""
    collect_stderr = collect_proc.stderr or ""
    collected_nodes: set[str] = set()
    for raw_line in collect_stdout.splitlines():
        line = raw_line.strip()
        if "::" in line and not line.startswith(("=", "-", "ERROR", "WARNING")):
            collected_nodes.add(line)

    evidence: dict[str, Any] = {
        "catalogue_rules": len(active_rules),
        "test_files_verified": unique_files,
        "collection_executed": True,
        "collection_exit_code": collect_proc.returncode,
        "collected_node_ids_count": len(collected_nodes),
        "verified_catalogue_nodes": [],
        "uncollected_catalogue_nodes": [],
        "pytest_executed": False,
    }

    if collect_proc.returncode != 0:
        tail = (collect_stdout + "\n" + collect_stderr).strip().splitlines()[-8:]
        evidence["collection_tail"] = tail
        findings.append(
            Finding(
                rule_id="AUD-002",
                rule_name="regression_test_collection_failed",
                severity=Severity.CRITICAL,
                file_path="tests/intraday/",
                line_number=None,
                description=f"Pytest collection failed with exit code {collect_proc.returncode}; tests cannot be trusted.",
                evidence=" | ".join(tail),
                remediation="Fix import/syntax/collection errors in regression test files.",
                test_reference=" ".join(unique_files),
                is_known_historical=True,
            )
        )
        return CheckStatus.FAIL, findings, "Regression test collection FAILED", evidence

    verified_nodes: list[str] = []
    uncollected_nodes: list[str] = []
    for rule in active_rules:
        expected_node = f"{rule.test_file}::{rule.test_name}"
        matched = any(
            node == expected_node
            or node.startswith(f"{expected_node}[")
            or node.endswith(f"::{rule.test_name}")
            or f"::{rule.test_name}[" in node
            for node in collected_nodes
            if node.startswith(f"{rule.test_file}::")
        )
        if matched:
            verified_nodes.append(expected_node)
        else:
            uncollected_nodes.append(expected_node)
            findings.append(
                Finding(
                    rule_id=rule.rule_id,
                    rule_name="uncollected_historical_regression_test",
                    severity=Severity.CRITICAL,
                    file_path=rule.test_file,
                    line_number=None,
                    description=(
                        f"Regression test `{expected_node}` exists in AST/source but was NOT collected by pytest."
                    ),
                    evidence=f"Uncollected node ID: {expected_node}",
                    remediation="Ensure the test is collectable by pytest (not gated out, renamed, or shadowed).",
                    test_reference=expected_node,
                    is_known_historical=True,
                )
            )

    evidence["verified_catalogue_nodes"] = verified_nodes
    evidence["uncollected_catalogue_nodes"] = uncollected_nodes
    if findings:
        return (
            CheckStatus.FAIL,
            findings,
            f"{len(uncollected_nodes)} catalogued regression test(s) NOT collected by pytest",
            evidence,
        )

    # Step 3: Mandatory execution (when requested) or fail-closed BLOCKED when evidence is required
    if config.run_pytest_regression:
        cmd = [sys.executable, "-m", "pytest", "-q", *unique_files]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(config.repo_root),
                env=pytest_env,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return (
                CheckStatus.BLOCKED,
                [
                    Finding(
                        rule_id="AUD-002",
                        rule_name="regression_replay_execution_blocked",
                        severity=Severity.MEDIUM,
                        file_path="tests/intraday/",
                        line_number=None,
                        description=f"Regression pytest execution failed to run: {type(exc).__name__}.",
                        evidence=type(exc).__name__,
                        remediation="Resolve pytest execution error/timeout and re-run.",
                        test_reference=" ".join(unique_files),
                    )
                ],
                f"BLOCKED: regression pytest execution error ({type(exc).__name__})",
                evidence,
            )

        combined_out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        counts = _parse_pytest_counts(combined_out)
        evidence["pytest_executed"] = True
        evidence["pytest_exit_code"] = proc.returncode
        evidence["tests_passed"] = counts["passed"]
        evidence["tests_failed"] = counts["failed"]
        evidence["tests_skipped"] = counts["skipped"]
        evidence["tests_errors"] = counts["errors"]
        evidence["pytest_tail"] = combined_out.strip().splitlines()[-6:]

        if proc.returncode != 0 or counts["passed"] == 0:
            findings.append(
                Finding(
                    rule_id="SENT-REG-FAIL",
                    rule_name="regression_replay_failed",
                    severity=Severity.CRITICAL,
                    file_path="tests/intraday/",
                    line_number=None,
                    description=(
                        f"Historical regression replay exited with code {proc.returncode} "
                        f"(passed={counts['passed']}, failed={counts['failed']}, errors={counts['errors']})."
                    ),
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
                    severity=Severity.MEDIUM,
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

    exec_note = (
        f"; executed passed={evidence.get('tests_passed', 0)} skipped={evidence.get('tests_skipped', 0)}"
        if evidence["pytest_executed"]
        else "; collection-only verified"
    )
    return (
        CheckStatus.PASS,
        [],
        f"Collected & verified all {len(active_rules)} historical regression rules ({len(collected_nodes)} pytest nodes{exec_note})",
        evidence,
    )


# ---------------------------------------------------------------------------
# 12. workflow_integrity_check (AUD-005: Permissions, Triggers, Secrets, Retention, Safety)
# ---------------------------------------------------------------------------


def _check_workflow_integrity(config: SentinelConfig) -> tuple[CheckStatus, list[Finding], str, dict[str, Any]]:
    wf_dir = config.repo_root / ".github/workflows"
    if not wf_dir.exists():
        return CheckStatus.PASS, [], "No .github/workflows directory in fixture", {"workflows_scanned": 0}

    findings: list[Finding] = []
    wf_files = sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml")))
    scanned = 0
    unsafe_live_re = re.compile(
        r"^\s*(?:export\s+)?(LIVE_TRADING_ENABLED|LIVE_ORDERS_ENABLED)\s*[:=]\s*['\"]?true['\"]?\b",
        re.IGNORECASE,
    )
    unsafe_readonly_re = re.compile(
        r"^\s*(?:export\s+)?READ_ONLY_MODE\s*[:=]\s*['\"]?(?:false|0|no|off)['\"]?\b",
        re.IGNORECASE,
    )
    unsafe_mode_re = re.compile(
        r"^\s*(?:export\s+)?TRADING_MODE\s*[:=]\s*['\"]?(?:LIVE|REAL)['\"]?\b",
        re.IGNORECASE,
    )
    write_perm_re = re.compile(
        r"^\s*(?:contents|pull-requests|actions|packages|deployments|security-events|id-token)\s*:\s*write\b|^\s*permissions\s*:\s*write-all\b",
        re.IGNORECASE,
    )
    auto_merge_re = re.compile(r"\bgh\s+pr\s+merge\b|--auto\b.*merge|enable-auto-merge", re.IGNORECASE)
    direct_push_main_re = re.compile(r"\bgit\s+push\b[^\n]*\b(?:origin\s+)?main\b", re.IGNORECASE)

    for wf in wf_files:
        scanned += 1
        src = _read_text_safe(wf) or ""
        rel = wf.relative_to(config.repo_root).as_posix()
        lines = src.splitlines()
        has_permissions = False
        has_pr_trigger = False

        for lineno, line in enumerate(lines, start=1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            if re.match(r"^\s*permissions\s*:", line):
                has_permissions = True
            if re.match(r"^\s*pull_request\s*:", line):
                has_pr_trigger = True

            if unsafe_live_re.search(line) or unsafe_readonly_re.search(line) or unsafe_mode_re.search(line):
                findings.append(
                    Finding(
                        rule_id="SENT-WF-001",
                        rule_name="workflow_enables_live_trading",
                        severity=Severity.CRITICAL,
                        file_path=rel,
                        line_number=lineno,
                        description=f"Workflow {rel} weakens paper-only or read-only safety flags.",
                        evidence=stripped,
                        remediation="Enforce TRADING_MODE=PAPER, LIVE_ORDERS_ENABLED=false, LIVE_TRADING_ENABLED=false, READ_ONLY_MODE=true.",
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
            if write_perm_re.search(line):
                findings.append(
                    Finding(
                        rule_id="SENT-WF-003",
                        rule_name="workflow_excessive_write_permissions",
                        severity=Severity.HIGH,
                        file_path=rel,
                        line_number=lineno,
                        description=f"Workflow {rel} requests write permissions (`{stripped}`).",
                        evidence=stripped,
                        remediation="Restrict workflow permissions to minimum read-only (`contents: read`).",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                    )
                )
            if auto_merge_re.search(line):
                findings.append(
                    Finding(
                        rule_id="SENT-WF-004",
                        rule_name="workflow_auto_merge_prohibited",
                        severity=Severity.HIGH,
                        file_path=rel,
                        line_number=lineno,
                        description=f"Workflow {rel} contains prohibited auto-merge command.",
                        evidence=stripped,
                        remediation="Remove auto-merge; human approval is required for merging.",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                    )
                )
            if direct_push_main_re.search(line):
                findings.append(
                    Finding(
                        rule_id="SENT-WF-005",
                        rule_name="workflow_direct_push_to_main",
                        severity=Severity.HIGH,
                        file_path=rel,
                        line_number=lineno,
                        description=f"Workflow {rel} pushes directly to `main`.",
                        evidence=stripped,
                        remediation="Never push directly to main from CI workflows; upload artifacts instead.",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                    )
                )
            if has_pr_trigger and "secrets." in line and "secrets.GITHUB_TOKEN" not in line:
                findings.append(
                    Finding(
                        rule_id="SENT-WF-006",
                        rule_name="workflow_pr_uses_secrets",
                        severity=Severity.HIGH,
                        file_path=rel,
                        line_number=lineno,
                        description=f"Pull-request workflow {rel} references repository secrets.",
                        evidence=stripped,
                        remediation="Never pass broker/API secrets to untrusted pull_request workflows.",
                        test_reference="tests/intraday/test_audit_sentinel.py",
                    )
                )
            if "actions/upload-artifact" in line:
                # Look ahead within the next 10 lines of the same step for retention-days
                block = "\n".join(lines[lineno : min(len(lines), lineno + 10)])
                if "retention-days:" not in block:
                    findings.append(
                        Finding(
                            rule_id="SENT-WF-007",
                            rule_name="workflow_artifact_missing_retention_days",
                            severity=Severity.MEDIUM,
                            file_path=rel,
                            line_number=lineno,
                            description=f"Workflow {rel} uploads artifacts without explicit `retention-days`.",
                            evidence=stripped,
                            remediation="Specify bounded `retention-days` (e.g. 14 or 30) on every upload-artifact step.",
                            test_reference="tests/intraday/test_audit_sentinel.py",
                        )
                    )

        if not has_permissions:
            findings.append(
                Finding(
                    rule_id="SENT-WF-003",
                    rule_name="workflow_missing_explicit_permissions",
                    severity=Severity.HIGH,
                    file_path=rel,
                    line_number=1,
                    description=f"Workflow {rel} lacks an explicit top-level `permissions:` block.",
                    evidence="Missing permissions block",
                    remediation="Add explicit `permissions: contents: read`.",
                    test_reference="tests/intraday/test_audit_sentinel.py",
                )
            )

    status = CheckStatus.FAIL if any(f.severity in (Severity.CRITICAL, Severity.HIGH) for f in findings) else CheckStatus.PASS
    return (
        status,
        findings,
        f"Audited {scanned} GitHub Actions workflow(s) ({len(findings)} findings)",
        {"workflows_scanned": scanned},
    )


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
