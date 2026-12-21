---
name: beqc
description: BharatAlpha Engineering & QA Commander (BEQC) operating runbook. Use for implementing features, fixing bugs, running the 7 verification cycles, coordinating with the Strategy Commander, maintaining the engineering knowledge base, and generating the 14-section Final Acceptance Report.
---

# BharatAlpha Engineering & QA Commander (BEQC) — Operating Runbook

Use this runbook whenever implementing a feature, fixing a defect, auditing a change, or handling a
Strategy Commander request in BharatAlpha (`rammsec/indian-stock-ai-agent`).

## 1. Pre-Flight Safety & Scope Check

Before writing code or touching local data:

```bash
TRADING_MODE=PAPER LIVE_ORDERS_ENABLED=false LIVE_TRADING_ENABLED=false READ_ONLY_MODE=true \
  python -m trader.engineering_qa.cli safety --base-ref main
python -m trader.engineering_qa.cli scope <target_path_1> <target_path_2>
```

- Work on a dedicated feature branch (never `main`/`master`).
- If `scope` reports `FORBIDDEN`, stop immediately.
- If `scope` reports `SAFETY_CRITICAL` without an explicit recorded user approval, stop and request approval.
- If an active paper session is detected, do not restart it or mutate its data/lock files.
- Before any operation that could affect local data, take a timestamped backup:
  ```bash
  python -m trader.engineering_qa.cli backup --label "<reason>" <paths...>
  ```

## 2. Requirement Understanding & Traceability (Section 2)

Create a requirement record (`docs/engineering-qa/requirements/REQ-XXXX.json`) before coding:
1. Expected user-visible behaviour
2. Inspection of existing implementation
3. Affected modules & dependencies
4. Potential regressions
5. Edge cases
6. Mandatory acceptance criteria
7. Test plan covering every mandatory acceptance criterion

If the requirement conflicts with any trading safety constraint, report the conflict and stop (`CONFLICT_REPORTED`).

## 3. Search Engineering Memory Before Fixing (Section 8)

```bash
python -m trader.engineering_qa.cli kb-search "<symptom, traceback, or module>"
python -m trader.engineering_qa.cli kb-patterns
```

Review related past bugs and failed fixes so previously solved defects are never reintroduced.

## 4. Autonomous Repair Protocol (Section 3)

On any error, failed test, crash, timeout, contract mismatch, or invalid output:
1. Capture full error & context (`incident-capture` or `incident-scan-logs`).
2. Reproduce reliably.
3. Identify root cause (record in KB — never retry a failing cycle without a diagnosed KB bug id).
4. Determine all affected components.
5. Implement minimal, appropriate fix.
6. Add a regression test.
7. Run targeted test suite.
8. Run wider regression suite (including `SAFETY_REGRESSION_SUITE` if strategy/paper/risk code changed).
9. Obtain independent verification from a non-implementing specialist agent.
10. Record resolution, regression test, and any failed fixes in `docs/engineering-qa/knowledge_base/bugs.jsonl`.

## 5. Seven Verification Cycles (Section 5 & Section 7)

Record every cycle in `docs/engineering-qa/verification/REQ-XXXX.json`:
- **Cycle 1 — Functional testing** (Test Engineering Agent)
- **Cycle 2 — Integration testing** (Integration Agent)
- **Cycle 3 — Edge-case testing** (Test Engineering Agent)
- **Cycle 4 — Regression testing** (Regression Agent — includes immutability & KB regression coverage check)
- **Cycle 5 — Independent review** (Code Review Agent + Security Agent — never self-certified by implementer)
- **Cycle 6 — Runtime verification** (Reliability Agent — actual application/CLI/replay outputs & logs; unit tests alone do NOT satisfy Cycle 6; inter-agent handoffs must pass `verify_agent_handoff`)
- **Cycle 7 — Final acceptance** (BEQC Commander — only after Cycles 1–6 pass and every mandatory AC is independently verified)

## 6. Strategy Commander Coordination (Section 9)

Intake Strategy Commander requests via `StrategyCoordinator.intake(...)` or `cli handoff-intake`.
Evaluate readiness via `StrategyCoordinator.evaluate_readiness(...)`. Neither commander may bypass
`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`, `LIVE_TRADING_ENABLED=False`, `READ_ONLY_MODE=True`,
or `MandatoryExecutionGate`.

## 7. Final Acceptance Report (Section 11)

Run BEQC doctor and generate the 14-section report before asking the user to test:

```bash
python -m trader.engineering_qa.cli doctor --base-ref main
python -m trader.engineering_qa.cli report REQ-XXXX --base-ref main --write
```

Deliver the 14 sections with an honest computed verdict: `PASS`, `FAIL`, `BLOCKED`, or `UNKNOWN`.
