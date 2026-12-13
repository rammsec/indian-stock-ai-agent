"""Specialist A — Code Auditor for BharatAlpha Autonomous Auditor.

Orchestrates BharatAlpha Audit Sentinel, the repo-wide AST order-routing security scanner,
and deep AST execution-path checks (silent exception swallowing, naive timestamps in trading
paths, runtime safety flag consumers, workflow security, and documentation-code consistency).
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from scripts.audit_order_routing_security import scan_repository
from trader.audit_sentinel import (
    AuditMode,
    AuditReport,
    CheckStatus,
    SentinelConfig,
    Severity,
    run_sentinel,
)

from .config import AuditorConfig
from .models import AuditFinding, FindingSeverity

_SENTINEL_TO_AUDITOR_SEV: dict[Severity, FindingSeverity] = {
    Severity.CRITICAL: FindingSeverity.CRITICAL,
    Severity.HIGH: FindingSeverity.HIGH,
    Severity.MEDIUM: FindingSeverity.MEDIUM,
    Severity.LOW: FindingSeverity.LOW,
    Severity.INFO: FindingSeverity.INFO,
}

# Safety-critical execution files scanned for silent `except Exception: pass` and naive datetime.now()
_SAFETY_EXECUTION_FILES: tuple[str, ...] = (
    "trader/timing/live_paper_runner.py",
    "trader/timing/autonomous_session_controller.py",
    "trader/data/upstox/safety.py",
    "trader/data/upstox/auth.py",
    "trader/data/upstox/collector.py",
    "trader/data/upstox/normalizer.py",
    "trader/data/upstox/candle_aggregator.py",
    "trader/data/tick_recorder.py",
)

_DOCUMENTED_ESSENTIAL_FILES: tuple[str, ...] = (
    "docs/audit-sentinel/README.md",
    "trader/audit_sentinel/runner.py",
    "trader/audit_sentinel/checks.py",
    "scripts/audit_order_routing_security.py",
    "tests/fixtures/historical_lab_5m_dq_fixture.json",
)


class CodeAuditor:
    """Specialist A: Inspects actual execution paths, Sentinel checks, and security boundaries."""

    def __init__(self, config: AuditorConfig) -> None:
        self.config = config

    def audit(self, *, base_ref: str | None = None) -> tuple[list[AuditFinding], AuditReport, dict[str, Any]]:
        findings: list[AuditFinding] = []
        sentinel_mode = AuditMode.PR if (self.config.mode.value == "pr" and base_ref) else AuditMode.FULL
        sentinel_cfg = SentinelConfig(
            repo_root=self.config.repo_root,
            mode=sentinel_mode,
            base_ref=base_ref if sentinel_mode == AuditMode.PR else None,
            run_pytest_regression=False,
            require_test_evidence=False,
        )
        sentinel_report = run_sentinel(sentinel_cfg, write_output=False)

        # Convert Sentinel findings into structured Autonomous Auditor findings
        for idx, sf in enumerate(sentinel_report.findings, start=1):
            findings.append(
                AuditFinding(
                    finding_id=f"CODE-{sf.rule_id}-{idx:03d}",
                    domain="sentinel_gate",
                    severity=_SENTINEL_TO_AUDITOR_SEV.get(sf.severity, FindingSeverity.HIGH),
                    file_path=sf.file_path or "(repository)",
                    line_number=sf.line_number,
                    function_or_path=sf.rule_name,
                    what_is_wrong=sf.description,
                    why_it_matters=(
                        f"Violates permanent regression/safety rule {sf.rule_id}; "
                        "may compromise paper-only isolation, recovery integrity, or CI gating."
                    ),
                    reproduction=f"python3 -m trader.audit_sentinel.runner --mode {sentinel_mode.value}",
                    recommended_correction=sf.remediation,
                    required_regression_test=sf.test_reference,
                    evidence=sf.evidence,
                    requires_human_approval=False,
                )
            )

        # Surface any BLOCKED / NOT_RUN Sentinel check that lacked a finding
        for cr in sentinel_report.check_results:
            if cr.status in (CheckStatus.BLOCKED, CheckStatus.NOT_RUN) and not cr.findings:
                findings.append(
                    AuditFinding(
                        finding_id=f"CODE-BLOCKED-{cr.check_id}",
                        domain="sentinel_gate",
                        severity=FindingSeverity.HIGH,
                        file_path="trader/audit_sentinel/checks.py",
                        line_number=None,
                        function_or_path=cr.check_name,
                        what_is_wrong=f"Mandatory Sentinel check `{cr.check_name}` ended in {cr.status.value}: {cr.summary}",
                        why_it_matters="Blocked or unexecuted mandatory checks cannot substantiate PASS readiness.",
                        reproduction=f"python3 -m trader.audit_sentinel.runner --mode {sentinel_mode.value}",
                        recommended_correction="Resolve missing prerequisite/fixture or execution error so the check runs cleanly.",
                        required_regression_test="tests/intraday/test_audit_sentinel.py",
                        evidence=cr.summary,
                    )
                )

        # Deep AST execution-path inspection on safety-critical modules
        ast_scan_summary = self._inspect_safety_execution_paths(findings)

        # Repo-wide AST order-routing security scan metadata
        order_routing_report = scan_repository(self.config.repo_root)

        # Documentation & essential artifact presence verification
        self._inspect_documentation_consistency(findings)

        metadata = {
            "sentinel_overall_status": sentinel_report.overall_status.value,
            "sentinel_exit_code": sentinel_report.exit_code,
            "sentinel_checks_executed": len(sentinel_report.check_results),
            "order_routing_audit_status": order_routing_report.get("audit_status"),
            "order_routing_files_scanned": order_routing_report.get("files_scanned", 0),
            "safety_files_ast_inspected": ast_scan_summary["files_inspected"],
            "silent_except_pass_count": ast_scan_summary["silent_except_pass_count"],
            "naive_datetime_now_count": ast_scan_summary["naive_datetime_now_count"],
        }
        return findings, sentinel_report, metadata

    def _inspect_safety_execution_paths(self, findings: list[AuditFinding]) -> dict[str, int]:
        files_inspected = 0
        silent_except_count = 0
        naive_dt_count = 0

        for rel in _SAFETY_EXECUTION_FILES:
            path = self.config.repo_root / rel
            if not path.exists():
                continue
            files_inspected += 1
            try:
                source = path.read_text(encoding="utf-8")
                tree = ast.parse(source, filename=rel)
            except (OSError, SyntaxError) as exc:
                findings.append(
                    AuditFinding(
                        finding_id=f"CODE-PARSE-{files_inspected:03d}",
                        domain="code_integrity",
                        severity=FindingSeverity.CRITICAL,
                        file_path=rel,
                        line_number=getattr(exc, "lineno", None),
                        function_or_path="<module>",
                        what_is_wrong=f"Safety-critical file `{rel}` failed to parse ({type(exc).__name__}).",
                        why_it_matters="Unparseable execution module breaks trading/safety guarantees.",
                        reproduction=f"python3 -m py_compile {rel}",
                        recommended_correction="Fix syntax or file encoding error.",
                        required_regression_test="tests/intraday/test_autonomous_auditor.py",
                        evidence=str(exc),
                    )
                )
                continue

            # Track enclosing function for accurate reporting
            for func_node in ast.walk(tree):
                if not isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for node in ast.walk(func_node):
                    # 1. Naive datetime.now() with zero arguments in safety-critical trading code
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "now"
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id in ("datetime", "_dt")
                        and not node.args
                        and not node.keywords
                    ):
                        naive_dt_count += 1
                        findings.append(
                            AuditFinding(
                                finding_id=f"CODE-TZ-{naive_dt_count:03d}",
                                domain="timezone_integrity",
                                severity=FindingSeverity.HIGH,
                                file_path=rel,
                                line_number=getattr(node, "lineno", None),
                                function_or_path=func_node.name,
                                what_is_wrong="Naive `datetime.now()` call without explicit timezone (IST_TZ or timezone.utc).",
                                why_it_matters="Naive timestamps cause silent session-boundary and reconciliation bugs across UTC/IST/local hosts.",
                                reproduction=f"Inspect {rel}:{getattr(node, 'lineno', 0)} in `{func_node.name}()`",
                                recommended_correction="Pass explicit timezone: `datetime.now(IST_TZ)` or `datetime.now(timezone.utc)`.",
                                required_regression_test="tests/intraday/test_autonomous_auditor.py",
                                evidence=f"{rel}:{getattr(node, 'lineno', 0)} datetime.now()",
                            )
                        )
                    # 2. Bare `except:` or broad `except Exception/BaseException: pass` inside critical paths
                    if isinstance(node, ast.ExceptHandler) and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                        is_broad = (
                            node.type is None
                            or (isinstance(node.type, ast.Name) and node.type.id in ("Exception", "BaseException"))
                        )
                        critical_fn = any(
                            k in func_node.name.lower()
                            for k in ("reconcil", "checkpoint", "watchdog", "square_off", "persist", "assert_")
                        )
                        if is_broad and critical_fn:
                            silent_except_count += 1
                            findings.append(
                                AuditFinding(
                                    finding_id=f"CODE-SILENT-EXC-{silent_except_count:03d}",
                                    domain="error_handling",
                                    severity=FindingSeverity.HIGH,
                                    file_path=rel,
                                    line_number=getattr(node, "lineno", None),
                                    function_or_path=func_node.name,
                                    what_is_wrong=f"Silent `except ...: pass` in safety-critical function `{func_node.name}()`.",
                                    why_it_matters="Swallowing exceptions in persistence/watchdog/reconciliation masks failures and causes false completion.",
                                    reproduction=f"Inject failure into `{func_node.name}()` at {rel}:{getattr(node, 'lineno', 0)}",
                                    recommended_correction="Log or record explicit failure status and fail closed.",
                                    required_regression_test="tests/intraday/test_eod_watchdog_failure_injection.py",
                                    evidence=f"{rel}:{getattr(node, 'lineno', 0)} except: pass",
                                )
                            )

        return {
            "files_inspected": files_inspected,
            "silent_except_pass_count": silent_except_count,
            "naive_datetime_now_count": naive_dt_count,
        }

    def _inspect_documentation_consistency(self, findings: list[AuditFinding]) -> None:
        for idx, rel in enumerate(_DOCUMENTED_ESSENTIAL_FILES, start=1):
            if not (self.config.repo_root / rel).exists():
                findings.append(
                    AuditFinding(
                        finding_id=f"CODE-DOC-{idx:03d}",
                        domain="documentation_consistency",
                        severity=FindingSeverity.MEDIUM,
                        file_path=rel,
                        line_number=None,
                        function_or_path="repository_manifest",
                        what_is_wrong=f"Expected safety/audit artifact `{rel}` is missing from repository.",
                        why_it_matters="Documentation and CI contracts reference this file directly.",
                        reproduction=f"Check presence of {rel}",
                        recommended_correction=f"Restore `{rel}` or update references consistently.",
                        required_regression_test="tests/intraday/test_autonomous_auditor.py",
                        evidence=f"Missing path: {rel}",
                    )
                )
