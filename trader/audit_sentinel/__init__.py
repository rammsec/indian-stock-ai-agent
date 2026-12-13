"""BharatAlpha Audit Sentinel — Permanent Independent Regression-Prevention Agent."""

from .catalogue import HISTORICAL_REGRESSION_CATALOGUE, HistoricalRegressionRule
from .config import SentinelConfig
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
from .reporting import redact_report_text, render_markdown_report, write_reports


def __getattr__(name: str):
    if name in ("evaluate_overall_outcome", "identify_safety_sensitive_changes", "run_sentinel"):
        from . import runner

        return getattr(runner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AuditMode",
    "AuditReport",
    "CheckResult",
    "CheckStatus",
    "EXIT_BLOCKED",
    "EXIT_CONFIG_OR_EXEC_ERROR",
    "EXIT_FAIL",
    "EXIT_PASS",
    "Finding",
    "GitDiffResult",
    "GitDiffStatus",
    "HISTORICAL_REGRESSION_CATALOGUE",
    "HistoricalRegressionRule",
    "SentinelConfig",
    "SentinelConfigError",
    "SentinelReportError",
    "Severity",
    "evaluate_overall_outcome",
    "identify_safety_sensitive_changes",
    "redact_report_text",
    "render_markdown_report",
    "run_sentinel",
    "write_reports",
]
