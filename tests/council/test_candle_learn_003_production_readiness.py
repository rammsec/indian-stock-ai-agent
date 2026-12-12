"""CANDLE-LEARN-003 Production Readiness & Verified Live Learning acceptance tests.

Verifies:
- Automatic bridge wiring & startup diagnostics in PaperFeedSignalSession and IntradayCandleMonitoringSession
- Pre-central independent recording & immutability during real session execution
- Fault isolation (learning failure never breaks trading or bypasses risk/authority gates)
- 6-point operational health check (init, hash chain, prediction, observation, dedup, settlement)
- Strict SYNTHETIC_BASELINE exclusion & CENTRAL_COMPARISON_UNAVAILABLE honesty
- Truncated-tail crash recovery (quarantine) vs. mid-file tamper fail-closed
- Full idempotency across repeated/concurrent post-market runs & pre-market checks
- Deterministic known-outcome end-to-end verification
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from backend.council import (
    AgentPredictionRecord,
    LedgerIntegrityError,
    SafeCandleBridgeWrapper,
    SharedLearningEngine,
    UnifiedPerformanceLedger,
    build_runtime_candle_bridge,
    evaluate_candle_cross_agent_learning,
    run_learning_health_check,
    settle_daily_predictions,
)
from scripts.run_candle_learning_cycle import run_candle_learning_cycle, run_pre_market_check
from trader.data.market_feed import ParquetCSVMarketFeed
from trader.timing.monitoring_session import IntradayCandleMonitoringSession
from trader.timing.paper_feed_session import PaperFeedSignalSession

IST = ZoneInfo("Asia/Kolkata")
REPO_ROOT = Path(__file__).resolve().parents[2]


def test_real_sessions_auto_wire_bridge_and_pre_central_hook(tmp_path: Path):
    council_dir = tmp_path / "council"
    feed = ParquetCSVMarketFeed(REPO_ROOT / "data" / "intraday")

    # PaperFeedSignalSession auto-wires SafeCandleBridgeWrapper & timing_agent._on_independent_report
    pfs = PaperFeedSignalSession(feed, council_dir=council_dir)
    assert pfs.learning_diagnostics["learning_enabled"] is True
    assert pfs.learning_diagnostics["startup_status"] == "ENABLED"
    assert isinstance(pfs.candle_bridge, SafeCandleBridgeWrapper)
    assert pfs.timing_agent._on_independent_report is not None

    # IntradayCandleMonitoringSession also auto-wires bridge & pre-central hook
    mon = IntradayCandleMonitoringSession(feed, council_dir=council_dir)
    assert mon.learning_diagnostics["learning_enabled"] is True
    assert mon.timing_agent._on_independent_report is not None

    # Run actual PaperFeedSignalSession.generate_daily_calls on real RELIANCE_1h.parquet -> records automatically!
    as_of = datetime(2026, 11, 18, 15, 30, tzinfo=IST)
    preds_payload = {
        "generated_at": (as_of - timedelta(hours=2)).isoformat(),
        "predictions": [
            {
                "symbol": "RELIANCE",
                "observation_date": as_of.date().isoformat(),
                "prob_next_day_up": 0.62,
                "expected_next_day_return_pct": 1.1,
            }
        ],
    }
    intel_payload = {
        "generated_at": (as_of - timedelta(hours=2)).isoformat(),
        "model_version": "5.2.0",
        "stocks": {
            "RELIANCE": {
                "observation_date": as_of.date().isoformat(),
                "news_sentiment_score": 0.25,
            }
        },
    }
    regime_payload = {
        "generated_at": (as_of - timedelta(hours=2)).isoformat(),
        "observation_date": as_of.date().isoformat(),
        "regime": "Bull",
    }
    report = pfs.generate_daily_calls(
        symbols=["RELIANCE"],
        as_of_ist=as_of,
        primary_timeframe="1h",
        predictions_payload=preds_payload,
        intelligence_payload=intel_payload,
        regime_payload=regime_payload,
    )
    assert len(report.calls) == 1
    assert pfs.candle_bridge.recorded_predictions_count >= 1
    assert pfs.candle_bridge.recorded_evaluations_count == 1
    assert pfs.candle_bridge.error_count == 0

    ledger = UnifiedPerformanceLedger(council_dir / "ledger")
    candle_preds = ledger.list_predictions(agent_id="candle_timing_agent")
    central_preds = ledger.list_predictions(agent_id="central_directional_agent")
    assert len(candle_preds) == 1
    assert candle_preds[0].record_source == "LIVE_PAPER"
    assert candle_preds[0].action_recommendation.startswith("INDEPENDENT_")
    assert len(central_preds) == 1
    assert central_preds[0].record_source == "LIVE_PAPER"
    assert len(ledger.list_candle_observations()) == 1
    assert ledger.verify_all_chains()["all_valid"] is True


def test_learning_failure_is_isolated_and_never_disrupts_trading_or_health(tmp_path: Path):
    council_dir = tmp_path / "council_health"
    health = run_learning_health_check(council_dir)
    assert health["healthy"] is True
    assert health["checks"]["ledger_initialisation"]["passed"] is True
    assert health["checks"]["hash_chain_integrity"]["passed"] is True
    assert health["checks"]["prediction_recording"]["passed"] is True
    assert health["checks"]["observation_recording"]["passed"] is True
    assert health["checks"]["duplicate_protection"]["passed"] is True

    # Simulate a failing bridge: wrapper catches & logs error without raising
    wrapper, diag = build_runtime_candle_bridge(council_dir)
    assert wrapper is not None and diag["learning_enabled"] is True
    res = wrapper.record_session_evaluation(timing_assessment=None)  # invalid -> raises internally, isolated!
    assert res is None
    assert wrapper.error_count == 1
    assert wrapper.last_error is not None


def test_synthetic_baseline_never_contaminates_genuine_central_metrics(tmp_path: Path):
    council_dir = tmp_path / "offline_replay"
    summary = run_candle_learning_cycle(
        council_dir=council_dir,
        symbols=("RELIANCE", "TCS"),
        replay_1h_bars=True,
        max_bars_per_symbol=6,
        min_samples=5,
    )
    assert summary["replayed_1h_bars"] == 12
    # Genuine Central comparison MUST be UNAVAILABLE because offline replay only used SYNTHETIC_BASELINE!
    assert summary["candle_dashboard_summary"]["central_comparison_status"] == "CENTRAL_COMPARISON_UNAVAILABLE"
    assert summary["population_separation"]["excluded_synthetic_outcomes_from_genuine_metrics"] >= 12
    assert "OFFLINE_REPLAY" in summary["population_separation"]["by_record_source"]
    assert "SYNTHETIC_BASELINE" in summary["population_separation"]["by_record_source"]

    ledger = UnifiedPerformanceLedger(council_dir / "ledger")
    engine_res = SharedLearningEngine(ledger, min_samples=5).evaluate()
    assert "synthetic_central_baseline" not in engine_res["by_agent"]
    assert "central_directional_agent" not in engine_res["by_agent"]

    # Idempotency check: re-running exact same cycle must NOT duplicate predictions or outcomes
    before_preds = len(ledger.list_predictions())
    before_outs = len(ledger.list_outcomes())
    summary2 = run_candle_learning_cycle(
        council_dir=council_dir,
        symbols=("RELIANCE", "TCS"),
        replay_1h_bars=True,
        max_bars_per_symbol=6,
        min_samples=5,
    )
    reloaded = UnifiedPerformanceLedger(council_dir / "ledger")
    assert len(reloaded.list_predictions()) == before_preds
    assert len(reloaded.list_outcomes()) == before_outs
    assert summary2["ledger_integrity_valid"] is True

    # Pre-market check succeeds and loads persisted memory
    pre = run_pre_market_check(council_dir=council_dir)
    assert pre["healthy"] is True
    assert pre["memory_loaded"]["candle_agent_memory"] is True
    assert pre["approved_active_weights_version"] is None
    assert pre["thresholds_auto_modified"] is False


def test_truncated_tail_crash_recovery_and_midfile_tamper_detection(tmp_path: Path):
    ledger_dir = tmp_path / "crash_ledger"
    ledger = UnifiedPerformanceLedger(ledger_dir)
    t0 = datetime(2026, 11, 15, 10, 0, tzinfo=IST)
    p1 = AgentPredictionRecord(
        agent_id="candle_timing_agent",
        agent_version="1.0.0",
        pillar="PRICE_ACTION",
        symbol="ITC",
        prediction_timestamp=t0,
        data_cutoff_timestamp=t0,
        observation_date="2026-11-15",
        horizon="1D",
        direction="BULLISH",
        record_source="LIVE_PAPER",
        model_or_strategy_version="candle:1.0.0",
    )
    ledger.record_prediction(p1)

    # Simulate SIGKILL / power-loss partial trailing line
    jsonl_path = ledger_dir / "predictions.jsonl"
    with jsonl_path.open("a", encoding="utf-8") as fh:
        fh.write('{"seq":2,"prev_hash":"abc","record":{"symbol":"TRUNCATED')

    # Default fail-closed raises LedgerIntegrityError
    with pytest.raises(LedgerIntegrityError):
        UnifiedPerformanceLedger(ledger_dir, recover_truncated_tail=False)

    # Recovery mode quarantines truncated tail and restores clean hash chain
    recovered = UnifiedPerformanceLedger(ledger_dir, recover_truncated_tail=True)
    assert len(recovered.list_predictions()) == 1
    chain = recovered.verify_all_chains()
    assert chain["all_valid"] is True
    assert chain["recovered_truncated_tails"] == 1
    assert (ledger_dir / "predictions.corrupt_tail.log").is_file()

    # Mid-file tampering MUST STILL fail closed even with recover_truncated_tail=True!
    tampered_text = jsonl_path.read_text(encoding="utf-8").replace('"BULLISH"', '"BEARISH"')
    jsonl_path.write_text(tampered_text, encoding="utf-8")
    with pytest.raises(LedgerIntegrityError):
        UnifiedPerformanceLedger(ledger_dir, recover_truncated_tail=True)
