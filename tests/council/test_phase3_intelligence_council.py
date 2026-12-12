"""Phase 3 automated test suite: BharatAlpha Intelligence Council, Bull/Bear Debate, Risk Veto & Shadow Replay."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from backend.council import (
    AgentPredictionRecord,
    BharatAlphaIntelligenceCouncil,
    UnifiedPerformanceLedger,
    run_shadow_council_replay,
)
from backend.phase6.evidence import load_evidence

IST = ZoneInfo("Asia/Kolkata")
REPO_ROOT = Path(__file__).resolve().parents[2]


def _pred(
    *,
    agent_id: str,
    pillar: str,
    symbol: str = "RELIANCE",
    day: int = 19,
    horizon: str = "1D",
    direction: str = "BULLISH",
    action: str | None = None,
    prob: float | None = None,
    regime: str = "Weak Bull",
    evidence: tuple[str, ...] = ("evidence_point",),
) -> AgentPredictionRecord:
    ts = datetime(2026, 11, day, 9, 30, tzinfo=IST)
    return AgentPredictionRecord(
        agent_id=agent_id,
        agent_version="1.0.0",
        pillar=pillar,  # type: ignore[arg-type]
        symbol=symbol,
        prediction_timestamp=ts,
        data_cutoff_timestamp=ts,
        observation_date=f"2026-11-{day:02d}",
        horizon=horizon,  # type: ignore[arg-type]
        direction=direction,  # type: ignore[arg-type]
        probability=prob,
        confidence_calibration_status="PLATT_CALIBRATED" if prob is not None else "UNCALIBRATED",
        action_recommendation=action,
        supporting_evidence=evidence,
        market_regime=regime,
        model_or_strategy_version=f"{agent_id}:1.0.0",
        independent_before_collaboration=True,
    )


def test_unanimous_bullish_council_buy_and_immutable_predictions(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)

    preds = [
        _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", direction="BULLISH", prob=0.64, action="BUY"),
        _pred(agent_id="central_directional_agent", pillar="PRICE_ACTION", direction="BULLISH", action="CENTRAL_BULLISH"),
        _pred(agent_id="candle_timing_agent", pillar="PRICE_ACTION", direction="BULLISH", action="ENTER_NOW"),
        _pred(agent_id="market_intelligence_phase5", pillar="MARKET", direction="BULLISH", action="MARKET_BULLISH"),
        _pred(agent_id="execution_daily_liquidity", pillar="EXECUTION", direction="NEUTRAL", action="PASS"),
        _pred(agent_id="risk_manager_deterministic", pillar="RISK", direction="NEUTRAL", action="APPROVE"),
    ]

    res = council.deliberate(symbol="RELIANCE", horizon="1D", independent_predictions=preds)
    dec = res.decision

    assert dec.action == "BUY"
    assert dec.final_direction == "BULLISH"
    assert dec.shadow_mode is True
    assert dec.risk_veto_applied is False
    assert dec.expected_holding_horizon == "1 trading session"
    assert len(dec.entry_conditions) >= 1
    assert len(dec.invalidation_conditions) >= 1
    assert len(res.missing_pillars) == 0
    assert len(res.agreements) >= 1
    assert len(res.disagreements) == 0

    # All 6 independent predictions must be persisted in ledger and untouched
    assert len(ledger.list_predictions()) == 6
    assert len(ledger.list_council_decisions()) == 1
    assert set(dec.input_prediction_ids) == {p.prediction_id for p in preds}
    assert ledger.verify_all_chains()["all_valid"] is True


def test_risk_veto_overrides_unanimous_bullish_consensus(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)

    preds = [
        _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", direction="BULLISH", prob=0.72),
        _pred(agent_id="central_directional_agent", pillar="PRICE_ACTION", direction="BULLISH"),
        _pred(agent_id="market_intelligence_phase5", pillar="MARKET", direction="BULLISH"),
        _pred(agent_id="execution_daily_liquidity", pillar="EXECUTION", direction="NEUTRAL", action="PASS"),
        _pred(
            agent_id="risk_manager_deterministic",
            pillar="RISK",
            direction="NEUTRAL",
            action="REJECT",
            evidence=("liquidity risk HIGH", "2 HIGH risk dimensions"),
        ),
    ]

    # When flat -> NO TRADE (never BUY)
    res_flat = council.deliberate(symbol="RELIANCE", horizon="1D", independent_predictions=preds, has_open_position=False)
    assert res_flat.decision.risk_veto_applied is True
    assert res_flat.decision.action == "NO TRADE"
    assert any("veto" in r.lower() for r in res_flat.decision.abstention_reasons)

    # When holding open position -> EXIT
    preds_day2 = [
        _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", day=20, direction="BULLISH", prob=0.72),
        _pred(agent_id="risk_manager_deterministic", pillar="RISK", day=20, direction="NEUTRAL", action="REJECT"),
    ]
    res_open = council.deliberate(symbol="RELIANCE", horizon="1D", independent_predictions=preds_day2, has_open_position=True)
    assert res_open.decision.risk_veto_applied is True
    assert res_open.decision.action == "EXIT"


def test_disagreement_does_not_force_consensus_and_preserves_original_predictions(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)

    quant_pred = _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", direction="BULLISH", prob=0.63)
    candle_pred = _pred(
        agent_id="candle_timing_agent",
        pillar="PRICE_ACTION",
        direction="BEARISH",
        action="CONTRADICT_CENTRAL",
        evidence=("Bearish engulfing on elevated RVOL",),
    )
    risk_pred = _pred(agent_id="risk_manager_deterministic", pillar="RISK", direction="NEUTRAL", action="APPROVE")

    res = council.deliberate(
        symbol="RELIANCE",
        horizon="1D",
        independent_predictions=[quant_pred, candle_pred, risk_pred],
    )
    dec = res.decision

    # Must NOT force BUY; preserves disagreement as WAIT
    assert dec.action == "WAIT"
    assert dec.final_direction == "NEUTRAL"
    assert len(res.disagreements) >= 1
    assert "quant_ml_ensemble" in res.bull_case.supporting_agents
    assert "candle_timing_agent" in res.bear_case.supporting_agents

    # Verify original predictions in ledger were NEVER overwritten
    stored_quant = ledger.get_prediction(quant_pred.prediction_id)
    stored_candle = ledger.get_prediction(candle_pred.prediction_id)
    assert stored_quant is not None and stored_quant.direction == "BULLISH"
    assert stored_candle is not None and stored_candle.direction == "BEARISH"


def test_execution_reject_blocks_entry_and_long_only_preserved(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)

    # Execution REJECT blocks BUY
    preds_exec = [
        _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", symbol="TCS", direction="BULLISH", prob=0.68),
        _pred(agent_id="execution_microstructure", pillar="EXECUTION", symbol="TCS", direction="NEUTRAL", action="REJECT"),
        _pred(agent_id="risk_manager_deterministic", pillar="RISK", symbol="TCS", direction="NEUTRAL", action="APPROVE"),
    ]
    res_exec = council.deliberate(symbol="TCS", horizon="1D", independent_predictions=preds_exec)
    assert res_exec.decision.action == "NO TRADE"

    # Unanimous BEARISH under long-only -> NO TRADE when flat, EXIT when holding
    preds_bear = [
        _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", symbol="ITC", direction="BEARISH", prob=0.32),
        _pred(agent_id="market_intelligence_phase5", pillar="MARKET", symbol="ITC", direction="BEARISH"),
        _pred(agent_id="risk_manager_deterministic", pillar="RISK", symbol="ITC", direction="NEUTRAL", action="APPROVE"),
    ]
    res_flat = council.deliberate(symbol="ITC", horizon="1D", independent_predictions=preds_bear, has_open_position=False)
    assert res_flat.decision.action == "NO TRADE"
    assert res_flat.decision.final_direction == "BEARISH"

    preds_bear2 = [
        _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", symbol="ITC", day=20, direction="BEARISH", prob=0.32),
        _pred(agent_id="market_intelligence_phase5", pillar="MARKET", symbol="ITC", day=20, direction="BEARISH"),
        _pred(agent_id="risk_manager_deterministic", pillar="RISK", symbol="ITC", day=20, direction="NEUTRAL", action="APPROVE"),
    ]
    res_hold = council.deliberate(symbol="ITC", horizon="1D", independent_predictions=preds_bear2, has_open_position=True)
    assert res_hold.decision.action == "EXIT"


def test_deliberate_from_real_evidence_and_shadow_replay(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)

    pkg = load_evidence("RELIANCE", "2026-11-19", repo_root=REPO_ROOT)
    res = council.deliberate_from_evidence(pkg, horizon="1D")
    assert res.decision.shadow_mode is True
    assert res.decision.symbol == "RELIANCE"
    assert res.decision.action in ("BUY", "HOLD", "WAIT", "NO TRADE", "EXIT")
    assert len(res.independent_predictions) >= 3
    assert ledger.verify_all_chains()["all_valid"] is True

    # Shadow replay across 2 synthetic sessions
    replay = run_shadow_council_replay(
        council,
        [
            {
                "symbol": "TCS",
                "horizon": "1D",
                "predictions": [
                    _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", symbol="TCS", day=15, direction="BULLISH", prob=0.66),
                    _pred(agent_id="risk_manager_deterministic", pillar="RISK", symbol="TCS", day=15, direction="NEUTRAL", action="APPROVE"),
                ],
            },
            {
                "symbol": "TCS",
                "horizon": "1D",
                "predictions": [
                    _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", symbol="TCS", day=16, direction="BULLISH", prob=0.66),
                    _pred(agent_id="candle_timing_agent", pillar="PRICE_ACTION", symbol="TCS", day=16, direction="BEARISH", action="CONTRADICT_CENTRAL"),
                    _pred(agent_id="risk_manager_deterministic", pillar="RISK", symbol="TCS", day=16, direction="NEUTRAL", action="APPROVE"),
                ],
            },
        ],
    )
    assert replay["total_sessions"] == 2
    assert replay["action_counts"]["BUY"] == 1
    assert replay["action_counts"]["WAIT"] == 1
    assert replay["disagreement_count"] == 1
    assert ledger.verify_all_chains()["all_valid"] is True
