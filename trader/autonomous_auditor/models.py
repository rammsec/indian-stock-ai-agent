"""Data models, enums, and structured schemas for the BharatAlpha Autonomous Auditor."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AuditorMode(str, Enum):
    PR = "pr"
    FULL = "full"
    LOGS = "logs"
    REMEDIATE = "remediate"
    VERIFY = "verify"
    READINESS = "readiness"


class ReadinessVerdict(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    CONDITIONAL = "CONDITIONAL"


class FindingSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class RootCauseCategory(str, Enum):
    IMPLEMENTATION_DEFECT = "implementation_defect"
    INCORRECT_TEST_EXPECTATION = "incorrect_test_expectation"
    NONDETERMINISTIC_EXTERNAL_DEPENDENCY = "nondeterministic_external_dependency"
    DATA_CORRUPTION = "data_corruption"
    MISSING_VALIDATION = "missing_validation"
    ENVIRONMENT_CONFIG_DEFECT = "environment_config_defect"
    TIMING_RACE_CONDITION = "timing_race_condition"
    PERSISTENCE_RECOVERY_DEFECT = "persistence_recovery_defect"
    SECURITY_DEFECT = "security_defect"
    DOCUMENTATION_MISMATCH = "documentation_mismatch"
    UNKNOWN_INSUFFICIENT_EVIDENCE = "unknown_insufficient_evidence"


class EvidenceBasis(str, Enum):
    STATIC_EVIDENCE = "STATIC_EVIDENCE"
    LOG_EVIDENCE = "LOG_EVIDENCE"
    REPRODUCED = "REPRODUCED"
    INDEPENDENTLY_VERIFIED = "INDEPENDENTLY_VERIFIED"
    UNKNOWN_INSUFFICIENT_EVIDENCE = "UNKNOWN_INSUFFICIENT_EVIDENCE"


class ConfidenceLevel(str, Enum):
    UNKNOWN = "UNKNOWN"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    VERIFIED = "VERIFIED"


class RemediationStatus(str, Enum):
    PROPOSED = "PROPOSED"
    APPLIED = "APPLIED"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    BLOCKED_OUT_OF_SCOPE = "BLOCKED_OUT_OF_SCOPE"
    REQUIRES_HUMAN_APPROVAL = "REQUIRES_HUMAN_APPROVAL"
    NO_SAFE_HANDLER_AVAILABLE = "NO_SAFE_HANDLER_AVAILABLE"
    CYCLE_LIMIT_REACHED = "CYCLE_LIMIT_REACHED"
    SKIPPED_AUDIT_ONLY = "SKIPPED_AUDIT_ONLY"
    SKIPPED_DRY_RUN = "SKIPPED_DRY_RUN"


@dataclass(frozen=True)
class ReproductionEvidence:
    command: str
    environment: str
    commit_sha: str
    exit_code: int | None
    output_excerpt: str
    reproduced_at_utc: str = ""

    def is_complete(self) -> tuple[bool, tuple[str, ...]]:
        missing: list[str] = []
        if not self.command or not self.command.strip():
            missing.append("command")
        if not self.environment or not self.environment.strip():
            missing.append("environment")
        if not self.commit_sha or not self.commit_sha.strip() or self.commit_sha.upper() == "UNKNOWN":
            missing.append("commit_sha")
        if self.exit_code is None:
            missing.append("exit_code")
        if not self.output_excerpt or not self.output_excerpt.strip():
            missing.append("output_excerpt")
        return len(missing) == 0, tuple(missing)

    def to_dict(self) -> dict[str, Any]:
        complete, missing = self.is_complete()
        return {
            "command": self.command,
            "environment": self.environment,
            "commit_sha": self.commit_sha,
            "exit_code": self.exit_code,
            "output_excerpt": self.output_excerpt,
            "reproduced_at_utc": self.reproduced_at_utc,
            "complete": complete,
            "missing_fields": list(missing),
        }


@dataclass(frozen=True)
class AuditFinding:
    finding_id: str
    domain: str
    severity: FindingSeverity
    file_path: str
    line_number: int | None
    function_or_path: str
    what_is_wrong: str
    why_it_matters: str
    reproduction: str
    recommended_correction: str
    required_regression_test: str
    evidence: str = ""
    requires_human_approval: bool = False
    evidence_basis: EvidenceBasis = EvidenceBasis.STATIC_EVIDENCE
    reproduction_evidence: ReproductionEvidence | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "domain": self.domain,
            "severity": self.severity.value,
            "file_path": self.file_path,
            "line_number": self.line_number,
            "function_or_path": self.function_or_path,
            "what_is_wrong": self.what_is_wrong,
            "why_it_matters": self.why_it_matters,
            "reproduction": self.reproduction,
            "recommended_correction": self.recommended_correction,
            "required_regression_test": self.required_regression_test,
            "evidence": self.evidence,
            "evidence_basis": self.evidence_basis.value,
            "reproduction_evidence": self.reproduction_evidence.to_dict() if self.reproduction_evidence else None,
            "requires_human_approval": self.requires_human_approval,
        }


@dataclass(frozen=True)
class WorkflowRunEvidence:
    run_id: str
    workflow_name: str
    head_sha: str
    status: str
    conclusion: str
    event: str
    created_at_utc: str
    url: str = ""
    failed_jobs: tuple[str, ...] = ()
    failed_steps: tuple[str, ...] = ()
    log_completeness: str = "UNAVAILABLE"  # FULL | FAILED_STEPS_ONLY | EXCERPT | JOB_METADATA_ONLY | UNAVAILABLE
    first_meaningful_error: str | None = None
    downstream_errors: tuple[str, ...] = ()
    log_excerpt: tuple[str, ...] = ()
    later_retry_succeeded: bool = False
    retry_concealed_issue: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "workflow_name": self.workflow_name,
            "head_sha": self.head_sha,
            "status": self.status,
            "conclusion": self.conclusion,
            "event": self.event,
            "created_at_utc": self.created_at_utc,
            "url": self.url,
            "failed_jobs": list(self.failed_jobs),
            "failed_steps": list(self.failed_steps),
            "log_completeness": self.log_completeness,
            "first_meaningful_error": self.first_meaningful_error,
            "downstream_errors": list(self.downstream_errors),
            "log_excerpt": list(self.log_excerpt),
            "later_retry_succeeded": self.later_retry_succeeded,
            "retry_concealed_issue": self.retry_concealed_issue,
        }


@dataclass(frozen=True)
class LocalLogSourceEvidence:
    source_name: str
    path_or_ref: str
    available: bool
    status: str  # INSPECTED | BLOCKED_UNAVAILABLE | ERROR
    entries_inspected: int = 0
    errors_detected: tuple[str, ...] = ()
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_name": self.source_name,
            "path_or_ref": self.path_or_ref,
            "available": self.available,
            "status": self.status,
            "entries_inspected": self.entries_inspected,
            "errors_detected": list(self.errors_detected),
            "summary": self.summary,
        }


@dataclass
class LogInvestigationReport:
    investigated_at_utc: str
    pr_number: int | None
    branch: str | None
    github_cli_available: bool
    workflow_runs: list[WorkflowRunEvidence] = field(default_factory=list)
    local_log_sources: list[LocalLogSourceEvidence] = field(default_factory=list)
    recurring_failures: list[str] = field(default_factory=list)
    blocked_sources: list[str] = field(default_factory=list)
    status: ReadinessVerdict = ReadinessVerdict.BLOCKED
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "investigated_at_utc": self.investigated_at_utc,
            "pr_number": self.pr_number,
            "branch": self.branch,
            "github_cli_available": self.github_cli_available,
            "status": self.status.value,
            "workflow_runs_count": len(self.workflow_runs),
            "workflow_runs": [r.to_dict() for r in self.workflow_runs],
            "local_log_sources": [s.to_dict() for s in self.local_log_sources],
            "recurring_failures": list(self.recurring_failures),
            "blocked_sources": list(self.blocked_sources),
            "notes": list(self.notes),
        }


@dataclass
class RootCauseRecord:
    finding_id: str
    category: RootCauseCategory
    evidence_basis: EvidenceBasis
    confidence: ConfidenceLevel
    reproduced: bool
    failing_execution_path: str
    first_divergence_point: str
    expected_behavior: str
    actual_behavior: str
    evidence_items: tuple[str, ...] = ()
    reproduction_evidence: ReproductionEvidence | None = None
    conflicting_evidence: tuple[str, ...] = ()
    unavailable_evidence: tuple[str, ...] = ()
    external_dependencies_checked: tuple[str, ...] = ()
    environmental_factors: tuple[str, ...] = ()
    safe_remediation_feasible: bool = False
    requires_human_approval: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "category": self.category.value,
            "evidence_basis": self.evidence_basis.value,
            "confidence": self.confidence.value,
            "reproduced": self.reproduced,
            "failing_execution_path": self.failing_execution_path,
            "first_divergence_point": self.first_divergence_point,
            "expected_behavior": self.expected_behavior,
            "actual_behavior": self.actual_behavior,
            "evidence_items": list(self.evidence_items),
            "reproduction_evidence": self.reproduction_evidence.to_dict() if self.reproduction_evidence else None,
            "conflicting_evidence": list(self.conflicting_evidence),
            "unavailable_evidence": list(self.unavailable_evidence),
            "external_dependencies_checked": list(self.external_dependencies_checked),
            "environmental_factors": list(self.environmental_factors),
            "safe_remediation_feasible": self.safe_remediation_feasible,
            "requires_human_approval": self.requires_human_approval,
        }


@dataclass(frozen=True)
class RemediationAttempt:
    cycle_number: int
    timestamp_utc: str
    action_taken: str
    files_modified: tuple[str, ...]
    functions_modified: tuple[str, ...]
    status: RemediationStatus
    detail: str
    independently_detected_changes: tuple[str, ...] = ()
    isolated_worktree_used: bool = False
    patch_applied: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle_number": self.cycle_number,
            "timestamp_utc": self.timestamp_utc,
            "action_taken": self.action_taken,
            "files_modified": list(self.files_modified),
            "independently_detected_changes": list(self.independently_detected_changes),
            "functions_modified": list(self.functions_modified),
            "status": self.status.value,
            "detail": self.detail,
            "isolated_worktree_used": self.isolated_worktree_used,
            "patch_applied": self.patch_applied,
        }


@dataclass
class RemediationRecord:
    finding_id: str
    original_failure: str
    original_implementation: str
    root_cause: str
    exact_correction: str
    why_correction_is_safe: str
    regression_test_added: str
    expected_behavior_after_fix: str
    status: RemediationStatus
    max_cycles_allowed: int
    handler_id: str | None = None
    permitted_manifest: tuple[str, ...] = ()
    attempts: list[RemediationAttempt] = field(default_factory=list)
    files_modified: list[str] = field(default_factory=list)
    functions_modified: list[str] = field(default_factory=list)
    requires_human_approval: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "handler_id": self.handler_id,
            "permitted_manifest": list(self.permitted_manifest),
            "original_failure": self.original_failure,
            "original_implementation": self.original_implementation,
            "root_cause": self.root_cause,
            "files_modified": list(self.files_modified),
            "functions_modified": list(self.functions_modified),
            "exact_correction": self.exact_correction,
            "why_correction_is_safe": self.why_correction_is_safe,
            "regression_test_added": self.regression_test_added,
            "expected_behavior_after_fix": self.expected_behavior_after_fix,
            "status": self.status.value,
            "max_cycles_allowed": self.max_cycles_allowed,
            "cycles_used": len(self.attempts),
            "attempts": [a.to_dict() for a in self.attempts],
            "requires_human_approval": self.requires_human_approval,
        }


@dataclass(frozen=True)
class PytestExecutionEvidence:
    suite_name: str
    targets: tuple[str, ...]
    executed: bool
    exit_code: int | None
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    errors: int = 0
    duration_seconds: float = 0.0
    command: str = ""
    commit_sha: str | None = None
    output_tail: tuple[str, ...] = ()
    error_detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite_name": self.suite_name,
            "targets": list(self.targets),
            "command": self.command,
            "commit_sha": self.commit_sha,
            "executed": self.executed,
            "exit_code": self.exit_code,
            "passed": self.passed,
            "failed": self.failed,
            "skipped": self.skipped,
            "errors": self.errors,
            "duration_seconds": round(self.duration_seconds, 3),
            "output_tail": list(self.output_tail),
            "error_detail": self.error_detail,
        }


@dataclass(frozen=True)
class MutationProbeResult:
    probe_id: str
    description: str
    target_behavior: str
    mutation_applied: str
    expected_outcome: str
    actual_outcome: str
    passed: bool
    is_behavioral_mutation: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "probe_id": self.probe_id,
            "description": self.description,
            "target_behavior": self.target_behavior,
            "mutation_applied": self.mutation_applied,
            "expected_outcome": self.expected_outcome,
            "actual_outcome": self.actual_outcome,
            "passed": self.passed,
            "is_behavioral_mutation": self.is_behavioral_mutation,
        }


@dataclass
class VerificationReport:
    verified_at_utc: str
    independent_verifier_ran: bool
    sentinel_overall_status: str
    sentinel_exit_code: int | None
    audited_commit_sha: str | None = None
    base_sha: str | None = None
    git_diff_available: bool = False
    git_diff_changed_files: list[str] = field(default_factory=list)
    protected_files_changed: list[str] = field(default_factory=list)
    safety_invariants_intact: bool = True
    sentinel_report_summary: dict[str, Any] = field(default_factory=dict)
    pytest_runs: list[PytestExecutionEvidence] = field(default_factory=list)
    mutation_probes: list[MutationProbeResult] = field(default_factory=list)
    normal_condition_probes: dict[str, bool] = field(default_factory=dict)
    status: ReadinessVerdict = ReadinessVerdict.BLOCKED
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified_at_utc": self.verified_at_utc,
            "independent_verifier_ran": self.independent_verifier_ran,
            "audited_commit_sha": self.audited_commit_sha,
            "base_sha": self.base_sha,
            "git_diff_available": self.git_diff_available,
            "git_diff_changed_files": list(self.git_diff_changed_files),
            "protected_files_changed": list(self.protected_files_changed),
            "safety_invariants_intact": self.safety_invariants_intact,
            "status": self.status.value,
            "sentinel_overall_status": self.sentinel_overall_status,
            "sentinel_exit_code": self.sentinel_exit_code,
            "sentinel_report_summary": self.sentinel_report_summary,
            "pytest_runs": [p.to_dict() for p in self.pytest_runs],
            "mutation_probes": [m.to_dict() for m in self.mutation_probes],
            "normal_condition_probes": dict(self.normal_condition_probes),
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class DomainReadiness:
    domain: str
    verdict: ReadinessVerdict
    mandatory_for_engineering: bool
    mandatory_for_unattended_session: bool
    evidence_summary: str
    blocking_reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "verdict": self.verdict.value,
            "mandatory_for_engineering": self.mandatory_for_engineering,
            "mandatory_for_unattended_session": self.mandatory_for_unattended_session,
            "evidence_summary": self.evidence_summary,
            "blocking_reasons": list(self.blocking_reasons),
        }


@dataclass
class ReadinessDecision:
    assessed_at_utc: str
    overall_verdict: ReadinessVerdict
    engineering_readiness: ReadinessVerdict
    unattended_session_readiness: ReadinessVerdict
    domains: list[DomainReadiness] = field(default_factory=list)
    blocking_issues: list[str] = field(default_factory=list)
    human_approval_required_items: list[str] = field(default_factory=list)
    outstanding_risks: list[str] = field(default_factory=list)
    recommendation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "assessed_at_utc": self.assessed_at_utc,
            "overall_verdict": self.overall_verdict.value,
            "engineering_readiness": self.engineering_readiness.value,
            "unattended_session_readiness": self.unattended_session_readiness.value,
            "domains": [d.to_dict() for d in self.domains],
            "blocking_issues": list(self.blocking_issues),
            "human_approval_required_items": list(self.human_approval_required_items),
            "outstanding_risks": list(self.outstanding_risks),
            "recommendation": self.recommendation,
        }


@dataclass
class AutonomousAuditBundle:
    run_id: str
    mode: AuditorMode
    started_at_utc: str
    completed_at_utc: str
    repo_root: str
    branch: str | None
    head_sha: str | None
    base_ref: str | None
    base_sha: str | None
    pr_number: int | None
    safety_invariants: dict[str, Any]
    findings: list[AuditFinding]
    root_causes: list[RootCauseRecord]
    remediations: list[RemediationRecord]
    log_investigation: LogInvestigationReport
    verification: VerificationReport
    readiness: ReadinessDecision
    command_executed: str = ""
    evidence_dir: str | None = None
    schema_version: str = "bharatalpha_autonomous_auditor_report_v2"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "mode": self.mode.value,
            "started_at_utc": self.started_at_utc,
            "completed_at_utc": self.completed_at_utc,
            "repo_root": self.repo_root,
            "branch": self.branch,
            "head_sha": self.head_sha,
            "base_ref": self.base_ref,
            "base_sha": self.base_sha,
            "pr_number": self.pr_number,
            "command_executed": self.command_executed,
            "safety_invariants": self.safety_invariants,
            "findings_count": len(self.findings),
            "findings": [f.to_dict() for f in self.findings],
            "root_causes_count": len(self.root_causes),
            "root_causes": [r.to_dict() for r in self.root_causes],
            "remediations_count": len(self.remediations),
            "remediations": [r.to_dict() for r in self.remediations],
            "log_investigation": self.log_investigation.to_dict(),
            "verification": self.verification.to_dict(),
            "readiness": self.readiness.to_dict(),
            "evidence_dir": self.evidence_dir,
        }
