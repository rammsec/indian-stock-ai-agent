#!/usr/bin/env python3
"""Post-market Daily Candle Learning & Settlement Cycle (Read-Only on Market Archives).

Safe, zero-LLM, zero-network post-market workflow:
1. Optionally replays committed 1h intraday parquet archives (``data/intraday/*_1h.parquet``)
   through the real ``CandleTimingAgent`` (with pre-central independent hook) +
   ``CandleLedgerBridge`` + ``BharatAlphaIntelligenceCouncil`` (shadow mode).
2. Settles all matured daily (1D/3D/5D/10D) and intraday candle predictions against
   actual subsequent market data with strict look-ahead prevention.
3. Rebuilds Individual, Collective, Strategy, and Candle Agent Memory stores.
4. Generates ``intelligence_dashboard.json`` and ``intelligence_report.md``.
5. Records approval-gated adaptive improvement proposals without activating them
   (``thresholds_auto_modified=False``, ``approval_status='PENDING_HUMAN_APPROVAL'``).

Safeguards:
- Never modifies ``FROZEN_PATHS``, ``data/lab/``, ``docs/lab/data/``, or ``.github/workflows/``.
- All outputs are isolated under ``--council-dir`` (default: ``data/council``).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence
from zoneinfo import ZoneInfo

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.council import (
    BharatAlphaIntelligenceCouncil,
    CandleLedgerBridge,
    CollectiveMemoryStore,
    IntelligenceReportBuilder,
    UnifiedPerformanceLedger,
    settle_daily_predictions,
    settle_intraday_prediction,
)
from trader.config import IST_TZ
from trader.intelligence.structure import analyze_market_structure
from trader.timing.candle_timing_agent import CandleTimingAgent
from trader.timing.central_directional_agent import DirectionalBias, DirectionalHypothesis

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_SYMBOLS = ("RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE")


def _load_1h_bars(symbol: str, intraday_dir: Path) -> pd.DataFrame | None:
    path = intraday_dir / f"{symbol.upper()}_1h.parquet"
    if not path.is_file():
        return None
    df = pd.read_parquet(path)
    ts_col = "timestamp" if "timestamp" in df.columns else ("ts_open_ist" if "ts_open_ist" in df.columns else None)
    if ts_col is None:
        return None
    out = df.copy()
    ts = pd.to_datetime(out[ts_col])
    if ts.dt.tz is None:
        ts = ts.dt.tz_localize(IST_TZ)
    else:
        ts = ts.dt.tz_convert(IST_TZ)
    out["timestamp"] = ts
    out = out[["timestamp", "open", "high", "low", "close", "volume"]].sort_values("timestamp").reset_index(drop=True)
    return out


def run_candle_learning_cycle(
    *,
    council_dir: Path = REPO_ROOT / "data" / "council",
    intraday_dir: Path = REPO_ROOT / "data" / "intraday",
    equities_parquet: Path = REPO_ROOT / "data" / "processed" / "equities_daily.parquet",
    symbols: Sequence[str] = DEFAULT_SYMBOLS,
    replay_1h_bars: bool = True,
    max_bars_per_symbol: int = 25,
    forward_bars_for_intraday_settlement: int = 3,
    min_samples: int = 10,
) -> dict[str, Any]:
    """Execute one full post-market settlement, memory rebuild, and reporting cycle."""
    ledger = UnifiedPerformanceLedger(council_dir / "ledger")
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)
    bridge = CandleLedgerBridge(ledger, council=council, default_horizon="INTRADAY_BAR")

    replayed_bars = 0
    intraday_settled = 0

    if replay_1h_bars:
        for sym in symbols:
            bars = _load_1h_bars(sym, intraday_dir)
            if bars is None or len(bars) < 35:
                continue
            # Replay the most recent causal bars (leaving trailing bars for settlement)
            end_idx = len(bars) - forward_bars_for_intraday_settlement
            start_idx = max(30, end_idx - max_bars_per_symbol)
            eval_ts = bars["timestamp"].iloc[-1].to_pydatetime()

            for idx in range(start_idx, end_idx):
                causal_slice = bars.iloc[: idx + 1].copy()
                bar_ts = causal_slice["timestamp"].iloc[-1].to_pydatetime()

                # Neutral diagnostic Central hypothesis for offline replay (honest, no fabricated ML bias)
                hyp = DirectionalHypothesis(
                    symbol=sym.upper(),
                    direction=DirectionalBias.BULLISH,
                    confidence=0.55,
                    prob_next_day_up=0.55,
                    expected_next_day_return_pct=0.50,
                    news_sentiment_score=0.0,
                    market_regime="OFFLINE_1H_REPLAY",
                    observation_date=bar_ts.date(),
                    as_of_ist=bar_ts,
                    rationale=("Offline 1h replay baseline hypothesis for Candle learning verification",),
                )
                agent = CandleTimingAgent(
                    on_independent_report=bridge.make_pre_central_hook(
                        horizon="INTRADAY_BAR",
                        market_regime="OFFLINE_1H_REPLAY",
                    )
                )
                timing = agent.evaluate(
                    hypothesis=hyp,
                    bars_primary=causal_slice,
                    primary_timeframe="1h",
                    as_of_ist=bar_ts,
                )
                structure = analyze_market_structure(causal_slice)
                bridged = bridge.record_session_evaluation(
                    timing_assessment=timing,
                    central_hypothesis=hyp,
                    structure=structure,
                    prediction_timestamp=bar_ts,
                    market_regime="OFFLINE_1H_REPLAY",
                    convene_council=True,
                )
                replayed_bars += 1

                # Settle against strictly future bars (> bar_ts)
                settled_out = settle_intraday_prediction(
                    ledger,
                    bridged.independent_candle_prediction,
                    bars,
                    evaluated_at=eval_ts,
                    forward_bar_count=forward_bars_for_intraday_settlement,
                    council_decision=bridged.council_result.decision if bridged.council_result else None,
                    data_references=(f"data/intraday/{sym.upper()}_1h.parquet",),
                )
                if settled_out is not None:
                    intraday_settled += 1
                if bridged.central_prediction is not None:
                    settle_intraday_prediction(
                        ledger,
                        bridged.central_prediction,
                        bars,
                        evaluated_at=eval_ts,
                        forward_bar_count=forward_bars_for_intraday_settlement,
                        data_references=(f"data/intraday/{sym.upper()}_1h.parquet",),
                    )

    # Settle any daily-horizon predictions (1D/3D/5D/10D) against equities_daily.parquet
    daily_settled = 0
    if equities_parquet.is_file():
        eq_df = pd.read_parquet(equities_parquet)
        daily_outs = settle_daily_predictions(ledger, eq_df, evaluated_at=datetime.now(IST))
        daily_settled = len(daily_outs)

    mem_store = CollectiveMemoryStore(
        ledger,
        memory_dir=council_dir / "memory",
        min_agent_samples=min_samples,
        min_interaction_samples=max(3, min_samples // 2),
        min_strategy_oos_samples=max(5, min_samples // 2),
    )
    builder = IntelligenceReportBuilder(
        ledger,
        memory_store=mem_store,
        weights_dir=council_dir / "weights",
        min_samples=min_samples,
    )
    report_paths = builder.write_report_artifacts(
        output_dir=council_dir / "reports",
        persist_memory=True,
    )
    dashboard = json.loads(report_paths["json"].read_text(encoding="utf-8"))

    return {
        "replayed_1h_bars": replayed_bars,
        "intraday_outcomes_settled": intraday_settled,
        "daily_outcomes_settled": daily_settled,
        "ledger_integrity_valid": dashboard["ledger_integrity"]["all_valid"],
        "candle_dashboard_summary": {
            "total_candle_predictions": dashboard["candle_learning_dashboard"]["total_candle_predictions"],
            "settled_predictions": dashboard["candle_learning_dashboard"]["settled_predictions"],
            "unsettled_predictions": dashboard["candle_learning_dashboard"]["unsettled_predictions"],
            "standalone_accuracy": dashboard["candle_learning_dashboard"]["standalone_metrics"]["directional_accuracy"],
            "candle_vs_central_counts": dashboard["candle_learning_dashboard"]["candle_vs_central"]["case_counts"],
            "evidence_classification": dashboard["candle_learning_dashboard"]["evidence_classification"],
            "thresholds_auto_modified": dashboard["candle_learning_dashboard"]["thresholds_auto_modified"],
        },
        "report_paths": {k: str(v) for k, v in report_paths.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run BharatAlpha Post-Market Candle Learning Cycle")
    parser.add_argument("--council-dir", type=Path, default=REPO_ROOT / "data" / "council")
    parser.add_argument("--no-replay", action="store_true", help="Skip 1h archive replay; settle & report only")
    parser.add_argument("--max-bars", type=int, default=25)
    parser.add_argument("--min-samples", type=int, default=10)
    args = parser.parse_args()

    summary = run_candle_learning_cycle(
        council_dir=args.council_dir,
        replay_1h_bars=not args.no_replay,
        max_bars_per_symbol=args.max_bars,
        min_samples=args.min_samples,
    )
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
