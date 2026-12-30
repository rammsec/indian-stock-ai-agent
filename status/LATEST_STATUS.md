# BharatAlpha Job Status — `COMPLETED`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-30` |
| **Phase** | **`COMPLETED`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-30T15:31:17.375750+05:30` |
| **Updated (Local)** | `2026-12-30T21:01:17.375756+11:00` |
| **Started (IST)** | `2026-12-30T08:50:01.250052+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `19808` / `0` |
| **Note** | Session finished (exit=0) |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `False` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `43465` |
| `bars_1m_evaluated` | `1823` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (10 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Live Paper Session State (`live_paper_state.json`)

| Metric | Value |
| :--- | :--- |
| `session_status` | `COMPLETED` |
| `ticks_accepted` | `43465` |
| `bars_1m_evaluated` | `1823` |
| `trade_count` | `2` |
| `open_positions_count` | `0` |
| `total_gross_pnl_inr` | `-37.2` |
| `total_net_pnl_inr` | `-67.58` |
| `final_equity_inr` | `49932.42` |
| `final_risk_state` | `REDUCING` |
| `gate_rejections_count` | `0` |
| `max_intraday_drawdown_pct` | `0.1372` |
| `authority_audit_verified` | `True` |
| `risk_audit_verified` | `True` |
| `ledger_integrity_verified` | `True` |

## Session Artifacts

- Directory exists: `True` | Files: `68` | Parquet files: `20` | Latest write (IST): `2026-12-30T15:31:01.327465+05:30`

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
[2026-12-30 21:01:15 +11:00] [LEARN]     }
[2026-12-30 21:01:15 +11:00] [LEARN]   },
[2026-12-30 21:01:15 +11:00] [LEARN]   "by_daily_ai_alignment": {
[2026-12-30 21:01:15 +11:00] [LEARN]     "NO_DAILY_AI_BIAS": {
[2026-12-30 21:01:15 +11:00] [LEARN]       "trades": 23,
[2026-12-30 21:01:15 +11:00] [LEARN]       "wins": 2,
[2026-12-30 21:01:15 +11:00] [LEARN]       "win_rate_pct": 8.7,
[2026-12-30 21:01:15 +11:00] [LEARN]       "net_pnl_inr": -385.67,
[2026-12-30 21:01:15 +11:00] [LEARN]       "avg_pnl_inr": -16.77,
[2026-12-30 21:01:15 +11:00] [LEARN]       "profit_factor": 0.018
[2026-12-30 21:01:15 +11:00] [LEARN]     }
[2026-12-30 21:01:15 +11:00] [LEARN]   },
[2026-12-30 21:01:15 +11:00] [LEARN]   "ml_scorer_live_calibration": {
[2026-12-30 21:01:15 +11:00] [LEARN]     "scored_trades": 12,
[2026-12-30 21:01:15 +11:00] [LEARN]     "recalibration_threshold_trades": 25,
[2026-12-30 21:01:15 +11:00] [LEARN]     "ready_for_walkforward_recalibration": false,
[2026-12-30 21:01:15 +11:00] [LEARN]     "avg_predicted_win_prob": 0.2428,
[2026-12-30 21:01:15 +11:00] [LEARN]     "actual_win_rate": 0.1667,
[2026-12-30 21:01:15 +11:00] [LEARN]     "brier_score": 0.14256
[2026-12-30 21:01:15 +11:00] [LEARN]   },
[2026-12-30 21:01:15 +11:00] [LEARN]   "recommendations": [
[2026-12-30 21:01:15 +11:00] [LEARN]     "Accumulated 12/25 ML-scored live trades. Hold existing model weights fixed until 25+ live settled trades are collected to avoid overfitting."
[2026-12-30 21:01:15 +11:00] [LEARN]   ]
[2026-12-30 21:01:15 +11:00] [LEARN] }
[2026-12-30 21:01:15 +11:00] [INFO] Post-session AI/ML learning exited with code 0.
```
