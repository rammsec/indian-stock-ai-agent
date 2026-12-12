"""Phase 2 automated test suite: Outcome Settlement, Shared Learning Engine & Candle Learning Loop."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from backend.council import (
    AgentPredictionRecord,
    CandleIntelligenceLearningLoop,
    CandleObservationRecord,
    SharedLearningEngine,
    UnifiedPerformanceLedger,
    compute_brier_score,
    compute_calibration_ece,
    compute_roc_auc,
    settle_daily_predictions,
    settle_intraday_prediction,
    wilson_confidence_interval,
)

IST = ZoneInfo("Asia/Kolkata")


def _daily_price_series(symbol: str, start_day: int, closes: list[float]) -> pd.DataFrame:
    rows = []
    for i, c in enumerate(closes):
        day = start_day + i
        o = c * 0.995
        h = c * 1.015
        l = c * 0.985
        rows.append(
            {
                "symbol": symbol,
                "observation_date": f"2026-11-{day:02d}",
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "adj_close": c,
            }
        )
    return pd.DataFrame(rows)


def _make_pred(
    *,
    agent_id: str,
    pillar: str,
    symbol: str,
    day: int,
    horizon: str,
    direction: str,
    prob: float | None = None,
    conf: float | None = None,
    action: str | None = None,
    regime: str = "Weak Bull",
) -> AgentPredictionRecord:
    ts = datetime(2026, 11, day, 18, 0, tzinfo=IST)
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
        confidence=conf,
        action_recommendation=action,
        market_regime=regime,
        model_or_strategy_version=f"{agent_id}:1.0.0",
        independent_before_collaboration=True,
    )


# ------------------------------------------------------------------ Outcome Settlement Tests
def test_daily_settlement_multi_horizon_maturity_and_dedup(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    # Prediction on 2026-11-02 for 1D, 3D, 5D, 10D
    for h in ("1D", "3D", "5D", "10D"):
        ledger.record_prediction(
            _make_pred(
                agent_id="quant_ml",
                pillar="QUANTITATIVE",
                symbol="RELIANCE",
                day=2,
                horizon=h,
                direction="BULLISH",
                prob=0.68,
                conf=0.72,
                action="BUY",
            )
        )

    # Provide 6 trading days after Nov 2 (Nov 3..8) -> 1D, 3D, 5D mature; 10D MUST NOT mature
    eq_df = _daily_price_series("RELIANCE", 2, [100.0, 102.0, 103.0, 105.0, 104.0, 108.0, 109.0])
    eval_ts = datetime(2026, 11, 10, 18, 0, tzinfo=IST)

    settled = settle_daily_predictions(ledger, eq_df, evaluated_at=eval_ts)
    horizons_settled = {o.horizon for o in settled}
    assert horizons_settled == {"1D", "3D", "5D"}
    assert len(ledger.list_outcomes()) == 3

    # Verify MFE >= 0, MAE <= 0 (or bounded), and net return < gross return due to NSE costs
    out_1d = next(o for o in settled if o.horizon == "1D")
    assert out_1d.is_correct is True
    assert out_1d.mfe_pct is not None and out_1d.mfe_pct > 0
    assert out_1d.net_return_after_costs_pct is not None
    assert out_1d.net_return_after_costs_pct < out_1d.actual_return_pct

    # Second run MUST NOT create duplicates
    settled_again = settle_daily_predictions(ledger, eq_df, evaluated_at=eval_ts)
    assert settled_again == []
    assert len(ledger.list_outcomes()) == 3


def test_wait_avoided_loss_and_no_trade_missed_opportunity(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")

    # WAIT call before a -4% drop -> avoided_loss=True
    p_wait = _make_pred(
        agent_id="candle_timing_agent",
        pillar="PRICE_ACTION",
        symbol="TCS",
        day=2,
        horizon="1D",
        direction="NEUTRAL",
        action="WAIT",
    )
    # NO TRADE call before a +5% rally -> missed_opportunity=True
    p_notrade = _make_pred(
        agent_id="risk_manager",
        pillar="RISK",
        symbol="ITC",
        day=2,
        horizon="1D",
        direction="NEUTRAL",
        action="NO TRADE",
    )
    ledger.record_predictions([p_wait, p_notrade])

    eq_df = pd.concat(
        [
            pd.DataFrame(
                [
                    {"symbol": "TCS", "observation_date": "2026-11-02", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
                    {"symbol": "TCS", "observation_date": "2026-11-03", "open": 100.0, "high": 100.5, "low": 95.0, "close": 96.0},
                ]
            ),
            pd.DataFrame(
                [
                    {"symbol": "ITC", "observation_date": "2026-11-02", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
                    {"symbol": "ITC", "observation_date": "2026-11-03", "open": 100.0, "high": 106.0, "low": 99.5, "close": 105.0},
                ]
            ),
        ],
        ignore_index=True,
    )
    settled = settle_daily_predictions(ledger, eq_df, evaluated_at=datetime(2026, 11, 4, 18, 0, tzinfo=IST))
    by_sym = {o.symbol: o for o in settled}

    assert by_sym["TCS"].is_correct is None
    assert by_sym["TCS"].avoided_loss is True
    assert by_sym["TCS"].avoided_loss_pct == pytest.approx(4.0, abs=0.05)

    assert by_sym["ITC"].is_correct is None
    assert by_sym["ITC"].missed_opportunity is True
    assert by_sym["ITC"].missed_opportunity_pct is not None and by_sym["ITC"].missed_opportunity_pct > 4.0


def test_intraday_settlement_lookahead_and_mfe_mae(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    t0 = datetime(2026, 11, 19, 10, 0, tzinfo=IST)
    pred = AgentPredictionRecord(
        agent_id="candle_timing_agent",
        agent_version="1.0.0",
        pillar="PRICE_ACTION",
        symbol="RELIANCE",
        prediction_timestamp=t0,
        data_cutoff_timestamp=t0,
        observation_date="2026-11-19",
        horizon="INTRADAY_BAR",
        direction="BEARISH",
        action_recommendation="CONTRADICT_CENTRAL",
        model_or_strategy_version="candle:1.0.0",
    )
    ledger.record_prediction(pred)

    bars = pd.DataFrame(
        [
            {"timestamp": t0, "open": 100.0, "high": 105.0, "low": 99.0, "close": 100.0},  # current bar (must ignore!)
            {"timestamp": t0 + timedelta(minutes=15), "open": 100.0, "high": 100.5, "low": 98.0, "close": 98.5},
            {"timestamp": t0 + timedelta(minutes=30), "open": 98.5, "high": 99.0, "low": 97.0, "close": 97.5},
            {"timestamp": t0 + timedelta(minutes=45), "open": 97.5, "high": 98.0, "low": 96.5, "close": 97.0},
        ]
    )

    # Premature evaluation (before 10:45) must return None
    assert settle_intraday_prediction(ledger, pred, bars, evaluated_at=t0 + timedelta(minutes=30)) is None

    # After maturity (10:45+), settles cleanly with bearish MFE = +3.5% (100 -> 96.5), MAE = -0.5% (100 -> 100.5)
    out = settle_intraday_prediction(ledger, pred, bars, evaluated_at=t0 + timedelta(minutes=50))
    assert out is not None
    assert out.is_correct is True
    assert out.mfe_pct == pytest.approx(3.5, abs=0.05)
    assert out.mae_pct == pytest.approx(-0.5, abs=0.05)


# ------------------------------------------------------------------ Shared Learning Engine Tests
def test_math_primitives_wilson_brier_auc_ece():
    low, high = wilson_confidence_interval(15, 20)
    assert low is not None and high is not None
    assert 0.50 < low < 0.75 < high < 0.92

    assert compute_brier_score([0.8, 0.2], [1, 0]) == pytest.approx(0.04)
    assert compute_roc_auc([0.9, 0.7, 0.3, 0.1], [1, 1, 0, 0]) == pytest.approx(1.0)
    ece, bins = compute_calibration_ece([0.9, 0.1], [1, 0], n_bins=5)
    assert ece == pytest.approx(0.10)
    assert len(bins) == 2


def test_shared_learning_engine_agreement_disagreement_and_profiles(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")

    # Build explicit open[t+1] -> close[t+1] sessions for days 1..7:
    # Prediction on day d settles on session d+1 (open -> close).
    day_actual_bull = {1: True, 2: True, 3: False, 4: False, 5: True, 6: False}
    eq_rows = [
        {"symbol": "RELIANCE", "observation_date": "2026-11-01", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "adj_close": 100.0}
    ]
    for d, is_up in day_actual_bull.items():
        next_day = d + 1
        c = 103.0 if is_up else 97.0
        eq_rows.append(
            {
                "symbol": "RELIANCE",
                "observation_date": f"2026-11-{next_day:02d}",
                "open": 100.0,
                "high": max(100.0, c) + 1.0,
                "low": min(100.0, c) - 1.0,
                "close": c,
                "adj_close": c,
            }
        )
    eq_df = pd.DataFrame(eq_rows)
    for d, is_up in day_actual_bull.items():
        actual_dir = "BULLISH" if is_up else "BEARISH"
        wrong_dir = "BEARISH" if is_up else "BULLISH"
        # Majority (agent_a + agent_b) is right on up days, wrong on down days; early_warn is ALWAYS right
        maj_dir = actual_dir if is_up else wrong_dir
        ledger.record_predictions(
            [
                _make_pred(agent_id="agent_a", pillar="QUANTITATIVE", symbol="RELIANCE", day=d, horizon="1D",
                           direction=maj_dir, prob=0.70 if maj_dir == "BULLISH" else 0.30, conf=0.75, action="BUY"),
                _make_pred(agent_id="agent_b", pillar="MARKET", symbol="RELIANCE", day=d, horizon="1D",
                           direction=maj_dir, conf=0.72, action="BUY"),
                _make_pred(agent_id="early_warn_agent", pillar="PRICE_ACTION", symbol="RELIANCE", day=d, horizon="1D",
                           direction=actual_dir, conf=0.80, action="ENTER_NOW"),
            ]
        )

    settle_daily_predictions(ledger, eq_df, evaluated_at=datetime(2026, 11, 10, 18, 0, tzinfo=IST))
    engine = SharedLearningEngine(ledger, min_samples=5)
    report = engine.evaluate()

    assert report["total_outcomes"] == 18
    assert report["by_agent"]["early_warn_agent"]["directional_accuracy"] == pytest.approx(1.0)
    assert "STRONG" in report["agent_profiles"]["early_warn_agent"]
    assert "EARLY_WARNING" in report["agent_profiles"]["early_warn_agent"]

    ad = report["agreement_vs_disagreement"]
    assert ad["agreement_count"] == 3
    assert ad["disagreement_count"] == 3
    assert ad["per_agent_disagreement"]["early_warn_agent"]["minority_early_warnings"] == 3
    assert ad["per_agent_disagreement"]["early_warn_agent"]["disagreement_win_rate"] == pytest.approx(1.0)


# ------------------------------------------------------------------ Candle Intelligence Learning Loop Tests
def test_candle_learning_loop_pattern_conditions_and_alignment(tmp_path: Path):
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")

    # Scenario 1: Bearish Engulfing with ELEVATED RVOL, BEARISH 15m trend, BELOW EMA21 -> price drops (Candle right, contradicts Central BULLISH)
    t1 = datetime(2026, 11, 19, 10, 0, tzinfo=IST)
    p1 = AgentPredictionRecord(
        agent_id="candle_timing_agent",
        agent_version="1.0.0",
        pillar="PRICE_ACTION",
        symbol="RELIANCE",
        prediction_timestamp=t1,
        data_cutoff_timestamp=t1,
        observation_date="2026-11-19",
        horizon="INTRADAY_BAR",
        direction="BEARISH",
        action_recommendation="CONTRADICT_CENTRAL",
        market_regime="Bear",
        model_or_strategy_version="candle:1.0.0",
    )
    obs1 = CandleObservationRecord(
        prediction_id=p1.prediction_id,
        symbol="RELIANCE",
        observation_timestamp=t1,
        data_cutoff_timestamp=t1,
        primary_timeframe="15m",
        candle_bias="BEARISH",
        candle_decision="CONTRADICT_CENTRAL",
        central_direction="BULLISH",
        alignment_status="CONTRADICTED",
        patterns=("BEARISH_ENGULFING",),
        rvol=2.1,
        trend_15m="BEARISH",
        market_regime="Bear",
        above_ema_21=False,
        quality_score=0.78,
        reference_price=100.0,
    )

    # Scenario 2: Hammer with NORMAL RVOL, BULLISH 15m trend, ABOVE EMA21 -> price rallies (aligned with Central BULLISH)
    t2 = datetime(2026, 11, 19, 11, 0, tzinfo=IST)
    p2 = AgentPredictionRecord(
        agent_id="candle_timing_agent",
        agent_version="1.0.0",
        pillar="PRICE_ACTION",
        symbol="TCS",
        prediction_timestamp=t2,
        data_cutoff_timestamp=t2,
        observation_date="2026-11-19",
        horizon="INTRADAY_BAR",
        direction="BULLISH",
        action_recommendation="ENTER_NOW",
        market_regime="Weak Bull",
        model_or_strategy_version="candle:1.0.0",
    )
    obs2 = CandleObservationRecord(
        prediction_id=p2.prediction_id,
        symbol="TCS",
        observation_timestamp=t2,
        data_cutoff_timestamp=t2,
        primary_timeframe="15m",
        candle_bias="BULLISH",
        candle_decision="ENTER_NOW",
        central_direction="BULLISH",
        alignment_status="CONFIRMED",
        patterns=("HAMMER",),
        rvol=1.1,
        trend_15m="BULLISH",
        market_regime="Weak Bull",
        above_ema_21=True,
        quality_score=0.81,
        reference_price=100.0,
    )

    ledger.record_predictions([p1, p2])
    ledger.record_candle_observation(obs1)
    ledger.record_candle_observation(obs2)

    bars_drop = pd.DataFrame(
        [
            {"timestamp": t1 + timedelta(minutes=15), "open": 100.0, "high": 100.2, "low": 98.0, "close": 98.2},
            {"timestamp": t1 + timedelta(minutes=30), "open": 98.2, "high": 98.5, "low": 97.0, "close": 97.4},
            {"timestamp": t1 + timedelta(minutes=45), "open": 97.4, "high": 97.8, "low": 96.8, "close": 97.0},
        ]
    )
    bars_rally = pd.DataFrame(
        [
            {"timestamp": t2 + timedelta(minutes=15), "open": 100.0, "high": 101.5, "low": 99.8, "close": 101.2},
            {"timestamp": t2 + timedelta(minutes=30), "open": 101.2, "high": 102.5, "low": 101.0, "close": 102.0},
            {"timestamp": t2 + timedelta(minutes=45), "open": 102.0, "high": 103.2, "low": 101.8, "close": 103.0},
        ]
    )
    settle_intraday_prediction(ledger, p1, bars_drop, evaluated_at=t1 + timedelta(hours=1))
    settle_intraday_prediction(ledger, p2, bars_rally, evaluated_at=t2 + timedelta(hours=1))

    loop = CandleIntelligenceLearningLoop(ledger, min_samples=10)
    res = loop.evaluate()

    assert res["thresholds_auto_modified"] is False
    assert res["settled_candle_observations"] == 2
    assert res["standalone_candle"]["directional_accuracy"] == pytest.approx(1.0)
    assert res["standalone_candle"]["statistical_reliability"] == "INSUFFICIENT_SAMPLE"
    assert "CONTRADICTS_CENTRAL" in res["by_central_alignment"]
    assert "ALIGNED_WITH_CENTRAL" in res["by_central_alignment"]
    assert "BEARISH_ENGULFING|rvol=ELEVATED" in res["by_pattern_rvol"]
    assert "BEARISH_ENGULFING|trend15m=BEARISH" in res["by_pattern_trend_15m"]
    assert "BEARISH_ENGULFING|ema21=BELOW_EMA21" in res["by_pattern_ema21"]
    assert "HAMMER|rvol=NORMAL|trend15m=BULLISH|ema21=ABOVE_EMA21|regime=Weak Bull" in res["by_composite_condition"]
