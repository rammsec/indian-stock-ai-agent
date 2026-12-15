# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-15` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-15T10:06:47.551156+05:30` |
| **Updated (Local)** | `2026-12-15T15:36:47.551164+11:00` |
| **Started (IST)** | `2026-12-15T10:06:46.080560+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `28132` / `None` |
| **Note** | Wrapper initialized; starting Stage A preflight |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `False` |
| `live_state_present` | `True` |
| `fresh_ticks_received` | `False` |
| `ticks_accepted` | `0` |
| `bars_1m_evaluated` | `0` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `ACTIVE_SHADOW (8 agents)` |
| `post_session_learning_status` | `COMPLETED` |

## Live Paper Session State (`live_paper_state.json`)

| Metric | Value |
| :--- | :--- |
| `session_status` | `COMPLETED` |
| `ticks_accepted` | `0` |
| `bars_1m_evaluated` | `0` |
| `trade_count` | `0` |
| `open_positions_count` | `0` |
| `total_gross_pnl_inr` | `0` |
| `total_net_pnl_inr` | `0` |
| `final_equity_inr` | `50000.0` |
| `final_risk_state` | `ACTIVE` |
| `gate_rejections_count` | `0` |
| `max_intraday_drawdown_pct` | `0.0` |
| `authority_audit_verified` | `True` |
| `risk_audit_verified` | `True` |
| `ledger_integrity_verified` | `True` |

## Session Artifacts

- Directory exists: `True` | Files: `23` | Parquet files: `0` | Latest write (IST): `2026-12-15T10:06:00.423299+05:30`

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
[2026-12-15 14:43:57 +11:00] [STATUS] Status report [PREFLIGHT_PASS -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "9100995", "pushed": true, "phase": "PREFLIGHT_PASS", "updated_at_ist": "2026-12-15T09:13:51.877566+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\status_20261215_091351_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\status_20261215_091351_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\monitor.log"}}
[2026-12-15 14:43:57 +11:00] [STATUS] Started background 30-min status monitor (PID=28376, mode=local+telemetry/yoga7i-status).
[2026-12-15 14:43:57 +11:00] [INFO] Launching autonomous paper session (LONG 09:30-14:45 IST, SHORT 09:30-14:00 IST)...
[2026-12-15 14:44:00 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:00.697567+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-15 14:44:00 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:00.697953+05:30", "event": "upstox_auth_validated", "trading_mode": "PAPER", "live_orders_enabled": false, "user_id_masked": "ANALYTICS_TOKEN", "exchanges": ["NSE"], "is_active": true, "auth_mode": "analytics_ws_authorize_fallback"}
[2026-12-15 14:44:02 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:02.548944+05:30", "event": "upstox_instrument_master_loaded", "trading_mode": "PAPER", "live_orders_enabled": false, "nse_eq_count": 2812, "ambiguous_symbol_count": 0, "source_url": "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"}
[2026-12-15 14:44:02 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:02.846949+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-15 14:44:03 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:03.525989+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 1, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-15 14:44:03 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:03.527093+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-15 14:44:03 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:03.528050+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "PRE_OPEN_END", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-15 14:44:33 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:33.732424+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-15 14:44:38 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:38.741741+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-15 14:44:43 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:43.751120+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-15 14:44:48 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:48.758534+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-15 14:44:53 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:53.761070+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-15 14:44:58 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:58.773888+05:30", "event": "upstox_feed_stale", "trading_mode": "PAPER", "live_orders_enabled": false, "stale_threshold_sec": 30.0}
[2026-12-15 14:44:59 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:14:59.975405+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "PRE_OPEN_END"}}
[2026-12-15 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:15:00.140627+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "PRE_OPEN_END", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-15 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:15:00.202003+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "PRE_OPEN_END", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-15 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:15:00.211249+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "PRE_OPEN_END", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-15 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:15:00.274776+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "PRE_OPEN_END", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-15 14:45:00 +11:00] [SESSION] {"ts_ist": "2026-12-15T09:15:00.298022+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-15 15:36:46 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-15T10:06:46.080560+05:30 Date=2026-12-15 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-15 15:36:46 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-15 15:36:46 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
