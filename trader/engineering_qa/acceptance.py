"""Final acceptance report (Section 11).

The verdict is computed, never asserted:

* ``FAIL``    – any mandatory criterion FAILED, any cycle's latest attempt FAILED/TIMEOUT, or a safety
                check found a violation in the code.
* ``BLOCKED`` – unresolved safety conflict, missing approval, or any mandatory criterion / cycle BLOCKED.
* ``UNKNOWN`` – evidence missing: a mandatory criterion not verified with evidence, a cycle not run,
                no safety verification, or a stale final acceptance.
* ``PASS``    – every mandatory criterion VERIFIED with evidence by a non-implementer, all seven cycles
                PASS (final acceptance current), and safety verification clean.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .knowledge_base import KnowledgeBase, write_json_atomic
from .models import CycleId, EvidenceKind, FinalStatus, ProcessViolationError, VerificationStatus, utc_now_iso
from .requirements import Requirement, RequirementStatus
from .runner import run_git
from .safety import REPO_ROOT, SafetyReport
from .scope import evaluate_change_set
from .semantic_review import SemanticReviewRecord, verify_semantic_review
from .verification import VerificationLedger

DEFAULT_REPORT_DIR = REPO_ROOT / "docs" / "engineering-qa" / "reports"


@dataclass
class AcceptanceInputs:
    requirement: Requirement
    ledger: VerificationLedger
    safety: SafetyReport | None
    implementation_summary: str = ""
    root_causes: list[str] = field(default_factory=list)
    fixes_applied: list[str] = field(default_factory=list)
    known_issues: list[str] = field(default_factory=list)
    git_branch: str | None = None
    git_commit: str | None = None
    pr_url: str | None = None
    repo_root: Path = REPO_ROOT
    semantic_review: SemanticReviewRecord | None = None
    current_diff_text: str | None = None


def compute_final_status(inp: AcceptanceInputs) -> tuple[FinalStatus, list[str]]:
    if inp.semantic_review is None:
        return FinalStatus.BLOCKED, ["missing mandatory independent semantic review"]
    ok, rev_reason = verify_semantic_review(
        inp.semantic_review,
        expected_req_id=inp.requirement.req_id,
        current_commit_sha=inp.git_commit or "",
        current_diff_text=inp.current_diff_text or "",
    )
    if not ok:
        return FinalStatus.FAIL, [f"semantic review failed: {rev_reason}"]
    reasons: list[str] = []
    req, ledger = inp.requirement, inp.ledger
    fail = blocked = unknown = False

    if req.safety_conflicts:
        blocked = True
        reasons.append("unresolved safety conflict(s): " + ", ".join(c.rule for c in req.safety_conflicts))
    if req.status is RequirementStatus.AWAITING_APPROVAL:
        blocked = True
        reasons.append("requirement is AWAITING_APPROVAL for safety-critical path(s)")
    if req.files_changed:
        scope = evaluate_change_set(req.files_changed, inp.repo_root, approved_prefixes=req.approved_prefixes())
        if scope.blocked:
            fail = True
            reasons.append("forbidden path(s) in files_changed: " + ", ".join(c.path for c in scope.blocked))
        if scope.needs_approval:
            blocked = True
            reasons.append("unapproved safety-critical path(s): " + ", ".join(c.path for c in scope.needs_approval))

    if inp.safety is None:
        unknown = True
        reasons.append("no safety verification recorded")
    else:
        code_findings = [f for f in inp.safety.findings if f.code != "ACTIVE_PAPER_SESSION"]
        if code_findings:
            fail = True
            reasons.append(f"{len(code_findings)} safety finding(s): " + ", ".join(sorted({f.code for f in code_findings})))

    mandatory = [ac for ac in req.acceptance_criteria if ac.mandatory]
    if not mandatory:
        unknown = True
        reasons.append("no mandatory acceptance criteria defined")
    for ac in mandatory:
        if ac.status in (VerificationStatus.FAIL, VerificationStatus.TIMEOUT):
            fail = True
            reasons.append(f"{ac.ac_id} {ac.status.value}")
        elif ac.status is VerificationStatus.BLOCKED:
            blocked = True
            reasons.append(f"{ac.ac_id} BLOCKED")
        elif ac.status is not VerificationStatus.PASS or not ac.evidence:
            unknown = True
            reasons.append(f"{ac.ac_id} not verified with evidence ({ac.status.value})")
        elif ac.verified_by is None or ac.verified_by is req.implementer_role:
            unknown = True
            reasons.append(f"{ac.ac_id} lacks independent verification")

    for cycle in CycleId:
        st = ledger.latest_status(cycle)
        if st in (VerificationStatus.FAIL, VerificationStatus.TIMEOUT):
            fail = True
            reasons.append(f"cycle {int(cycle)} ({cycle.title}) latest attempt {st.value}")
        elif st is VerificationStatus.BLOCKED:
            blocked = True
            reasons.append(f"cycle {int(cycle)} ({cycle.title}) BLOCKED")
        elif st is not VerificationStatus.PASS:
            unknown = True
            reasons.append(f"cycle {int(cycle)} ({cycle.title}) {st.value}")
    if ledger.latest_status(CycleId.FINAL_ACCEPTANCE) is VerificationStatus.PASS and not ledger.final_acceptance_is_current():
        unknown = True
        reasons.append("final acceptance is stale (earlier cycles re-run afterwards)")

    if fail:
        return FinalStatus.FAIL, reasons
    if blocked:
        return FinalStatus.BLOCKED, reasons
    if unknown:
        return FinalStatus.UNKNOWN, reasons
    return FinalStatus.PASS, ["all mandatory acceptance criteria verified; all seven cycles PASS; safety clean"]


def _git(args: list[str], repo_root: Path = REPO_ROOT) -> str | None:
    try:
        res = run_git(args, repo_root=repo_root, timeout_s=60)
    except Exception:
        return None
    return res.stdout.strip() if res.returncode == 0 else None


def build_report(inp: AcceptanceInputs, kb: KnowledgeBase | None = None) -> dict[str, Any]:
    status, reasons = compute_final_status(inp)
    req, ledger = inp.requirement, inp.ledger
    commands = [
        {"cycle": int(a.cycle), "role": a.role.value, **e.to_dict()}
        for a in ledger.attempts
        for e in a.evidence
        if e.kind is EvidenceKind.COMMAND
    ]
    reviews = [
        {"cycle": int(a.cycle), "role": a.role.value, "status": a.status.value, "summary": a.summary,
         "findings": a.findings}
        for a in ledger.attempts
        if a.cycle in (CycleId.INDEPENDENT_REVIEW,) or any(e.kind is EvidenceKind.REVIEW for e in a.evidence)
    ]
    runtime = [
        {"cycle": int(a.cycle), "role": a.role.value, **e.to_dict()}
        for a in ledger.attempts
        for e in a.evidence
        if e.kind in (EvidenceKind.RUNTIME_OUTPUT, EvidenceKind.LOG, EvidenceKind.ARTIFACT)
    ]
    regression = [a.to_dict() for a in ledger.attempts if a.cycle is CycleId.REGRESSION]
    related = []
    if kb is not None:
        bugs = kb.bugs()
        related = [bugs[b].to_dict() for b in req.related_bugs if b in bugs]
    return {
        "generated_at": utc_now_iso(),
        "req_id": req.req_id,
        "1_original_requirement": req.original_text,
        "2_implementation_summary": inp.implementation_summary,
        "3_files_changed": req.files_changed,
        "4_root_causes": inp.root_causes,
        "5_fixes_applied": inp.fixes_applied,
        "6_tests_executed": commands,
        "7_test_results": [
            {"command": c["command"], "exit_code": c["exit_code"], "status": c["status"], "metrics": c["metrics"]}
            for c in commands
        ],
        "8_regression_results": regression,
        "9_independent_qa_findings": reviews,
        "10_runtime_verification_evidence": runtime,
        "11_safety_verification": inp.safety.to_dict() if inp.safety else None,
        "12_remaining_known_issues": inp.known_issues,
        "13_git": {
            "branch": inp.git_branch or _git(["rev-parse", "--abbrev-ref", "HEAD"], inp.repo_root),
            "commit": inp.git_commit or _git(["rev-parse", "HEAD"], inp.repo_root),
            "pr_url": inp.pr_url,
        },
        "14_final_status": status.value,
        "final_status_reasons": reasons,
        "acceptance_criteria": [ac.to_dict() for ac in req.acceptance_criteria],
        "cycle_summary": ledger.summary(),
        "related_bugs": related,
    }


def _md_escape(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    L: list[str] = []
    L.append(f"# BEQC Final Acceptance Report — {report['req_id']}")
    L.append("")
    L.append(f"**Final status: `{report['14_final_status']}`**  ")
    L.append(f"Generated: {report['generated_at']}")
    L.append("")
    for r in report["final_status_reasons"]:
        L.append(f"- {r}")
    L.append("")
    L.append("## 1. Original requirement")
    L.append("")
    L.append("> " + "\n> ".join(report["1_original_requirement"].strip().splitlines()[:60]))
    if len(report["1_original_requirement"].strip().splitlines()) > 60:
        L.append("> … (truncated; full text in the requirement record)")
    L.append("")
    L.append("## 2. Implementation summary")
    L.append("")
    L.append(report["2_implementation_summary"] or "_not provided_")
    L.append("")
    L.append("## 3. Files changed")
    L.append("")
    L.extend(f"- `{f}`" for f in report["3_files_changed"]) if report["3_files_changed"] else L.append("_none recorded_")
    L.append("")
    L.append("## 4. Root causes of discovered bugs")
    L.append("")
    L.extend(f"- {x}" for x in report["4_root_causes"]) if report["4_root_causes"] else L.append("_none_")
    L.append("")
    L.append("## 5. Fixes applied")
    L.append("")
    L.extend(f"- {x}" for x in report["5_fixes_applied"]) if report["5_fixes_applied"] else L.append("_none_")
    L.append("")
    L.append("## 6–7. Tests executed and results")
    L.append("")
    L.append("| Cycle | Role | Command | Exit | Status | Pytest | Log |")
    L.append("|---|---|---|---|---|---|---|")
    for c in report["6_tests_executed"]:
        py = c.get("metrics", {}).get("pytest")
        pys = (
            f"{py['passed']} passed / {py['failed']} failed / {py['errors']} errors / {py['skipped']} skipped"
            if py and py.get("parsed")
            else "—"
        )
        L.append(
            f"| {c['cycle']} | {c['role']} | `{_md_escape(c['command'])}` | {c['exit_code']} | {c['status']} | {pys} | "
            f"`{c.get('log_path') or ''}` |"
        )
    L.append("")
    L.append("## 8. Regression results")
    L.append("")
    for a in report["8_regression_results"]:
        L.append(f"- attempt {a['attempt']} by `{a['role']}`: **{a['status']}** — {a['summary']}")
    if not report["8_regression_results"]:
        L.append("_regression cycle not run_")
    L.append("")
    L.append("## 9. Independent QA findings")
    L.append("")
    for r in report["9_independent_qa_findings"]:
        L.append(f"### Cycle {r['cycle']} — `{r['role']}` — {r['status']}")
        L.append("")
        L.append(r["summary"])
        for f in r["findings"]:
            L.append(f"- {f}")
        L.append("")
    L.append("## 10. Runtime verification evidence")
    L.append("")
    for e in report["10_runtime_verification_evidence"]:
        L.append(f"- [{e['kind']}] {e['description']} (by `{e['recorded_by']}`)")
        if e.get("output_excerpt"):
            L.append("")
            L.append("```text")
            L.append(e["output_excerpt"][:2500])
            L.append("```")
    if not report["10_runtime_verification_evidence"]:
        L.append("_no runtime evidence recorded_")
    L.append("")
    L.append("## 11. Safety verification")
    L.append("")
    s = report["11_safety_verification"]
    if s is None:
        L.append("_not run_ → status cannot be PASS")
    else:
        L.append(f"- Result: **{'CLEAN' if s['ok'] else 'FINDINGS'}**; checks: {', '.join(s['checks_run'])}")
        for f in s["findings"]:
            L.append(f"- `{f['code']}` ({f['severity']}) {f['location']}: {f['message']}")
    L.append("")
    L.append("## 12. Remaining known issues")
    L.append("")
    L.extend(f"- {x}" for x in report["12_remaining_known_issues"]) if report["12_remaining_known_issues"] else L.append("_none_")
    L.append("")
    L.append("## 13. Git")
    L.append("")
    g = report["13_git"]
    L.append(f"- Branch: `{g['branch']}`")
    L.append(f"- Commit: `{g['commit']}`")
    L.append(f"- PR: {g['pr_url'] or '_not yet opened_'}")
    L.append("")
    L.append("## 14. Final status")
    L.append("")
    L.append(f"**`{report['14_final_status']}`**")
    L.append("")
    L.append("### Acceptance criteria")
    L.append("")
    L.append("| ID | Mandatory | Status | Verified by | Description |")
    L.append("|---|---|---|---|---|")
    for ac in report["acceptance_criteria"]:
        L.append(
            f"| {ac['ac_id']} | {'yes' if ac['mandatory'] else 'no'} | {ac['status']} | {ac['verified_by'] or '—'} | "
            f"{_md_escape(ac['description'])} |"
        )
    L.append("")
    L.append("### Cycle summary")
    L.append("")
    L.append("| Cycle | Title | Status | Attempts |")
    L.append("|---|---|---|---|")
    for k, v in report["cycle_summary"].items():
        L.append(f"| {k} | {v['title']} | {v['status']} | {v['attempts']} |")
    L.append("")
    return "\n".join(L)


def write_report(report: dict[str, Any], out_dir: Path = DEFAULT_REPORT_DIR) -> tuple[Path, Path]:
    import re

    req_id = str(report.get("req_id", ""))
    if not re.fullmatch(r"REQ-\d{4,}", req_id):
        raise ProcessViolationError(f"invalid requirement id {req_id!r}")
    out_dir.mkdir(parents=True, exist_ok=True)
    jp = out_dir / f"{req_id}_ACCEPTANCE.json"
    mp = out_dir / f"{req_id}_ACCEPTANCE.md"
    write_json_atomic(jp, report)
    mp.write_text(render_markdown(report), encoding="utf-8")
    return jp, mp
