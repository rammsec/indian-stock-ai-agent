"""Core data models, severities, statuses, and exit codes for BharatAlpha Audit Sentinel."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Final

EXIT_PASS: Final[int] = 0
EXIT_FAIL: Final[int] = 1
EXIT_BLOCKED: Final[int] = 2
EXIT_CONFIG_OR_EXEC_ERROR: Final[int] = 3


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class CheckStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    NOT_RUN = "NOT_RUN"


class AuditMode(str, Enum):
    PR = "pr"
    FULL = "full"
    REGRESSION = "regression"
    SCHEDULED = "scheduled"
    LOCAL = "local"


class GitDiffStatus(str, Enum):
    SUCCESS_WITH_CHANGES = "SUCCESS_WITH_CHANGES"
    SUCCESS_EMPTY_DIFF = "SUCCESS_EMPTY_DIFF"
    BLOCKED_INVALID_BASE = "BLOCKED_INVALID_BASE"
    BLOCKED_MISSING_HEAD = "BLOCKED_MISSING_HEAD"
    BLOCKED_GIT_EXECUTION = "BLOCKED_GIT_EXECUTION"
    BLOCKED_DIFF_FAILURE = "BLOCKED_DIFF_FAILURE"


@dataclass(frozen=True)
class GitDiffResult:
    status: GitDiffStatus
    changed_files: tuple[str, ...] = ()
    base_ref: str | None = None
    base_sha: str | None = None
    head_sha: str | None = None
    error_detail: str | None = None
    exit_code: int | None = None

    @property
    def is_blocked(self) -> bool:
        return self.status not in (
            GitDiffStatus.SUCCESS_WITH_CHANGES,
            GitDiffStatus.SUCCESS_EMPTY_DIFF,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "is_blocked": self.is_blocked,
            "changed_files_count": len(self.changed_files),
            "changed_files": list(self.changed_files),
            "base_ref": self.base_ref,
            "base_sha": self.base_sha,
            "head_sha": self.head_sha,
            "error_detail": self.error_detail,
            "exit_code": self.exit_code,
        }


class SentinelConfigError(ValueError):
    """Raised when Sentinel configuration is invalid (exit code 3)."""


class SentinelReportError(RuntimeError):
    """Raised when Sentinel report generation fails or receives malformed input."""


@dataclass(frozen=True)
class Finding:
    rule_id: str
    rule_name: str
    severity: Severity
    file_path: str
    line_number: int | None
    description: str
    evidence: str
    remediation: str
    test_reference: str
    is_known_historical: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "severity": self.severity.value,
            "file_path": self.file_path,
            "line_number": self.line_number,
            "description": self.description,
            "evidence": self.evidence,
            "remediation": self.remediation,
            "test_reference": self.test_reference,
            "is_known_historical": self.is_known_historical,
        }


@dataclass
class CheckResult:
    check_id: str
    check_name: str
    status: CheckStatus
    mandatory: bool = True
    findings: list[Finding] = field(default_factory=list)
    summary: str = ""
    duration_ms: float = 0.0
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "check_name": self.check_name,
            "status": self.status.value,
            "mandatory": self.mandatory,
            "summary": self.summary,
            "duration_ms": round(self.duration_ms, 2),
            "findings_count": len(self.findings),
            "findings": [f.to_dict() for f in self.findings],
            "evidence": self.evidence,
        }


@dataclass
class AuditReport:
    run_id: str
    commit_sha: str
    base_sha: str | None
    timestamp_ist: str
    mode: str
    overall_status: CheckStatus
    exit_code: int
    check_results: list[CheckResult]
    test_results: dict[str, Any] = field(default_factory=dict)
    changed_files: list[str] = field(default_factory=list)
    limitations: str = (
        "BharatAlpha Audit Sentinel provides deterministic static, structural, and regression "
        "verification; it does not replace human security review or live market-hours validation."
    )
    schema_version: str = "bharatalpha_audit_sentinel_report_v1"

    @property
    def findings(self) -> list[Finding]:
        out: list[Finding] = []
        for cr in self.check_results:
            out.extend(cr.findings)
        return out

    def to_dict(self) -> dict[str, Any]:
        rules_executed = len(self.check_results)
        rules_passed = sum(1 for c in self.check_results if c.status == CheckStatus.PASS)
        rules_failed = sum(1 for c in self.check_results if c.status == CheckStatus.FAIL)
        rules_blocked = sum(1 for c in self.check_results if c.status == CheckStatus.BLOCKED)
        rules_not_run = sum(1 for c in self.check_results if c.status == CheckStatus.NOT_RUN)
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "commit_sha": self.commit_sha,
            "base_sha": self.base_sha,
            "timestamp_ist": self.timestamp_ist,
            "mode": self.mode,
            "overall_status": self.overall_status.value,
            "exit_code": self.exit_code,
            "rules_executed": rules_executed,
            "rules_passed": rules_passed,
            "rules_failed": rules_failed,
            "rules_blocked": rules_blocked,
            "rules_not_run": rules_not_run,
            "changed_files": list(self.changed_files),
            "findings": [f.to_dict() for f in self.findings],
            "check_results": [c.to_dict() for c in self.check_results],
            "test_results": self.test_results,
            "limitations": self.limitations,
        }
