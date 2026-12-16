# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-16` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-16T08:58:56.617520+05:30` |
| **Updated (Local)** | `2026-12-16T14:28:56.617526+11:00` |
| **Started (IST)** | `2026-12-16T08:58:54.838861+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `8732` / `None` |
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
| `shadow_council_status` | `IDLE_SHADOW` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `8` | Parquet files: `0` | Latest write (IST): `2026-12-16T08:56:17.728478+05:30`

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
[2026-12-16 14:26:35 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:56:35.949673+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-16 14:26:35 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:56:35.951134+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_CLOSE", "BSE_INDEX": "CLOSING_END", "NSE_COM": "NORMAL_CLOSE", "BSE_EQ": "CLOSING_END", "MCX_FO": "NORMAL_CLOSE", "NCD_FO": "NORMAL_CLOSE", "NSE_EG": "PRE_OPEN_END", "NSE_EQ": "CLOSING_END", "BSE_FO": "NORMAL_CLOSE", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "CLOSING_END", "NSE_FO": "NORMAL_CLOSE"}}
[2026-12-16 14:27:06 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:06.255749+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:11 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:11.258397+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:16 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:16.260428+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:21 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:21.267097+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:26 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:26.269015+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:31 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:31.270560+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:36 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:36.276695+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:41 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:41.280986+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:46 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:46.284060+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:51 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:51.291340+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:27:56 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:57:56.301063+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:01 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:01.311295+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:06 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:06.323574+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:11 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:11.335710+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:16 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:16.342895+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:21 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:21.346319+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:26 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:26.348264+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:31 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:31.363157+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:36 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:36.372870+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:41 +11:00] [SESSION] {"ts_ist": "2026-12-16T08:58:41.387104+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-16 14:28:54 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-16T08:58:54.838861+05:30 Date=2026-12-16 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-16 14:28:54 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-16 14:28:54 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
