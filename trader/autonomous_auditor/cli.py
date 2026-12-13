"""CLI entrypoint for BharatAlpha Autonomous Audit, Root-Cause & Independent Verification Agent.

Default behavior is strictly AUDIT-ONLY. Automatic remediation is disabled unless explicitly
requested via `--propose-remediation` (isolated dry-run) or `--execute-remediation` (isolated
worktree patch application on non-main branches only).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import (
    AuditorConfig,
    AuditorConfigError,
    AuditorSafetyViolationError,
    MAX_REMEDIATION_CYCLES_HARD_LIMIT,
)
from .models import AuditorMode, ReadinessVerdict
from .orchestrator import AutonomousAuditOrchestrator
from .remediation import build_default_handler_registry


def verdict_to_exit_code(verdict: ReadinessVerdict) -> int:
    if verdict == ReadinessVerdict.PASS:
        return 0
    if verdict == ReadinessVerdict.FAIL:
        return 1
    if verdict in (ReadinessVerdict.BLOCKED, ReadinessVerdict.CONDITIONAL):
        return 2
    return 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="BharatAlpha Autonomous Audit, Root-Cause, Remediation & Independent Verification Agent"
    )
    parser.add_argument(
        "--mode",
        default="full",
        choices=[m.value for m in AuditorMode],
        help="Execution mode: pr, full, logs, remediate, verify, readiness (default: full audit-only)",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Repository root path (default: current working directory)",
    )
    parser.add_argument(
        "--base-ref",
        type=str,
        default="origin/main",
        help="Base git ref for PR diff checks (default: origin/main)",
    )
    parser.add_argument(
        "--pr-number",
        type=int,
        default=None,
        help="Optional GitHub Pull Request number to inspect",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Root directory for permanent evidence packages (default: artifacts/autonomous_auditor_security)",
    )
    parser.add_argument(
        "--max-remediation-cycles",
        type=int,
        default=MAX_REMEDIATION_CYCLES_HARD_LIMIT,
        help="Maximum bounded remediation cycles per defect (1..3, default: 3)",
    )
    parser.add_argument(
        "--propose-remediation",
        action="store_true",
        help="Run vetted remediation handlers in isolated worktree dry-run mode without modifying primary tree",
    )
    parser.add_argument(
        "--execute-remediation",
        "--apply-remediations",
        dest="execute_remediation",
        action="store_true",
        help="Explicitly execute vetted remediation handlers in an isolated worktree and apply validated patch to feature branch",
    )
    parser.add_argument(
        "--list-handlers",
        action="store_true",
        help="Enumerate all registered vetted remediation handlers with their permitted file manifests and exit",
    )
    parser.add_argument(
        "--run-full-pytest",
        action="store_true",
        help="Also run full intraday & phase6 pytest suites inside Independent Verifier",
    )
    parser.add_argument(
        "--skip-github",
        action="store_true",
        help="Skip live GitHub CLI inspection (marks CI log evidence BLOCKED)",
    )
    parser.add_argument(
        "--no-sentinel-tests",
        action="store_true",
        help="Do not run pytest inside Audit Sentinel (will fail closed if test evidence is required)",
    )

    try:
        args = parser.parse_args(argv)
        repo_root = args.repo_root.resolve()
        if args.list_handlers:
            reg = build_default_handler_registry(repo_root)
            handlers = reg.list_handlers()
            if not handlers:
                print("REMEDIATION_UNAVAILABLE: No safe remediation handlers are registered.")
                return 2
            print(json.dumps({"registered_handlers": handlers}, indent=2))
            return 0

        cfg = AuditorConfig(
            repo_root=repo_root,
            mode=AuditorMode(args.mode),
            base_ref=args.base_ref,
            pr_number=args.pr_number,
            output_root=args.output_dir,
            max_remediation_cycles=args.max_remediation_cycles,
            apply_remediations=bool(args.execute_remediation),
            propose_remediations=bool(args.propose_remediation),
            run_full_pytest=bool(args.run_full_pytest),
            run_sentinel_tests=not bool(args.no_sentinel_tests),
            require_test_evidence=True,
            run_mutation_probes=True,
            inspect_github=not bool(args.skip_github),
        )
        orchestrator = AutonomousAuditOrchestrator(cfg)
        if cfg.mode == AuditorMode.REMEDIATE and len(orchestrator.remediation_engineer.registry) == 0:
            print("REMEDIATION_UNAVAILABLE: Handler registry is empty; cannot execute automatic remediation.")
            return 2

        cmd_str = "python3 -m trader.autonomous_auditor.cli " + " ".join(argv or [f"--mode {args.mode}"])
        bundle, written = orchestrator.run(write_evidence=True, command_executed=cmd_str)
    except (AuditorConfigError, AuditorSafetyViolationError) as exc:
        print(f"AUTONOMOUS_AUDITOR_ERROR: {exc}")
        return 3
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 3
    except Exception as exc:
        print(f"AUTONOMOUS_AUDITOR_EXECUTION_ERROR: {type(exc).__name__}: {exc}")
        return 3

    print(
        f"BharatAlpha Autonomous Auditor [{bundle.mode.value}] run_id={bundle.run_id} "
        f"| engineering={bundle.readiness.engineering_readiness.value} "
        f"| unattended_session={bundle.readiness.unattended_session_readiness.value} "
        f"| overall={bundle.readiness.overall_verdict.value} "
        f"| findings={len(bundle.findings)} "
        f"| evidence_files={len(written)} "
        f"| evidence_dir={bundle.evidence_dir}"
    )

    if bundle.mode == AuditorMode.LOGS:
        return verdict_to_exit_code(bundle.log_investigation.status)
    if bundle.mode == AuditorMode.VERIFY:
        return verdict_to_exit_code(bundle.verification.status)
    return verdict_to_exit_code(bundle.readiness.engineering_readiness)


if __name__ == "__main__":
    raise SystemExit(main())
