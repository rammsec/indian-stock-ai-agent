"""Phase 1 automated test suite: Unified Agent Performance Ledger, 5-pillar adapters, and Phase 6 risk fix."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from backend.council import (
    AgentOutcomeRecord,
    AgentPredictionRecord,
    CandleObservationRecord,
    CouncilDecisionRecord,
    ImmutableRecordConflictError,
    LedgerIntegrityError,
    OutcomeReferenceError,
    UnifiedPerformanceLedger,
    adapt_candle_timing_assessment,
    adapt_central_directional_hypothesis,
    adapt_microstructure_message,
    adapt_quant_prediction_payload,
    collect_and_record_from_evidence,
)
from backend.phase6.evidence import load_evidence
from backend.phase6.frozen_guard import assert_unchanged, snapshot_frozen_files
from backend.phase6.risk import assess_dimensions, deterministic_verdict

IST = ZoneInfo("Asia/Kolkata")
REPO_ROOT = Path(__file__).resolve().parents[2]


def _ts(hour: int = 9, minute: int = 30, day: int = 19) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=IST)


def _sample_prediction(**overrides) -> AgentPredictionRecord:
    base = dict(
        agent_id="quant_ml_ensemble",
        agent_version="3.2.0",
        pillar="QUANTITATIVE",
        symbol="RELIANCE",
        prediction_timestamp=_ts(9, 30),
        data_cutoff_timestamp=_ts(9, 15),
        observation_date="2026-11-19",
        horizon="1D",
        direction="BULLISH",
        probability=0.62,
        confidence=0.71,
        confidence_calibration_status="PLATT_CALIBRATED",
        expected_return_pct=1.15,
        action_recommendation="BUY / ACCUMULATE",
        supporting_evidence=("pm_ret_5d_pct:+0.12",),
        features_and_indicators={"rsi_14": 58.2},
        market_regime="Weak Bull",
        validity_period_minutes=1440,
        data_references=("data/predictions/latest_predictions.json",),
        model_or_strategy_version="ml_ensemble:3.2.0",
        independent_before_collaboration=True,
    )
    base.update(overrides)
    return AgentPredictionRecord(**base)


# ------------------------------------------------------------------ Schema & Safeguard Tests
def test_naive_timestamp_rejected():
    with pytest.raises(ValidationError, match="timezone-aware"):
        _sample_prediction(prediction_timestamp=datetime(2026, 11, 19, 9, 30))


def test_lookahead_data_cutoff_after_prediction_rejected():
    with pytest.raises(ValidationError, match="Look-ahead violation"):
        _sample_prediction(
            prediction_timestamp=_ts(9, 30),
            data_cutoff_timestamp=_ts(9, 45),
        )


def test_non_independent_prediction_rejected():
    with pytest.raises(ValidationError, match="independently before collaboration"):
        _sample_prediction(independent_before_collaboration=False)


def test_prediction_is_frozen_immutable():
    rec = _sample_prediction()
    assert rec.verify_content_hash() is True
    with pytest.raises(ValidationError):
        rec.direction = "BEARISH"  # type: ignore[misc]


def test_outcome_lookahead_and_premature_evaluation_rejected():
    pred = _sample_prediction()
    with pytest.raises(ValidationError, match="Look-ahead violation"):
        AgentOutcomeRecord(
            prediction_id=pred.prediction_id,
            agent_id=pred.agent_id,
            agent_version=pred.agent_version,
            pillar=pred.pillar,
            symbol=pred.symbol,
            prediction_timestamp=pred.prediction_timestamp,
            horizon="1D",
            maturity_timestamp=pred.prediction_timestamp,  # not strictly after!
            evaluated_at=pred.prediction_timestamp + timedelta(hours=1),
            predicted_direction="BULLISH",
            actual_direction="BULLISH",
            actual_return_pct=1.0,
        )

    with pytest.raises(ValidationError, match="Premature evaluation"):
        AgentOutcomeRecord(
            prediction_id=pred.prediction_id,
            agent_id=pred.agent_id,
            agent_version=pred.agent_version,
            pillar=pred.pillar,
            symbol=pred.symbol,
            prediction_timestamp=pred.prediction_timestamp,
            horizon="1D",
            maturity_timestamp=_ts(15, 30, day=20),
            evaluated_at=_ts(12, 0, day=20),  # evaluated BEFORE maturity!
            predicted_direction="BULLISH",
            actual_direction="BULLISH",
            actual_return_pct=1.0,
        )


def test_council_decision_cannot_override_risk_veto():
    with pytest.raises(ValidationError, match="Risk veto violation"):
        CouncilDecisionRecord(
            symbol="RELIANCE",
            decision_timestamp=_ts(9, 35),
            data_cutoff_timestamp=_ts(9, 30),
            horizon="1D",
            action="BUY",
            final_direction="BULLISH",
            risk_veto_applied=True,
        )


# ------------------------------------------------------------------ Ledger Persistence, Dedup & Integrity Tests
def test_ledger_append_dedup_conflict_and_persistence(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    pred = _sample_prediction()

    stored, inserted = ledger.record_prediction(pred)
    assert inserted is True
    assert stored.prediction_id == pred.prediction_id

    # Identical resubmission is idempotent (no duplicate)
    stored2, inserted2 = ledger.record_prediction(pred)
    assert inserted2 is False
    assert stored2.content_hash == pred.content_hash
    assert len(ledger.list_predictions()) == 1

    # Attempting to overwrite same prediction_id with altered direction MUST fail
    mutated = _sample_prediction(direction="BEARISH", prediction_id=pred.prediction_id)
    with pytest.raises(ImmutableRecordConflictError):
        ledger.record_prediction(mutated)

    # Reload from disk and verify SHA-256 chains + DuckDB query
    reloaded = UnifiedPerformanceLedger(tmp_path / "ledger")
    assert len(reloaded.list_predictions(symbol="RELIANCE")) == 1
    chain_report = reloaded.verify_all_chains()
    assert chain_report["all_valid"] is True
    assert chain_report["streams"]["predictions"]["records"] == 1

    df = reloaded.query_df("SELECT symbol, agent_id, direction, probability FROM v_agent_predictions")
    assert len(df) == 1
    assert df.iloc[0]["symbol"] == "RELIANCE"
    assert df.iloc[0]["direction"] == "BULLISH"


def test_ledger_tamper_detection(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    ledger.record_prediction(_sample_prediction())

    jsonl_file = tmp_path / "ledger" / "predictions.jsonl"
    raw = jsonl_file.read_text(encoding="utf-8")
    tampered = raw.replace('"BULLISH"', '"BEARISH"')
    jsonl_file.write_text(tampered, encoding="utf-8")

    with pytest.raises(LedgerIntegrityError):
        ledger.verify_all_chains()
    with pytest.raises(LedgerIntegrityError):
        UnifiedPerformanceLedger(tmp_path / "ledger")


def test_outcome_and_council_referential_integrity(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    pred = _sample_prediction()

    # Outcome before prediction is registered must fail
    orphan_outcome = AgentOutcomeRecord(
        prediction_id=pred.prediction_id,
        agent_id=pred.agent_id,
        agent_version=pred.agent_version,
        pillar=pred.pillar,
        symbol=pred.symbol,
        prediction_timestamp=pred.prediction_timestamp,
        horizon="1D",
        maturity_timestamp=_ts(15, 30, day=20),
        evaluated_at=_ts(16, 0, day=20),
        predicted_direction="BULLISH",
        actual_direction="BULLISH",
        actual_return_pct=1.4,
        mfe_pct=1.9,
        mae_pct=-0.3,
        is_correct=True,
        is_actionable=True,
    )
    with pytest.raises(OutcomeReferenceError, match="unknown prediction_id"):
        ledger.record_outcome(orphan_outcome)

    # Council decision before independent prediction is registered must fail
    decision = CouncilDecisionRecord(
        symbol="RELIANCE",
        decision_timestamp=_ts(9, 35),
        data_cutoff_timestamp=_ts(9, 30),
        horizon="1D",
        action="WAIT",
        final_direction="NEUTRAL",
        supporting_agents=("quant_ml_ensemble",),
        opposing_agents=("candle_timing_agent",),
        disagreement_reasons=("Candle bearish vs Quant bullish",),
        input_prediction_ids=(pred.prediction_id,),
    )
    with pytest.raises(OutcomeReferenceError, match="unregistered prediction_ids"):
        ledger.record_council_decision(decision)

    # Once independent prediction is recorded, both outcome and council decision succeed
    ledger.record_prediction(pred)
    _, out_ins = ledger.record_outcome(orphan_outcome)
    assert out_ins is True
    _, dec_ins = ledger.record_council_decision(decision)
    assert dec_ins is True
    assert ledger.verify_all_chains()["all_valid"] is True


# ------------------------------------------------------------------ 5-Pillar Adapters & Real Evidence Tests
def test_quant_adapter_strict_horizon_isolation():
    payload = {
        "symbol": "TCS",
        "observation_date": "2026-11-19",
        "model_name": "ml_ensemble",
        "model_version": "3.2.0",
        "prob_next_day_up": 0.61,
        "expected_next_day_return_pct": 0.85,
        "prob_5d_up": 0.42,
        "expected_5d_return_pct": -1.10,
        # 10D intentionally absent -> must NOT fabricate 10D record
        "confidence_score": 68.0,
    }
    recs = adapt_quant_prediction_payload(payload, prediction_timestamp=_ts(18, 30))
    assert [r.horizon for r in recs] == ["1D", "5D"]
    assert recs[0].direction == "BULLISH"
    assert recs[1].direction == "BEARISH"
    assert all(r.independent_before_collaboration for r in recs)


def test_candle_adapter_preserves_independent_bias_on_contradiction(tmp_path: Path):
    central = SimpleNamespace(
        symbol="RELIANCE",
        bias=SimpleNamespace(value="BULLISH"),
        confidence=0.65,
        confidence_calibration_status="UNCALIBRATED",
        regime="Weak Bull",
        rationale="ML bullish",
        as_of_ist=_ts(9, 15),
    )
    candle_report = SimpleNamespace(
        primary_timeframe="1h",
        overall_bias=SimpleNamespace(value="BEARISH"),
        detected_patterns=(SimpleNamespace(value="BEARISH_ENGULFING"),),
        rvol=1.85,
    )
    assessment = SimpleNamespace(
        symbol="RELIANCE",
        as_of_ist=_ts(10, 15),
        candle_bias=SimpleNamespace(value="BEARISH"),
        decision=SimpleNamespace(value="CONTRADICT_CENTRAL"),
        alignment=SimpleNamespace(value="CONTRADICTED"),
        central_hypothesis=central,
        candle_report=candle_report,
        timing_quality_score=0.72,
        reasons=("Bearish engulfing with elevated RVOL 1.85",),
        entry_price=1360.0,
    )

    central_rec = adapt_central_directional_hypothesis(central, prediction_timestamp=_ts(9, 15))
    candle_rec, candle_obs = adapt_candle_timing_assessment(
        assessment,
        market_regime="Weak Bull",
        trend_15m="BEARISH",
        above_ema_21=False,
    )

    # Candle Agent's own BEARISH assessment must NEVER be overwritten by Central's BULLISH
    assert central_rec.direction == "BULLISH"
    assert candle_rec.direction == "BEARISH"
    assert candle_rec.action_recommendation == "CONTRADICT_CENTRAL"
    assert isinstance(candle_obs, CandleObservationRecord)
    assert candle_obs.candle_bias == "BEARISH"
    assert candle_obs.central_direction == "BULLISH"
    assert "BEARISH_ENGULFING" in candle_obs.patterns

    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    ledger.record_predictions([central_rec, candle_rec])
    _, obs_inserted = ledger.record_candle_observation(candle_obs)
    assert obs_inserted is True


def test_microstructure_adapter():
    msg = SimpleNamespace(
        symbol="ITC",
        timestamp=_ts(10, 0),
        spread_bps=4.2,
        liquidity_tier="HIGH",
        execution_feasibility="PASS",
        traded_volume_20m=45000,
    )
    rec = adapt_microstructure_message(msg)
    assert rec.pillar == "EXECUTION"
    assert rec.action_recommendation == "PASS"
    assert rec.features_and_indicators["spread_bps"] == 4.2


def test_real_evidence_pipeline_and_phase6_risk_schema_fix(tmp_path: Path):
    """End-to-end test on real committed RELIANCE 2026-11-19 evidence + Phase 6 risk fix."""
    pkg = load_evidence("RELIANCE", "2026-11-19", repo_root=REPO_ROOT)

    # Regression check for Phase 6 risk.py <-> evidence.py key mismatch fix:
    # Previously 0/7 dimensions were known (all 7 UNKNOWN). Now real metrics must evaluate.
    dims = assess_dimensions(pkg.data, pkg.quantitative_predictions)
    assert dims["volatility_risk"].level != "UNKNOWN"
    assert dims["drawdown_risk"].level != "UNKNOWN"
    assert dims["event_risk"].level != "UNKNOWN"
    assert dims["risk_reward"].level != "UNKNOWN"
    verdict, _ = deterministic_verdict(dims, pkg.quantitative_predictions, bool(pkg.data.get("price_risk")))
    assert verdict in ("APPROVE", "REDUCE", "REJECT")

    # Collect and persist independent predictions across daily pillars
    ledger = UnifiedPerformanceLedger(tmp_path / "council_ledger")
    recorded = collect_and_record_from_evidence(pkg, ledger, horizon="1D")
    pillars = {r.pillar for r in recorded}
    assert {"QUANTITATIVE", "MARKET", "EXECUTION", "RISK"}.issubset(pillars)
    assert ledger.verify_all_chains()["all_valid"] is True


def test_phase6_frozen_files_remain_untouched():
    snap = snapshot_frozen_files(root=REPO_ROOT)
    assert len(snap) >= 35
    assert_unchanged(snap, root=REPO_ROOT)
