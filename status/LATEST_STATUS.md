# BharatAlpha Job Status — `DRY_RUN_OK`

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | `READ_ONLY_MODE=True`

## Overview

| Field | Value |
| :--- | :--- |
| **Job** | `BharatAlpha-ForwardPaperSoak-LongOnly` |
| **Host** | `DESKTOP-SUDH6GV` (Windows 11) |
| **Session Date (IST)** | `2026-12-12` |
| **Phase** | **`DRY_RUN_OK`** (heartbeat `#0`) |
| **Updated (IST)** | `2026-12-12T17:28:54.957566+05:30` |
| **Updated (Local)** | `2026-12-12T22:58:54.957572+11:00` |
| **Started (IST)** | `2026-12-12T17:28:36.172510+05:30` |
| **Provider / Profile** | `upstox` / `ORB_BREAKOUT` |
| **Symbols** | `RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE` |
| **Capital (Paper INR)** | `50000.0` |
| **Flags** | `observation_only=False`, `dry_run=True` |
| **Wrapper PID / Exit Code** | `15924` / `0` |
| **Note** | Dry-run validation finished |

## Session Artifacts

- Directory exists: `True` | Files: `1` | Parquet files: `0` | Latest write (IST): `2026-12-12T17:28:50.136712+05:30`

## Recent Log Tail (Redacted)

```text
[2026-12-12 22:58:50 +11:00] [PREFLIGHT]   ]
[2026-12-12 22:58:50 +11:00] [PREFLIGHT] }
[2026-12-12 22:58:50 +11:00] [WARN] Stage A preflight: all non-calendar checks PASSED; only nse_trading_day=false on weekend/holiday (2026-12-12). Continuing to --dry-run.
[2026-12-12 22:58:50 +11:00] [INFO] Running --dry-run validation...
[2026-12-12 22:58:52 +11:00] [DRYRUN] {
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "status": "DRY_RUN_OK",
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "provider": "upstox_v3",
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "symbols": [
[2026-12-12 22:58:52 +11:00] [DRYRUN]     "RELIANCE",
[2026-12-12 22:58:52 +11:00] [DRYRUN]     "TCS",
[2026-12-12 22:58:52 +11:00] [DRYRUN]     "ITC",
[2026-12-12 22:58:52 +11:00] [DRYRUN]     "TATAELXSI",
[2026-12-12 22:58:52 +11:00] [DRYRUN]     "BIRLACABLE"
[2026-12-12 22:58:52 +11:00] [DRYRUN]   ],
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "token_map_count": 0,
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "human_permission": "NO_NEW_ENTRIES",
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "central_direction": "AUTO",
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "profile": "ORB_BREAKOUT",
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "capital_inr": 50000.0,
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "autonomous_long_only": false,
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "observation_only": false,
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "live_trading_enabled": false,
[2026-12-12 22:58:52 +11:00] [DRYRUN]   "read_only_mode": true
[2026-12-12 22:58:52 +11:00] [DRYRUN] }
[2026-12-12 22:58:52 +11:00] [INFO] Dry-run finished with exit code 0.
```
