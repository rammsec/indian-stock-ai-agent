"""Main Orchestrator coordinating Specialists A–F for BharatAlpha Autonomous Auditor."""

from __future__ import annotations

import uuid
from pathlib import Path

from .code_auditor import CodeAuditor
from .config import AuditorConfig, assert_auditor_safety_invariants
from .evidence import utc_now_iso, write_evidence_package
from .github_integration import ReadOnlyGitHubClient
from .independent_verifier import IndependentVerifier
from .log_investigator import LogInvestigator
from .models import (
    AuditorMode,
    AutonomousAuditBundle,
    LogInvestigationReport,
    ReadinessVerdict,
    VerificationReport,
)
from .readiness import ReadinessAssessor
from .remediation import RemediationEngineer, SafeHandlerRegistry
from .reporting import render_audit_markdown
from .root_cause import RootCauseAnalyst


class AutonomousAuditOrchestrator:
    """Orchestrates Specialists A–F under strict paper-only, read-only, bounded safety invariants."""

    def __init__(
        self,
        config: AuditorConfig,
        *,
        github_client: ReadOnlyGitHubClient | None = None,
        handler_registry: SafeHandlerRegistry | None = None,
    ) -> None:
        self.config = config
        self.gh = github_client or ReadOnlyGitHubClient(config.repo_root)
        self.code_auditor = CodeAuditor(config)
        self.log_investigator = LogInvestigator(config, github_client=self.gh)
        self.root_cause_analyst = RootCauseAnalyst(config)
        self.remediation_engineer = RemediationEngineer(config, registry=handler_registry)
        self.independent_verifier = IndependentVerifier(config)
        self.readiness_assessor = ReadinessAssessor()

    def run(
        self,
        *,
        write_evidence: bool = True,
        extra_test_targets: tuple[str, ...] = (),
        command_executed: str = "",
    ) -> tuple[AutonomousAuditBundle, dict[str, Path]]:
        self.config.validate()
        safety_state = assert_auditor_safety_invariants()
        started_at = utc_now_iso()
        run_id = f"auditor-{uuid.uuid4().hex[:12]}"

        branch = self.gh.current_branch()
        head_sha = self.gh.rev_parse("HEAD")
        base_sha = self.gh.rev_parse(self.config.base_ref) if self.config.base_ref else None

        findings = []
        root_causes = []
        remediations = []

        # Specialist A: Code Auditor
        if self.config.mode in (
            AuditorMode.PR,
            AuditorMode.FULL,
            AuditorMode.REMEDIATE,
            AuditorMode.READINESS,
        ):
            findings, _, _ = self.code_auditor.audit(base_ref=self.config.base_ref)

        # Specialist B: Log Investigator
        if self.config.mode in (
            AuditorMode.PR,
            AuditorMode.FULL,
            AuditorMode.LOGS,
            AuditorMode.READINESS,
        ):
            log_report = self.log_investigator.investigate(
                pr_number=self.config.pr_number,
                branch=branch,
            )
        else:
            log_report = LogInvestigationReport(
                investigated_at_utc=utc_now_iso(),
                pr_number=self.config.pr_number,
                branch=branch,
                github_cli_available=False,
                blocked_sources=["log_investigation_not_executed_in_mode"],
                status=ReadinessVerdict.BLOCKED,
                notes=[f"Log investigation not run in mode={self.config.mode.value} (marked BLOCKED)."],
            )

        # Specialist C: Root Cause Analyst
        if self.config.mode in (
            AuditorMode.PR,
            AuditorMode.FULL,
            AuditorMode.LOGS,
            AuditorMode.REMEDIATE,
            AuditorMode.READINESS,
        ):
            root_causes = self.root_cause_analyst.analyze(findings, log_report)

        # Specialist D: Remediation Engineer (default audit-only; isolated worktree when requested)
        if self.config.mode in (AuditorMode.FULL, AuditorMode.REMEDIATE) or (
            self.config.propose_remediations or self.config.apply_remediations
        ):
            remediations = self.remediation_engineer.remediate(
                findings,
                root_causes,
                current_branch=branch,
            )

        # Specialist E: Independent Verifier (separate stage; never accepts engineer self-report)
        if self.config.mode in (
            AuditorMode.PR,
            AuditorMode.FULL,
            AuditorMode.REMEDIATE,
            AuditorMode.VERIFY,
            AuditorMode.READINESS,
        ):
            verification = self.independent_verifier.verify(
                remediations=remediations,
                extra_test_targets=extra_test_targets,
                base_ref=self.config.base_ref,
            )
            self.root_cause_analyst.reconcile_with_verification(
                root_causes,
                remediations,
                independent_verification_passed=(verification.status == ReadinessVerdict.PASS),
            )
        else:
            verification = VerificationReport(
                verified_at_utc=utc_now_iso(),
                independent_verifier_ran=False,
                audited_commit_sha=head_sha,
                base_sha=base_sha,
                sentinel_overall_status="NOT_RUN",
                sentinel_exit_code=None,
                status=ReadinessVerdict.BLOCKED,
                notes=[f"Independent verification not run in mode={self.config.mode.value} (marked BLOCKED)."],
            )

        # Specialist F: 9-Domain Readiness Assessor
        readiness = self.readiness_assessor.assess(
            findings=findings,
            remediations=remediations,
            log_report=log_report,
            verification=verification,
        )

        # Re-verify safety invariants before writing final evidence
        safety_state = assert_auditor_safety_invariants()
        completed_at = utc_now_iso()

        bundle = AutonomousAuditBundle(
            run_id=run_id,
            mode=self.config.mode,
            started_at_utc=started_at,
            completed_at_utc=completed_at,
            repo_root=str(self.config.repo_root),
            branch=branch,
            head_sha=head_sha,
            base_ref=self.config.base_ref,
            base_sha=base_sha,
            pr_number=self.config.pr_number,
            command_executed=command_executed or f"python3 -m trader.autonomous_auditor.cli --mode {self.config.mode.value}",
            safety_invariants=safety_state,
            findings=findings,
            root_causes=root_causes,
            remediations=remediations,
            log_investigation=log_report,
            verification=verification,
            readiness=readiness,
        )

        written: dict[str, Path] = {}
        if write_evidence:
            md_report = render_audit_markdown(bundle)
            diff_patch = self.gh.get_git_diff_patch(self.config.base_ref)
            written = write_evidence_package(
                bundle,
                md_report,
                self.config.resolved_output_root,
                git_diff_patch=diff_patch,
            )

        return bundle, written
