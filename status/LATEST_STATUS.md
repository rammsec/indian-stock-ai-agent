# BharatAlpha Job Status — `FAILED`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-14` |
| **Phase** | **`FAILED`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-14T15:31:18.433572+05:30` |
| **Updated (Local)** | `2026-12-14T21:01:18.433580+11:00` |
| **Started (IST)** | `2026-12-14T14:40:43.837871+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `8800` / `1` |
| **Note** | Wrapper exited unexpectedly before terminal status |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `True` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `6110` |
| `bars_1m_evaluated` | `241` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (8 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Live Paper Session State (`live_paper_state.json`)

| Metric | Value |
| :--- | :--- |
| `session_status` | `COMPLETED` |
| `ticks_accepted` | `6110` |
| `bars_1m_evaluated` | `241` |
| `trade_count` | `0` |
| `open_positions_count` | `0` |
| `total_gross_pnl_inr` | `0` |
| `total_net_pnl_inr` | `0` |
| `final_equity_inr` | `50000.0` |
| `final_risk_state` | `REDUCING` |
| `gate_rejections_count` | `0` |
| `max_intraday_drawdown_pct` | `0.0` |
| `authority_audit_verified` | `True` |
| `risk_audit_verified` | `True` |
| `ledger_integrity_verified` | `True` |

## Session Artifacts

- Directory exists: `True` | Files: `69` | Parquet files: `20` | Latest write (IST): `2026-12-14T15:31:00.943222+05:30`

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
[2026-12-14 21:01:14 +11:00] [LEARN]   "overall": {
[2026-12-14 21:01:14 +11:00] [LEARN]     "trades": 0,
[2026-12-14 21:01:14 +11:00] [LEARN]     "wins": 0,
[2026-12-14 21:01:14 +11:00] [LEARN]     "win_rate_pct": 0.0,
[2026-12-14 21:01:14 +11:00] [LEARN]     "net_pnl_inr": 0.0,
[2026-12-14 21:01:14 +11:00] [LEARN]     "avg_pnl_inr": 0.0,
[2026-12-14 21:01:14 +11:00] [LEARN]     "profit_factor": 0.0
[2026-12-14 21:01:14 +11:00] [LEARN]   },
[2026-12-14 21:01:14 +11:00] [LEARN]   "by_side": {},
[2026-12-14 21:01:14 +11:00] [LEARN]   "by_symbol": {},
[2026-12-14 21:01:14 +11:00] [LEARN]   "by_exit_reason": {},
[2026-12-14 21:01:14 +11:00] [LEARN]   "by_daily_ai_alignment": {},
[2026-12-14 21:01:14 +11:00] [LEARN]   "ml_scorer_live_calibration": {
[2026-12-14 21:01:14 +11:00] [LEARN]     "scored_trades": 0,
[2026-12-14 21:01:14 +11:00] [LEARN]     "recalibration_threshold_trades": 25,
[2026-12-14 21:01:14 +11:00] [LEARN]     "ready_for_walkforward_recalibration": false,
[2026-12-14 21:01:14 +11:00] [LEARN]     "avg_predicted_win_prob": null,
[2026-12-14 21:01:14 +11:00] [LEARN]     "actual_win_rate": null,
[2026-12-14 21:01:14 +11:00] [LEARN]     "brier_score": null
[2026-12-14 21:01:14 +11:00] [LEARN]   },
[2026-12-14 21:01:14 +11:00] [LEARN]   "recommendations": [
[2026-12-14 21:01:14 +11:00] [LEARN]     "No completed live paper trades yet. Accumulate live Upstox sessions before adjusting weights."
[2026-12-14 21:01:14 +11:00] [LEARN]   ]
[2026-12-14 21:01:14 +11:00] [LEARN] }
[2026-12-14 21:01:15 +11:00] [INFO] Post-session AI/ML learning exited with code [2026-12-14 21:01:14 +11:00] [LEARN] { [2026-12-14 21:01:14 +11:00] [LEARN]   "schema_version": "bharatalpha_post_session_learning_v1", [2026-12-14 21:01:14 +11:00] [LEARN]   "generated_at_ist": "2026-12-14T15:31:14.411142+05:30", [2026-12-14 21:01:14 +11:00] [LEARN]   "trading_mode": "PAPER", [2026-12-14 21:01:14 +11:00] [LEARN]   "live_orders_enabled": false, [2026-12-14 21:01:14 +11:00] [LEARN]   "sessions_scanned": 1, [2026-12-14 21:01:14 +11:00] [LEARN]   "total_live_paper_trades": 0, [2026-12-14 21:01:14 +11:00] [LEARN]   "ledger_newly_recorded_predictions": 0, [2026-12-14 21:01:14 +11:00] [LEARN]   "ledger_newly_recorded_outcomes": 0, [2026-12-14 21:01:14 +11:00] [LEARN]   "ledger_duplicate_predictions_skipped": 0, [2026-12-14 21:01:14 +11:00] [LEARN]   "ledger_duplicate_outcomes_skipped": 0, [2026-12-14 21:01:14 +11:00] [LEARN]   "overall": { [2026-12-14 21:01:14 +11:00] [LEARN]     "trades": 0, [2026-12-14 21:01:14 +11:00] [LEARN]     "wins": 0, [2026-12-14 21:01:14 +11:00] [LEARN]     "win_rate_pct": 0.0, [2026-12-14 21:01:14 +11:00] [LEARN]     "net_pnl_inr": 0.0, [2026-12-14 21:01:14 +11:00] [LEARN]     "avg_pnl_inr": 0.0, [2026-12-14 21:01:14 +11:00] [LEARN]     "profit_factor": 0.0 [2026-12-14 21:01:14 +11:00] [LEARN]   }, [2026-12-14 21:01:14 +11:00] [LEARN]   "by_side": {}, [2026-12-14 21:01:14 +11:00] [LEARN]   "by_symbol": {}, [2026-12-14 21:01:14 +11:00] [LEARN]   "by_exit_reason": {}, [2026-12-14 21:01:14 +11:00] [LEARN]   "by_daily_ai_alignment": {}, [2026-12-14 21:01:14 +11:00] [LEARN]   "ml_scorer_live_calibration": { [2026-12-14 21:01:14 +11:00] [LEARN]     "scored_trades": 0, [2026-12-14 21:01:14 +11:00] [LEARN]     "recalibration_threshold_trades": 25, [2026-12-14 21:01:14 +11:00] [LEARN]     "ready_for_walkforward_recalibration": false, [2026-12-14 21:01:14 +11:00] [LEARN]     "avg_predicted_win_prob": null, [2026-12-14 21:01:14 +11:00] [LEARN]     "actual_win_rate": null, [2026-12-14 21:01:14 +11:00] [LEARN]     "brier_score": null [2026-12-14 21:01:14 +11:00] [LEARN]   }, [2026-12-14 21:01:14 +11:00] [LEARN]   "recommendations": [ [2026-12-14 21:01:14 +11:00] [LEARN]     "No completed live paper trades yet. Accumulate live Upstox sessions before adjusting weights." [2026-12-14 21:01:14 +11:00] [LEARN]   ] [2026-12-14 21:01:14 +11:00] [LEARN] } 0.
```
