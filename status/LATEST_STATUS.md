# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-14` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-14T14:40:45.249804+05:30` |
| **Updated (Local)** | `2026-12-14T20:10:45.249810+11:00` |
| **Started (IST)** | `2026-12-14T14:40:43.837871+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `8800` / `None` |
| **Note** | Wrapper initialized; starting Stage A preflight |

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

- Directory exists: `True` | Files: `35` | Parquet files: `0` | Latest write (IST): `2026-12-14T14:40:01.980325+05:30`

## Recent Log Tail (Redacted)

```text
[2026-12-14 14:43:44 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:13:44.449946+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:43:49 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:13:49.462213+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:43:54 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:13:54.468882+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:43:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:13:59.471042+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:04 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:04.477155+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:09 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:09.490615+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:14 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:14.492324+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:19 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:19.498706+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:24 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:24.505626+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:29 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:29.511670+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:34 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:34.520862+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:39 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:39.532175+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:44 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:44.548169+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:49 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:49.551832+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:54 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:54.564068+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:59.569187+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-14 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:59.575695+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-14 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:59.697375+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-14 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:59.712470+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-14 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:59.772709+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-14 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:59.904147+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-14 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-14T09:14:59.907154+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-14 20:10:43 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-14T14:40:43.837871+05:30 Date=2026-12-14 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-14 20:10:43 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-14 20:10:43 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
