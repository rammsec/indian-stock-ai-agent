# BharatAlpha — Multi-Month Causal Gross-Win Learning Validation (Sep – Dec 2026)

> [!IMPORTANT]
> All experiments and candidate models recorded here were executed strictly offline in `PAPER` / `READ_ONLY` mode (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`, `LIVE_TRADING_ENABLED=False`, `READ_ONLY_MODE=True`).
> Production `models/setup_scorer_1m.json`, deterministic entry/exit gates, risk limits, and broker permissions were **not** modified.

## 1. Candidate Model Artifact

- **Artifact**: `models/setup_scorer_5m_candidate.json`
- **Reproducible Trainer**: `scripts/train_candidate_5m_gross_scorer.py`
- **Universe**: `RELIANCE`, `TCS`, `ITC`, `TATAELXSI`, `BIRLACABLE` (NSE 5m OHLCV bars)
- **Strictly Chronological Split (Zero Date Overlap)**:
  - **Train**: `2026-08-20` → `2026-11-25` (`1,645` setups)
  - **Future OOS Holdout**: `2026-11-26` → `2026-12-23` (`711` setups, 20 trading days)

### Chronological Future OOS Holdout Performance (`2026-11-26` → `2026-12-23`, Gross P&L)

| Metric | Unfiltered (711 trades) | Candidate `≥ 0.50` (268 trades) | Candidate `≥ 0.55` (136 trades) |
|---|---:|---:|---:|
| **OOS ROC-AUC** | — | **0.6561** | **0.6561** |
| **OOS Brier Score** | 0.2461 (baseline) | **0.2289** | **0.2289** |
| **OOS Log Loss** | — | **0.6495** | **0.6495** |
| **Gross Win Rate** | ~44% | **58.2%** | **65.4%** |
| **Total Gross P&L (₹)** | +1,503.95 | **+2,780.63** | **+1,634.45** |
| **Avg Gross / Trade (₹)** | +2.12 | **+10.38** (4.9×) | **+12.02** (5.7×) |

## 2. Multi-Month Walk-Forward Validation Reports

| Report File | Period Covered | Key Verified Result (Gross P&L / AUC) |
|---|---|---|
| `7day_standalone_summary.json` | `2026-12-14` – `2026-12-23` (257,275 real Upstox ticks) | Baseline: 49 trades, -₹148.00 gross, -₹670.28 net, 19,700 AI invocations, 0 ops incidents |
| `7day_gross_learning_report.json` | `2026-12-14` – `2026-12-23` (Upstox tick runner) | Causal WF (`≥ 0.55`) flipped 7-day Gross P&L from `-₹148.00` → `+₹44.25` (OOS AUC `0.5369` vs frozen `0.4561`) |
| `nov26_dec23_learning_report.json` | `2026-11-26` – `2026-12-23` (20 days 5m + 7-day Upstox runner) | 20d 5m WF AUC `0.5783` (`+₹1,934.26`, 50.8% WR); Nov 26 pre-warmed Upstox runner `+₹73.85` gross (53.3% WR) |
| `november_learning_report.json` | `2026-11-02` – `2026-11-25` (16 trading days, 570 setups) | Causal WF AUC `0.5468` (51.2% WR); Disjoint transfer AUC `0.5813` (56.1% WR, `+₹9.23`/trade) |
| `september_learning_report.json` | `2026-09-01` – `2026-09-30` (21 trading days, 653 setups) | Causal WF AUC `0.5739` (49.1% WR); Disjoint transfer AUC `0.6221` (57.0% WR, `+₹10.22`/trade) |
