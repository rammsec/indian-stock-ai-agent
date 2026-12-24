# BharatAlpha Job Status — `RUNNING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-24` |
| **Phase** | **`RUNNING`** (heartbeat `#12`) |
| **Updated (IST)** | `2026-12-24T14:51:18.033104+05:30` |
| **Updated (Local)** | `2026-12-24T20:21:18.033272+11:00` |
| **Started (IST)** | `2026-12-24T08:50:02.074617+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `9400` / `None` |
| **Note** | Periodic 30-minute local status heartbeat |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `True` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `True` |
| `ticks_accepted` | `50969` |
| `bars_1m_evaluated` | `1595` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (10 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Session Artifacts

- Directory exists: `True` | Files: `36` | Parquet files: `0` | Latest write (IST): `2026-12-24T14:51:01.546321+05:30`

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
[2026-12-24 14:43:28 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:13:28.743095+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:43:33 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:13:33.752506+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:43:38 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:13:38.754981+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:43:43 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:13:43.770491+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:43:48 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:13:48.773301+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:43:53 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:13:53.774203+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:43:58 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:13:58.787869+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:03 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:03.788251+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:08 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:08.792998+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:13 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:13.806687+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:18 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:18.819795+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:23 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:23.832872+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:28 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:28.837536+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:33 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:33.842167+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:38 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:38.856373+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:43 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:43.856788+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:48 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:48.861106+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:53 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:53.874651+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:58 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:58.890227+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-24 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:59.267503+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "PRE_OPEN_END", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-24 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:59.466694+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-24 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:59.523049+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-24 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:59.535096+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-24 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:59.567035+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-24 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-24T09:14:59.585863+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
```
