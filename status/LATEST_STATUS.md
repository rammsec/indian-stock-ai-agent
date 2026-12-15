# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-15` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-15T11:06:33.906504+05:30` |
| **Updated (Local)** | `2026-12-15T16:36:33.906509+11:00` |
| **Started (IST)** | `2026-12-15T11:06:31.771749+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `11720` / `None` |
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
| `shadow_council_status` | `ACTIVE_SHADOW (9 agents)` |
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

- Directory exists: `True` | Files: `29` | Parquet files: `0` | Latest write (IST): `2026-12-15T11:04:00.124063+05:30`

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
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]     "nse_trading_day": true,
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]     "credentials_valid": true,
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]     "token_map_valid": true,
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]     "connectivity_ok": true,
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]     "clock_synced": true,
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]     "risk_engine_active": true,
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]     "storage_writable_and_disk_ok": true,
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]     "single_instance_lock": true
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]   },
[2026-12-15 15:36:54 +11:00] [PREFLIGHT]   "failure_reasons": []
[2026-12-15 15:36:54 +11:00] [PREFLIGHT] }
[2026-12-15 15:36:54 +11:00] [INFO] Stage A preflight PASSED.
[2026-12-15 15:37:02 +11:00] [STATUS] Status report [PREFLIGHT_PASS -> local+telemetry/yoga7i-status]: {"status": "OK", "branch": "telemetry/yoga7i-status", "worktree_dir": "C:\\Users\\ramak\\AppData\\Local\\BharatAlpha\\telemetry-worktree", "committed": true, "commit_sha": "1e78114", "pushed": true, "phase": "PREFLIGHT_PASS", "updated_at_ist": "2026-12-15T10:06:56.902321+05:30", "local": {"local_status_dir": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status", "latest_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\LATEST_STATUS.json", "latest_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\LATEST_STATUS.md", "timestamped_json": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\status_20261215_100656_IST.json", "timestamped_md": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\status_20261215_100656_IST.md", "monitor_log": "C:\\Users\\ramak\\Projects\\indian-stock-ai-agent\\data\\forward_soak\\2026-12-15\\status\\monitor.log"}}
[2026-12-15 15:37:02 +11:00] [STATUS] Started background 30-min status monitor (PID=12628, mode=local+telemetry/yoga7i-status).
[2026-12-15 15:37:02 +11:00] [INFO] Launching autonomous paper session (LONG 09:30-14:45 IST, SHORT 09:30-14:00 IST)...
[2026-12-15 15:37:05 +11:00] [SESSION] {"ts_ist": "2026-12-15T10:07:05.357524+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-15 15:37:05 +11:00] [SESSION] {"ts_ist": "2026-12-15T10:07:05.357785+05:30", "event": "upstox_auth_validated", "trading_mode": "PAPER", "live_orders_enabled": false, "user_id_masked": "ANALYTICS_TOKEN", "exchanges": ["NSE"], "is_active": true, "auth_mode": "analytics_ws_authorize_fallback"}
[2026-12-15 15:37:07 +11:00] [SESSION] {"ts_ist": "2026-12-15T10:07:07.109270+05:30", "event": "upstox_instrument_master_loaded", "trading_mode": "PAPER", "live_orders_enabled": false, "nse_eq_count": 2812, "ambiguous_symbol_count": 0, "source_url": "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"}
[2026-12-15 15:37:07 +11:00] [SESSION] {"ts_ist": "2026-12-15T10:07:07.391696+05:30", "event": "upstox_ws_authorized", "trading_mode": "PAPER", "live_orders_enabled": false, "ws_uri_redacted": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=[REDACTED]&code=[REDACTED]
[2026-12-15 15:37:08 +11:00] [SESSION] {"ts_ist": "2026-12-15T10:07:08.030731+05:30", "event": "upstox_ws_connected", "trading_mode": "PAPER", "live_orders_enabled": false, "attempt": 1, "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"]}
[2026-12-15 15:37:08 +11:00] [SESSION] {"ts_ist": "2026-12-15T10:07:08.031265+05:30", "event": "upstox_ws_subscribed", "trading_mode": "PAPER", "live_orders_enabled": false, "mode": "full", "instrument_count": 5, "instrument_keys": ["NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029", "NSE_EQ|INE154A01025", "NSE_EQ|INE670A01012", "NSE_EQ|INE800A01015"]}
[2026-12-15 15:37:08 +11:00] [SESSION] {"ts_ist": "2026-12-15T10:07:08.031759+05:30", "event": "upstox_market_info", "trading_mode": "PAPER", "live_orders_enabled": false, "segment_status": {"BCD_FO": "NORMAL_OPEN", "BSE_INDEX": "NORMAL_OPEN", "NSE_COM": "NORMAL_OPEN", "BSE_EQ": "NORMAL_OPEN", "MCX_FO": "NORMAL_OPEN", "NCD_FO": "NORMAL_OPEN", "MCX_INDEX": "NORMAL_OPEN", "NSE_EG": "NORMAL_OPEN", "NSE_EQ": "NORMAL_OPEN", "BSE_FO": "NORMAL_OPEN", "US_EQ": "NORMAL_CLOSE", "NSE_INDEX": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}
[2026-12-15 16:36:31 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-15T11:06:31.771749+05:30 Date=2026-12-15 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-15 16:36:31 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-15 16:36:31 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
