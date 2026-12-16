# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-16` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-16T11:47:20.702432+05:30` |
| **Updated (Local)** | `2026-12-16T17:17:20.702438+11:00` |
| **Started (IST)** | `2026-12-16T11:47:19.143393+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `29416` / `None` |
| **Note** | Wrapper initialized; starting Stage A preflight |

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

- Directory exists: `True` | Files: `24` | Parquet files: `0` | Latest write (IST): `2026-12-16T11:46:00.256127+05:30`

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
[2026-12-16 16:50:11 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:11.190128+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 12, "delay_seconds": 1.11, "reason": "UpstoxAuthError"}
[2026-12-16 16:50:12 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:12.315842+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 16:50:12 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:12.315968+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 13, "delay_seconds": 2.09, "reason": "UpstoxAuthError"}
[2026-12-16 16:50:14 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:14.739865+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 16:50:15 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:15.450048+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 14, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 16:50:15 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:15.451369+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 16:50:15 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:15.452259+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-16 17:04:06 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:06.515793+05:30", "event": "upstox_ws_disconnected", "trading_mode": "PAPER", "live_orders_enabled": false, "error_type": "ConnectionClosedError", "attempt": 14}
[2026-12-16 17:04:07 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:07.618566+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 17:04:07 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:07.618771+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 15, "delay_seconds": 1.13, "reason": "UpstoxAuthError"}
[2026-12-16 17:04:08 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:08.777943+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 17:04:08 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:08.778075+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 16, "delay_seconds": 2.21, "reason": "UpstoxAuthError"}
[2026-12-16 17:04:11 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:11.390900+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 17:04:12 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:12.049668+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 17, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 17:04:12 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:12.051058+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 17:04:12 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:34:12.052036+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-16 17:15:22 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:45:22.858538+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 17:15:22 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:45:22.860101+05:30", "event": "upstox_ws_disconnected", "trading_mode": "PAPER", "live_orders_enabled": false, "error_type": "ConnectionClosedError", "attempt": 17}
[2026-12-16 17:15:24 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:45:24.187443+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 17:15:24 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:45:24.803247+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 18, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 17:15:24 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:45:24.803701+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 17:15:24 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:45:24.803951+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-16 17:17:19 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-16T11:47:19.143393+05:30 Date=2026-12-16 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-16 17:17:19 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-16 17:17:19 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
