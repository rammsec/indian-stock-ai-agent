# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-14` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-14T08:50:07.277291+05:30` |
| **Updated (Local)** | `2026-12-14T14:20:07.277295+11:00` |
| **Started (IST)** | `2026-12-14T08:50:02.052490+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=False` |
| **Wrapper PID / Exit Code** | `23948` / `None` |
| **Note** | Wrapper initialized; starting Stage A preflight |

## Runtime Health Breakdown

| Dimension | State |
| :--- | :--- |
| `runner_process_alive` | `True` |
| `live_state_present` | `False` |
| `fresh_ticks_received` | `False` |
| `ticks_accepted` | `0` |
| `bars_1m_evaluated` | `0` |
| `ml_model_status` | `LOADED_FILE_VERIFIED` |
| `shadow_council_status` | `DEFERRED_TO_P1_POST_MONDAY` |
| `post_session_learning_status` | `PENDING_POST_SESSION` |

## Session Artifacts

- Directory exists: `True` | Files: `0` | Parquet files: `0` | Latest write (IST): `None`

## Recent Log Tail (Redacted)

```text
﻿[2026-12-14 13:20:02 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-14T07:50:02.926826+05:30 Date=2026-12-14 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-14 13:20:03 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-14 13:20:03 +11:00] [INFO] Current IST time (2026-12-14T07:50:02.926826+05:30) is outside the 08:30-09:25 IST launch window (DST-safe dual-trigger guard). Exiting cleanly.
[2026-12-14 13:20:03 +11:00] [INFO] Restored normal Windows sleep state (ES_CONTINUOUS).
[2026-12-14 14:20:02 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-14T08:50:02.052490+05:30 Date=2026-12-14 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-14 14:20:02 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-14 14:20:02 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
