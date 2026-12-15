# BharatAlpha Job Status — `COMPLETED`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-15` |
| **Phase** | **`COMPLETED`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-15T08:50:36.977980+05:30` |
| **Updated (Local)** | `2026-12-15T14:20:36.977987+11:00` |
| **Started (IST)** | `2026-12-15T08:50:02.392306+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `8196` / `0` |
| **Note** | Session finished (exit=0) |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `False` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `False` |
| `ticks_accepted` | `0` |
| `bars_1m_evaluated` | `0` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `IDLE_SHADOW` |
| `post_session_learning_status` | `COMPLETED` |

## Live Paper Session State (`live_paper_state.json`)

| Metric | Value |
| :--- | :--- |
| `session_status` | `COMPLETED` |
| `ticks_accepted` | `0` |
| `bars_1m_evaluated` | `0` |
| `trade_count` | `0` |
| `open_positions_count` | `0` |
| `total_gross_pnl_inr` | `0` |
| `total_net_pnl_inr` | `0` |
| `final_equity_inr` | `50000.0` |
| `final_risk_state` | `ACTIVE` |
| `gate_rejections_count` | `0` |
| `max_intraday_drawdown_pct` | `0.0` |
| `authority_audit_verified` | `True` |
| `risk_audit_verified` | `True` |
| `ledger_integrity_verified` | `True` |

## Session Artifacts

- Directory exists: `True` | Files: `12` | Parquet files: `0` | Latest write (IST): `2026-12-15T08:50:27.099070+05:30`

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
[2026-12-15 14:20:34 +11:00] [LEARN]     }
[2026-12-15 14:20:34 +11:00] [LEARN]   },
[2026-12-15 14:20:34 +11:00] [LEARN]   "by_daily_ai_alignment": {
[2026-12-15 14:20:34 +11:00] [LEARN]     "NO_DAILY_AI_BIAS": {
[2026-12-15 14:20:34 +11:00] [LEARN]       "trades": 8,
[2026-12-15 14:20:34 +11:00] [LEARN]       "wins": 0,
[2026-12-15 14:20:34 +11:00] [LEARN]       "win_rate_pct": 0.0,
[2026-12-15 14:20:34 +11:00] [LEARN]       "net_pnl_inr": -165.04,
[2026-12-15 14:20:34 +11:00] [LEARN]       "avg_pnl_inr": -20.63,
[2026-12-15 14:20:34 +11:00] [LEARN]       "profit_factor": 0.0
[2026-12-15 14:20:34 +11:00] [LEARN]     }
[2026-12-15 14:20:34 +11:00] [LEARN]   },
[2026-12-15 14:20:34 +11:00] [LEARN]   "ml_scorer_live_calibration": {
[2026-12-15 14:20:34 +11:00] [LEARN]     "scored_trades": 0,
[2026-12-15 14:20:34 +11:00] [LEARN]     "recalibration_threshold_trades": 25,
[2026-12-15 14:20:34 +11:00] [LEARN]     "ready_for_walkforward_recalibration": false,
[2026-12-15 14:20:34 +11:00] [LEARN]     "avg_predicted_win_prob": null,
[2026-12-15 14:20:34 +11:00] [LEARN]     "actual_win_rate": null,
[2026-12-15 14:20:34 +11:00] [LEARN]     "brier_score": null
[2026-12-15 14:20:34 +11:00] [LEARN]   },
[2026-12-15 14:20:34 +11:00] [LEARN]   "recommendations": [
[2026-12-15 14:20:34 +11:00] [LEARN]     "Accumulated 0/25 ML-scored live trades. Hold existing model weights fixed until 25+ live settled trades are collected to avoid overfitting."
[2026-12-15 14:20:34 +11:00] [LEARN]   ]
[2026-12-15 14:20:34 +11:00] [LEARN] }
[2026-12-15 14:20:34 +11:00] [INFO] Post-session AI/ML learning exited with code 0.
```
