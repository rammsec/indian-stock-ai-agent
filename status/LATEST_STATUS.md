# BharatAlpha Job Status — `STARTING`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-13` |
| **Phase** | **`STARTING`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-13T08:58:08.234451+05:30` |
| **Updated (Local)** | `2026-12-13T14:28:08.234455+11:00` |
| **Started (IST)** | `2026-12-13T08:58:06.912475+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=True` |
| **Wrapper PID / Exit Code** | `28700` / `None` |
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
﻿[2026-12-13 14:28:06 +11:00] [INFO] BharatAlpha Forward Soak Wrapper started. IST=2026-12-13T08:58:06.912475+05:30 Date=2026-12-13 Provider=upstox Profile=ORB_BREAKOUT ObservationOnly=False
[2026-12-13 14:28:06 +11:00] [INFO] Reversible sleep guard enabled (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED).
[2026-12-13 14:28:07 +11:00] [INFO] Loaded encrypted DPAPI broker credentials into process environment (values redacted).
```
