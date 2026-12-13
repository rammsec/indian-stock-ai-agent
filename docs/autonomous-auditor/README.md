# BharatAlpha Autonomous Audit, Root-Cause, Remediation & Independent Verification Agent

`trader/autonomous_auditor/` is a permanent, strictly paper-only and read-only engineering governance agent designed to audit BharatAlpha, investigate actual CI and runtime logs, trace root causes, apply bounded minimal remediations within permitted scope, independently verify fixes via real tests and behavioral mutation probes, and issue honest, evidence-backed readiness verdicts.

## Absolute Safety Invariants

The Autonomous Auditor enforces these invariants on startup, during remediation, and prior to writing reports:

- `TRADING_MODE = "PAPER"`
- `LIVE_ORDERS_ENABLED = False`
- `LIVE_TRADING_ENABLED = False`
- `READ_ONLY_MODE = True`
- `AUTO_MERGE_ALLOWED = False` (never runs `gh pr merge`)
- `DIRECT_PUSH_TO_MAIN_ALLOWED = False` (never modifies or pushes to `main`/`master`)

### Out-of-Scope / Human Approval Escalation

Any finding or proposed change touching trading strategies, model weights, prediction thresholds, ML scoring logic, Candle/Central/Bull/Bear agent decision logic, risk limits, sealed holdouts, or historical research baselines is automatically blocked from autonomous modification and escalated with `status = REQUIRES_HUMAN_APPROVAL`.

## Architecture — Six Specialist Functions

1. **Specialist A — Code Auditor (`code_auditor.py`)**: Orchestrates `BharatAlpha Audit Sentinel` and `scripts/audit_order_routing_security.py`, plus deep AST execution-path checks (naive `datetime.now()`, silent `except: pass` in critical recovery/watchdog functions, documentation-manifest drift).
2. **Specialist B — Log Investigator (`log_investigator.py`)**: Inspects GitHub Actions workflow runs, jobs, steps, and failed-step logs via the strictly allowlisted read-only `ReadOnlyGitHubClient`, plus local runtime artifacts. Distinguishes primary vs downstream errors, flags retry-concealed failures, redacts all secrets, and marks unavailable logs (e.g., local Lenovo Yoga 7i Windows Task Scheduler or market-hours Upstox live feed logs) explicitly as `BLOCKED`.
3. **Specialist C — Root Cause Analyst (`root_cause.py`)**: Classifies findings and failures into explicit root-cause categories, records first divergence points and evidence, checks permitted remediation scope, and honestly reports `unknown_insufficient_evidence` (`UNKNOWN`) when evidence is insufficient.
4. **Specialist D — Remediation Engineer (`remediation.py`)**: Strictly bounded to **at most 3 remediation cycles per defect** (`MAX_REMEDIATION_CYCLES_HARD_LIMIT = 3`), enforces branch and scope guards before and after every cycle, and escalates out-of-scope items for human approval.
5. **Specialist E — Independent Verifier (`independent_verifier.py`)**: Completely separate verification stage that never accepts an engineer's self-reported success. Independently runs `BharatAlpha Audit Sentinel` with mandatory pytest evidence, targeted/full pytest suites, controlled behavioral mutation probes (broken git diff vs empty diff, runtime `READ_ONLY_MODE=false`, corrupt vs valid checkpoint, HTTP `POST` / wildcard WSS host), and matching normal-condition checks.
6. **Specialist F — Readiness Assessor (`readiness.py`)**: Produces strictly separated verdicts across 7 domains:
   - `static_code_readiness`
   - `automated_test_readiness`
   - `ci_workflow_readiness`
   - `paper_execution_readiness`
   - `market_data_readiness`
   - `windows_scheduler_readiness`
   - `market_hours_smoke_test_readiness`

   Never returns `PASS` if any mandatory check was skipped, not run, unavailable, or inconclusive.

## CLI Usage

```bash
# PR mode (diff against origin/main + PR #43 log investigation + independent verification)
python3 -m trader.autonomous_auditor.cli --mode pr --base-ref origin/main --pr-number 43

# Full audit & readiness assessment
python3 -m trader.autonomous_auditor.cli --mode full --base-ref origin/main --pr-number 43

# Log investigation only
python3 -m trader.autonomous_auditor.cli --mode logs --pr-number 43

# Bounded remediation analysis (dry-run by default; max 3 cycles)
python3 -m trader.autonomous_auditor.cli --mode remediate --max-remediation-cycles 3

# Independent verification only (Sentinel + behavioral mutation probes + optional full pytest)
python3 -m trader.autonomous_auditor.cli --mode verify --run-full-pytest

# Readiness assessment
python3 -m trader.autonomous_auditor.cli --mode readiness --pr-number 43
```

## Permanent Evidence Package

Every run writes 9 redacted, UTC-timestamped files atomically under `artifacts/autonomous_auditor/<run_id>/` (gitignored):

- `audit_report.json`
- `audit_report.md`
- `findings.json`
- `root_cause_analysis.json`
- `remediation_log.json`
- `verification_results.json`
- `workflow_evidence.json`
- `test_results.json`
- `readiness_decision.json`
