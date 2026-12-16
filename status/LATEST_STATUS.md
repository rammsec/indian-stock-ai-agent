# BharatAlpha Job Status — `PREFLIGHT_PASS`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-16` |
| **Phase** | **`PREFLIGHT_PASS`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-16T08:56:17.676689+05:30` |
| **Updated (Local)** | `2026-12-16T14:26:17.676699+11:00` |
| **Started (IST)** | `2026-12-16T08:55:46.312681+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `31968` / `None` |
| **Note** | Stage A preflight passed |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `False` |
| `live_state_present` | `False` |
| `fresh_ticks_received` | `False` |
| `ticks_accepted` | `0` |
| `bars_1m_evaluated` | `0` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `IDLE_SHADOW` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `6` | Parquet files: `0` | Latest write (IST): `2026-12-16T08:56:14.500980+05:30`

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
[2026-12-16 13:20:05 +11:00] [INFO] Restored normal Windows sleep state (ES_CONTINUOUS).
[2026-12-16 14:25:46 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-16T08:55:46.312681+05:30 Date=2026-12-16 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-16 14:25:46 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-16 14:25:46 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
[2026-12-16 14:26:07 +11:00] [STATUS] Status report [STARTING -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "f92f9fc", "pushed": true, "phase": "STARTING", "updated_at_ist": "2026-12-16T08:55:55.096458+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\status_20261216_085555_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\status_20261216_085555_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\monitor.log"}}
[2026-12-16 14:26:07 +11:00] [INFO] Running Stage A preflight check (--preflight-only)...
[2026-12-16 14:26:14 +11:00] [PREFLIGHT] {
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]   "passed": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]   "session_date": "2026-12-16",
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]   "checked_at_ist": "2026-12-16T08:56:13.803553+05:30",
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]   "checks": {
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "live_trading_disabled": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "timezone_ist_valid": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "nse_trading_day": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "credentials_valid": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "token_map_valid": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "connectivity_ok": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "clock_synced": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "risk_engine_active": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "storage_writable_and_disk_ok": true,
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]     "single_instance_lock": true
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]   },
[2026-12-16 14:26:14 +11:00] [PREFLIGHT]   "failure_reasons": []
[2026-12-16 14:26:14 +11:00] [PREFLIGHT] }
[2026-12-16 14:26:14 +11:00] [INFO] Stage A preflight PASSED.
```
