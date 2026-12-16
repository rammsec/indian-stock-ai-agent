# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-16` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-16T13:49:59.371699+05:30` |
| **Updated (Local)** | `2026-12-16T19:19:59.371704+11:00` |
| **Started (IST)** | `2026-12-16T13:49:57.877969+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `25840` / `None` |
| **Note** | Wrapper initialized; starting Stage A preflight |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `False` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `4712` |
| `bars_1m_evaluated` | `125` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (9 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `29` | Parquet files: `0` | Latest write (IST): `2026-12-16T13:49:00.046016+05:30`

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
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]   },
[2026-12-16 17:17:27 +11:00] [PREFLIGHT]   "failure_reasons": []
[2026-12-16 17:17:27 +11:00] [PREFLIGHT] }
[2026-12-16 17:17:27 +11:00] [INFO] Stage A preflight PASSED.
[2026-12-16 17:17:34 +11:00] [STATUS] Status report [PREFLIGHT_PASS -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "2fcb15f", "pushed": true, "phase": "PREFLIGHT_PASS", "updated_at_ist": "2026-12-16T11:47:29.366954+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\status_20261216_114729_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\status_20261216_114729_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-16\\status\\monitor.log"}}
[2026-12-16 17:17:34 +11:00] [STATUS] Started background 30-min status monitor (PID=2996, mode=local+telemetry/yoga7i-status).
[2026-12-16 17:17:34 +11:00] [INFO] Launching autonomous paper session (LONG 09:30-14:45 IST, SHORT 09:30-14:00 IST)...
[2026-12-16 17:17:37 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:47:37.281358+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 17:17:37 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:47:37.281563+05:30", "event": "upstox_auth_validated", "trading_mode": "PAPER", "live_orders_enabled": false, "user_id_masked": "ANALYTICS_TOKEN", "exchanges": ["NSE"], "is_active": true, "auth_mode": "analytics_ws_authorize_fallback"}
[2026-12-16 17:17:38 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:47:38.984290+05:30", "event": "upstox_instrument_master_loaded", "trading_mode": "PAPER", "live_orders_enabled": false, "nse_eq_count": 2813, "ambiguous_symbol_count": 0, "source_url": "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"}
[2026-12-16 17:17:39 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:47:39.324763+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 17:17:40 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:47:40.071597+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 1, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 17:17:40 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:47:40.072467+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 17:17:40 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:47:40.073108+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-16 19:16:15 +11:00] [SESSION] {"ts_ist": "2026-12-16T13:46:15.274528+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 19:16:15 +11:00] [SESSION] {"ts_ist": "2026-12-16T13:46:15.300407+05:30", "event": "upstox_ws_disconnected", "trading_mode": "PAPER", "live_orders_enabled": false, "error_type": "ConnectionClosedError", "attempt": 1}
[2026-12-16 19:16:16 +11:00] [SESSION] {"ts_ist": "2026-12-16T13:46:16.863081+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 19:16:16 +11:00] [SESSION] {"ts_ist": "2026-12-16T13:46:16.863448+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 2, "delay_seconds": 0.87, "reason": "UpstoxAuthError"}
[2026-12-16 19:16:18 +11:00] [SESSION] {"ts_ist": "2026-12-16T13:46:18.109829+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 19:16:18 +11:00] [SESSION] {"ts_ist": "2026-12-16T13:46:18.864689+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 3, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 19:16:18 +11:00] [SESSION] {"ts_ist": "2026-12-16T13:46:18.865419+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 19:16:18 +11:00] [SESSION] {"ts_ist": "2026-12-16T13:46:18.865787+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-16 19:19:57 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-16T13:49:57.877969+05:30 Date=2026-12-16 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-16 19:19:57 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-16 19:19:57 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
