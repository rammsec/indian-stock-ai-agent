# BharatAlpha AI & ML Live Paper Learning Report

> **Mode**: `TRADING_MODE=PAPER` | `LIVE_ORDERS_ENABLED=false` | **Updated (IST)**: `2026-12-24T15:31:23.632952+05:30`

## Cumulative Summary

| Metric | Value |
| :--- | :--- |
| **Sessions Scanned** | `11` |
| **Total Live Paper Trades** | `21` |
| **Win Rate** | `9.52%` (`2/21`) |
| **Cumulative Net PnL (Paper INR)** | `₹-318.09` |
| **Profit Factor** | `0.021` |
| **ML-Scored Trades** | `10 / 25` (Ready for recalibration: `False`) |
| **Live ML Brier Score** | `0.15817` (Pred avg: `0.2409`, Actual WR: `0.2`) |

## Performance by Side (LONG vs SHORT)

| Side | Trades | Win Rate | Net PnL (INR) | Profit Factor |
| :--- | :---: | :---: | :---: | :---: |
| `LONG` | 17 | 11.76% | ₹-221.02 | 0.031 |
| `SHORT` | 4 | 0.0% | ₹-97.07 | 0.0 |

## Performance by Symbol

| Symbol | Trades | Win Rate | Net PnL (INR) | Profit Factor |
| :--- | :---: | :---: | :---: | :---: |
| `BIRLACABLE` | 4 | 25.0% | ₹-103.03 | 0.007 |
| `ITC` | 3 | 0.0% | ₹-40.04 | 0.0 |
| `RELIANCE` | 4 | 0.0% | ₹-46.99 | 0.0 |
| `TATAELXSI` | 8 | 12.5% | ₹-105.11 | 0.056 |
| `TCS` | 2 | 0.0% | ₹-22.92 | 0.0 |

## Daily AI / News Alignment Check

| Bucket | Trades | Win Rate | Net PnL (INR) |
| :--- | :---: | :---: | :---: |
| `NO_DAILY_AI_BIAS` | 21 | 9.52% | ₹-318.09 |

## Learning Recommendations

- Accumulated 10/25 ML-scored live trades. Hold existing model weights fixed until 25+ live settled trades are collected to avoid overfitting.
