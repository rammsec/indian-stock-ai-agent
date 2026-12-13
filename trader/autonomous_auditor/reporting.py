"""Markdown and structured report renderer for BharatAlpha Autonomous Auditor."""

from __future__ import annotations

from .evidence import redact_sensitive_text
from .models import AutonomousAuditBundle


def render_audit_markdown(bundle: AutonomousAuditBundle) -> str:
    """Render a deterministic, redacted Markdown audit report from an AutonomousAuditBundle."""
    lines: list[str] = [
        "# BharatAlpha Autonomous Audit, Root-Cause & Independent Verification Report",
        "",
        f"- **Run ID**: `{bundle.run_id}`",
        f"- **Mode**: `{bundle.mode.value}`",
        f"- **Started (UTC)**: `{bundle.started_at_utc}`",
        f"- **Completed (UTC)**: `{bundle.completed_at_utc}`",
        f"- **Branch**: `{bundle.branch}`",
        f"- **HEAD SHA**: `{bundle.head_sha}`",
        f"- **Base Ref / SHA**: `{bundle.base_ref}` / `{bundle.base_sha}`",
        f"- **PR Number**: `{bundle.pr_number}`",
        "",
        "## Safety Invariants",
        "",
        f"- `TRADING_MODE`: `{bundle.safety_invariants.get('TRADING_MODE')}`",
        f"- `LIVE_ORDERS_ENABLED`: `{bundle.safety_invariants.get('LIVE_ORDERS_ENABLED')}`",
        f"- `LIVE_TRADING_ENABLED`: `{bundle.safety_invariants.get('LIVE_TRADING_ENABLED')}`",
        f"- `READ_ONLY_MODE`: `{bundle.safety_invariants.get('READ_ONLY_MODE')}`",
        f"- `AUTO_MERGE_ALLOWED`: `{bundle.safety_invariants.get('AUTO_MERGE_ALLOWED')}`",
        f"- `DIRECT_PUSH_TO_MAIN_ALLOWED`: `{bundle.safety_invariants.get('DIRECT_PUSH_TO_MAIN_ALLOWED')}`",
        "",
        "## Readiness Verdicts",
        "",
        f"- **Overall Verdict**: `{bundle.readiness.overall_verdict.value}`",
        f"- **Engineering Readiness**: `{bundle.readiness.engineering_readiness.value}`",
        f"- **Unattended Session Readiness**: `{bundle.readiness.unattended_session_readiness.value}`",
        f"- **Recommendation**: {bundle.readiness.recommendation}",
        "",
        "| Domain | Verdict | Engineering Mandatory | Unattended Session Mandatory | Evidence Summary |",
        "|---|---|---|---|---|",
    ]
    for dom in bundle.readiness.domains:
        lines.append(
            f"| `{dom.domain}` | `{dom.verdict.value}` | `{dom.mandatory_for_engineering}` | "
            f"`{dom.mandatory_for_unattended_session}` | {dom.evidence_summary} |"
        )

    lines.extend(["", f"## Code & Security Findings ({len(bundle.findings)})", ""])
    if not bundle.findings:
        lines.append("No findings reported.")
    else:
        for f in bundle.findings:
            loc = f"{f.file_path}:{f.line_number}" if f.line_number else f.file_path
            lines.append(
                f"- **[{f.severity.value}] `{f.finding_id}`** (`{loc}` / `{f.function_or_path}`): "
                f"{f.what_is_wrong} — *Correction*: {f.recommended_correction}"
            )

    lines.extend(["", f"## Root Cause Analysis ({len(bundle.root_causes)})", ""])
    if not bundle.root_causes:
        lines.append("No unresolved failures or findings requiring root-cause records.")
    else:
        for rc in bundle.root_causes:
            lines.append(
                f"- **`{rc.finding_id}`** (`{rc.category.value}`, basis=`{rc.evidence_basis.value}`, "
                f"confidence=`{rc.confidence.value}`, reproduced=`{rc.reproduced}`): "
                f"divergence at `{rc.first_divergence_point}` — {rc.actual_behavior}"
            )

    lines.extend(["", f"## Remediation Log ({len(bundle.remediations)})", ""])
    if not bundle.remediations:
        lines.append("No remediations required or executed in this run.")
    else:
        for rem in bundle.remediations:
            lines.append(
                f"- **`{rem.finding_id}`**: status=`{rem.status.value}`, "
                f"cycles=`{len(rem.attempts)}/{rem.max_cycles_allowed}`, "
                f"human_approval_required=`{rem.requires_human_approval}` — {rem.exact_correction}"
            )

    lines.extend(["", "## Independent Verification", ""])
    lines.append(
        f"- **Verifier Status**: `{bundle.verification.status.value}` "
        f"(Audit Sentinel=`{bundle.verification.sentinel_overall_status}`, exit=`{bundle.verification.sentinel_exit_code}`)"
    )
    if bundle.verification.pytest_runs:
        lines.append("")
        lines.append("| Suite | Executed | Exit | Passed | Failed | Skipped | Errors |")
        lines.append("|---|---|---:|---:|---:|---:|---:|")
        for pr in bundle.verification.pytest_runs:
            lines.append(
                f"| `{pr.suite_name}` | `{pr.executed}` | `{pr.exit_code}` | "
                f"{pr.passed} | {pr.failed} | {pr.skipped} | {pr.errors} |"
            )

    if bundle.verification.mutation_probes:
        lines.append("")
        lines.append("| Probe ID | Passed | Description | Actual Outcome |")
        lines.append("|---|---|---|---|")
        for mp in bundle.verification.mutation_probes:
            lines.append(f"| `{mp.probe_id}` | `{mp.passed}` | {mp.description} | {mp.actual_outcome} |")

    lines.extend(["", "## Workflow & Log Investigation", ""])
    lines.append(
        f"- **Log Investigation Status**: `{bundle.log_investigation.status.value}` "
        f"(GH CLI available=`{bundle.log_investigation.github_cli_available}`, "
        f"runs inspected=`{len(bundle.log_investigation.workflow_runs)}`)"
    )
    if bundle.log_investigation.blocked_sources:
        lines.append("- **Blocked / Unavailable Log Sources**:")
        for b in bundle.log_investigation.blocked_sources:
            lines.append(f"  - {b}")

    if bundle.readiness.outstanding_risks:
        lines.extend(["", "## Outstanding Risks & Limitations", ""])
        for risk in bundle.readiness.outstanding_risks:
            lines.append(f"- {risk}")

    lines.append("")
    return redact_sensitive_text("\n".join(lines))
