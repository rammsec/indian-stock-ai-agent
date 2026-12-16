# BharatAlpha Job Status — `RUNNING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-16` |
| **Phase** | **`RUNNING`** (heartbeat `#1`) |
| **Updated (IST)** | `2026-12-16T09:59:24.987082+05:30` |
| **Updated (Local)** | `2026-12-16T15:29:24.988470+11:00` |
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
| `ticks_accepted` | `4248` |
| `bars_1m_evaluated` | `104` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (9 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `18` | Parquet files: `0` | Latest write (IST): `2026-12-16T09:59:00.655471+05:30`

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
[2026-12-16 14:30:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:00:00.194813+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_CLOSE", "BSE_INDEX": "CLOSING_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "CLOSING_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "PRE_OPEN_END", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "NORMAL_CLOSE"}}
[2026-12-16 14:30:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:00:00.294687+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_CLOSE", "BSE_INDEX": "CLOSING_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "PRE_OPEN_END", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "NORMAL_CLOSE"}}
[2026-12-16 14:30:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:00:00.315465+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_CLOSE", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "PRE_OPEN_END", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "NORMAL_CLOSE"}}
[2026-12-16 14:30:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:00:00.381066+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_CLOSE", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "PRE_OPEN_END", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:30:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:00:00.466159+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_CLOSE", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:30:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:00:00.573113+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:34:59 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:04:59.858911+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:35:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:05:00.059579+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:35:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:05:00.191648+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:35:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:05:00.200443+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:35:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:05:00.303694+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:35:00 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:05:00.312081+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_START", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:38:01 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:08:01.169011+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_START", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_START", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_START", "BSE_FO": "PRE_OPEN_END", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_START", "NSE_FO": "PRE_OPEN_START"}}
[2026-12-16 14:52:26 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:22:26.940486+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:52:26 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:22:26.942908+05:30", "event": "upstox_ws_disconnected", "trading_mode": "PAPER", "live_orders_enabled": false, "error_type": "ConnectionClosedError", "attempt": 1}
[2026-12-16 14:52:28 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:22:28.121959+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 14:52:28 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:22:28.122591+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 2, "delay_seconds": 0.99, "reason": "UpstoxAuthError"}
[2026-12-16 14:52:29 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:22:29.163601+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 14:52:29 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:22:29.164144+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 3, "delay_seconds": 1.89, "reason": "UpstoxAuthError"}
[2026-12-16 14:52:31 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:22:31.141079+05:30", "event": "upstox_ws_authorize_network_error", "trading_mode": "PAPER", "live_orders_enabled": false, "error": "ConnectError: [Errno 11001] getaddrinfo failed"}
[2026-12-16 14:52:31 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:22:31.141598+05:30", "event": "upstox_ws_reconnect_backoff", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 4, "delay_seconds": 3.76, "reason": "UpstoxAuthError"}
[2026-12-16 15:08:28 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:38:28.446487+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-16 15:08:29 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:38:29.111344+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 5, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-16 15:08:29 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:38:29.112107+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 15:08:29 +11:00] [SESSION] {"ts_ist": "2026-12-16T09:38:29.112501+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
```
