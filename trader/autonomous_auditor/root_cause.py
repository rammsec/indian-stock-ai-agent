"""Specialist C — Evidence-Based Root Cause Analyst (Finding C).

Strictly separates evidence basis from confidence level and reproduction status:
- STATIC_EVIDENCE  -> ConfidenceLevel.LOW,      reproduced=False
- LOG_EVIDENCE     -> ConfidenceLevel.MEDIUM,   reproduced=False
- REPRODUCED       -> ConfidenceLevel.HIGH,     reproduced=True  (ONLY with complete ReproductionEvidence!)
- INDEPENDENTLY_VERIFIED -> ConfidenceLevel.VERIFIED, reproduced=True (ONLY promoted by IndependentVerifier)
- UNKNOWN_INSUFFICIENT_EVIDENCE -> ConfidenceLevel.UNKNOWN, reproduced=False

Never inflates static findings or log lines to reproduced/VERIFIED.
Detects and records conflicting and unavailable evidence rather than forcing certainty.
"""

from __future__ import annotations

from .config import AuditorConfig, validate_remediation_path
from .models import (
    AuditFinding,
    ConfidenceLevel,
    EvidenceBasis,
    LogInvestigationReport,
    RemediationRecord,
    RemediationStatus,
    RootCauseCategory,
    RootCauseRecord,
)


def _classify_finding_category(finding: AuditFinding) -> RootCauseCategory:
    if not finding.evidence or not finding.evidence.strip():
        return RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE
    text = f"{finding.domain} {finding.function_or_path} {finding.what_is_wrong} {finding.evidence}".lower()
    if any(k in text for k in ("order_routing", "wildcard", "redirect", "pull_request_target", "secret", "permission", "live_trading", "read_only_mode", "traversal", "symlink")):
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
    if finding.file_path and finding.file_path != "(repository)":
        return RootCauseCategory.IMPLEMENTATION_DEFECT
    return RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE


class RootCauseAnalyst:
    """Specialist C: Produces calibrated, evidence-based root-cause records without overclaiming."""

    def __init__(self, config: AuditorConfig) -> None:
        self.config = config

    def analyze(
        self,
        findings: list[AuditFinding],
        log_report: LogInvestigationReport,
    ) -> list[RootCauseRecord]:
        records: list[RootCauseRecord] = []

        # Determine whether latest CI workflows succeeded (to flag conflicting log vs source evidence)
        latest_wf_passed = bool(
            log_report.workflow_runs
            and all(
                r.conclusion.lower() == "success"
                for r in _latest_per_workflow(log_report.workflow_runs)
            )
        )

        for finding in findings:
            category = _classify_finding_category(finding)
            has_text_evidence = bool(finding.evidence and finding.evidence.strip())
            conflicting: list[str] = []
            unavailable: list[str] = []
            reproduced = False

            if not has_text_evidence and finding.reproduction_evidence is None:
                basis = EvidenceBasis.UNKNOWN_INSUFFICIENT_EVIDENCE
                confidence = ConfidenceLevel.UNKNOWN
                unavailable.append("No static trace, log evidence, or reproduction evidence supplied.")
            elif finding.reproduction_evidence is not None:
                complete, missing_fields = finding.reproduction_evidence.is_complete()
                if complete and finding.reproduction_evidence.exit_code != 0:
                    basis = EvidenceBasis.REPRODUCED
                    confidence = ConfidenceLevel.HIGH
                    reproduced = True
                elif complete and finding.reproduction_evidence.exit_code == 0:
                    # Reproduction command exited 0 -> contradicts defect claim (possible false positive)
                    basis = EvidenceBasis.STATIC_EVIDENCE if has_text_evidence else EvidenceBasis.UNKNOWN_INSUFFICIENT_EVIDENCE
                    confidence = ConfidenceLevel.UNKNOWN
                    reproduced = False
                    conflicting.append(
                        f"Reproduction command `{finding.reproduction_evidence.command}` exited 0 (no failure reproduced)."
                    )
                else:
                    # Incomplete reproduction evidence (e.g. missing environment or commit_sha)
                    basis = EvidenceBasis.LOG_EVIDENCE if finding.evidence_basis == EvidenceBasis.LOG_EVIDENCE else EvidenceBasis.STATIC_EVIDENCE
                    confidence = ConfidenceLevel.MEDIUM if basis == EvidenceBasis.LOG_EVIDENCE else ConfidenceLevel.LOW
                    reproduced = False
                    unavailable.append(
                        f"Reproduction evidence incomplete; missing required field(s): {', '.join(missing_fields)}."
                    )
            elif finding.evidence_basis == EvidenceBasis.LOG_EVIDENCE:
                basis = EvidenceBasis.LOG_EVIDENCE
                confidence = ConfidenceLevel.MEDIUM
                reproduced = False
                unavailable.append("Log evidence observed, but defect has not been independently reproduced locally.")
            else:
                # Default static finding: NEVER mark reproduced or HIGH/VERIFIED
                basis = EvidenceBasis.STATIC_EVIDENCE
                confidence = ConfidenceLevel.LOW
                reproduced = False
                unavailable.append("Static inspection only; no runtime reproduction evidence recorded.")

            if latest_wf_passed and basis in (EvidenceBasis.STATIC_EVIDENCE, EvidenceBasis.LOG_EVIDENCE):
                conflicting.append(
                    "Latest CI workflows reported conclusion=success while static/log finding remains open."
                )

            if log_report.blocked_sources:
                unavailable.append(
                    f"{len(log_report.blocked_sources)} log source(s) unavailable/blocked during investigation."
                )

            permitted, _, scope_reason = validate_remediation_path(
                finding.file_path, repo_root=self.config.repo_root
            )
            requires_human = finding.requires_human_approval or (not permitted)

            records.append(
                RootCauseRecord(
                    finding_id=finding.finding_id,
                    category=category,
                    evidence_basis=basis,
                    confidence=confidence,
                    reproduced=reproduced,
                    failing_execution_path=f"{finding.file_path}::{finding.function_or_path}",
                    first_divergence_point=(
                        f"{finding.file_path}:{finding.line_number} ({finding.function_or_path})"
                        if finding.line_number
                        else f"{finding.file_path} ({finding.function_or_path})"
                    ),
                    expected_behavior=finding.recommended_correction,
                    actual_behavior=finding.what_is_wrong,
                    evidence_items=(finding.evidence,) if has_text_evidence else (),
                    reproduction_evidence=finding.reproduction_evidence,
                    conflicting_evidence=tuple(conflicting),
                    unavailable_evidence=tuple(unavailable),
                    external_dependencies_checked=("local_filesystem", "ast_source_tree"),
                    environmental_factors=(scope_reason,),
                    safe_remediation_feasible=bool(
                        permitted
                        and not requires_human
                        and confidence in (ConfidenceLevel.MEDIUM, ConfidenceLevel.HIGH, ConfidenceLevel.VERIFIED)
                    ),
                    requires_human_approval=requires_human,
                )
            )

        # Analyze any unresolved latest CI workflow failures (LOG_EVIDENCE -> MEDIUM, reproduced=False!)
        for run in _latest_per_workflow(log_report.workflow_runs):
            if run.conclusion.lower() in ("failure", "timed_out", "cancelled"):
                if run.first_meaningful_error and run.log_completeness != "UNAVAILABLE":
                    err_low = run.first_meaningful_error.lower()
                    cat = (
                        RootCauseCategory.NONDETERMINISTIC_EXTERNAL_DEPENDENCY
                        if "yfinance" in err_low or "fully_ready_sessions" in err_low
                        else RootCauseCategory.IMPLEMENTATION_DEFECT
                    )
                    basis = EvidenceBasis.LOG_EVIDENCE
                    conf = ConfidenceLevel.MEDIUM
                    actual = run.first_meaningful_error
                    ev: tuple[str, ...] = (
                        f"run_id={run.run_id}",
                        f"failed_steps={list(run.failed_steps)}",
                        f"first_error={run.first_meaningful_error}",
                    )
                    unavail = ("CI log failure has not yet been reproduced locally.",)
                else:
                    cat = RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE
                    basis = EvidenceBasis.UNKNOWN_INSUFFICIENT_EVIDENCE
                    conf = ConfidenceLevel.UNKNOWN
                    actual = (
                        f"Workflow `{run.workflow_name}` run {run.run_id} failed; "
                        f"failure log unavailable ({run.log_completeness})."
                    )
                    ev = (f"run_id={run.run_id}", f"log_completeness={run.log_completeness}")
                    unavail = (f"CI failure logs unavailable for run {run.run_id}.",)

                records.append(
                    RootCauseRecord(
                        finding_id=f"CI-RUN-{run.run_id}",
                        category=cat,
                        evidence_basis=basis,
                        confidence=conf,
                        reproduced=False,
                        failing_execution_path=f"{run.workflow_name} -> {', '.join(run.failed_steps) or 'unknown_step'}",
                        first_divergence_point=run.failed_steps[0] if run.failed_steps else f"run:{run.run_id}",
                        expected_behavior=f"Workflow `{run.workflow_name}` completes with conclusion=success.",
                        actual_behavior=actual,
                        evidence_items=ev,
                        unavailable_evidence=unavail,
                        external_dependencies_checked=("github_actions",),
                        environmental_factors=(f"head_sha={run.head_sha}", f"event={run.event}"),
                        safe_remediation_feasible=False,
                        requires_human_approval=(cat == RootCauseCategory.UNKNOWN_INSUFFICIENT_EVIDENCE),
                    )
                )

        return records

    @staticmethod
    def reconcile_with_verification(
        root_causes: list[RootCauseRecord],
        remediations: list[RemediationRecord],
        *,
        independent_verification_passed: bool,
    ) -> None:
        """Promote to VERIFIED ONLY after IndependentVerifier confirms; flag conflicts on failed claims."""
        rem_by_id = {r.finding_id: r for r in remediations}
        for rc in root_causes:
            rem = rem_by_id.get(rc.finding_id)
            if rem is None:
                continue
            if rem.status == RemediationStatus.VERIFIED and independent_verification_passed and rc.reproduced:
                rc.evidence_basis = EvidenceBasis.INDEPENDENTLY_VERIFIED
                rc.confidence = ConfidenceLevel.VERIFIED
            elif rem.status == RemediationStatus.FAILED and any(
                a.status == RemediationStatus.APPLIED for a in rem.attempts
            ):
                conflict = (
                    "Remediation handler claimed APPLIED, but Independent Verifier did NOT confirm resolution."
                )
                if conflict not in rc.conflicting_evidence:
                    rc.conflicting_evidence = (*rc.conflicting_evidence, conflict)
                # Never promote on unverified claim
                if rc.confidence == ConfidenceLevel.VERIFIED:
                    rc.confidence = ConfidenceLevel.HIGH if rc.reproduced else ConfidenceLevel.LOW


def _latest_per_workflow(runs):
    seen: set[str] = set()
    latest = []
    for run in runs:
        if run.workflow_name not in seen:
            seen.add(run.workflow_name)
            latest.append(run)
    return latest
