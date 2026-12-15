# BharatAlpha Job Status — `COMPLETED`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-15` |
| **Phase** | **`COMPLETED`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-15T15:31:15.798993+05:30` |
| **Updated (Local)** | `2026-12-15T21:01:15.798996+11:00` |
| **Started (IST)** | `2026-12-15T13:04:58.360055+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `12684` / `0` |
| **Note** | Session finished (exit=0) |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `False` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `17972` |
| `bars_1m_evaluated` | `684` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (9 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Live Paper Session State (`live_paper_state.json`)

| Metric | Value |
| :--- | :--- |
| `session_status` | `COMPLETED` |
| `ticks_accepted` | `17972` |
| `bars_1m_evaluated` | `684` |
| `trade_count` | `8` |
| `open_positions_count` | `0` |
| `total_gross_pnl_inr` | `-18.5` |
| `total_net_pnl_inr` | `-74.74` |
| `final_equity_inr` | `49925.26` |
| `final_risk_state` | `REDUCING` |
| `gate_rejections_count` | `9` |
| `max_intraday_drawdown_pct` | `0.1495` |
| `authority_audit_verified` | `True` |
| `risk_audit_verified` | `True` |
| `ledger_integrity_verified` | `True` |

## Session Artifacts

- Directory exists: `True` | Files: `80` | Parquet files: `20` | Latest write (IST): `2026-12-15T15:31:01.204875+05:30`

## Post-Session Forward Soak Evaluator

```json
{
  "keys": [
    "audit_chain_integrity",
    "completed_trades",
    "data_provenance_summary",
    "distinct_symbol_count",
    "distinct_symbols",
    "evaluated_at_ist",
    "expectancy_per_trade_inr",
    "exposure_and_capital_utilization",
    "gate_rejections_total",
    "gates",
    "invalid_sessions",
    "max_cumulative_drawdown_pct",
    "profit_factor",
    "qualification_status",
    "real_money_authorized",
    "rejection_reasons_summary",
    "risk_events_and_interruptions",
    "schema_version",
    "sealed_holdout_governance",
    "soak_dir"
  ]
}
```

## Recent Log Tail (Redacted)

```text
[2026-12-15 21:01:14 +11:00] [LEARN] Traceback (most recent call last):
[2026-12-15 21:01:14 +11:00] [LEARN]   File "C:\Users\ramak\Projects\indian-stock-ai-agent\scripts\run_post_session_learning.py", line 476, in <module>
[2026-12-15 21:01:14 +11:00] [LEARN]     raise SystemExit(main())
[2026-12-15 21:01:14 +11:00] [LEARN]                      ~~~~^^
[2026-12-15 21:01:14 +11:00] [LEARN]   File "C:\Users\ramak\Projects\indian-stock-ai-agent\scripts\run_post_session_learning.py", line 466, in main
[2026-12-15 21:01:14 +11:00] [LEARN]     digest = run_post_session_learning(
[2026-12-15 21:01:14 +11:00] [LEARN]         soak_dir=args.soak_dir,
[2026-12-15 21:01:14 +11:00] [LEARN]         predictions_path=args.predictions_file if args.predictions_file.exists() else None,
[2026-12-15 21:01:14 +11:00] [LEARN]         output_dir=args.output_dir or args.soak_dir,
[2026-12-15 21:01:14 +11:00] [LEARN]     )
[2026-12-15 21:01:14 +11:00] [LEARN]   File "C:\Users\ramak\Projects\indian-stock-ai-agent\scripts\run_post_session_learning.py", line 317, in run_post_session_learning
[2026-12-15 21:01:14 +11:00] [LEARN]     ) = _record_to_council_ledger(ledger_dir, ledger_inputs)
[2026-12-15 21:01:14 +11:00] [LEARN]         ~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^
[2026-12-15 21:01:14 +11:00] [LEARN]   File "C:\Users\ramak\Projects\indian-stock-ai-agent\scripts\run_post_session_learning.py", line 237, in _record_to_council_ledger
[2026-12-15 21:01:14 +11:00] [LEARN]     if _is_inserted_result(ledger.record_outcome(out_rec)):
[2026-12-15 21:01:14 +11:00] [LEARN]                            ~~~~~~~~~~~~~~~~~~~~~^^^^^^^^^
[2026-12-15 21:01:14 +11:00] [LEARN]   File "C:\Users\ramak\Projects\indian-stock-ai-agent\backend\council\ledger.py", line 306, in record_outcome
[2026-12-15 21:01:14 +11:00] [LEARN]     return self._outcomes.append(record, sync_parquet=sync_parquet)
[2026-12-15 21:01:14 +11:00] [LEARN]            ~~~~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
[2026-12-15 21:01:14 +11:00] [LEARN]   File "C:\Users\ramak\Projects\indian-stock-ai-agent\backend\council\ledger.py", line 153, in append
[2026-12-15 21:01:14 +11:00] [LEARN]     raise ImmutableRecordConflictError(
[2026-12-15 21:01:14 +11:00] [LEARN]     ...<2 lines>...
[2026-12-15 21:01:14 +11:00] [LEARN]     )
[2026-12-15 21:01:14 +11:00] [LEARN] backend.council.ledger.ImmutableRecordConflictError: Cannot overwrite immutable outcomes record 'out_INTRADAY_SESSION_c796d6668113cd44': existing hash 72c6bf4f8eab != incoming 0c9750106195
[2026-12-15 21:01:14 +11:00] [INFO] Post-session AI/ML learning exited with code 1.
```
