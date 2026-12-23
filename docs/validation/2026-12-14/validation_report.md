# BharatAlpha — 14 December 2026 Master Validation Report

- **Branch**: `feat/real-multi-agent-shadow-intelligence`
- **Base Commit**: `2b8f530`
- **Safety Invariants**: `TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`, `LIVE_TRADING_ENABLED=False`, `READ_ONLY_MODE=True`.

## Acceptance Criteria Matrix

| Area | Verdict | Summary |
|---|---|---|
| EOD Completion & Parquet Flush | **PASS** | Natural exit at `15:31:00 IST`, lock released, `15:15:00 IST` watchdog fired, 20 Parquet files flushed. |
| Actual 1m/5m Data Integrity | **PASS** | `246` 1m bars across all 5 symbols (`14:41–15:30 IST`), `0` duplicates, SHA-256 manifest recorded. |
| 9-Agent V2 Shadow Replay (Actual 1m Data) | **PASS** | `739` real invocations, `41` council decisions, `0` errors/timeouts, `22.92 s` runtime, `1.30 MB` peak RAM. |
| ResearchCacheAgent Strict Causality | **PASS** | Correctly detected `2026-11-20` artefacts as `STALE_RESEARCH` (`573.2h`); rejects future/conflicting timestamps. |
| Council Voting Analysis | **PASS** | Documented `>= +2` net argument requirement causing `NEUTRAL` when `news_intel=None` and `technical=NEUTRAL`. |
| Shadow AI Regression Tests (`tests/test_shadow_ai_orchestrator.py`) | **PASS** | `5/5` passed. |
| Pre-existing Repo-Data Tests (`70` vs `65` snapshots) | **FAIL** *(pre-existing, unrelated)* | Automated daily NSE workflow (`f3fbcc5`) appended 1 legitimate 5-symbol run to `forward_predictions.parquet`; `replay_exact_match=True`. |
| Same-Day Live V2 Market Test | **BLOCKED** *(NSE closed)* | Regular NSE session closed at `15:30 IST`; no fake live session started. Next eligible session: **Tuesday 15 Dec 2026, 08:50 IST (`14:20 AEDT`)**. |

## Next-Session Startup Procedure (Tuesday 15 Dec 2026)

1. Verify `bharatalpha_soak.lock` does not exist and no previous `run_live_paper_session.py` process is running.
2. Refresh daily Upstox read-only access token in `%LOCALAPPDATA%\BharatAlpha\secrets.xml`.
3. Run preflight fail-closed check:
   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\windows\run_bharatalpha_soak.ps1 -Provider upstox -Symbols RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE -Profile ORB_BREAKOUT -Capital 50000 -MlModel models\setup_scorer_1m.json -DryRun
   ```
4. Confirm `TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`, `READ_ONLY_MODE=True`, and let the `14:20 AEDT` (`08:50 IST`) Task Scheduler trigger launch the session (or launch manually with `-AllowShortUntil1400` after branch approval).
5. Monitor live via `http://127.0.0.1:8765`, `data/forward_soak/<date>/ai_invocations.jsonl`, `council_decisions.jsonl`, and GitHub branch `telemetry/yoga7i-status`.
