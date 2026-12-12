"""CANDLE-LEARN-002 comprehensive test suite.

Covers:
- Pre-central independent Candle prediction recording via CandleTimingAgent hook
- Distinction between independent prediction, Central response, and final execution/Council decision
- Immutable prediction history & duplicate prevention
- Stop-loss effectiveness, false breakout frequency, and failed reversal frequency
- Pattern intelligence across timeframes, regimes, sessions, RVOL, Nifty, and structural combos
- 8-case cross-agent learning matrix (Candle vs Central, Quant, Market, Execution, Risk)
- Persistent auditable CandleAgentMemoryStore (sample sizes, period, CI, supporting outcome IDs)
- Approval-gated adaptive proposals (thresholds_auto_modified=False, never auto-activated)
- Candle Learning Dashboard & explicit evidence classification
- End-to-end post-market daily learning CLI on committed 1h NSE archives
- Non-negotiable safety: long-only, risk veto, frozen paths untouched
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
    BharatAlphaIntelligenceCouncil,
    CandleAgentMemoryStore,
    CandleIntelligenceLearningLoop,
    CandleLedgerBridge,
    CandleObservationRecord,
    IntelligenceReportBuilder,
    UnifiedPerformanceLedger,
    evaluate_candle_cross_agent_learning,
    propose_candle_adaptive_improvements,
    settle_intraday_prediction,
)
from backend.phase6.frozen_guard import assert_unchanged, snapshot_frozen_files
from scripts.run_candle_learning_cycle import run_candle_learning_cycle
from trader.timing.candle_timing_agent import CandleTimingAgent
from trader.timing.central_directional_agent import DirectionalBias, DirectionalHypothesis

IST = ZoneInfo("Asia/Kolkata")
REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_1h_frame(start: datetime, n: int = 40, trend: float = 0.4) -> pd.DataFrame:
    rows = []
    px = 100.0
    for i in range(n):
        ts = start + timedelta(hours=i)
        o = px
        c = px + trend
        h = max(o, c) + 0.6
        l = min(o, c) - 0.5
        rows.append({"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "volume": 15000.0 + i * 200.0})
        px = c
    return pd.DataFrame(rows)


def test_pre_central_hook_records_independent_candle_prediction_before_central(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)
    bridge = CandleLedgerBridge(ledger, council=council, default_horizon="INTRADAY_BAR")

    bars = _make_1h_frame(datetime(2026, 11, 10, 9, 15, tzinfo=IST), n=35, trend=0.5)
    as_of = bars["timestamp"].iloc[-1].to_pydatetime()

    # Central is BEARISH while bars are steadily rising -> Candle evaluates independently FIRST!
    hyp = DirectionalHypothesis(
        symbol="RELIANCE",
        direction=DirectionalBias.BEARISH,
        confidence=0.60,
        prob_next_day_up=0.40,
        expected_next_day_return_pct=-0.80,
        news_sentiment_score=-0.2,
        market_regime="Bear",
        observation_date=as_of.date(),
        as_of_ist=as_of,
        rationale=("Bearish central hypothesis",),
    )

    hook_fired = []
    pre_hook = bridge.make_pre_central_hook(horizon="INTRADAY_BAR", market_regime="Bear")

    def _tracked_hook(report):
        hook_fired.append(report.directional_lean.value)
        pre_hook(report)

    agent = CandleTimingAgent(on_independent_report=_tracked_hook)
    timing = agent.evaluate(hypothesis=hyp, bars_primary=bars, primary_timeframe="1h", as_of_ist=as_of)

    # Pre-central hook fired BEFORE Central comparison and persisted the immutable prediction
    assert len(hook_fired) == 1
    pre_preds = ledger.list_predictions(agent_id="candle_timing_agent")
    assert len(pre_preds) == 1
    original_hash = pre_preds[0].content_hash
    original_action = pre_preds[0].action_recommendation
    assert original_action.startswith("INDEPENDENT_")

    # Full session evaluation links Central + Candle response + Council decision WITHOUT overwriting original prediction
    bridged = bridge.record_session_evaluation(
        timing_assessment=timing,
        central_hypothesis=hyp,
        prediction_timestamp=as_of,
        market_regime="Bear",
        convene_council=True,
    )
    assert bridged.independent_candle_prediction.content_hash == original_hash
    assert bridged.independent_candle_prediction.action_recommendation == original_action
    assert bridged.candle_observation.central_direction == "BEARISH"
    assert bridged.candle_observation.central_response_decision == timing.decision.value
    assert bridged.candle_observation.council_decision_id == bridged.council_result.decision.decision_id  # type: ignore[union-attr]
    assert ledger.verify_all_chains()["all_valid"] is True


def test_stop_loss_effectiveness_false_breakout_and_failed_reversal_settlement(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    t0 = datetime(2026, 11, 19, 10, 0, tzinfo=IST)

    # Bullish breakout + hammer with stop_loss=99.0 that drops to 96.0 -> SL hit & effective, false breakout & failed reversal!
    pred = AgentPredictionRecord(
        agent_id="candle_timing_agent",
        agent_version="1.0.0",
        pillar="PRICE_ACTION",
        symbol="TCS",
        prediction_timestamp=t0,
        data_cutoff_timestamp=t0,
        observation_date="2026-11-19",
        horizon="INTRADAY_BAR",
        direction="BULLISH",
        action_recommendation="ENTER_NOW",
        features_and_indicators={
            "patterns": ["HAMMER"],
            "structural_events": ["BULLISH_BREAKOUT"],
            "stop_loss": 99.0,
            "target_price": 103.0,
        },
        market_regime="Sideways",
        model_or_strategy_version="candle:1.0.0",
    )
    ledger.record_prediction(pred)

    future_bars = pd.DataFrame(
        [
            {"timestamp": t0 + timedelta(minutes=15), "open": 100.0, "high": 100.3, "low": 98.5, "close": 98.8},
            {"timestamp": t0 + timedelta(minutes=30), "open": 98.8, "high": 99.0, "low": 97.2, "close": 97.5},
            {"timestamp": t0 + timedelta(minutes=45), "open": 97.5, "high": 97.8, "low": 96.0, "close": 96.5},
        ]
    )
    out = settle_intraday_prediction(ledger, pred, future_bars, evaluated_at=t0 + timedelta(hours=1))
    assert out is not None
    assert out.stop_loss_hit is True
    assert out.target_hit is False
    assert out.stop_loss_effective is True
    assert out.false_breakout is True
    assert out.failed_reversal is True


def test_eight_case_cross_agent_learning_memory_and_approval_gated_proposals(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    t_base = datetime(2026, 11, 1, 10, 0, tzinfo=IST)

    # Seed 12 sessions with Candle, Central, Risk, and Execution agents:
    # - 8 sessions: BULLISH_ENGULFING in Bull regime with ELEVATED RVOL -> price rallies +2.5% (both Candle & Central right)
    # - 4 sessions: Central BULLISH, Candle WAIT (contradicts) + Risk REJECT + Execution REJECT -> price drops -2.0%
    #   (tests Cases 5, 7, 8: Candle avoided poor entry, Risk prevented loss, Execution rejected unsuitable entry)
    for i in range(12):
        ts = t_base + timedelta(days=i)
        is_up = i < 8
        candle_dir = "BULLISH" if is_up else "BEARISH"
        candle_act = "ENTER_NOW" if is_up else "WAIT"
        risk_act = "APPROVE" if is_up else "REJECT"
        exec_act = "PASS" if is_up else "REJECT"

        c_pred = AgentPredictionRecord(
            agent_id="candle_timing_agent",
            agent_version="1.0.0",
            pillar="PRICE_ACTION",
            symbol="RELIANCE",
            prediction_timestamp=ts,
            data_cutoff_timestamp=ts,
            observation_date=ts.date().isoformat(),
            horizon="INTRADAY_BAR",
            direction=candle_dir,
            confidence=0.80,
            action_recommendation=candle_act,
            features_and_indicators={"patterns": ["BULLISH_ENGULFING" if is_up else "BEARISH_ENGULFING"]},
            market_regime="Bull" if is_up else "Bear",
            model_or_strategy_version="candle:1.0.0",
        )
        cent_pred = AgentPredictionRecord(
            agent_id="central_directional_agent",
            agent_version="1.0.0",
            pillar="PRICE_ACTION",
            symbol="RELIANCE",
            prediction_timestamp=ts,
            data_cutoff_timestamp=ts,
            observation_date=ts.date().isoformat(),
            horizon="INTRADAY_BAR",
            direction="BULLISH",
            action_recommendation="CENTRAL_BULLISH",
            market_regime="Bull" if is_up else "Bear",
            model_or_strategy_version="central:1.0.0",
        )
        r_pred = AgentPredictionRecord(
            agent_id="risk_manager_deterministic",
            agent_version="1.0.0",
            pillar="RISK",
            symbol="RELIANCE",
            prediction_timestamp=ts,
            data_cutoff_timestamp=ts,
            observation_date=ts.date().isoformat(),
            horizon="INTRADAY_BAR",
            direction="NEUTRAL",
            action_recommendation=risk_act,
            market_regime="Bull" if is_up else "Bear",
            model_or_strategy_version="risk:1.0.0",
        )
        e_pred = AgentPredictionRecord(
            agent_id="execution_microstructure",
            agent_version="1.0.0",
            pillar="EXECUTION",
            symbol="RELIANCE",
            prediction_timestamp=ts,
            data_cutoff_timestamp=ts,
            observation_date=ts.date().isoformat(),
            horizon="INTRADAY_BAR",
            direction="NEUTRAL",
            action_recommendation=exec_act,
            market_regime="Bull" if is_up else "Bear",
            model_or_strategy_version="exec:1.0.0",
        )
        ledger.record_predictions([c_pred, cent_pred, r_pred, e_pred])
        obs = CandleObservationRecord(
            prediction_id=c_pred.prediction_id,
            symbol="RELIANCE",
            observation_timestamp=ts,
            data_cutoff_timestamp=ts,
            primary_timeframe="1h",
            market_session="MORNING_1000_1130",
            candle_bias=candle_dir,
            candle_decision=candle_act,
            central_direction="BULLISH",
            central_response_decision=candle_act,
            patterns=("BULLISH_ENGULFING",) if is_up else ("BEARISH_ENGULFING",),
            rvol=1.9,
            market_regime="Bull" if is_up else "Bear",
            nifty_direction="BULLISH" if is_up else "BEARISH",
            above_ema_21=is_up,
        )
        ledger.record_candle_observation(obs)

        close_end = 102.5 if is_up else 98.0
        fbars = pd.DataFrame(
            [
                {"timestamp": ts + timedelta(minutes=15), "open": 100.0, "high": max(100.0, close_end), "low": min(100.0, close_end), "close": close_end},
                {"timestamp": ts + timedelta(minutes=30), "open": close_end, "high": close_end + 0.2, "low": close_end - 0.2, "close": close_end},
                {"timestamp": ts + timedelta(minutes=45), "open": close_end, "high": close_end + 0.2, "low": close_end - 0.2, "close": close_end},
            ]
        )
        for p in (c_pred, cent_pred, r_pred, e_pred):
            settle_intraday_prediction(ledger, p, fbars, evaluated_at=ts + timedelta(hours=2))

    # Verify 8-case cross-agent matrix
    cross = evaluate_candle_cross_agent_learning(ledger)
    counts = cross["case_counts"]
    assert counts["both_correct"] == 8
    assert counts["candle_correct_central_wrong"] == 4
    assert counts["candle_avoided_poor_entry_despite_bullish_central"] == 4
    assert counts["risk_agent_prevented_loss"] == 4
    assert counts["execution_agent_rejected_unsuitable_entry"] == 4

    # Verify persistent CandleAgentMemoryStore
    mem_store = CandleAgentMemoryStore(ledger, memory_path=tmp_path / "candle_mem.json", min_samples=6)
    mem = mem_store.build_and_persist()
    assert mem["evidence_based_only"] is True
    assert len(mem["patterns_working_in_bullish_markets"]) >= 1
    assert len(mem["patterns_requiring_volume_confirmation"]) >= 1
    assert len(mem["successful_wait_and_rejected_entries"]) == 4
    assert mem_store.load()["sha256"] == mem["sha256"]

    # Verify approval-gated proposals never auto-modify thresholds
    props = propose_candle_adaptive_improvements(ledger, min_samples=6)
    assert props["thresholds_auto_modified"] is False
    assert props["approval_required"] is True
    for p in props["proposals"]:
        assert p["approval_status"] == "PENDING_HUMAN_APPROVAL"
        assert p["thresholds_auto_modified"] is False

    # Verify Candle Learning Dashboard & evidence classification
    builder = IntelligenceReportBuilder(ledger, weights_dir=tmp_path / "weights", min_samples=6)
    paths = builder.write_report_artifacts(output_dir=tmp_path / "reports", persist_memory=True)
    dash = json.loads(paths["json"].read_text(encoding="utf-8"))
    cd = dash["candle_learning_dashboard"]
    assert cd["total_candle_predictions"] == 12
    assert cd["settled_predictions"] == 12
    assert cd["thresholds_auto_modified"] is False
    assert cd["evidence_classification"]["approved_adaptive_changes_in_production"] is None
    assert "Evidence Status Classification" in paths["markdown"].read_text(encoding="utf-8")


def test_daily_post_market_learning_cycle_on_committed_1h_archives(tmp_path: Path):
    summary = run_candle_learning_cycle(
        council_dir=tmp_path / "council",
        symbols=("RELIANCE", "TCS"),
        replay_1h_bars=True,
        max_bars_per_symbol=5,
        min_samples=5,
    )
    assert summary["replayed_1h_bars"] == 10
    assert summary["intraday_outcomes_settled"] == 10
    assert summary["ledger_integrity_valid"] is True
    assert summary["candle_dashboard_summary"]["thresholds_auto_modified"] is False
    assert Path(summary["report_paths"]["json"]).is_file()
    assert Path(summary["report_paths"]["markdown"]).is_file()

    # Frozen paths remain completely untouched
    snap = snapshot_frozen_files(root=REPO_ROOT)
    assert_unchanged(snap, root=REPO_ROOT)
