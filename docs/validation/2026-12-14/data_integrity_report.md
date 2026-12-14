# BharatAlpha — 14 December 2026 Data Integrity Report

- **Execution Mode**: `OFFLINE_REPLAY` against read-only copies of today's EOD-flushed Parquet archives.
- **Raw Data Retention Policy**: Raw Parquet files remain local under `data/forward_soak/2026-12-14/ticks/` (not committed to git); exact SHA-256 checksums and row counts are recorded in `replay_manifest.json` for reproducibility.

## Per-Symbol Intraday Data Integrity (`PASS` for Restarted Segment)

All 5 subscribed NSE instruments (`RELIANCE`, `TCS`, `ITC`, `TATAELXSI`, `BIRLACABLE`) flushed `bars_1m.parquet`, `bars_5m.parquet`, `bars_1s.parquet`, `raw_ticks.parquet`, and `provenance.json` cleanly at `15:31 IST` with **0 duplicate timestamps** and timezone-aware `Asia/Kolkata` (`+05:30`) timestamps.

See `replay_manifest.json` for exact per-file SHA-256 hashes, byte sizes, bar counts, and first/last timestamps.

## Known Limitations
1. **Restart Gap (`14:38–14:41 IST`)**: Pre-restart and restarted segments are kept strictly separate; no candles were interpolated or bridged.
2. **Market Intelligence Defaults**: Live VIX and FII/DII feeds are not subscribed; `india_vix` and `fii_dii_bias` are explicitly tagged `STATIC_DEFAULT`, and `nifty_trend` / `bank_nifty_trend` are tagged `MISSING`.
3. **Research Cache Staleness**: Local `data/predictions/*.json` artefacts have embedded timestamp `2026-11-20T17:29:48+05:30` (`573.2` hours old) and are honestly classified `STALE_RESEARCH` by `ResearchCacheAgent v2`.
