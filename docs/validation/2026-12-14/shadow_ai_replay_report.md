# BharatAlpha — 14 December 2026 V2 Shadow AI Replay Report

- **Branch**: `feat/real-multi-agent-shadow-intelligence` (base commit `2b8f530`)
- **Execution Mode**: `OFFLINE_REPLAY` (strictly isolated in `data/forward_soak/2026-12-14_v2_actual_1m_replay/`)
- **Dataset**: Today's actual flushed `bars_1m.parquet` (`246` 1m bars across all 5 symbols, `14:41–15:30 IST`, `0` duplicates)

## Nine-Agent Replay Summary (`PASS`)

- **Total Invocations**: `739` (`0` errors, `0` timeouts)
- **Total Council Decisions**: `41` (all 5 symbols)
- **Total Runtime**: `22.921 s` | **Peak Traced Memory**: `1.30 MB`

| Agent | Class & Method | Invocations | Statuses | Avg / Max ms | Recommendations |
|---|---|---|---|---|---|
| `candle_timing_agent` | `CandleTimingAgent.evaluate` | 246 | `246 SUCCESS` | `49.36 / 197.70` | `WAIT: 85`, `CONTRADICT_CENTRAL: 65`, `ENTER_NOW: 41`, `NO_TRADE: 35`, `REJECT: 20` |
| `setup_scorer_1m` | `CausalSetupScorerModel.predict_proba` | 246 | `151 SUCCESS`, `95 INSUFFICIENT_HISTORY` | `0.41 / 2.30` | `UNFAVORABLE: 151`, `INSUFFICIENT_HISTORY: 95` |
| `technical_agent` | `TechnicalAnalysisAgent.analyze_candles` | 41 | `41 SUCCESS` | `73.50 / 119.97` | `NEUTRAL: 41` |
| `microstructure_agent` | `MicrostructureAgent.analyze_microstructure` | 41 | `41 SUCCESS` | `1.39 / 36.40` | `PASS: 41` |
| `bull_agent` | `BullAgent.evaluate` | 41 | `41 SUCCESS` | `0.49 / 3.57` | `NEUTRAL: 32`, `BULLISH: 9` |
| `bear_agent` | `BearAgent.evaluate` | 41 | `41 SUCCESS` | `0.31 / 0.83` | `NEUTRAL: 36`, `BEARISH: 5` |
| `central_directional_agent` | `CentralDirectionalAgent.evaluate_intraday` | 41 | `41 SUCCESS` | `0.78 / 1.92` | `BEARISH: 17`, `BULLISH: 13`, `NEUTRAL: 11` |
| `central_market_council` | `CentralMarketCouncil.evaluate_council` | 41 | `41 SUCCESS` | `0.74 / 2.70` | `NEUTRAL: 41` |
| `research_agent` | `ResearchCacheAgent.evaluate` | 1 | `1 SUCCESS` | `85.01 / 85.01` | `STALE_RESEARCH: 1` (`573.2h` old) |

## Council Neutrality Analysis
`CentralMarketCouncil.evaluate_council()` requires `len(bull_arguments) >= len(bear_arguments) + 2` (or `>= +2` bearish). Because `news_intel=None` (`0` args) and `TechnicalAnalysisAgent` emitted `NEUTRAL` (`0` args for `bank_nifty_trend`), maximum net arguments was `1`, resulting in `MarketPosture.NEUTRAL` on all `41/41` cycles. See `council_analysis.json`.
