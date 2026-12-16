# BharatAlpha Job Status — `RUNNING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-16` |
| **Phase** | **`RUNNING`** (heartbeat `#3`) |
| **Updated (IST)** | `2026-12-16T11:22:30.323551+05:30` |
| **Updated (Local)** | `2026-12-16T16:52:30.323889+11:00` |
| **Started (IST)** | `2026-12-16T08:58:54.838861+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `8732` / `None` |
| **Note** | Periodic 30-minute local status heartbeat |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `True` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `14636` |
| `bars_1m_evaluated` | `401` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (9 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `23` | Parquet files: `0` | Latest write (IST): `2026-12-16T11:22:00.704811+05:30`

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
[2026-12-16 16:30:16 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:16.599616+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 16:30:16 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:16.601211+05:30", "event": "upstox_ws_disconnected", "trading_mode": "PAPER", "live_orders_enabled": false, "error_type": "ConnectionClosedError", "attempt": 7}
[2026-12-16 16:30:17 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:17.510019+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 16:30:17 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:17.510205+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 8, "delay_seconds": 0.96, "reason": "UpstoxAuthError"}
[2026-12-16 16:30:18 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:18.497395+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 16:30:18 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:18.497595+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 9, "delay_seconds": 2.19, "reason": "UpstoxAuthError"}
[2026-12-16 16:30:20 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:20.970976+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 16:30:21 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:21.584470+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 10, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 16:30:21 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:21.585272+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 16:30:21 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:00:21.586122+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-16 16:46:26 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:16:26.900793+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 16:46:26 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:16:26.906096+05:30", "event": "upstox_ws_disconnected", "trading_mode": "PAPER", "live_orders_enabled": false, "error_type": "ConnectionClosedError", "attempt": 10}
[2026-12-16 16:46:28 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:16:28.382168+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 16:46:29 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:16:29.097092+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 11, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 16:46:29 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:16:29.097603+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 16:46:29 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:16:29.097908+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-16 16:50:10 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:10.275429+05:30", "event": "upstox_ws_disconnected", "trading_mode": "PAPER", "live_orders_enabled": false, "error_type": "ConnectionClosedError", "attempt": 11}
[2026-12-16 16:50:11 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:11.189943+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 16:50:11 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:11.190128+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 12, "delay_seconds": 1.11, "reason": "UpstoxAuthError"}
[2026-12-16 16:50:12 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:12.315842+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 16:50:12 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:12.315968+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 13, "delay_seconds": 2.09, "reason": "UpstoxAuthError"}
[2026-12-16 16:50:14 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:14.739865+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 16:50:15 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:15.450048+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 14, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 16:50:15 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:15.451369+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 16:50:15 +11:00] [SESSION] {"ts_ist": "2026-12-16T11:20:15.452259+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
```
