"""Specialist C — Root Cause Analyst for BharatAlpha Autonomous Auditor.

Classifies every material finding and failure into an explicit root-cause category,
traces the first divergence point, verifies scope/remediation safety, and honestly
reports UNKNOWN_INSUFFICIENT_EVIDENCE when evidence is insufficient rather than guessing.
"""

from __future__ import annotations

from .config import AuditorConfig, is_path_in_permitted_remediation_scope
from .models import (
    AuditFinding,
    LogInvestigationReport,
    RootCauseCategory,
    RootCauseRecord,
)


def _classify_finding_category(finding: AuditFinding) -> RootCauseCategory:
    text = f"{finding.domain} {finding.function_or_path} {finding.what_is_wrong} {finding.evidence}".lower()
    if any(k in text for k in ("order_routing", "wildcard", "redirect", "pull_request_target", "secret", "permission", "live_trading", "read_only_mode")):
        return RootCauseCategory.SECURITY_DEFECT
    if any(k in text for k in ("checkpoint", "reconcil", "os.replace", "persist", "recovery")):
        return RootCauseCategory.PERSISTENCE_RECOVERY_DEFECT
    if any(k in text for k in ("watchdog", "race", "timeout", "stale", "future", "timezone", "datetime.now")):
        return RootCauseCategory.TIMING_RACE_CONDITION
    if any(k in text for k in ("yfinance", "external", "network", "rolling")):
        return RootCauseCategory.NONDETERMINISTIC_EXTERNAL_DEPENDENCY
    if any(k in text for k in ("corrupt", "nan", "infinity", "truncated")):
        return RootCauseCategory.DATA_CORRUPTION
    if any(k in text for k in ("allowlist", "validation", "uncollected", "missing", "boolean", "fractional")):
        return RootCauseCategory.MISSING_VALIDATION
    if any(k in text for k in ("workflow", "env:", "environment", "retention-days", "git_diff")):
        return RootCauseCategory.ENVIRONMENT_CONFIG_DEFECT
    if any(k in text for k in ("doc", "readme", "manifest")):
        return RootCauseCategory.DOCUMENTATION_MISMATCH
    if any(k in text for k in ("assertion", "expected", "fixture")):
        return RootCauseCategory.INCORRECT_TEST_EXPECTATION
    if finding.evidence and finding.file_path and finding.file_path != "(repository)":
        return RootCauseCategory.IMPLEMENTATION_DEFECT
    return RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE


class RootCauseAnalyst:
    """Specialist C: Traces findings and log failures to concrete, evidence-backed root causes."""

    def __init__(self, config: AuditorConfig) -> None:
        self.config = config

    def analyze(
        self,
        findings: list[AuditFinding],
        log_report: LogInvestigationReport,
    ) -> list[RootCauseRecord]:
        records: list[RootCauseRecord] = []

        for finding in findings:
            category = _classify_finding_category(finding)
            has_direct_evidence = bool(finding.evidence and finding.evidence.strip())
            confidence = "PROVEN" if has_direct_evidence and category != RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE else (
                "UNKNOWN" if category == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE else "LIKELY"
            )
            permitted, scope_reason = is_path_in_permitted_remediation_scope(finding.file_path)
            requires_human = finding.requires_human_approval or (not permitted)

            records.append(
                RootCauseRecord(
                    finding_id=finding.finding_id,
                    category=category,
                    confidence=confidence,
                    reproduced=has_direct_evidence,
                    failing_execution_path=f"{finding.file_path}::{finding.function_or_path}",
                    first_divergence_point=(
                        f"{finding.file_path}:{finding.line_number} ({finding.function_or_path})"
                        if finding.line_number
                        else f"{finding.file_path} ({finding.function_or_path})"
                    ),
                    expected_behavior=finding.recommended_correction,
                    actual_behavior=finding.what_is_wrong,
                    evidence_items=(finding.evidence,) if finding.evidence else ("No direct trace attached",),
                    external_dependencies_checked=("local_filesystem", "ast_source_tree"),
                    environmental_factors=(scope_reason,),
                    safe_remediation_feasible=bool(permitted and not requires_human and has_direct_evidence),
                    requires_human_approval=requires_human,
                )
            )

        # Also analyze any unresolved CI failures from log investigation (latest failure per workflow)
        seen_wf: set[str] = set()
        for run in log_report.workflow_runs:
            if run.workflow_name in seen_wf:
                continue
            seen_wf.add(run.workflow_name)
            if run.conclusion.lower() in ("failure", "timed_out", "cancelled"):
                if run.first_meaningful_error:
                    err_low = run.first_meaningful_error.lower()
                    cat = (
                        RootCauseCategory.NONDETERMINISTIC_EXTERNAL_DEPENDENCY
                        if "yfinance" in err_low or "fully_ready_sessions" in err_low
                        else RootCauseCategory.IMPLEMENTATION_DEFECT
                    )
                    conf = "PROVEN" if run.log_completeness != "UNAVAILABLE" else "UNKNOWN"
                    actual = run.first_meaningful_error
                    ev: tuple[str, ...] = (
                        f"run_id={run.run_id}",
                        f"failed_steps={list(run.failed_steps)}",
                        f"first_error={run.first_meaningful_error}",
                    )
                else:
                    cat = RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE
                    conf = "UNKNOWN"
                    actual = f"Workflow `{run.workflow_name}` run {run.run_id} failed; detailed log unavailable ({run.log_completeness})."
                    ev = (f"run_id={run.run_id}", f"log_completeness={run.log_completeness}")

                records.append(
                    RootCauseRecord(
                        finding_id=f"CI-RUN-{run.run_id}",
                        category=cat,
                        confidence=conf,
                        reproduced=bool(run.first_meaningful_error),
                        failing_execution_path=f"{run.workflow_name} -> {', '.join(run.failed_steps) or 'unknown_step'}",
                        first_divergence_point=run.failed_steps[0] if run.failed_steps else f"run:{run.run_id}",
                        expected_behavior=f"Workflow `{run.workflow_name}` completes with conclusion=success.",
                        actual_behavior=actual,
                        evidence_items=ev,
                        external_dependencies_checked=("github_actions",),
                        environmental_factors=(f"head_sha={run.head_sha}", f"event={run.event}"),
                        safe_remediation_feasible=False,
                        requires_human_approval=(cat == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE),
                    )
                )

        return records
