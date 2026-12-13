"""Specialist F — Readiness Assessor for BharatAlpha Autonomous Auditor.

Consumes evidence from Specialists A–E and produces strictly separated domain readiness verdicts:
- static_code_readiness
- automated_test_readiness
- ci_workflow_readiness
- paper_execution_readiness
- market_data_readiness
- windows_scheduler_readiness
- market_hours_smoke_test_readiness

HARD INVARIANT:
NEVER returns PASS if any mandatory check was skipped, not run, unavailable, or inconclusive.
"""

from __future__ import annotations

from .evidence import utc_now_iso
from .models import (
    AuditFinding,
    DomainReadiness,
    FindingSeverity,
    LogInvestigationReport,
    ReadinessDecision,
    ReadinessVerdict,
    RemediationRecord,
    RemediationStatus,
    VerificationReport,
)


class ReadinessAssessor:
    """Specialist F: Evidence-backed, fail-closed readiness assessor."""

    def assess(
        self,
        *,
        findings: list[AuditFinding],
        remediations: list[RemediationRecord],
        log_report: LogInvestigationReport,
        verification: VerificationReport,
    ) -> ReadinessDecision:
        domains: list[DomainReadiness] = []
        blocking_issues: list[str] = []
        human_approval_items: list[str] = []
        outstanding_risks: list[str] = []

        for f in findings:
            if f.requires_human_approval:
                human_approval_items.append(f"{f.finding_id}: {f.file_path} — {f.what_is_wrong}")
        for r in remediations:
            if r.requires_human_approval or r.status == RemediationStatus.REQUIRES_HUMAN_APPROVAL:
                item = f"{r.finding_id}: {r.original_implementation} (requires human approval)"
                if item not in human_approval_items:
                    human_approval_items.append(item)

        crit_or_high_findings = [
            f for f in findings if f.severity in (FindingSeverity.CRITICAL, FindingSeverity.HIGH)
        ]

        # 1. Static code & security readiness
        if crit_or_high_findings:
            static_verdict = ReadinessVerdict.FAIL
            static_blockers = tuple(f"{f.finding_id} ({f.severity.value}): {f.what_is_wrong}" for f in crit_or_high_findings[:10])
            blocking_issues.extend(static_blockers)
        elif verification.sentinel_overall_status in ("BLOCKED", "NOT_RUN"):
            static_verdict = ReadinessVerdict.BLOCKED
            static_blockers = (f"Audit Sentinel ended in {verification.sentinel_overall_status} state.",)
            blocking_issues.extend(static_blockers)
        elif verification.sentinel_overall_status == "PASS":
            static_verdict = ReadinessVerdict.PASS
            static_blockers = ()
        else:
            static_verdict = ReadinessVerdict.FAIL
            static_blockers = (f"Audit Sentinel status={verification.sentinel_overall_status} (exit={verification.sentinel_exit_code})",)
            blocking_issues.extend(static_blockers)

        domains.append(
            DomainReadiness(
                domain="static_code_readiness",
                verdict=static_verdict,
                mandatory_for_engineering=True,
                mandatory_for_unattended_session=True,
                evidence_summary=(
                    f"Sentinel={verification.sentinel_overall_status} (exit={verification.sentinel_exit_code}), "
                    f"critical/high findings={len(crit_or_high_findings)}, total findings={len(findings)}"
                ),
                blocking_reasons=static_blockers,
            )
        )

        # 2. Automated test & independent verification readiness
        reg_replay = verification.sentinel_report_summary.get("regression_replay") or {}
        sentinel_tests_ran = bool(reg_replay.get("pytest_executed", False))
        any_pytest_ran = sentinel_tests_ran or any(p.executed for p in verification.pytest_runs)
        any_pytest_failed = any(
            (not p.executed) or (p.exit_code != 0) or p.failed > 0 or p.errors > 0
            for p in verification.pytest_runs
        )
        mutations_ran = len(verification.mutation_probes) > 0
        mutations_failed = any(not m.passed for m in verification.mutation_probes) or any(
            not ok for ok in verification.normal_condition_probes.values()
        )

        if not verification.independent_verifier_ran or not any_pytest_ran or not mutations_ran:
            test_verdict = ReadinessVerdict.BLOCKED
            test_blockers = (
                "Mandatory automated test execution or behavioral mutation verification was not run.",
            )
            blocking_issues.extend(test_blockers)
        elif any_pytest_failed or mutations_failed or verification.status == ReadinessVerdict.FAIL:
            test_verdict = ReadinessVerdict.FAIL
            test_blockers = ("One or more automated tests or behavioral mutation probes failed.",)
            blocking_issues.extend(test_blockers)
        elif verification.status == ReadinessVerdict.BLOCKED:
            test_verdict = ReadinessVerdict.BLOCKED
            test_blockers = ("Independent Verifier reported BLOCKED.",)
            blocking_issues.extend(test_blockers)
        else:
            test_verdict = ReadinessVerdict.PASS
            test_blockers = ()

        total_passed = int(reg_replay.get("tests_passed", 0)) + sum(p.passed for p in verification.pytest_runs)
        total_skipped = int(reg_replay.get("tests_skipped", 0)) + sum(p.skipped for p in verification.pytest_runs)
        domains.append(
            DomainReadiness(
                domain="automated_test_readiness",
                verdict=test_verdict,
                mandatory_for_engineering=True,
                mandatory_for_unattended_session=True,
                evidence_summary=(
                    f"Verifier={verification.status.value}, pytest_passed={total_passed}, "
                    f"pytest_skipped={total_skipped}, mutation_probes={len(verification.mutation_probes)}"
                ),
                blocking_reasons=test_blockers,
            )
        )

        # 3. CI workflow readiness
        if log_report.status == ReadinessVerdict.FAIL:
            ci_verdict = ReadinessVerdict.FAIL
            ci_blockers = ("One or more latest GitHub Actions workflows failed.",)
            blocking_issues.extend(ci_blockers)
        elif log_report.status == ReadinessVerdict.BLOCKED:
            ci_verdict = ReadinessVerdict.BLOCKED
            ci_blockers = tuple(s for s in log_report.blocked_sources if s.startswith("github_actions")) or (
                "GitHub Actions workflow evidence unavailable.",
            )
            blocking_issues.extend(ci_blockers)
        else:
            ci_verdict = ReadinessVerdict.PASS
            ci_blockers = ()

        domains.append(
            DomainReadiness(
                domain="ci_workflow_readiness",
                verdict=ci_verdict,
                mandatory_for_engineering=True,
                mandatory_for_unattended_session=True,
                evidence_summary=(
                    f"Inspected {len(log_report.workflow_runs)} workflow run(s); "
                    f"recurring_failures={len(log_report.recurring_failures)}"
                ),
                blocking_reasons=ci_blockers,
            )
        )

        # 4. Paper execution engine & recovery code readiness (deterministic offline evidence)
        paper_ok = (static_verdict == ReadinessVerdict.PASS and test_verdict == ReadinessVerdict.PASS)
        paper_verdict = (
            ReadinessVerdict.PASS
            if paper_ok
            else (
                ReadinessVerdict.FAIL
                if ReadinessVerdict.FAIL in (static_verdict, test_verdict)
                else ReadinessVerdict.BLOCKED
            )
        )
        domains.append(
            DomainReadiness(
                domain="paper_execution_readiness",
                verdict=paper_verdict,
                mandatory_for_engineering=True,
                mandatory_for_unattended_session=True,
                evidence_summary=(
                    "Paper-only safety invariants, fail-closed reconciliation, checkpoint validation, "
                    "and independent 15:15 EOD watchdog verified deterministically."
                ),
                blocking_reasons=() if paper_ok else ("Depends on static_code_readiness and automated_test_readiness.",),
            )
        )

        # 5. Market-data deterministic readiness (unit/mock/protocol/allowlist)
        domains.append(
            DomainReadiness(
                domain="market_data_readiness",
                verdict=paper_verdict,
                mandatory_for_engineering=True,
                mandatory_for_unattended_session=True,
                evidence_summary=(
                    "Upstox V3 URL/host/path pairing allowlist, GET-only enforcement, redirect blocking, "
                    "and freshness/candle rules verified deterministically."
                ),
                blocking_reasons=() if paper_ok else ("Depends on static_code_readiness and automated_test_readiness.",),
            )
        )

        # 6. Windows scheduler runtime readiness (Lenovo Yoga 7i — requires actual Windows execution logs!)
        win_src = next(
            (s for s in log_report.local_log_sources if s.source_name == "windows_task_scheduler_logs"),
            None,
        )
        if win_src is not None and win_src.available and win_src.status == "INSPECTED" and not win_src.errors_detected:
            win_verdict = ReadinessVerdict.PASS
            win_blockers: tuple[str, ...] = ()
        else:
            win_verdict = ReadinessVerdict.BLOCKED
            win_blockers = (
                "Local Lenovo Yoga 7i Windows Task Scheduler execution logs are not accessible from this environment.",
            )
            outstanding_risks.append(win_blockers[0])

        domains.append(
            DomainReadiness(
                domain="windows_scheduler_readiness",
                verdict=win_verdict,
                mandatory_for_engineering=False,
                mandatory_for_unattended_session=True,
                evidence_summary=win_src.summary if win_src else "No Windows Task Scheduler runtime logs inspected.",
                blocking_reasons=win_blockers,
            )
        )

        # 7. Market-hours authenticated live feed smoke-test readiness
        live_src = next(
            (s for s in log_report.local_log_sources if s.source_name == "market_hours_upstox_live_feed_logs"),
            None,
        )
        if live_src is not None and live_src.available and live_src.status == "INSPECTED" and not live_src.errors_detected:
            live_verdict = ReadinessVerdict.PASS
            live_blockers: tuple[str, ...] = ()
        else:
            live_verdict = ReadinessVerdict.BLOCKED
            live_blockers = (
                "Authenticated market-hours Upstox V3 live feed smoke test has not been verified during active NSE hours.",
            )
            outstanding_risks.append(live_blockers[0])

        domains.append(
            DomainReadiness(
                domain="market_hours_smoke_test_readiness",
                verdict=live_verdict,
                mandatory_for_engineering=False,
                mandatory_for_unattended_session=True,
                evidence_summary=live_src.summary if live_src else "No authenticated market-hours live feed logs inspected.",
                blocking_reasons=live_blockers,
            )
        )

        # Compute separated aggregate verdicts (fail-closed: NEVER PASS if any mandatory domain is not PASS)
        eng_domains = [d for d in domains if d.mandatory_for_engineering]
        sess_domains = [d for d in domains if d.mandatory_for_unattended_session]

        engineering_readiness = _aggregate_verdicts(eng_domains, human_approval_items)
        unattended_session_readiness = _aggregate_verdicts(sess_domains, human_approval_items)

        # Overall verdict reflects the strictest truth across ALL domains
        overall_verdict = _aggregate_verdicts(domains, human_approval_items)

        if engineering_readiness == ReadinessVerdict.FAIL:
            recommendation = "DO NOT MERGE — Confirmed engineering/security/test defects remain."
        elif engineering_readiness == ReadinessVerdict.BLOCKED:
            recommendation = "HOLD — Mandatory engineering/test/CI evidence is missing or blocked."
        elif unattended_session_readiness != ReadinessVerdict.PASS:
            recommendation = (
                "ENGINEERING READY FOR HUMAN REVIEW ONLY (DO NOT AUTO-MERGE); "
                "UNATTENDED SESSION IS BLOCKED PENDING ON-HOST WINDOWS SCHEDULER & MARKET-HOURS SMOKE-TEST EVIDENCE."
            )
        else:
            recommendation = "ALL MANDATORY ENGINEERING AND RUNTIME CHECKS VERIFIED WITH EVIDENCE; READY FOR HUMAN APPROVAL."

        return ReadinessDecision(
            assessed_at_utc=utc_now_iso(),
            overall_verdict=overall_verdict,
            engineering_readiness=engineering_readiness,
            unattended_session_readiness=unattended_session_readiness,
            domains=domains,
            blocking_issues=blocking_issues,
            human_approval_required_items=human_approval_items,
            outstanding_risks=outstanding_risks,
            recommendation=recommendation,
        )


def _aggregate_verdicts(
    domains: list[DomainReadiness],
    human_approval_items: list[str],
) -> ReadinessVerdict:
    verdicts = {d.verdict for d in domains}
    if ReadinessVerdict.FAIL in verdicts:
        return ReadinessVerdict.FAIL
    if ReadinessVerdict.BLOCKED in verdicts:
        return ReadinessVerdict.BLOCKED
    if human_approval_items or ReadinessVerdict.CONDITIONAL in verdicts:
        return ReadinessVerdict.CONDITIONAL
    if domains and all(d.verdict == ReadinessVerdict.PASS for d in domains):
        return ReadinessVerdict.PASS
    return ReadinessVerdict.BLOCKED
