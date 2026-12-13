"""Specialist D — Remediation Engineer for BharatAlpha Autonomous Auditor.

HARD CONSTRAINTS:
- Bounded strictly to at most 3 remediation cycles per defect (`max_remediation_cycles <= 3`).
- Refuses to modify `main`/`master`, auto-merge PRs, enable live trading, weaken tests,
  or alter trading strategies, model weights, prediction thresholds, risk limits, or baselines.
- Escalates any out-of-scope or strategy/risk/broker-authority defect to `REQUIRES_HUMAN_APPROVAL`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from .config import (
    AuditorConfig,
    MAX_REMEDIATION_CYCLES_HARD_LIMIT,
    assert_auditor_safety_invariants,
    assert_not_protected_branch,
    is_path_in_permitted_remediation_scope,
)
from .evidence import utc_now_iso
from .models import (
    AuditFinding,
    RemediationAttempt,
    RemediationRecord,
    RemediationStatus,
    RootCauseRecord,
)

# Signature for a bounded deterministic remediation handler:
# returns (success: bool, files_modified: list[str], functions_modified: list[str], detail: str)
RemediationHandler = Callable[
    [Path, AuditFinding, RootCauseRecord, int],
    tuple[bool, list[str], list[str], str],
]


class RemediationEngineer:
    """Specialist D: Applies or proposes minimal, bounded, scope-guarded remediations."""

    def __init__(
        self,
        config: AuditorConfig,
        *,
        handlers: dict[str, RemediationHandler] | None = None,
    ) -> None:
        self.config = config
        self.handlers: dict[str, RemediationHandler] = dict(handlers or {})

    def remediate(
        self,
        findings: list[AuditFinding],
        root_causes: list[RootCauseRecord],
        *,
        current_branch: str | None = None,
    ) -> list[RemediationRecord]:
        assert_auditor_safety_invariants()
        max_cycles = min(self.config.max_remediation_cycles, MAX_REMEDIATION_CYCLES_HARD_LIMIT)
        if self.config.apply_remediations:
            assert_not_protected_branch(current_branch)

        rc_by_id = {rc.finding_id: rc for rc in root_causes}
        records: list[RemediationRecord] = []

        for finding in findings:
            rc = rc_by_id.get(finding.finding_id)
            permitted, scope_reason = is_path_in_permitted_remediation_scope(finding.file_path)

            if finding.requires_human_approval or not permitted or (rc is not None and rc.requires_human_approval):
                records.append(
                    RemediationRecord(
                        finding_id=finding.finding_id,
                        original_failure=finding.what_is_wrong,
                        original_implementation=f"{finding.file_path}::{finding.function_or_path}",
                        root_cause=rc.category.value if rc else "unknown_insufficient_evidence",
                        exact_correction=finding.recommended_correction,
                        why_correction_is_safe=f"BLOCKED — {scope_reason}",
                        regression_test_added=finding.required_regression_test,
                        expected_behavior_after_fix="Awaiting explicit human approval before any change.",
                        status=RemediationStatus.REQUIRES_HUMAN_APPROVAL,
                        max_cycles_allowed=max_cycles,
                        requires_human_approval=True,
                    )
                )
                continue

            handler = self.handlers.get(finding.finding_id) or self.handlers.get(finding.function_or_path)
            if not self.config.apply_remediations or handler is None:
                records.append(
                    RemediationRecord(
                        finding_id=finding.finding_id,
                        original_failure=finding.what_is_wrong,
                        original_implementation=f"{finding.file_path}::{finding.function_or_path}",
                        root_cause=rc.category.value if rc else "implementation_defect",
                        exact_correction=finding.recommended_correction,
                        why_correction_is_safe=(
                            f"Minimal scoped change within `{finding.file_path}`; "
                            "preserves strategy logic, model weights, risk limits, and paper-only invariants."
                        ),
                        regression_test_added=finding.required_regression_test,
                        expected_behavior_after_fix="Finding resolved and independently verified by Specialist E.",
                        status=(
                            RemediationStatus.SKIPPED_DRY_RUN
                            if not self.config.apply_remediations
                            else RemediationStatus.PROPOSED
                        ),
                        max_cycles_allowed=max_cycles,
                        requires_human_approval=False,
                    )
                )
                continue

            # Execute bounded remediation loop (strictly <= max_cycles <= 3)
            attempts: list[RemediationAttempt] = []
            modified_files: list[str] = []
            modified_funcs: list[str] = []
            final_status = RemediationStatus.CYCLE_LIMIT_REACHED

            for cycle in range(1, max_cycles + 1):
                assert_auditor_safety_invariants()
                assert_not_protected_branch(current_branch)
                assert rc is not None
                ok, files_changed, funcs_changed, detail = handler(
                    self.config.repo_root,
                    finding,
                    rc,
                    cycle,
                )
                # Double-check every modified file is strictly within permitted scope
                out_of_scope = [
                    f for f in files_changed if not is_path_in_permitted_remediation_scope(f)[0]
                ]
                if out_of_scope:
                    attempts.append(
                        RemediationAttempt(
                            cycle_number=cycle,
                            timestamp_utc=utc_now_iso(),
                            action_taken="scope_violation_aborted",
                            files_modified=tuple(files_changed),
                            functions_modified=tuple(funcs_changed),
                            status=RemediationStatus.BLOCKED_OUT_OF_SCOPE,
                            detail=f"Blocked out-of-scope path(s): {out_of_scope}",
                        )
                    )
                    final_status = RemediationStatus.REQUIRES_HUMAN_APPROVAL
                    break

                for f in files_changed:
                    if f not in modified_files:
                        modified_files.append(f)
                for fn in funcs_changed:
                    if fn not in modified_funcs:
                        modified_funcs.append(fn)

                attempt_status = RemediationStatus.APPLIED if ok else RemediationStatus.FAILED
                attempts.append(
                    RemediationAttempt(
                        cycle_number=cycle,
                        timestamp_utc=utc_now_iso(),
                        action_taken=f"remediation_cycle_{cycle}",
                        files_modified=tuple(files_changed),
                        functions_modified=tuple(funcs_changed),
                        status=attempt_status,
                        detail=detail,
                    )
                )
                if ok:
                    final_status = RemediationStatus.APPLIED
                    break

            records.append(
                RemediationRecord(
                    finding_id=finding.finding_id,
                    original_failure=finding.what_is_wrong,
                    original_implementation=f"{finding.file_path}::{finding.function_or_path}",
                    root_cause=rc.category.value if rc else "implementation_defect",
                    exact_correction=finding.recommended_correction,
                    why_correction_is_safe=(
                        "Bounded minimal remediation inside permitted security/reliability scope; "
                        "awaiting independent verification by Specialist E."
                    ),
                    regression_test_added=finding.required_regression_test,
                    expected_behavior_after_fix="Must pass Independent Verifier (tests + Sentinel + mutation probes).",
                    status=final_status,
                    max_cycles_allowed=max_cycles,
                    attempts=attempts,
                    files_modified=modified_files,
                    functions_modified=modified_funcs,
                    requires_human_approval=(final_status == RemediationStatus.REQUIRES_HUMAN_APPROVAL),
                )
            )

        return records
