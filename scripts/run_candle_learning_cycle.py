#!/usr/bin/env python3
"""BharatAlpha Daily Candle Learning, Settlement & Health Automation CLI.

Supports three operational modes (zero LLM, zero network, idempotent):
- ``pre-market``: Validates ledger SHA-256 chains, loads verified memory and approved
  weight configs (if any), and runs the 6-point learning health check.
- ``post-market``: Settles matured daily (1D/3D/5D/10D) and intraday predictions,
  rebuilds verified metrics & memory, generates ``intelligence_dashboard.json`` and
  ``intelligence_report.md``, logs approval-gated proposals (without activating them),
  and writes ``run_summary.json``.
- ``health``: Runs the 6-point learning health check and exits 0 (healthy) or 2 (unhealthy).

CRITICAL SAFEGUARD (Phase 2 — Zero Synthetic Contamination):
- When ``--replay-1h`` is used for offline archive testing, Candle predictions are
  tagged ``record_source='OFFLINE_REPLAY'`` and any diagnostic Central baseline is
  tagged ``central_record_source='SYNTHETIC_BASELINE'`` (routed to
  ``synthetic_central_baseline`` and STRICTLY excluded from genuine Central Agent
  accuracy, calibration, and Candle-vs-Central statistics).
- Never modifies ``FROZEN_PATHS``, ``data/lab/``, ``docs/lab/data/``, or ``.github/workflows/``.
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
    CandleAgentMemoryStore,
    CandleLedgerBridge,
    CollectiveMemoryStore,
    IntelligenceReportBuilder,
    UnifiedPerformanceLedger,
    WeightConfigRegistry,
    run_learning_health_check,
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


def run_pre_market_check(
    *,
    council_dir: Path = REPO_ROOT / "data" / "council",
    equities_parquet: Path = REPO_ROOT / "data" / "processed" / "equities_daily.parquet",
    intraday_dir: Path = REPO_ROOT / "data" / "intraday",
) -> dict[str, Any]:
    """Pre-market routine: validate ledger, load verified memory & approved weights only."""
    health = run_learning_health_check(
        council_dir,
        equities_parquet=equities_parquet,
        intraday_dir=intraday_dir,
    )
    ledger = UnifiedPerformanceLedger(council_dir / "ledger", recover_truncated_tail=True)
    mem_store = CollectiveMemoryStore(ledger, memory_dir=council_dir / "memory")
    candle_mem = CandleAgentMemoryStore(ledger, memory_path=council_dir / "memory" / "candle_agent_memory.json")
    registry = WeightConfigRegistry(council_dir / "weights")
    active_weights = registry.get_active_config()

    return {
        "mode": "pre-market",
        "checked_at": datetime.now(IST).isoformat(),
        "healthy": health["healthy"],
        "health_checks": health["checks"],
        "lifecycle_summary": ledger.get_lifecycle_summary(),
        "memory_loaded": {
            "collective_layers": {k: (v is not None) for k, v in mem_store.load_all().items()},
            "candle_agent_memory": candle_mem.load() is not None,
        },
        "approved_active_weights_version": active_weights.version_id if active_weights is not None else None,
        "thresholds_auto_modified": False,
    }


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
    """Execute one full post-market settlement, memory rebuild, and reporting cycle.

    Idempotent: re-running never duplicates predictions, settlements, or memory records.
    """
    ledger = UnifiedPerformanceLedger(council_dir / "ledger", recover_truncated_tail=True)
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)
    bridge = CandleLedgerBridge(
        ledger,
        council=council,
        default_horizon="INTRADAY_BAR",
        default_record_source="OFFLINE_REPLAY",
        default_session_type="offline_1h_replay",
    )

    replayed_bars = 0
    intraday_settled = 0

    if replay_1h_bars:
        for sym in symbols:
            bars = _load_1h_bars(sym, intraday_dir)
            if bars is None or len(bars) < 35:
                continue
            end_idx = len(bars) - forward_bars_for_intraday_settlement
            start_idx = max(30, end_idx - max_bars_per_symbol)
            eval_ts = bars["timestamp"].iloc[-1].to_pydatetime()

            for idx in range(start_idx, end_idx):
                causal_slice = bars.iloc[: idx + 1].copy()
                bar_ts = causal_slice["timestamp"].iloc[-1].to_pydatetime()

                # Explicitly marked SYNTHETIC_BASELINE — NEVER treated as genuine Central Agent!
                synthetic_hyp = DirectionalHypothesis(
                    symbol=sym.upper(),
                    direction=DirectionalBias.BULLISH,
                    confidence=0.55,
                    prob_next_day_up=0.55,
                    expected_next_day_return_pct=0.50,
                    news_sentiment_score=0.0,
                    market_regime="OFFLINE_1H_REPLAY",
                    observation_date=bar_ts.date(),
                    as_of_ist=bar_ts,
                    rationale=("SYNTHETIC_BASELINE placeholder for offline 1h replay (excluded from genuine Central stats)",),
                )
                agent = CandleTimingAgent(
                    on_independent_report=bridge.make_pre_central_hook(
                        horizon="INTRADAY_BAR",
                        market_regime="OFFLINE_1H_REPLAY",
                        record_source="OFFLINE_REPLAY",
                        session_type="offline_1h_replay",
                    )
                )
                timing = agent.evaluate(
                    hypothesis=synthetic_hyp,
                    bars_primary=causal_slice,
                    primary_timeframe="1h",
                    as_of_ist=bar_ts,
                )
                structure = analyze_market_structure(causal_slice)
                bridged = bridge.record_session_evaluation(
                    timing_assessment=timing,
                    central_hypothesis=synthetic_hyp,
                    structure=structure,
                    prediction_timestamp=bar_ts,
                    market_regime="OFFLINE_1H_REPLAY",
                    record_source="OFFLINE_REPLAY",
                    central_record_source="SYNTHETIC_BASELINE",
                    session_type="offline_1h_replay",
                    convene_council=True,
                )
                replayed_bars += 1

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

    # Also settle any previously recorded intraday predictions against available 1h bars
    if intraday_dir.is_dir():
        bars_cache: dict[str, pd.DataFrame | None] = {}
        now_ist = datetime.now(IST)
        for pred in ledger.list_predictions(horizon="INTRADAY_BAR"):
            if pred.symbol not in bars_cache:
                bars_cache[pred.symbol] = _load_1h_bars(pred.symbol, intraday_dir)
            bdf = bars_cache[pred.symbol]
            if bdf is not None and not bdf.empty:
                out = settle_intraday_prediction(
                    ledger,
                    pred,
                    bdf,
                    evaluated_at=now_ist,
                    forward_bar_count=forward_bars_for_intraday_settlement,
                    data_references=(f"data/intraday/{pred.symbol}_1h.parquet",),
                )
                if out is not None:
                    intraday_settled += 1

    # Settle daily-horizon predictions (1D/3D/5D/10D) against equities_daily.parquet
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

    summary = {
        "mode": "post-market",
        "completed_at": datetime.now(IST).isoformat(),
        "replayed_1h_bars": replayed_bars,
        "intraday_outcomes_settled": intraday_settled,
        "daily_outcomes_settled": daily_settled,
        "ledger_integrity_valid": dashboard["ledger_integrity"]["all_valid"],
        "operational_health": dashboard["operational_health"],
        "population_separation": dashboard["population_separation"],
        "candle_dashboard_summary": {
            "total_candle_predictions": dashboard["candle_learning_dashboard"]["total_candle_predictions"],
            "settled_predictions": dashboard["candle_learning_dashboard"]["settled_predictions"],
            "unsettled_predictions": dashboard["candle_learning_dashboard"]["unsettled_predictions"],
            "standalone_accuracy": dashboard["candle_learning_dashboard"]["standalone_metrics"]["directional_accuracy"],
            "central_comparison_status": dashboard["candle_learning_dashboard"]["candle_vs_central"]["central_comparison_status"],
            "candle_vs_central_counts": dashboard["candle_learning_dashboard"]["candle_vs_central"]["case_counts"],
            "evidence_classification": dashboard["candle_learning_dashboard"]["evidence_classification"],
            "thresholds_auto_modified": dashboard["candle_learning_dashboard"]["thresholds_auto_modified"],
        },
        "report_paths": {k: str(v) for k, v in report_paths.items()},
    }

    summary_path = council_dir / "reports" / "run_summary.json"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="BharatAlpha Daily Candle Learning, Settlement & Health CLI")
    parser.add_argument(
        "--mode",
        choices=("pre-market", "post-market", "health"),
        default="post-market",
    )
    parser.add_argument("--council-dir", type=Path, default=REPO_ROOT / "data" / "council")
    parser.add_argument("--replay-1h", action="store_true", help="Explicitly replay committed 1h archives (tagged OFFLINE_REPLAY)")
    parser.add_argument("--no-replay", action="store_true", help="Deprecated alias (default in post-market is no replay unless --replay-1h)")
    parser.add_argument("--max-bars", type=int, default=25)
    parser.add_argument("--min-samples", type=int, default=10)
    args = parser.parse_args()

    if args.mode == "health":
        res = run_learning_health_check(args.council_dir)
        print(json.dumps(res, indent=2, default=str))
        return 0 if res["healthy"] else 2

    if args.mode == "pre-market":
        res = run_pre_market_check(council_dir=args.council_dir)
        print(json.dumps(res, indent=2, default=str))
        return 0 if res["healthy"] else 2

    summary = run_candle_learning_cycle(
        council_dir=args.council_dir,
        replay_1h_bars=bool(args.replay_1h) and not bool(args.no_replay),
        max_bars_per_symbol=args.max_bars,
        min_samples=args.min_samples,
    )
    print(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
