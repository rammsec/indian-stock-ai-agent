# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-15` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-15T09:13:41.065670+05:30` |
| **Updated (Local)** | `2026-12-15T14:43:41.065680+11:00` |
| **Started (IST)** | `2026-12-15T09:13:39.460251+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `19824` / `None` |
| **Note** | Wrapper initialized; starting Stage A preflight |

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

- Directory exists: `True` | Files: `14` | Parquet files: `0` | Latest write (IST): `2026-12-15T08:50:37.020336+05:30`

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
[2026-12-15 14:20:42 +11:00] [STATUS] Status report [COMPLETED -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "94b4a62", "pushed": true, "phase": "COMPLETED", "updated_at_ist": "2026-12-15T08:50:36.977980+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\status_20261215_085037_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\status_20261215_085037_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\monitor.log"}}
[2026-12-15 14:20:42 +11:00] [INFO] Restored normal Windows sleep state (ES_CONTINUOUS).
[2026-12-15 14:43:39 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-15T09:13:39.460251+05:30 Date=2026-12-15 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-15 14:43:39 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-15 14:43:39 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
