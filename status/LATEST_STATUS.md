# BharatAlpha Job Status — `RUNNING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-14` |
| **Phase** | **`RUNNING`** (heartbeat `#1`) |
| **Updated (IST)** | `2026-12-14T15:11:00.237969+05:30` |
| **Updated (Local)** | `2026-12-14T20:41:00.238333+11:00` |
| **Started (IST)** | `2026-12-14T14:40:43.837871+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `8800` / `None` |
| **Note** | Periodic 30-minute local status heartbeat |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `True` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `3508` |
| `bars_1m_evaluated` | `146` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (8 agents)` |
| `post_session_learning_status` | `PENDING_POST_SESSION` |

## Session Artifacts

- Directory exists: `True` | Files: `41` | Parquet files: `0` | Latest write (IST): `2026-12-14T15:10:00.290926+05:30`

## Recent Log Tail (Redacted)

```text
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
[2026-12-14 20:10:58 +11:00] [STATUS] Status report [PREFLIGHT_PASS -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "a0aa591", "pushed": true, "phase": "PREFLIGHT_PASS", "updated_at_ist": "2026-12-14T14:40:53.241311+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\status_20261214_144053_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\status_20261214_144053_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-14\\status\\monitor.log"}}
[2026-12-14 20:10:58 +11:00] [STATUS] Started background 30-min status monitor (PID=4860, mode=local+telemetry/yoga7i-status).
[2026-12-14 20:10:58 +11:00] [INFO] Launching autonomous paper session (LONG 09:30-14:45 IST, SHORT 09:30-14:00 IST)...
[2026-12-14 20:11:01 +11:00] [SESSION] {"ts_ist": "2026-12-14T14:41:01.285610+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-14 20:11:01 +11:00] [SESSION] {"ts_ist": "2026-12-14T14:41:01.285800+05:30", "event": "upstox_auth_validated", "trading_mode": "PAPER", "live_orders_enabled": false, "user_id_masked": "ANALYTICS_TOKEN", "exchanges": ["NSE"], "is_active": true, "auth_mode": "analytics_ws_authorize_fallback"}
[2026-12-14 20:11:02 +11:00] [SESSION] {"ts_ist": "2026-12-14T14:41:02.711110+05:30", "event": "upstox_instrument_master_loaded", "trading_mode": "PAPER", "live_orders_enabled": false, "nse_eq_count": 2813, "ambiguous_symbol_count": 0, "source_url": "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"}
[2026-12-14 20:11:02 +11:00] [SESSION] {"ts_ist": "2026-12-14T14:41:02.989919+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-14 20:11:03 +11:00] [SESSION] {"ts_ist": "2026-12-14T14:41:03.621199+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 1, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-14 20:11:03 +11:00] [SESSION] {"ts_ist": "2026-12-14T14:41:03.621970+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-14 20:11:03 +11:00] [SESSION] {"ts_ist": "2026-12-14T14:41:03.622494+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
```
