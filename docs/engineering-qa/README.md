# BharatAlpha Engineering & QA Commander (BEQC)

The **BharatAlpha Engineering & QA Commander (BEQC)** is the permanent autonomous engineering,
quality assurance, verification, and reliability organisation inside BharatAlpha.

## Architecture

| Component | Location | Responsibility |
|---|---|---|
| Core package (pure stdlib) | `trader/engineering_qa/` | Safety invariants, 4-tier scope policy, requirement traceability, 7-cycle verification ledger, incident repair protocol, append-only KB, Strategy Commander coordination, specialist verifiers, 14-section acceptance report, CLI |
| Project-wide rule | `AGENTS.md` | Automatically discovered by Antigravity on every session |
| Operating runbook skill | `.agents/skills/beqc/SKILL.md` | Step-by-step BEQC workflow & CLI commands |
| Commander & 7 specialists | `.agents/agents/bharatalpha-engineering-qa-commander.md`, `.agents/agents/beqc-*.md` | Role boundaries for Commander, Development, Test Engineering, Code Review, Security, Integration, Regression, Reliability |
| Persistent knowledge base | `docs/engineering-qa/knowledge_base/` | `bugs.jsonl` (bugs, root causes, resolutions, regression tests, failed fixes) & `notes.jsonl` (limitations, tech debt) |
| Requirements & verifications | `docs/engineering-qa/requirements/`, `docs/engineering-qa/verification/` | Traceable `REQ-XXXX.json` records and 7-cycle ledgers |
| Acceptance reports | `docs/engineering-qa/reports/` | Computed 14-section `REQ-XXXX_ACCEPTANCE.md` & `.json` |
| CI quality gate | `.github/workflows/beqc-engineering-qa.yml` | Runs BEQC safety check, KB integrity/gap checks, and `tests/engineering_qa/` on every PR |

## Trading Safety Invariants (Fail-Closed)

BEQC enforces and preserves:
- `TRADING_MODE=PAPER`
- `LIVE_ORDERS_ENABLED=false`
- `LIVE_TRADING_ENABLED=False`
- `READ_ONLY_MODE=True`

Subprocess execution is strictly isolated to `trader/engineering_qa/runner.py` (allowlisted local
commands, `shell=False`, scrubbed credential environment variables, forced paper-only env) and
registered in `scripts/audit_order_routing_security.py`.

## Seven Verification Cycles

1. **Cycle 1 — Functional testing** (`TestEngineeringAgent`)
2. **Cycle 2 — Integration testing** (`IntegrationAgent`)
3. **Cycle 3 — Edge-case testing** (`TestEngineeringAgent`)
4. **Cycle 4 — Regression testing** (`RegressionAgent`)
5. **Cycle 5 — Independent review** (`CodeReviewAgent` + `SecurityAgent`, never self-certified by implementer)
6. **Cycle 6 — Runtime verification** (`ReliabilityAgent` — requires `RUNTIME_OUTPUT`/`LOG`/`ARTIFACT` evidence; unit tests alone do not suffice)
7. **Cycle 7 — Final acceptance** (`BEQC Commander` — only after Cycles 1–6 pass and every mandatory acceptance criterion is independently verified)

## Common CLI Commands

```bash
# Safety & diff check
python -m trader.engineering_qa.cli safety --base-ref main

# Path authority classification
python -m trader.engineering_qa.cli scope trader/strategies/ema_cross.py

# Search engineering memory before fixing a bug
python -m trader.engineering_qa.cli kb-search "late ticks duplicate bar"
python -m trader.engineering_qa.cli kb-patterns
python -m trader.engineering_qa.cli kb-gaps

# Specialist health diagnostics
python -m trader.engineering_qa.cli doctor --base-ref main

# Strategy Commander intake
python -m trader.engineering_qa.cli handoff-intake \
  --request-id STRAT-001 --title "..." --objective "..." --description "..." \
  --target-path trader/strategies/ema_cross.py

# Generate 14-section acceptance report
python -m trader.engineering_qa.cli report REQ-0001 --base-ref main --write
```
