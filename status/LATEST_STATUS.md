# BharatAlpha Job Status — `PREFLIGHT_PASS`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-15` |
| **Phase** | **`PREFLIGHT_PASS`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-15T09:13:51.877566+05:30` |
| **Updated (Local)** | `2026-12-15T14:43:51.877571+11:00` |
| **Started (IST)** | `2026-12-15T09:13:39.460251+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `19824` / `None` |
| **Note** | Stage A preflight passed |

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

- Directory exists: `True` | Files: `16` | Parquet files: `0` | Latest write (IST): `2026-12-15T09:13:49.815334+05:30`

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
[2026-12-15 14:20:42 +11:00] [INFO] Restored normal Windows sleep state (ES_CONTINUOUS).
[2026-12-15 14:43:39 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-15T09:13:39.460251+05:30 Date=2026-12-15 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-15 14:43:39 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-15 14:43:39 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
[2026-12-15 14:43:47 +11:00] [STATUS] Status report [STARTING -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "f2a240c", "pushed": true, "phase": "STARTING", "updated_at_ist": "2026-12-15T09:13:41.065670+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\status_20261215_091341_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\status_20261215_091341_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\monitor.log"}}
[2026-12-15 14:43:47 +11:00] [INFO] Running Stage A preflight check (--preflight-only)...
[2026-12-15 14:43:49 +11:00] [PREFLIGHT] {
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]   "passed": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]   "session_date": "2026-12-15",
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]   "checked_at_ist": "2026-12-15T09:13:49.538194+05:30",
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]   "checks": {
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "live_trading_disabled": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "timezone_ist_valid": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "nse_trading_day": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "credentials_valid": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "token_map_valid": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "connectivity_ok": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "clock_synced": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "risk_engine_active": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "storage_writable_and_disk_ok": true,
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]     "single_instance_lock": true
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]   },
[2026-12-15 14:43:49 +11:00] [PREFLIGHT]   "failure_reasons": []
[2026-12-15 14:43:49 +11:00] [PREFLIGHT] }
[2026-12-15 14:43:49 +11:00] [INFO] Stage A preflight PASSED.
```
