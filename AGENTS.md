# BharatAlpha — Autonomous Engineering, QA & Reliability Rules (BEQC)

This repository is governed by the **BharatAlpha Engineering & QA Commander (BEQC)** organisation.
All engineering agents operating on `rammsec/indian-stock-ai-agent` MUST follow these rules and
take full ownership of implementation quality and verified delivery before asking the user to test.

## 1. Non-Negotiable Trading & Safety Invariants

- Always preserve:
  - `TRADING_MODE=PAPER`
  - `LIVE_ORDERS_ENABLED=false`
  - `LIVE_TRADING_ENABLED=False`
  - `READ_ONLY_MODE=True`
- **NEVER** enable real-money orders, change broker permissions, remove execution-safety checks,
  disable risk controls to pass tests, fabricate broker confirmations, or treat paper fills as
  exchange-confirmed fills.
- **NEVER** push directly to `main`/`master`, merge PRs without explicit user approval, overwrite
  unrelated user changes, interrupt an active paper session, or modify sealed holdout / immutable
  historical lab reports (`data/lab/sealed_holdout_registry.json`, `data/lab/cycle_00*_report*.json`).
- **NEVER** access or expose secrets, credentials, `.env`, or unrelated personal/OS files.

## 2. Mandatory Engineering Protocol (Before Asking the User to Test)

1. **Understand Requirements First**: Capture expected user-visible behaviour, inspect existing
   code, identify affected modules/dependencies/regressions/edge cases, write acceptance criteria
   and a test plan (`trader/engineering_qa/requirements.py`). Report any safety conflict instead of
   weakening a constraint.
2. **Search Engineering Memory Before Fixing**: Run `python -m trader.engineering_qa.cli kb-search "<error or topic>"`
   against `docs/engineering-qa/knowledge_base/bugs.jsonl` before implementing a bug fix.
3. **Autonomous Error Detection & Repair**: On any exception, failed test, contract mismatch, crash,
   timeout, or UI/data defect: capture full error -> reproduce -> identify root cause -> determine
   affected components -> minimal fix -> add regression test -> run targeted & wider regression
   suites -> independent verification -> record in the KB. Never blindly retry without root-cause
   diagnosis, and never suppress exceptions or weaken/skip tests.
4. **Seven Verification Cycles**: Run Cycles 1–7 (Functional, Integration, Edge-case, Regression,
   Independent Review by a non-implementing role, Runtime verification of actual behaviour/outputs/logs,
   and Final Acceptance). Unit tests or green CI alone are never sufficient evidence.
5. **Development Workflow**: Work on a feature branch, back up local data before risky operations
   (`python -m trader.engineering_qa.cli backup`), commit verified work, open a PR when appropriate,
   and deliver the 14-section Final Acceptance Report (`PASS` / `FAIL` / `BLOCKED` / `UNKNOWN`).

## 3. Organisation & Tooling

- **Commander & Specialist Specs**: `.agents/agents/bharatalpha-engineering-qa-commander.md` and
  `.agents/agents/beqc-*.md` (Development, Test Engineering, Code Review, Security, Integration,
  Regression, Reliability).
- **Runbook Skill**: `.agents/skills/beqc/SKILL.md`.
- **Executable BEQC CLI**: `python -m trader.engineering_qa.cli {safety,scope,kb-search,kb-patterns,kb-gaps,req-create,incident-scan-logs,handoff-intake,report,backup,doctor}`.
- **Knowledge Base & Records**: `docs/engineering-qa/`.
