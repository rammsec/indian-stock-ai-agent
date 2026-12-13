# BharatAlpha Autonomous Audit, Root-Cause, Remediation & Independent Verification Agent

`trader/autonomous_auditor/` is a permanent, strictly paper-only and read-only engineering governance agent designed to audit BharatAlpha, investigate actual CI and runtime logs, trace root causes with calibrated evidence-based confidence, execute vetted infrastructure remediations strictly inside isolated temporary Git worktrees, independently verify fixes via tests, Git diff inspection, and behavioral mutation probes, and issue honest 9-domain readiness verdicts.

## Absolute Safety Invariants

The Autonomous Auditor enforces these invariants on startup, during remediation, and prior to writing reports:

- `TRADING_MODE = "PAPER"`
- `LIVE_ORDERS_ENABLED = False`
- `LIVE_TRADING_ENABLED = False`
- `READ_ONLY_MODE = True`
- `AUTO_MERGE_ALLOWED = False` (never runs `gh pr merge`)
- `DIRECT_PUSH_TO_MAIN_ALLOWED = False` (never modifies or pushes to `main`/`master`)

### Narrow Permitted Scope & Canonical Path Containment

Autonomous remediation is narrowly limited to auditor/sentinel infrastructure:
- `trader/autonomous_auditor/`
- `trader/audit_sentinel/`
- `tests/intraday/`
- `docs/autonomous-auditor/`

`validate_remediation_path()` resolves canonical paths against the canonical repository root, rejects `..` traversal, Windows drive letters, UNC paths, URL-encoded traversal, NUL/control bytes, `.git` metadata, direct or nested symlinks escaping scope, and any protected strategy, risk, broker, market-data, model, or baseline path.

### Isolated Worktree Remediation Boundary & Safe Handler Registry

- **Default CLI mode is audit-only.** Automatic remediation is disabled unless explicitly requested (`--propose-remediation` or `--execute-remediation`).
- Every registered handler in `SafeHandlerRegistry` must declare an explicit non-empty `permitted_files` manifest, preconditions, rollback mechanism, and regression tests. Unknown handler IDs and out-of-scope manifests are rejected.
- If no vetted handler matches a finding, the engineer returns `NO_SAFE_HANDLER_AVAILABLE`.
- Handlers NEVER run against the primary working tree. They execute inside a detached temporary Git worktree (`git worktree add --detach`), and all filesystem changes (content hashes, symlinks, file permissions, deletions, renames, `.git` metadata) are independently diffed without trusting the handler's self-reported file list. Any scope or security violation discards the worktree immediately.

## Calibrated Root-Cause Confidence Model

| Level | Evidence Basis | Reproduced |
|---|---|---|
| `UNKNOWN` | `UNKNOWN_INSUFFICIENT_EVIDENCE` (or contradicting exit-0 repro) | `False` |
| `LOW` | `STATIC_EVIDENCE` only | `False` |
| `MEDIUM` | `LOG_EVIDENCE` / correlated evidence | `False` |
| `HIGH` | `REPRODUCED` with complete command, environment, commit SHA, exit code & output | `True` |
| `VERIFIED` | `INDEPENDENTLY_VERIFIED` (promoted ONLY by `IndependentVerifier` post-fix) | `True` |

## Nine Separated Readiness Dimensions

1. `code_security_readiness`
2. `remediation_isolation_readiness`
3. `audit_sentinel_readiness`
4. `automated_test_readiness`
5. `github_ci_readiness`
6. `paper_trading_runtime_readiness`
7. `market_data_feed_readiness`
8. `windows_task_scheduler_readiness`
9. `end_to_end_paper_forward_soak_readiness`

`PASS` is never returned if any mandatory check was skipped, not run, unavailable, or inconclusive.

## CLI Usage

```bash
# Default: audit-only full mode
python3 -m trader.autonomous_auditor.cli --mode full --base-ref origin/main --pr-number 43

# Enumerate vetted remediation handlers and their permitted file manifests
python3 -m trader.autonomous_auditor.cli --list-handlers

# Propose remediation (isolated worktree dry-run, never touches primary working tree)
python3 -m trader.autonomous_auditor.cli --mode remediate --propose-remediation

# Execute vetted remediation in isolated worktree and apply validated patch to feature branch
python3 -m trader.autonomous_auditor.cli --mode remediate --execute-remediation --max-remediation-cycles 3

# Independent verification only
python3 -m trader.autonomous_auditor.cli --mode verify --base-ref origin/main
```

## Permanent 11-File Security Evidence Package

Every run atomically writes 11 redacted, UTC-timestamped, SHA-bound artifacts under `artifacts/autonomous_auditor_security/<run_id>/` (gitignored):

- `audit_report.json`
- `audit_report.md`
- `findings.json`
- `root_cause_report.json`
- `remediation_report.json`
- `independent_verification.json`
- `test_results.json`
- `sentinel_report.json`
- `workflow_security_report.json`
- `git_diff.patch`
- `readiness_assessment.json`
