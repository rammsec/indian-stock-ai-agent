# BharatAlpha Job Status — `RUNNING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-30` |
| **Phase** | **`RUNNING`** (heartbeat `#10`) |
| **Updated (IST)** | `2026-12-30T13:51:06.849418+05:30` |
| **Updated (Local)** | `2026-12-30T19:21:06.850124+11:00` |
| **Started (IST)** | `2026-12-30T08:50:01.250052+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `19808` / `None` |
| **Note** | Periodic 30-minute local status heartbeat |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `True` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `31033` |
| `bars_1m_evaluated` | `1353` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (10 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `33` | Parquet files: `0` | Latest write (IST): `2026-12-30T13:51:00.239564+05:30`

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
[2026-12-30 14:43:25 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:13:25.464477+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:43:30 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:13:30.466361+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:43:35 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:13:35.477689+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:43:40 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:13:40.479138+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:43:45 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:13:45.485665+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:43:50 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:13:50.488559+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:43:55 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:13:55.489844+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:00 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:00.500939+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:05 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:05.507583+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:10 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:10.510526+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:15 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:15.518728+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:20 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:20.522101+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:25 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:25.533399+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:30 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:30.543830+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:35 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:35.549872+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:40 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:40.563521+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:45 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:45.574645+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:50 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:50.575715+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:55 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:55.589273+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-30 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:59.930704+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "PRE_OPEN_END", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-30 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:14:59.956373+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "PRE_OPEN_END", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-30 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:15:00.105770+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "PRE_OPEN_END", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-30 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:15:00.173219+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-30 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:15:00.255492+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-30 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-30T09:15:00.258318+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
```
