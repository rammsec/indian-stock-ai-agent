# BharatAlpha AI & ML Live Paper Learning Report

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | **Updated (IST)**: `2026-12-30T15:31:15.618188+05:30`

## Cumulative Summary

| Metric | Value |
| :--- | :--- |
| **Sessions Scanned** | `13` |
| **Total Live Paper Trades** | `23` |
| **Win Rate** | `8.7%` (`2/23`) |
| **Cumulative Net PnL (Paper INR)** | `₹-385.67` |
| **Profit Factor** | `0.018` |
| **ML-Scored Trades** | `12 / 25` (Ready for recalibration: `False`) |
| **Live ML Brier Score** | `0.14256` (Pred avg: `0.2428`, Actual WR: `0.1667`) |

## Performance by Side (LONG vs SHORT)

| Side | Trades | Win Rate | Net PnL (INR) | Profit Factor |
| :--- | :---: | :---: | :---: | :---: |
| `LONG` | 19 | 10.53% | ₹-288.60 | 0.024 |
| `SHORT` | 4 | 0.0% | ₹-97.07 | 0.0 |

## Performance by Symbol

| Symbol | Trades | Win Rate | Net PnL (INR) | Profit Factor |
| :--- | :---: | :---: | :---: | :---: |
| `BIRLACABLE` | 4 | 25.0% | ₹-103.03 | 0.007 |
| `ITC` | 3 | 0.0% | ₹-40.04 | 0.0 |
| `RELIANCE` | 6 | 0.0% | ₹-114.57 | 0.0 |
| `TATAELXSI` | 8 | 12.5% | ₹-105.11 | 0.056 |
| `TCS` | 2 | 0.0% | ₹-22.92 | 0.0 |

## Daily AI / News Alignment Check

| Bucket | Trades | Win Rate | Net PnL (INR) |
| :--- | :---: | :---: | :---: |
| `NO_DAILY_AI_BIAS` | 23 | 8.7% | ₹-385.67 |

## Learning Recommendations

- Accumulated 12/25 ML-scored live trades. Hold existing model weights fixed until 25+ live settled trades are collected to avoid overfitting.
