"""CLI entrypoint for BharatAlpha Autonomous Audit, Root-Cause & Independent Verification Agent.

Usage:
    python3 -m trader.autonomous_auditor.cli --mode pr --base-ref origin/main --pr-number 43
    python3 -m trader.autonomous_auditor.cli --mode full --base-ref origin/main --pr-number 43
    python3 -m trader.autonomous_auditor.cli --mode logs --pr-number 43
    python3 -m trader.autonomous_auditor.cli --mode remediate --max-remediation-cycles 3
    python3 -m trader.autonomous_auditor.cli --mode verify
    python3 -m trader.autonomous_auditor.cli --mode readiness

Exit codes:
    0: Engineering readiness PASS (note: unattended session readiness is reported separately).
    1: FAIL (confirmed defect or verification failure).
    2: BLOCKED (missing mandatory evidence or blocked prerequisite).
    3: Configuration or safety invariant violation error.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from .config import (
    AuditorConfig,
    AuditorConfigError,
    AuditorSafetyViolationError,
    MAX_REMEDIATION_CYCLES_HARD_LIMIT,
)
from .models import AuditorMode, ReadinessVerdict
from .orchestrator import AutonomousAuditOrchestrator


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
        required=True,
        choices=[m.value for m in AuditorMode],
        help="Execution mode: pr, full, logs, remediate, verify, readiness",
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
        help="Root directory for permanent evidence packages (default: artifacts/autonomous_auditor)",
    )
    parser.add_argument(
        "--max-remediation-cycles",
        type=int,
        default=MAX_REMEDIATION_CYCLES_HARD_LIMIT,
        help="Maximum bounded remediation cycles per defect (1..3, default: 3)",
    )
    parser.add_argument(
        "--apply-remediations",
        action="store_true",
        help="Allow bounded scoped remediation handlers to apply changes (still blocked on main & protected paths)",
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
        cfg = AuditorConfig(
            repo_root=args.repo_root.resolve(),
            mode=AuditorMode(args.mode),
            base_ref=args.base_ref,
            pr_number=args.pr_number,
            output_root=args.output_dir,
            max_remediation_cycles=args.max_remediation_cycles,
            apply_remediations=bool(args.apply_remediations),
            run_full_pytest=bool(args.run_full_pytest),
            run_sentinel_tests=not bool(args.no_sentinel_tests),
            require_test_evidence=True,
            run_mutation_probes=True,
            inspect_github=not bool(args.skip_github),
        )
        orchestrator = AutonomousAuditOrchestrator(cfg)
        bundle, written = orchestrator.run(write_evidence=True)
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

    # In logs/verify/remediate/pr/full/readiness modes, exit code reflects engineering readiness
    # (or verification/log status for dedicated modes) while never returning 0 on FAIL/BLOCKED.
    if bundle.mode == AuditorMode.LOGS:
        return verdict_to_exit_code(bundle.log_investigation.status)
    if bundle.mode == AuditorMode.VERIFY:
        return verdict_to_exit_code(bundle.verification.status)
    return verdict_to_exit_code(bundle.readiness.engineering_readiness)


if __name__ == "__main__":
    raise SystemExit(main())
