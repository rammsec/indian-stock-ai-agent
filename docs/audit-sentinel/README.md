# BharatAlpha Audit Sentinel

> **Mandatory Developer Rule**: **No safety-sensitive code may be merged unless the Sentinel passes and all mandatory CI checks pass.** A human reviewer must still inspect critical safety changes. The Sentinel is a regression-prevention control, not a substitute for engineering review or live-market validation.

---

## 1. Purpose

`BharatAlpha Audit Sentinel` (`trader/audit_sentinel/`) is a permanent, executable, deterministic regression-prevention agent built to ensure that previously discovered safety, security, recovery, and execution-reliability defects cannot silently re-enter the BharatAlpha paper-trading codebase.

Hard safety invariants independently verified on every run:
- `TRADING_MODE = "PAPER"`
- `LIVE_ORDERS_ENABLED = False`
- `LIVE_TRADING_ENABLED = False`
- `READ_ONLY_MODE = True`
- Zero real broker order placement, modification, cancellation, GTT, or HFT order routing.
- Zero fabricated fills, stale-price exits, corrupt-checkpoint clean-session resets, or Boolean reconciliation bypasses.

---

## 2. Architecture

```
trader/audit_sentinel/
├── __init__.py       # Public package exports
├── models.py         # Severity, CheckStatus, AuditMode, Finding, CheckResult, AuditReport, exit codes
├── config.py         # SentinelConfig validation & safety-sensitive path prefixes
├── catalogue.py      # Permanent 21-rule historical regression catalogue (SENT-001..SENT-021)
├── checks.py         # 12 independent AST, structural, security, and regression checks
├── reporting.py      # Secret-redacting atomic JSON & Markdown report generator
└── runner.py         # CLI entrypoint & execution engine across all 5 modes
```

Generated reports (gitignored):
- `artifacts/audit_sentinel/latest_report.json`
- `artifacts/audit_sentinel/latest_report.md`

---

## 3. Commands & Modes

```bash
# PR Audit (inspects diff against origin/main + safety-sensitive modules)
python -m trader.audit_sentinel.runner --mode pr --base-ref origin/main --run-tests --require-test-evidence

# Full Repository Audit
python -m trader.audit_sentinel.runner --mode full --run-tests --require-test-evidence

# Historical Regression Replay (executes all catalogued PR #43 regression tests)
python -m trader.audit_sentinel.runner --mode regression

# Scheduled Audit (used by GitHub Actions cron before NSE open)
python -m trader.audit_sentinel.runner --mode scheduled --run-tests --require-test-evidence

# Local Developer Pre-Push Audit (requires zero GitHub credentials)
python -m trader.audit_sentinel.runner --mode local
```

| Mode | Purpose |
|---|---|
| `pr` | Runs on every Pull Request; identifies changed safety-sensitive files and executes all mandatory checks. |
| `full` | Runs the complete 12-check safety suite across the entire repository. |
| `regression` | Automatically runs pytest across all test files referenced in `HISTORICAL_REGRESSION_CATALOGUE`. |
| `scheduled` | Runs on weekday cron schedule independent of PR activity. |
| `local` | Fast developer pre-push check with zero GitHub token requirements. |

---

## 4. Implemented Checks & Rules

1. `SENT-CHK-01` (`reconciliation_schema_check`) — Strict reconciliation top-level/position/decision allowlists, exact int qty, offset-aware timestamps, no Boolean bypass.
2. `SENT-CHK-02` (`checkpoint_integrity_check`) — Schema-specific structural, numeric, NaN/Infinity, and internal-consistency validators.
3. `SENT-CHK-03` (`eod_watchdog_check`) — Independent `15:15 IST` square-off watchdog, `15:31 IST` adapter shutdown, persistence state machine, and accurate stop telemetry.
4. `SENT-CHK-04` (`paper_mode_invariant_check`) — Independent AST literal verification of `TRADING_MODE`, `LIVE_ORDERS_ENABLED`, `LIVE_TRADING_ENABLED`, `READ_ONLY_MODE` across safety-critical modules plus runtime environment checks.
5. `SENT-CHK-05` (`broker_order_boundary_check`) — AST verification of zero order-routing or HTTP write calls in `trader/data/upstox/`.
6. `SENT-CHK-06` (`market_data_freshness_check`) — Freshness validation guards (`NO_MARKET_OBSERVATION`, `SYMBOL_MISMATCH`, `INVALID_OBSERVED_PRICE`, `STALE_PREVIOUS_SESSION_OBSERVATION`, `FUTURE_OBSERVATION_TIMESTAMP`, `STALE_MARKET_OBSERVATION`).
7. `SENT-CHK-07` (`transport_security_check`) — Exact `ALLOWED_WSS_HOST_PATHS`, GET-only REST allowlist, method-override blocking, `follow_redirects=False`, zero `.upstox.com` wildcard matching.
8. `SENT-CHK-08` (`ast_security_check`) — Runs `scripts/audit_order_routing_security.py::scan_repository()` fail-closed.
9. `SENT-CHK-09` (`persistence_atomicity_check`) — Verifies atomic `os.replace()` persistence for checkpoints and reconciliation audits.
10. `SENT-CHK-10` (`recovery_integrity_check`) — Verifies fail-closed startup recovery and atomic archive/audit failure handling.
11. `SENT-CHK-11` (`regression_test_coverage_check`) — Verifies every rule in `HISTORICAL_REGRESSION_CATALOGUE` (`SENT-001`..`SENT-023`) has its corresponding deterministic test and optionally executes pytest replay.
12. `SENT-CHK-12` (`workflow_integrity_check`) — Scans `.github/workflows/*.yml` for live-trading env flags or unsafe `pull_request_target` secret exposure.
13. `SENT-CHK-13` (`data_quality_analytics_check`) — Executes `compute_data_quality_analytics()` against committed fixture `tests/fixtures/historical_lab_5m_dq_fixture.json`, fails closed (`BLOCKED`, exit `2`) if the fixture is missing/corrupt, and reports exact failing session date and stock symbol (`FAIL`, exit `1`) on calculation regression.

---

## 5. Severity Levels & Exit Codes

**Severities**: `CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `INFO`. Any `CRITICAL` or `HIGH` finding fails the audit.

**Check Statuses**: `PASS`, `FAIL`, `BLOCKED`, `NOT_RUN`. Neither `BLOCKED` nor `NOT_RUN` is ever treated as `PASS`.

**Exit Codes**:
- `0`: All mandatory checks passed.
- `1`: One or more mandatory checks failed (or `CRITICAL`/`HIGH` finding reported).
- `2`: Audit could not complete (`BLOCKED` / `NOT_RUN` / missing mandatory test evidence).
- `3`: Invalid Sentinel configuration or execution/reporting error.

---

## 6. CI Integration

Workflow: `.github/workflows/audit-sentinel.yml`
- Runs on `pull_request` (to `main`), `push` (to `main`), weekday `schedule` (`02:00 UTC` / `07:30 IST`), and `workflow_dispatch`.
- Strictly `permissions: contents: read` with zero broker secrets exposed to untrusted PRs.
- Uploads `artifacts/audit_sentinel/` (`latest_report.json` and `latest_report.md`) on every run.
- Does **not** override failures in `intraday-lab-tests.yml` or other mandatory CI workflows.

---

## 7. Extending & Operating the Sentinel

### Adding a New Rule
1. Add a check function in `trader/audit_sentinel/checks.py` returning `(CheckStatus, list[Finding], summary, evidence)` and register it in `ALL_MANDATORY_CHECKS`.
2. Add both positive and controlled-mutation negative tests in `tests/intraday/test_audit_sentinel.py`.

### Adding a Regression Fixture
1. Write a deterministic pytest test in the appropriate `tests/intraday/test_*.py` file.
2. Append a new `HistoricalRegressionRule` with a unique `SENT-XXX` ID to `HISTORICAL_REGRESSION_CATALOGUE` in `trader/audit_sentinel/catalogue.py`. It is automatically discovered and verified on the next run.

### Reviewing a Finding & Handling False Positives
- Inspect the `file_path`, `line_number`, `evidence`, and `test_reference` in `artifacts/audit_sentinel/latest_report.md`.
- Never suppress a finding by weakening assertions or adding blanket file exclusions. If a non-trading call (e.g., read-only `git` provenance) is genuinely safe, document the exact file and reason in `scripts/audit_order_routing_security.py` and verify via human review.

### Updating Historical Baselines
- Historical research baselines (such as `tests/intraday/test_historical_lab.py` and `data/lab/sealed_holdout_registry.json`) must **never** be modified merely to turn CI green. Any baseline drift must be investigated independently against `origin/main` and documented transparently.

---

## 8. Security Limitations & What the Sentinel Cannot Guarantee

- **Static AST + unit-test scope**: Static AST scanning and deterministic unit/mutation tests provide strong defense-in-depth regression prevention, but cannot alone prove absolute impossibility of arbitrary runtime/dynamic code execution or OS-level compromise.
- **No live-market guarantee**: Passing Sentinel checks does **not** prove live Upstox WebSocket connectivity, NSE feed continuity during market hours, or broker token validity. Live market-hours validation during the mandatory `09:15–09:30 IST` `NO_NEW_ENTRIES` observation window and human review remain required.
