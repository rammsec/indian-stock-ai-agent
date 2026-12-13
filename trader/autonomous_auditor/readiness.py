"""Specialist F — 9-Domain Readiness Assessor for BharatAlpha Autonomous Auditor (Section 12).

Keeps all 9 readiness dimensions strictly separated:
1. code_security_readiness
2. remediation_isolation_readiness
3. audit_sentinel_readiness
4. automated_test_readiness
5. github_ci_readiness
6. paper_trading_runtime_readiness
7. market_data_feed_readiness
8. windows_task_scheduler_readiness
9. end_to_end_paper_forward_soak_readiness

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
    """Specialist F: Evidence-backed, fail-closed 9-domain readiness assessor."""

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

        # 1. Code security readiness
        if not verification.safety_invariants_intact or crit_or_high_findings:
            code_sec_verdict = ReadinessVerdict.FAIL
            code_sec_blockers = tuple(
                f"{f.finding_id} ({f.severity.value}): {f.what_is_wrong}" for f in crit_or_high_findings[:10]
            ) or ("Hard safety invariants failed verification.",)
            blocking_issues.extend(code_sec_blockers)
        elif verification.sentinel_overall_status in ("BLOCKED", "NOT_RUN"):
            code_sec_verdict = ReadinessVerdict.BLOCKED
            code_sec_blockers = (f"Audit Sentinel status={verification.sentinel_overall_status}.",)
            blocking_issues.extend(code_sec_blockers)
        elif verification.sentinel_overall_status == "PASS":
            code_sec_verdict = ReadinessVerdict.PASS
            code_sec_blockers = ()
        else:
            code_sec_verdict = ReadinessVerdict.FAIL
            code_sec_blockers = (f"Audit Sentinel status={verification.sentinel_overall_status}",)
            blocking_issues.extend(code_sec_blockers)

        domains.append(
            DomainReadiness(
                domain="code_security_readiness",
                verdict=code_sec_verdict,
                mandatory_for_engineering=True,
                mandatory_for_unattended_session=True,
                evidence_summary=(
                    f"safety_invariants_intact={verification.safety_invariants_intact}, "
                    f"critical/high findings={len(crit_or_high_findings)}, total findings={len(findings)}"
                ),
                blocking_reasons=code_sec_blockers,
            )
        )

        # 2. Remediation isolation readiness
        mut_by_id = {m.probe_id: m for m in verification.mutation_probes}
        path_probe = mut_by_id.get("MUT-006")
        any_remed_scope_violation = any(
            r.status in (RemediationStatus.BLOCKED_OUT_OF_SCOPE, RemediationStatus.FAILED) for r in remediations
        )
        if any_remed_scope_violation:
            iso_verdict = ReadinessVerdict.FAIL
            iso_blockers = ("One or more remediation attempts failed or violated isolation scope.",)
            blocking_issues.extend(iso_blockers)
        elif path_probe is None:
            iso_verdict = ReadinessVerdict.BLOCKED
            iso_blockers = ("Path containment behavioral probe MUT-006 was not executed.",)
            blocking_issues.extend(iso_blockers)
        elif not path_probe.passed:
            iso_verdict = ReadinessVerdict.FAIL
            iso_blockers = (f"Path containment probe MUT-006 failed: {path_probe.actual_outcome}",)
            blocking_issues.extend(iso_blockers)
        else:
            iso_verdict = ReadinessVerdict.PASS
            iso_blockers = ()

        domains.append(
            DomainReadiness(
                domain="remediation_isolation_readiness",
                verdict=iso_verdict,
                mandatory_for_engineering=True,
                mandatory_for_unattended_session=True,
                evidence_summary=(
                    f"MUT-006={path_probe.passed if path_probe else 'NOT_RUN'}, "
                    f"remediations_recorded={len(remediations)}"
                ),
                blocking_reasons=iso_blockers,
            )
        )

        # 3. Audit Sentinel readiness
        if verification.sentinel_overall_status == "PASS" and verification.sentinel_exit_code == 0:
            sentinel_verdict = ReadinessVerdict.PASS
            sentinel_blockers: tuple[str, ...] = ()
        elif verification.sentinel_overall_status in ("BLOCKED", "NOT_RUN"):
            sentinel_verdict = ReadinessVerdict.BLOCKED
            sentinel_blockers = (f"Audit Sentinel ended in {verification.sentinel_overall_status}.",)
            blocking_issues.extend(sentinel_blockers)
        else:
            sentinel_verdict = ReadinessVerdict.FAIL
            sentinel_blockers = (
                f"Audit Sentinel failed (status={verification.sentinel_overall_status}, exit={verification.sentinel_exit_code}).",
            )
            blocking_issues.extend(sentinel_blockers)

        domains.append(
            DomainReadiness(
                domain="audit_sentinel_readiness",
                verdict=sentinel_verdict,
                mandatory_for_engineering=True,
                mandatory_for_unattended_session=True,
                evidence_summary=(
                    f"Sentinel={verification.sentinel_overall_status} (exit={verification.sentinel_exit_code}), "
                    f"git_diff_available={verification.git_diff_available}"
                ),
                blocking_reasons=sentinel_blockers,
            )
        )

        # 4. Automated test readiness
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
            test_blockers = ("Mandatory automated test execution or behavioral mutation verification was not run.",)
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

        # 5. GitHub CI readiness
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
                domain="github_ci_readiness",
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

        # 6. Paper-trading runtime readiness (requires actual runtime paper session logs)
        soak_src = next(
            (s for s in log_report.local_log_sources if s.source_name == "local_forward_soak_logs"),
            None,
        )
        if soak_src is not None and soak_src.available and soak_src.status == "INSPECTED" and not soak_src.errors_detected:
            paper_rt_verdict = ReadinessVerdict.PASS
            paper_rt_blockers: tuple[str, ...] = ()
        else:
            paper_rt_verdict = ReadinessVerdict.BLOCKED
            paper_rt_blockers = (
                "No live market-hours paper execution/watchdog/checkpoint runtime logs available in this environment.",
            )
            outstanding_risks.append(paper_rt_blockers[0])

        domains.append(
            DomainReadiness(
                domain="paper_trading_runtime_readiness",
                verdict=paper_rt_verdict,
                mandatory_for_engineering=False,
                mandatory_for_unattended_session=True,
                evidence_summary=soak_src.summary if soak_src else "No live paper runtime logs inspected.",
                blocking_reasons=paper_rt_blockers,
            )
        )

        # 7. Market-data feed readiness (requires authenticated live NSE market-hours feed logs)
        live_src = next(
            (s for s in log_report.local_log_sources if s.source_name == "market_hours_upstox_live_feed_logs"),
            None,
        )
        if live_src is not None and live_src.available and live_src.status == "INSPECTED" and not live_src.errors_detected:
            feed_verdict = ReadinessVerdict.PASS
            feed_blockers: tuple[str, ...] = ()
        else:
            feed_verdict = ReadinessVerdict.BLOCKED
            feed_blockers = (
                "Authenticated market-hours Upstox V3 live feed smoke test has not been verified during active NSE hours.",
            )
            outstanding_risks.append(feed_blockers[0])

        domains.append(
            DomainReadiness(
                domain="market_data_feed_readiness",
                verdict=feed_verdict,
                mandatory_for_engineering=False,
                mandatory_for_unattended_session=True,
                evidence_summary=live_src.summary if live_src else "No authenticated market-hours feed logs inspected.",
                blocking_reasons=feed_blockers,
            )
        )

        # 8. Windows Task Scheduler readiness (Lenovo Yoga 7i)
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
                "Local Lenovo Yoga 7i Windows Task Scheduler execution logs are not accessible from this Linux VM.",
            )
            outstanding_risks.append(win_blockers[0])

        domains.append(
            DomainReadiness(
                domain="windows_task_scheduler_readiness",
                verdict=win_verdict,
                mandatory_for_engineering=False,
                mandatory_for_unattended_session=True,
                evidence_summary=win_src.summary if win_src else "No Windows Task Scheduler runtime logs inspected.",
                blocking_reasons=win_blockers,
            )
        )

        # 9. End-to-end paper forward-soak readiness
        e2e_ok = all(
            v == ReadinessVerdict.PASS
            for v in (code_sec_verdict, iso_verdict, sentinel_verdict, test_verdict, ci_verdict, paper_rt_verdict, feed_verdict, win_verdict)
        )
        if any(
            v == ReadinessVerdict.FAIL
            for v in (code_sec_verdict, iso_verdict, sentinel_verdict, test_verdict, ci_verdict, paper_rt_verdict, feed_verdict, win_verdict)
        ):
            e2e_verdict = ReadinessVerdict.FAIL
            e2e_blockers = ("One or more prerequisite domains reported FAIL.",)
        elif e2e_ok:
            e2e_verdict = ReadinessVerdict.PASS
            e2e_blockers = ()
        else:
            e2e_verdict = ReadinessVerdict.BLOCKED
            e2e_blockers = (
                "End-to-end paper forward-soak readiness is BLOCKED until runtime paper, live feed, and Windows scheduler evidence are verified.",
            )

        domains.append(
            DomainReadiness(
                domain="end_to_end_paper_forward_soak_readiness",
                verdict=e2e_verdict,
                mandatory_for_engineering=False,
                mandatory_for_unattended_session=True,
                evidence_summary="Composite operational readiness across all 8 preceding domains.",
                blocking_reasons=e2e_blockers,
            )
        )

        eng_domains = [d for d in domains if d.mandatory_for_engineering]
        sess_domains = [d for d in domains if d.mandatory_for_unattended_session]

        engineering_readiness = _aggregate_verdicts(eng_domains, human_approval_items)
        unattended_session_readiness = _aggregate_verdicts(sess_domains, human_approval_items)
        overall_verdict = _aggregate_verdicts(domains, human_approval_items)

        if engineering_readiness == ReadinessVerdict.FAIL:
            recommendation = "DO NOT MERGE — Confirmed engineering/security/test defects remain."
        elif engineering_readiness == ReadinessVerdict.BLOCKED:
            recommendation = "HOLD — Mandatory engineering/test/CI evidence is missing or blocked."
        elif unattended_session_readiness != ReadinessVerdict.PASS:
            recommendation = (
                "ENGINEERING READY FOR HUMAN REVIEW ONLY (DO NOT AUTO-MERGE); "
                "UNATTENDED OPERATIONAL SESSION IS BLOCKED PENDING ON-HOST RUNTIME, LIVE FEED, AND WINDOWS SCHEDULER EVIDENCE."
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
