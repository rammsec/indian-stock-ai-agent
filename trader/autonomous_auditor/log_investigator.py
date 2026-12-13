"""Specialist B — Log Investigator for BharatAlpha Autonomous Auditor.

Inspects real GitHub Actions workflow runs/jobs/steps/logs and local operational logs.
Explicitly distinguishes primary failures from downstream errors, checks whether later retries
concealed issues, marks unavailable logs as BLOCKED (never guesses or claims uninspected logs),
and redacts all credentials/tokens before storage.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .config import AuditorConfig
from .evidence import redact_sensitive_text, utc_now_iso
from .github_integration import ReadOnlyGitHubClient
from .models import (
    LocalLogSourceEvidence,
    LogInvestigationReport,
    ReadinessVerdict,
    WorkflowRunEvidence,
)

_PRIMARY_ERROR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAssertionError\b.*"),
    re.compile(r"\bFAILED\s+tests/[^\s]+.*"),
    re.compile(r"\b(?:RuntimeError|ValueError|TypeError|KeyError|ImportError|ModuleNotFoundError|SyntaxError|CorruptCheckpointError|UnresolvedEODPositionError|UpstoxSafetyViolationError):.*"),
    re.compile(r"^E\s+assert\s+.*"),
    re.compile(r"##\[error\].*"),
    re.compile(r"\bERROR\b.*"),
)


def extract_primary_and_downstream_errors(log_lines: list[str]) -> tuple[str | None, list[str]]:
    """Locate the first meaningful error and collect distinct downstream errors."""
    matched: list[str] = []
    for raw in log_lines:
        clean = redact_sensitive_text(raw).strip()
        if not clean:
            continue
        for pat in _PRIMARY_ERROR_PATTERNS:
            m = pat.search(clean)
            if m:
                snippet = clean[-240:] if len(clean) > 240 else clean
                if snippet not in matched:
                    matched.append(snippet)
                break
    if not matched:
        return None, []
    return matched[0], matched[1:8]


class LogInvestigator:
    """Specialist B: Investigates GitHub Actions runs, failure logs, and local runtime logs."""

    def __init__(
        self,
        config: AuditorConfig,
        *,
        github_client: ReadOnlyGitHubClient | None = None,
    ) -> None:
        self.config = config
        self.gh = github_client or ReadOnlyGitHubClient(config.repo_root)

    def investigate(
        self,
        *,
        pr_number: int | None = None,
        branch: str | None = None,
    ) -> LogInvestigationReport:
        now_utc = utc_now_iso()
        target_branch = branch or self.gh.current_branch()
        pr_meta = None
        gh_ok = False
        notes: list[str] = []
        blocked_sources: list[str] = []
        workflow_runs: list[WorkflowRunEvidence] = []

        if self.config.inspect_github:
            gh_ok = self.gh.is_gh_available()
            if not gh_ok:
                blocked_sources.append("github_actions_runs: gh CLI unavailable or unauthenticated")
                notes.append("GitHub Actions log inspection BLOCKED: gh CLI unavailable or unauthenticated.")
            else:
                if pr_number is not None:
                    pr_meta = self.gh.get_pr_metadata(pr_number)
                    if pr_meta and pr_meta.get("headRefName"):
                        target_branch = str(pr_meta["headRefName"])
                raw_runs, err = self.gh.list_workflow_runs(
                    branch=target_branch,
                    limit=self.config.workflow_run_limit,
                )
                if err is not None or raw_runs is None:
                    blocked_sources.append(f"github_actions_runs: {err}")
                    notes.append(f"GitHub Actions run list failed: {err}")
                else:
                    workflow_runs = self._inspect_workflow_runs(raw_runs, blocked_sources)
        else:
            blocked_sources.append("github_actions_runs: GitHub inspection disabled by configuration")
            notes.append("GitHub Actions log inspection skipped/disabled (marked BLOCKED).")

        local_sources = self._inspect_local_log_sources(blocked_sources)

        # Detect recurring failures across workflow runs
        err_counter: Counter[str] = Counter()
        for run in workflow_runs:
            if run.first_meaningful_error:
                key = run.first_meaningful_error[:120]
                err_counter[key] += 1
        recurring = [msg for msg, count in err_counter.items() if count >= 2]

        # Determine log investigation status honestly (fail-closed)
        latest_by_wf: dict[str, WorkflowRunEvidence] = {}
        for run in workflow_runs:
            if run.workflow_name not in latest_by_wf:
                latest_by_wf[run.workflow_name] = run

        has_latest_ci_failure = any(
            r.conclusion.lower() not in ("success", "neutral")
            for r in latest_by_wf.values()
        )
        if has_latest_ci_failure:
            status = ReadinessVerdict.FAIL
        elif not workflow_runs and self.config.inspect_github:
            status = ReadinessVerdict.BLOCKED
        elif any(s.startswith("github_actions") for s in blocked_sources):
            status = ReadinessVerdict.BLOCKED
        else:
            status = ReadinessVerdict.PASS

        return LogInvestigationReport(
            investigated_at_utc=now_utc,
            pr_number=pr_number,
            branch=target_branch,
            github_cli_available=gh_ok,
            workflow_runs=workflow_runs,
            local_log_sources=local_sources,
            recurring_failures=recurring,
            blocked_sources=blocked_sources,
            status=status,
            notes=notes,
        )

    def _inspect_workflow_runs(
        self,
        raw_runs: list[dict[str, Any]],
        blocked_sources: list[str],
    ) -> list[WorkflowRunEvidence]:
        # Track latest conclusion per workflow to detect retry-concealed failures
        latest_success_by_wf: dict[str, bool] = {}
        for item in raw_runs:
            wf = str(item.get("workflowName") or "unknown")
            if wf not in latest_success_by_wf:
                latest_success_by_wf[wf] = str(item.get("conclusion") or "").lower() == "success"

        results: list[WorkflowRunEvidence] = []
        failed_logs_fetched = 0
        for item in raw_runs:
            run_id = str(item.get("databaseId") or "")
            wf_name = str(item.get("workflowName") or "unknown")
            head_sha = str(item.get("headSha") or "")
            status = str(item.get("status") or "")
            conclusion = str(item.get("conclusion") or "")
            event = str(item.get("event") or "")
            created_at = str(item.get("createdAt") or "")
            url = str(item.get("url") or "")

            failed_jobs: list[str] = []
            failed_steps: list[str] = []
            first_err: str | None = None
            downstream: list[str] = []
            excerpt: list[str] = []
            log_completeness = "UNAVAILABLE"

            # Inspect job/step details for failed runs and latest successful runs
            is_failed = conclusion.lower() in ("failure", "timed_out", "cancelled", "action_required")
            if run_id and (is_failed or len(results) < 3):
                run_detail, job_err = self.gh.get_run_jobs(run_id)
                if job_err is not None or run_detail is None:
                    blocked_sources.append(f"gh_run_jobs:{run_id}: {job_err}")
                else:
                    for job in run_detail.get("jobs", []) or []:
                        if str(job.get("conclusion") or "").lower() != "success":
                            failed_jobs.append(str(job.get("name") or "unknown_job"))
                        for step in job.get("steps", []) or []:
                            if str(step.get("conclusion") or "").lower() not in ("success", "skipped", "neutral", ""):
                                failed_steps.append(f"{job.get('name')}:{step.get('name')}")

                if is_failed and failed_logs_fetched < 3:
                    failed_logs_fetched += 1
                    lines, completeness, log_err = self.gh.get_run_failure_logs(run_id)
                    log_completeness = completeness
                    if log_err is not None:
                        blocked_sources.append(f"gh_run_logs:{run_id}: {log_err}")
                    else:
                        first_err, downstream = extract_primary_and_downstream_errors(lines)
                        excerpt = lines[-15:] if lines else []
                elif not is_failed:
                    log_completeness = "JOB_METADATA_ONLY"

            later_retry_succeeded = bool(is_failed and latest_success_by_wf.get(wf_name, False))
            # Flag whether a retry on the exact same SHA succeeded (possible flake/concealed issue)
            same_sha_later_pass = any(
                str(other.get("workflowName") or "") == wf_name
                and str(other.get("headSha") or "") == head_sha
                and str(other.get("conclusion") or "").lower() == "success"
                for other in raw_runs
            )
            results.append(
                WorkflowRunEvidence(
                    run_id=run_id,
                    workflow_name=wf_name,
                    head_sha=head_sha,
                    status=status,
                    conclusion=conclusion,
                    event=event,
                    created_at_utc=created_at,
                    url=url,
                    failed_jobs=tuple(failed_jobs),
                    failed_steps=tuple(failed_steps),
                    log_completeness=log_completeness,
                    first_meaningful_error=first_err,
                    downstream_errors=tuple(downstream),
                    log_excerpt=tuple(excerpt),
                    later_retry_succeeded=later_retry_succeeded,
                    retry_concealed_issue=bool(is_failed and same_sha_later_pass),
                )
            )
        return results

    def _inspect_local_log_sources(self, blocked_sources: list[str]) -> list[LocalLogSourceEvidence]:
        sources: list[LocalLogSourceEvidence] = []

        # 1. Local Audit Sentinel report
        sentinel_json = self.config.repo_root / "artifacts/audit_sentinel/latest_report.json"
        if sentinel_json.exists():
            try:
                data = json.loads(sentinel_json.read_text(encoding="utf-8"))
                errs = tuple(
                    f"{f.get('rule_id')}: {f.get('description')}"
                    for f in data.get("findings", [])[:10]
                )
                sources.append(
                    LocalLogSourceEvidence(
                        source_name="audit_sentinel_latest_report",
                        path_or_ref="artifacts/audit_sentinel/latest_report.json",
                        available=True,
                        status="INSPECTED",
                        entries_inspected=int(data.get("rules_executed", 0)),
                        errors_detected=errs,
                        summary=f"overall_status={data.get('overall_status')}, exit_code={data.get('exit_code')}",
                    )
                )
            except Exception as exc:
                sources.append(
                    LocalLogSourceEvidence(
                        source_name="audit_sentinel_latest_report",
                        path_or_ref="artifacts/audit_sentinel/latest_report.json",
                        available=True,
                        status="ERROR",
                        summary=f"Failed to parse JSON: {type(exc).__name__}",
                    )
                )
        else:
            sources.append(
                LocalLogSourceEvidence(
                    source_name="audit_sentinel_latest_report",
                    path_or_ref="artifacts/audit_sentinel/latest_report.json",
                    available=False,
                    status="BLOCKED_UNAVAILABLE",
                    summary="No prior Audit Sentinel report artifact on disk.",
                )
            )

        # 2. Local forward-soak / paper-runner / watchdog / reconciliation logs
        soak_dir = self.config.repo_root / "data/forward_soak"
        if soak_dir.exists() and any(soak_dir.rglob("*")):
            files = [p for p in soak_dir.rglob("*") if p.is_file()]
            sources.append(
                LocalLogSourceEvidence(
                    source_name="local_forward_soak_logs",
                    path_or_ref="data/forward_soak/",
                    available=True,
                    status="INSPECTED",
                    entries_inspected=len(files),
                    summary=f"Found {len(files)} local soak/checkpoint artifact file(s).",
                )
            )
        else:
            blocked_sources.append("local_forward_soak_logs: no live paper-session logs in this environment")
            sources.append(
                LocalLogSourceEvidence(
                    source_name="local_forward_soak_logs",
                    path_or_ref="data/forward_soak/",
                    available=False,
                    status="BLOCKED_UNAVAILABLE",
                    summary="No local market-hours paper session, watchdog, or checkpoint logs present in this VM.",
                )
            )

        # 3. Windows Task Scheduler & Lenovo Yoga 7i live execution logs (honestly BLOCKED in Linux VM)
        blocked_sources.append(
            "windows_task_scheduler_logs: local Windows host (Lenovo Yoga 7i) runtime logs are not accessible from this Linux VM"
        )
        sources.append(
            LocalLogSourceEvidence(
                source_name="windows_task_scheduler_logs",
                path_or_ref="Lenovo Yoga 7i / Windows Task Scheduler",
                available=False,
                status="BLOCKED_UNAVAILABLE",
                summary="Unavailable from Linux cloud VM; requires on-host inspection or telemetry export after live session.",
            )
        )

        # 4. Market-hours authenticated Upstox live feed smoke test logs
        blocked_sources.append(
            "market_hours_upstox_live_feed_logs: no authenticated live NSE market-hours feed logs available in this run"
        )
        sources.append(
            LocalLogSourceEvidence(
                source_name="market_hours_upstox_live_feed_logs",
                path_or_ref="Upstox V3 Live Market-Hours Feed",
                available=False,
                status="BLOCKED_UNAVAILABLE",
                summary="Market-hours authenticated live feed verification must be executed during NSE hours (09:15-15:30 IST).",
            )
        )

        return sources
