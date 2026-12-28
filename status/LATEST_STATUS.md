# BharatAlpha Job Status — `COMPLETED`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-28` |
| **Phase** | **`COMPLETED`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-28T15:31:54.888884+05:30` |
| **Updated (Local)** | `2026-12-28T21:01:54.888888+11:00` |
| **Started (IST)** | `2026-12-28T08:50:01.982016+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `19332` / `0` |
| **Note** | Session finished (exit=0) |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `False` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `66573` |
| `bars_1m_evaluated` | `1771` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (10 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Live Paper Session State (`live_paper_state.json`)

| Metric | Value |
| :--- | :--- |
| `session_status` | `INTERRUPTED` |
| `ticks_accepted` | `66573` |
| `bars_1m_evaluated` | `1771` |
| `trade_count` | `0` |
| `open_positions_count` | `0` |
| `total_gross_pnl_inr` | `0` |
| `total_net_pnl_inr` | `0` |
| `final_equity_inr` | `50000.0` |
| `final_risk_state` | `REDUCING` |
| `gate_rejections_count` | `80` |
| `max_intraday_drawdown_pct` | `0.0` |
| `authority_audit_verified` | `True` |
| `risk_audit_verified` | `True` |
| `ledger_integrity_verified` | `True` |

## Session Artifacts

- Directory exists: `True` | Files: `72` | Parquet files: `24` | Latest write (IST): `2026-12-28T15:31:04.353327+05:30`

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
[2026-12-28 21:01:53 +11:00] [LEARN]     }
[2026-12-28 21:01:53 +11:00] [LEARN]   },
[2026-12-28 21:01:53 +11:00] [LEARN]   "by_daily_ai_alignment": {
[2026-12-28 21:01:53 +11:00] [LEARN]     "NO_DAILY_AI_BIAS": {
[2026-12-28 21:01:53 +11:00] [LEARN]       "trades": 21,
[2026-12-28 21:01:53 +11:00] [LEARN]       "wins": 2,
[2026-12-28 21:01:53 +11:00] [LEARN]       "win_rate_pct": 9.52,
[2026-12-28 21:01:53 +11:00] [LEARN]       "net_pnl_inr": -318.09,
[2026-12-28 21:01:53 +11:00] [LEARN]       "avg_pnl_inr": -15.15,
[2026-12-28 21:01:53 +11:00] [LEARN]       "profit_factor": 0.021
[2026-12-28 21:01:53 +11:00] [LEARN]     }
[2026-12-28 21:01:53 +11:00] [LEARN]   },
[2026-12-28 21:01:53 +11:00] [LEARN]   "ml_scorer_live_calibration": {
[2026-12-28 21:01:53 +11:00] [LEARN]     "scored_trades": 10,
[2026-12-28 21:01:53 +11:00] [LEARN]     "recalibration_threshold_trades": 25,
[2026-12-28 21:01:53 +11:00] [LEARN]     "ready_for_walkforward_recalibration": false,
[2026-12-28 21:01:53 +11:00] [LEARN]     "avg_predicted_win_prob": 0.2409,
[2026-12-28 21:01:53 +11:00] [LEARN]     "actual_win_rate": 0.2,
[2026-12-28 21:01:53 +11:00] [LEARN]     "brier_score": 0.15817
[2026-12-28 21:01:53 +11:00] [LEARN]   },
[2026-12-28 21:01:53 +11:00] [LEARN]   "recommendations": [
[2026-12-28 21:01:53 +11:00] [LEARN]     "Accumulated 10/25 ML-scored live trades. Hold existing model weights fixed until 25+ live settled trades are collected to avoid overfitting."
[2026-12-28 21:01:53 +11:00] [LEARN]   ]
[2026-12-28 21:01:53 +11:00] [LEARN] }
[2026-12-28 21:01:53 +11:00] [INFO] Post-session AI/ML learning exited with code 0.
```
