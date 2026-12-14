# BharatAlpha Job Status — `PREFLIGHT_PASS`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-14` |
| **Phase** | **`PREFLIGHT_PASS`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-14T14:40:53.241311+05:30` |
| **Updated (Local)** | `2026-12-14T20:10:53.241315+11:00` |
| **Started (IST)** | `2026-12-14T14:40:43.837871+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `8800` / `None` |
| **Note** | Stage A preflight passed |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `True` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `36169` |
| `bars_1m_evaluated` | `1582` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `IDLE_SHADOW` |
| `post_session_learning_status` | `PENDING_POST_SESSION` |

## Session Artifacts

- Directory exists: `True` | Files: `37` | Parquet files: `0` | Latest write (IST): `2026-12-14T14:40:52.048434+05:30`

## Recent Log Tail (Redacted)

```text
[2026-12-14 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:59.907154+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-14 20:10:43 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-14T14:40:43.837871+05:30 Date=2026-12-14 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-14 20:10:43 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-14 20:10:43 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
[2026-12-14 20:10:50 +11:00] [STATUS] Status report [STARTING -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "1722fcf", "pushed": true, "phase": "STARTING", "updated_at_ist": "2026-12-14T14:40:45.249804+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\status_20261214_144045_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\status_20261214_144045_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\monitor.log"}}
[2026-12-14 20:10:50 +11:00] [INFO] Running Stage A preflight check (--preflight-only)...
[2026-12-14 20:10:51 +11:00] [PREFLIGHT] {
[2026-12-14 20:10:51 +11:00] [PREFLIGHT]   "passed": true,
[2026-12-14 20:10:51 +11:00] [PREFLIGHT]   "session_date": "2026-12-14",
[2026-12-14 20:10:51 +11:00] [PREFLIGHT]   "checked_at_ist": "2026-12-14T14:40:51.818142+05:30",
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]   "checks": {
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "live_trading_disabled": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "timezone_ist_valid": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "nse_trading_day": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "credentials_valid": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "token_map_valid": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "connectivity_ok": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "clock_synced": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "risk_engine_active": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "storage_writable_and_disk_ok": true,
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]     "single_instance_lock": true
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]   },
[2026-12-14 20:10:52 +11:00] [PREFLIGHT]   "failure_reasons": []
[2026-12-14 20:10:52 +11:00] [PREFLIGHT] }
[2026-12-14 20:10:52 +11:00] [INFO] Stage A preflight PASSED.
```
