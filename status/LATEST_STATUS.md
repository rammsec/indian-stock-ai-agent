# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-18` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-18T08:50:06.508310+05:30` |
| **Updated (Local)** | `2026-12-18T14:20:06.508318+11:00` |
| **Started (IST)** | `2026-12-18T08:50:02.495129+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `20076` / `None` |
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

- Directory exists: `True` | Files: `0` | Parquet files: `0` | Latest write (IST): `None`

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
﻿[2026-12-18 13:20:08 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-18T07:50:08.122014+05:30 Date=2026-12-18 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-18 13:20:08 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-18 13:20:08 +11:00] [INFO] Current IST time (2026-12-18T07:50:08.122014+05:30) is outside the 08:30-09:25 IST launch window (DST-safe dual-trigger guard). Exiting cleanly.
[2026-12-18 13:20:08 +11:00] [INFO] Restored normal Windows sleep state (ES_CONTINUOUS).
[2026-12-18 14:20:02 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-18T08:50:02.495129+05:30 Date=2026-12-18 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-18 14:20:02 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-18 14:20:02 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
