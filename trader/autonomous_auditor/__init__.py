"""BharatAlpha Permanent Autonomous Audit, Root-Cause, Remediation & Independent Verification Agent."""

from .code_auditor import CodeAuditor
from .config import (
    AUTO_MERGE_ALLOWED,
    AuditorConfig,
    AuditorConfigError,
    AuditorSafetyViolationError,
    DIRECT_PUSH_TO_MAIN_ALLOWED,
    LIVE_ORDERS_ENABLED,
    LIVE_TRADING_ENABLED,
    MAX_REMEDIATION_CYCLES_HARD_LIMIT,
    READ_ONLY_MODE,
    TRADING_MODE,
    assert_auditor_safety_invariants,
    assert_not_protected_branch,
    is_path_in_permitted_remediation_scope,
    is_protected_trading_path,
    validate_remediation_path,
)
from .evidence import (
    REQUIRED_EVIDENCE_FILES,
    redact_payload,
    redact_sensitive_text,
    utc_now_iso,
    write_evidence_package,
)
from .github_integration import ReadOnlyGitHubClient
from .independent_verifier import IndependentVerifier
from .log_investigator import LogInvestigator
from .models import (
    AuditFinding,
    AuditorMode,
    AutonomousAuditBundle,
    ConfidenceLevel,
    DomainReadiness,
    EvidenceBasis,
    FindingSeverity,
    LocalLogSourceEvidence,
    LogInvestigationReport,
    MutationProbeResult,
    PytestExecutionEvidence,
    ReadinessDecision,
    ReadinessVerdict,
    RemediationAttempt,
    RemediationRecord,
    RemediationStatus,
    ReproductionEvidence,
    RootCauseCategory,
    RootCauseRecord,
    VerificationReport,
    WorkflowRunEvidence,
)
from .orchestrator import AutonomousAuditOrchestrator
from .readiness import ReadinessAssessor
from .remediation import (
    HandlerRegistryError,
    RemediationEngineer,
    RemediationHandlerSpec,
    SafeHandlerRegistry,
    build_default_handler_registry,
)
from .reporting import render_audit_markdown
from .root_cause import RootCauseAnalyst


def __getattr__(name: str):
    if name in ("main", "verdict_to_exit_code"):
        from . import cli

        return getattr(cli, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AUTO_MERGE_ALLOWED",
    "AuditFinding",
    "AuditorConfig",
    "AuditorConfigError",
    "AuditorMode",
    "AuditorSafetyViolationError",
    "AutonomousAuditBundle",
    "AutonomousAuditOrchestrator",
    "CodeAuditor",
    "ConfidenceLevel",
    "DIRECT_PUSH_TO_MAIN_ALLOWED",
    "DomainReadiness",
    "EvidenceBasis",
    "FindingSeverity",
    "HandlerRegistryError",
    "IndependentVerifier",
    "LIVE_ORDERS_ENABLED",
    "LIVE_TRADING_ENABLED",
    "LocalLogSourceEvidence",
    "LogInvestigationReport",
    "LogInvestigator",
    "MAX_REMEDIATION_CYCLES_HARD_LIMIT",
    "MutationProbeResult",
    "PytestExecutionEvidence",
    "READ_ONLY_MODE",
    "REQUIRED_EVIDENCE_FILES",
    "ReadOnlyGitHubClient",
    "ReadinessAssessor",
    "ReadinessDecision",
    "ReadinessVerdict",
    "RemediationAttempt",
    "RemediationEngineer",
    "RemediationHandlerSpec",
    "RemediationRecord",
    "RemediationStatus",
    "ReproductionEvidence",
    "RootCauseAnalyst",
    "RootCauseCategory",
    "RootCauseRecord",
    "SafeHandlerRegistry",
    "TRADING_MODE",
    "VerificationReport",
    "WorkflowRunEvidence",
    "assert_auditor_safety_invariants",
    "assert_not_protected_branch",
    "build_default_handler_registry",
    "is_path_in_permitted_remediation_scope",
    "is_protected_trading_path",
    "main",
    "redact_payload",
    "redact_sensitive_text",
    "render_audit_markdown",
    "utc_now_iso",
    "validate_remediation_path",
    "verdict_to_exit_code",
    "write_evidence_package",
]
