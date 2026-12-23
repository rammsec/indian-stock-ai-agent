# BharatAlpha — Multi-Month Causal Gross-Win Learning Validation (Sep – Dec 2026)

> [!IMPORTANT]
> All experiments and candidate models recorded here were executed strictly offline in `PAPER` / `READ_ONLY` mode (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`, `LIVE_TRADING_ENABLED=False`, `READ_ONLY_MODE=True`).
> Production `models/setup_scorer_1m.json`, deterministic entry/exit gates, risk limits, and broker permissions were **not** modified.

## 1. Candidate Model Artifact

- **Artifact**: `models/setup_scorer_5m_candidate.json` (14 features; constant `mtf_5m_aligned` dropped)
- **Reproducible Trainer**: `scripts/train_candidate_5m_gross_scorer.py`
- **Universe**: `RELIANCE`, `TCS`, `ITC`, `TATAELXSI`, `BIRLACABLE` (NSE 5m OHLCV bars)
- **Strictly Chronological 3-Way Split (Zero Date Overlap, Out-of-Sample Platt Calibration)**:
  - **Model Fit**: `2026-08-20` → `2026-11-09` (`1,310` setups)
  - **Platt Calibration (Held-Out OOS)**: `2026-11-11` → `2026-11-25` (`335` setups; `a=0.9639, b=-0.1411`)
  - **Future OOS Holdout**: `2026-11-26` → `2026-12-23` (`711` setups, 20 trading days)

### Apples-to-Apples 711-Setup Future OOS Comparison (`2026-11-26` → `2026-12-23`, Including Brokerage, Taxes & Slippage)

Full JSON: `apples_to_apples_711_net_comparison.json`

| Model / Bucket | Trades | Gross WR | Net WR | Gross P&L (₹) | Friction (₹) | **Net P&L (₹)** | Avg Net / Trade (₹) | OOS AUC (Gross / Net) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Unfiltered 5m All** | 711 | 43.0% | 35.3% | +1,503.95 | 9,070.17 | -7,566.46 | -10.64 | — |
| **Frozen `setup_scorer_1m` (`≥ 0.50`)** | 2 | 0.0% | 0.0% | -63.06 | 30.20 | -93.27 | -46.63 | 0.5031 / 0.5076 |
| **Candidate 5m (`≥ 0.50`)** | 178 | 61.2% | 46.1% | +2,108.21 | 2,434.35 | -326.23 | -1.83 | **0.6481 / 0.5891** |
| **Candidate 5m (`≥ 0.55`)** | **89** | **70.8%** | **50.6%** | **+1,268.70** | 1,248.32 | **+20.33** | **+0.23** | **0.6481 / 0.5891** |
| **Candidate 5m (`≥ 0.60`)** | 21 | 57.1% | 42.9% | +114.63 | 296.45 | -181.84 | -8.66 | **0.6481 / 0.5891** |

> [!NOTE]
> Promotion policy: Collect **≥10–15 live shadow sessions** in `candidate_ml_shadow.jsonl` on the Yoga 7i host before any promotion decision.

## 2. Multi-Month Walk-Forward Validation Reports

| Report File | Period Covered | Key Verified Result (Gross P&L / AUC) |
|---|---|---|
| `7day_standalone_summary.json` | `2026-12-14` – `2026-12-23` (257,275 real Upstox ticks) | Baseline: 49 trades, -₹148.00 gross, -₹670.28 net, 19,700 AI invocations, 0 ops incidents |
| `7day_gross_learning_report.json` | `2026-12-14` – `2026-12-23` (Upstox tick runner) | Causal WF (`≥ 0.55`) flipped 7-day Gross P&L from `-₹148.00` → `+₹44.25` (OOS AUC `0.5369` vs frozen `0.4561`) |
| `nov26_dec23_learning_report.json` | `2026-11-26` – `2026-12-23` (20 days 5m + 7-day Upstox runner) | 20d 5m WF AUC `0.5783` (`+₹1,934.26`, 50.8% WR); Nov 26 pre-warmed Upstox runner `+₹73.85` gross (53.3% WR) |
| `november_learning_report.json` | `2026-11-02` – `2026-11-25` (16 trading days, 570 setups) | Causal WF AUC `0.5468` (51.2% WR); Disjoint transfer AUC `0.5813` (56.1% WR, `+₹9.23`/trade) |
| `september_learning_report.json` | `2026-09-01` – `2026-09-30` (21 trading days, 653 setups) | Causal WF AUC `0.5739` (49.1% WR); Disjoint transfer AUC `0.6221` (57.0% WR, `+₹10.22`/trade) |
