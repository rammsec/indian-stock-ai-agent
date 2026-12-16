# BharatAlpha AI & ML Live Paper Learning Report

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | **Updated (IST)**: `2026-12-16T15:31:07.336360+05:30`

## Cumulative Summary

| Metric | Value |
| :--- | :--- |
| **Sessions Scanned** | `5` |
| **Total Live Paper Trades** | `16` |
| **Win Rate** | `6.25%` (`1/16`) |
| **Cumulative Net PnL (Paper INR)** | `₹-239.78` |
| **Profit Factor** | `0.003` |
| **ML-Scored Trades** | `6 / 25` (Ready for recalibration: `False`) |
| **Live ML Brier Score** | `0.15809` (Pred avg: `0.2107`, Actual WR: `0.1667`) |

## Performance by Side (LONG vs SHORT)

| Side | Trades | Win Rate | Net PnL (INR) | Profit Factor |
| :--- | :---: | :---: | :---: | :---: |
| `LONG` | 12 | 8.33% | ₹-142.71 | 0.005 |
| `SHORT` | 4 | 0.0% | ₹-97.07 | 0.0 |

## Performance by Symbol

| Symbol | Trades | Win Rate | Net PnL (INR) | Profit Factor |
| :--- | :---: | :---: | :---: | :---: |
| `BIRLACABLE` | 3 | 33.33% | ₹-81.61 | 0.008 |
| `ITC` | 3 | 0.0% | ₹-40.04 | 0.0 |
| `RELIANCE` | 4 | 0.0% | ₹-46.99 | 0.0 |
| `TATAELXSI` | 4 | 0.0% | ₹-48.22 | 0.0 |
| `TCS` | 2 | 0.0% | ₹-22.92 | 0.0 |

## Daily AI / News Alignment Check

| Bucket | Trades | Win Rate | Net PnL (INR) |
| :--- | :---: | :---: | :---: |
| `NO_DAILY_AI_BIAS` | 16 | 6.25% | ₹-239.78 |

## Learning Recommendations

- Accumulated 6/25 ML-scored live trades. Hold existing model weights fixed until 25+ live settled trades are collected to avoid overfitting.
