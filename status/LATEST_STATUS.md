# BharatAlpha Job Status — `RUNNING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-28` |
| **Phase** | **`RUNNING`** (heartbeat `#10`) |
| **Updated (IST)** | `2026-12-28T13:51:15.234248+05:30` |
| **Updated (Local)** | `2026-12-28T19:21:15.234698+11:00` |
| **Started (IST)** | `2026-12-28T08:50:01.982016+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `19332` / `None` |
| **Note** | Periodic 30-minute local status heartbeat |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `True` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `46111` |
| `bars_1m_evaluated` | `1311` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (10 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `32` | Parquet files: `0` | Latest write (IST): `2026-12-28T13:51:01.083701+05:30`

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
[2026-12-28 14:43:27 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:13:27.512907+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:43:32 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:13:32.527103+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:43:37 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:13:37.533189+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:43:42 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:13:42.545358+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:43:47 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:13:47.546386+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:43:52 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:13:52.548153+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:43:57 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:13:57.549324+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:02 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:02.560857+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:07 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:07.565309+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:12 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:12.571834+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:17 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:17.583856+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:22 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:22.588740+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:27 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:27.596729+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:32 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:32.607969+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:37 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:37.622958+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:42 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:42.630452+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:47 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:47.635357+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:52 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:52.640699+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:44:57 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:14:57.646854+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-28 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:15:00.063328+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "NORMAL_OPEN", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-28 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:15:00.208346+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "NORMAL_OPEN", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-28 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:15:00.233057+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "NORMAL_OPEN", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-28 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:15:00.285803+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "NORMAL_OPEN", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-28 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:15:00.320727+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-28 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-28T09:15:00.330530+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
```
