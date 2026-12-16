# BharatAlpha Job Status — `PREFLIGHT_PASS`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-16` |
| **Phase** | **`PREFLIGHT_PASS`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-16T11:47:29.366954+05:30` |
| **Updated (Local)** | `2026-12-16T17:17:29.366959+11:00` |
| **Started (IST)** | `2026-12-16T11:47:19.143393+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `29416` / `None` |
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
| `shadow_council_status` | `ACTIVE_SHADOW (9 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `26` | Parquet files: `0` | Latest write (IST): `2026-12-16T11:47:27.966909+05:30`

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
[2026-12-16 17:15:24 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:45:24.803951+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-16 17:17:19 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-16T11:47:19.143393+05:30 Date=2026-12-16 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-16 17:17:19 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-16 17:17:19 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
[2026-12-16 17:17:26 +11:00] [STATUS] Status report [STARTING -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "0e3508a", "pushed": true, "phase": "STARTING", "updated_at_ist": "2026-12-16T11:47:20.702432+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\status_20261216_114720_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\status_20261216_114720_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\monitor.log"}}
[2026-12-16 17:17:26 +11:00] [INFO] Running Stage A preflight check (--preflight-only)...
[2026-12-16 17:17:27 +11:00] [PREFLIGHT] {
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]   "passed": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]   "session_date": "2026-12-16",
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]   "checked_at_ist": "2026-12-16T11:47:27.714012+05:30",
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]   "checks": {
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "live_trading_disabled": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "timezone_ist_valid": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "nse_trading_day": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "credentials_valid": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "token_map_valid": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "connectivity_ok": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "clock_synced": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "risk_engine_active": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "storage_writable_and_disk_ok": true,
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]     "single_instance_lock": true
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]   },
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]   "failure_reasons": []
[2026-12-16 17:17:27 +11:00] [PREFLIGHT] }
[2026-12-16 17:17:27 +11:00] [INFO] Stage A preflight PASSED.
```
