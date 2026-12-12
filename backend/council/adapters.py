"""Read-only adapters bridging existing BharatAlpha agents into the Unified Performance Ledger.

Design principles:
- Strictly READ-ONLY: never modifies existing agent thresholds, prompts, or outputs.
- Zero circular imports: ``trader/`` objects (``DirectionalHypothesis``,
  ``TimingAssessment``, ``MarketIntelligenceMessage``, ``MicrostructureMessage``,
  ``RiskEvaluationResult``) are adapted via structural/duck-typed attribute access.
- Every adapter emits immutable ``AgentPredictionRecord``s with
  ``independent_before_collaboration=True`` and verified ``data_cutoff_timestamp <= prediction_timestamp``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import (
    AgentPredictionRecord,
    CandleObservationRecord,
    DirectionAssessment,
    HorizonName,
)
from backend.phase6.agents_base import EvidencePackage
from backend.phase6.contracts import RiskAssessment
from backend.phase6.risk import assess_dimensions, deterministic_verdict

IST = ZoneInfo("Asia/Kolkata")


def _to_tz(dt: Optional[datetime], fallback: datetime) -> datetime:
    if dt is None:
        return fallback
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt


def _parse_iso_ts(val: Any, fallback: datetime) -> datetime:
    if isinstance(val, datetime):
        return _to_tz(val, fallback)
    if isinstance(val, str) and val.strip():
        txt = val.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(txt)
            return _to_tz(dt, fallback)
        except ValueError:
            pass
    return fallback


def _prob_to_direction(prob: float, bull_th: float = 0.55, bear_th: float = 0.45) -> DirectionAssessment:
    if prob >= bull_th:
        return "BULLISH"
    if prob <= bear_th:
        return "BEARISH"
    return "NEUTRAL"


def _normalize_direction(raw: Any) -> DirectionAssessment:
    txt = str(getattr(raw, "value", raw) or "").strip().upper()
    if txt in ("BULLISH", "BUY", "BUY_BULLISH", "UP", "LONG", "POSITIVE", "STRONG BUY", "BUY / ACCUMULATE"):
        return "BULLISH"
    if txt in ("BEARISH", "SELL", "SELL_BEARISH", "DOWN", "SHORT", "NEGATIVE", "REDUCE / SELL", "AVOID / SHORT"):
        return "BEARISH"
    return "NEUTRAL"


# ------------------------------------------------------------------ Pillar A: Quantitative
def adapt_quant_prediction_payload(
    payload: dict[str, Any],
    *,
    prediction_timestamp: datetime,
    data_cutoff_timestamp: Optional[datetime] = None,
    market_regime: Optional[str] = None,
    data_references: tuple[str, ...] = ("data/predictions/latest_predictions.json",),
) -> list[AgentPredictionRecord]:
    """Adapt a ``BharatAlphaQuantEnsemble`` prediction dict into 1D/5D/10D records.

    Enforces strict horizon isolation: a horizon record is emitted ONLY when that
    horizon's probability or expected return is actually present.
    """
    symbol = str(payload.get("symbol", "")).strip().upper()
    if not symbol:
        raise ValueError("Quant payload missing symbol")

    pred_ts = _to_tz(prediction_timestamp, prediction_timestamp)
    cutoff_ts = min(_to_tz(data_cutoff_timestamp, pred_ts), pred_ts)
    obs_date = str(payload.get("observation_date") or pred_ts.astimezone(IST).date().isoformat())[:10]
    model_name = str(payload.get("model_name") or "ml_ensemble")
    model_ver = str(payload.get("model_version") or "3.2.0")
    regime = market_regime or payload.get("market_regime")

    raw_conf = payload.get("confidence_score")
    conf: Optional[float] = None
    if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool):
        conf = max(0.0, min(1.0, float(raw_conf) / 100.0 if float(raw_conf) > 1.0 else float(raw_conf)))

    evidence_lines: list[str] = []
    for key in ("top_bullish_drivers", "top_bearish_drivers"):
        drivers = payload.get(key) or []
        if isinstance(drivers, list):
            for item in drivers[:3]:
                if isinstance(item, dict) and item.get("feature"):
                    evidence_lines.append(f"{key}:{item['feature']}={item.get('contribution')}")

    horizon_specs: list[tuple[HorizonName, str, str, int]] = [
        ("1D", "prob_next_day_up", "expected_next_day_return_pct", 1440),
        ("5D", "prob_5d_up", "expected_5d_return_pct", 7200),
        ("10D", "prob_10d_up", "expected_10d_return_pct", 14400),
    ]

    records: list[AgentPredictionRecord] = []
    for horizon, prob_key, ret_key, validity_min in horizon_specs:
        prob_val = payload.get(prob_key)
        ret_val = payload.get(ret_key)
        prob = float(prob_val) if isinstance(prob_val, (int, float)) and not isinstance(prob_val, bool) else None
        exp_ret = float(ret_val) if isinstance(ret_val, (int, float)) and not isinstance(ret_val, bool) else None
        if prob is None and exp_ret is None:
            continue

        if prob is not None:
            direction = _prob_to_direction(prob)
        else:
            direction = "BULLISH" if (exp_ret or 0.0) > 0.25 else "BEARISH" if (exp_ret or 0.0) < -0.25 else "NEUTRAL"

        records.append(
            AgentPredictionRecord(
                agent_id=f"quant_{model_name}",
                agent_version=model_ver,
                pillar="QUANTITATIVE",
                symbol=symbol,
                prediction_timestamp=pred_ts,
                data_cutoff_timestamp=cutoff_ts,
                observation_date=obs_date,
                horizon=horizon,
                direction=direction,
                probability=prob,
                confidence=conf,
                confidence_calibration_status="PLATT_CALIBRATED" if prob is not None else "UNCALIBRATED",
                expected_return_pct=exp_ret,
                action_recommendation=payload.get("action") or payload.get("recommended_action"),
                supporting_evidence=tuple(evidence_lines),
                features_and_indicators={
                    "prob_key": prob_key,
                    "probability": prob,
                    "expected_return_pct": exp_ret,
                    "downside_risk_mae_pct": payload.get("downside_risk_mae_pct"),
                    "expected_upside_mfe_pct": payload.get("expected_upside_mfe_pct"),
                    "model_agreement_score": payload.get("model_agreement_score"),
                },
                market_regime=str(regime) if regime is not None else None,
                validity_period_minutes=validity_min,
                data_references=data_references,
                model_or_strategy_version=f"{model_name}:{model_ver}",
                independent_before_collaboration=True,
            )
        )
    return records


# ------------------------------------------------------------------ Pillar B: Price Action
def adapt_central_directional_hypothesis(
    hypothesis: Any,
    *,
    prediction_timestamp: Optional[datetime] = None,
    horizon: HorizonName = "INTRADAY_SESSION",
    agent_version: str = "1.0.0",
    data_references: tuple[str, ...] = ("trader/timing/central_directional_agent.py",),
) -> AgentPredictionRecord:
    """Adapt a ``CentralDirectionalAgent`` ``DirectionalHypothesis`` (read-only)."""
    as_of = _parse_iso_ts(getattr(hypothesis, "as_of_ist", None), prediction_timestamp or datetime.now(IST))
    pred_ts = _to_tz(prediction_timestamp, as_of)
    cutoff_ts = min(as_of, pred_ts)
    symbol = str(getattr(hypothesis, "symbol")).strip().upper()
    direction = _normalize_direction(getattr(hypothesis, "bias", "NEUTRAL"))
    raw_conf = getattr(hypothesis, "confidence", None)
    conf = float(raw_conf) if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool) else None
    regime = getattr(hypothesis, "regime", None)
    rationale = getattr(hypothesis, "rationale", None)
    evidence = (str(rationale),) if rationale else ()

    return AgentPredictionRecord(
        agent_id="central_directional_agent",
        agent_version=agent_version,
        pillar="PRICE_ACTION",
        symbol=symbol,
        prediction_timestamp=pred_ts,
        data_cutoff_timestamp=cutoff_ts,
        observation_date=pred_ts.astimezone(IST).date().isoformat(),
        horizon=horizon,
        direction=direction,
        probability=None,
        confidence=max(0.0, min(1.0, conf)) if conf is not None else None,
        confidence_calibration_status=str(
            getattr(hypothesis, "confidence_calibration_status", "UNCALIBRATED")
        ),
        expected_return_pct=getattr(hypothesis, "expected_next_day_return_pct", None),
        action_recommendation=f"CENTRAL_{direction}",
        supporting_evidence=evidence,
        features_and_indicators={
            "prob_next_day_up": getattr(hypothesis, "prob_next_day_up", None),
            "news_sentiment_score": getattr(hypothesis, "news_sentiment_score", None),
            "regime": regime,
        },
        market_regime=str(regime) if regime is not None else None,
        validity_period_minutes=480,
        data_references=data_references,
        model_or_strategy_version=f"central_directional:{agent_version}",
        independent_before_collaboration=True,
    )


def adapt_candle_timing_assessment(
    assessment: Any,
    *,
    prediction_timestamp: Optional[datetime] = None,
    horizon: HorizonName = "INTRADAY_BAR",
    market_regime: Optional[str] = None,
    trend_15m: Optional[str] = None,
    above_ema_21: Optional[bool] = None,
    reference_price: Optional[float] = None,
    agent_version: str = "1.0.0",
    data_references: tuple[str, ...] = ("trader/timing/candle_timing_agent.py",),
) -> tuple[AgentPredictionRecord, CandleObservationRecord]:
    """Adapt a ``CandleTimingAgent`` ``TimingAssessment`` into immutable records.

    Critically preserves the Candle Agent's **independent** ``candle_bias`` without
    overwriting it with Central's direction, and captures a ``CandleObservationRecord``
    for the Phase 2 Candle Intelligence Learning Loop.
    """
    as_of = _parse_iso_ts(getattr(assessment, "as_of_ist", None), prediction_timestamp or datetime.now(IST))
    pred_ts = _to_tz(prediction_timestamp, as_of)
    cutoff_ts = min(as_of, pred_ts)
    symbol = str(getattr(assessment, "symbol")).strip().upper()

    report = getattr(assessment, "candle_report", None)
    raw_candle_bias = getattr(assessment, "candle_bias", None) or getattr(report, "overall_bias", "NEUTRAL")
    candle_bias = _normalize_direction(raw_candle_bias)

    decision_raw = getattr(assessment, "decision", "NO_TRADE")
    decision_str = str(getattr(decision_raw, "value", decision_raw))
    alignment_raw = getattr(assessment, "alignment", None)
    alignment_str = str(getattr(alignment_raw, "value", alignment_raw)) if alignment_raw is not None else None

    central_hyp = getattr(assessment, "central_hypothesis", None)
    central_dir = _normalize_direction(getattr(central_hyp, "bias")) if central_hyp is not None else None

    quality = getattr(assessment, "timing_quality_score", None)
    quality_f = float(quality) if isinstance(quality, (int, float)) and not isinstance(quality, bool) else None

    primary_tf = str(getattr(report, "primary_timeframe", "1h")) if report is not None else "1h"
    patterns_raw = getattr(report, "detected_patterns", ()) if report is not None else ()
    patterns = tuple(str(getattr(p, "value", p)) for p in (patterns_raw or ()))
    rvol = getattr(report, "rvol", None) if report is not None else None
    if rvol is None and report is not None:
        tf_map = getattr(report, "timeframe_analyses", None) or {}
        primary_analysis = tf_map.get(primary_tf)
        if primary_analysis is not None:
            rvol = getattr(primary_analysis, "rvol", None)

    reasons = getattr(assessment, "reasons", None) or ()
    evidence = tuple(str(r) for r in reasons)

    pred_rec = AgentPredictionRecord(
        agent_id="candle_timing_agent",
        agent_version=agent_version,
        pillar="PRICE_ACTION",
        symbol=symbol,
        prediction_timestamp=pred_ts,
        data_cutoff_timestamp=cutoff_ts,
        observation_date=pred_ts.astimezone(IST).date().isoformat(),
        horizon=horizon,
        direction=candle_bias,
        probability=None,
        confidence=max(0.0, min(1.0, quality_f)) if quality_f is not None else None,
        confidence_calibration_status="UNCALIBRATED",
        action_recommendation=decision_str,
        supporting_evidence=evidence,
        features_and_indicators={
            "primary_timeframe": primary_tf,
            "patterns": list(patterns),
            "rvol": rvol,
            "trend_15m": trend_15m,
            "above_ema_21": above_ema_21,
            "alignment_status": alignment_str,
            "central_direction": central_dir,
            "entry_price": getattr(assessment, "entry_price", None),
            "stop_loss": getattr(assessment, "stop_loss", None),
            "target_price": getattr(assessment, "target_price", None),
        },
        market_regime=market_regime,
        validity_period_minutes=60,
        data_references=data_references,
        model_or_strategy_version=f"candle_timing:{agent_version}",
        independent_before_collaboration=True,
    )

    obs_rec = CandleObservationRecord(
        prediction_id=pred_rec.prediction_id,
        symbol=symbol,
        observation_timestamp=pred_ts,
        data_cutoff_timestamp=cutoff_ts,
        primary_timeframe=primary_tf,
        candle_bias=candle_bias,
        candle_decision=decision_str,
        central_direction=central_dir,
        alignment_status=alignment_str,
        patterns=patterns,
        rvol=float(rvol) if isinstance(rvol, (int, float)) and not isinstance(rvol, bool) else None,
        trend_15m=trend_15m,
        market_regime=market_regime,
        above_ema_21=above_ema_21,
        quality_score=max(0.0, min(1.0, quality_f)) if quality_f is not None else None,
        reference_price=reference_price if reference_price is not None else getattr(assessment, "entry_price", None),
    )
    return pred_rec, obs_rec


# ------------------------------------------------------------------ Pillar C: Market Intelligence
def adapt_market_intelligence_from_evidence(
    pkg: EvidencePackage,
    *,
    horizon: HorizonName = "1D",
    agent_version: str = "1.0.0",
) -> AgentPredictionRecord:
    """Derive an independent Market Intelligence record from a frozen Phase 6 EvidencePackage."""
    reg = pkg.data.get("market_regime") if isinstance(pkg.data.get("market_regime"), dict) else {}
    news = pkg.data.get("news") if isinstance(pkg.data.get("news"), dict) else {}
    events = news.get("events") if isinstance(news.get("events"), list) else []

    regime_label = str(reg.get("regime") or reg.get("label") or "UNKNOWN")
    vix = reg.get("india_vix_close") if reg.get("india_vix_close") is not None else reg.get("vix")

    pos_events = sum(1 for e in events if isinstance(e, dict) and str(e.get("sentiment", "")).upper() == "POSITIVE")
    neg_events = sum(1 for e in events if isinstance(e, dict) and str(e.get("sentiment", "")).upper() == "NEGATIVE")

    score = 0
    reg_upper = regime_label.upper()
    if "BULL" in reg_upper:
        score += 1
    elif "BEAR" in reg_upper or "CRISIS" in reg_upper:
        score -= 1
    if pos_events > neg_events:
        score += 1
    elif neg_events > pos_events:
        score -= 1

    direction: DirectionAssessment = "BULLISH" if score > 0 else "BEARISH" if score < 0 else "NEUTRAL"
    refs = tuple(ref.source_id for ref in pkg.evidence if ref.source_id.startswith(("market_regime:", "news:")))

    return AgentPredictionRecord(
        agent_id="market_intelligence_phase5",
        agent_version=agent_version,
        pillar="MARKET",
        symbol=pkg.symbol,
        prediction_timestamp=pkg.analysis_timestamp,
        data_cutoff_timestamp=pkg.data_cutoff_timestamp,
        observation_date=pkg.as_of,
        horizon=horizon,
        direction=direction,
        probability=None,
        confidence=None,
        confidence_calibration_status="UNCALIBRATED",
        action_recommendation=f"MARKET_{direction}",
        supporting_evidence=(
            f"regime={regime_label}",
            f"vix={vix}",
            f"news_events_pos={pos_events},neg={neg_events},total={len(events)}",
        ),
        features_and_indicators={
            "regime": regime_label,
            "india_vix_close": vix,
            "positive_events": pos_events,
            "negative_events": neg_events,
            "total_events": len(events),
        },
        market_regime=regime_label,
        validity_period_minutes=1440,
        data_references=refs or ("docs/data/regime.json", "data/predictions/structured_events.parquet"),
        model_or_strategy_version=f"market_intel_phase5:{agent_version}",
        independent_before_collaboration=True,
    )


def adapt_intraday_market_message(
    msg: Any,
    *,
    horizon: HorizonName = "INTRADAY_SESSION",
    agent_version: str = "1.0.0",
) -> AgentPredictionRecord:
    """Adapt ``trader.agents.contracts.MarketIntelligenceMessage`` (read-only)."""
    ts = _parse_iso_ts(getattr(msg, "timestamp", None), datetime.now(IST))
    direction = _normalize_direction(getattr(msg, "market_direction", "NEUTRAL"))
    vix_regime = getattr(msg, "vix_regime", None)
    return AgentPredictionRecord(
        agent_id="intraday_market_intelligence",
        agent_version=agent_version,
        pillar="MARKET",
        symbol=str(getattr(msg, "symbol", "NIFTY50") or "NIFTY50").upper(),
        prediction_timestamp=ts,
        data_cutoff_timestamp=ts,
        observation_date=ts.astimezone(IST).date().isoformat(),
        horizon=horizon,
        direction=direction,
        probability=None,
        confidence=None,
        confidence_calibration_status="UNCALIBRATED",
        action_recommendation=f"MARKET_{direction}",
        supporting_evidence=(f"vix_regime={vix_regime}",),
        features_and_indicators={
            "vix_regime": vix_regime,
            "india_vix": getattr(msg, "india_vix", None),
            "nifty_change_pct": getattr(msg, "nifty_change_pct", None),
        },
        market_regime=str(vix_regime) if vix_regime is not None else None,
        validity_period_minutes=60,
        data_references=("trader/agents/market_intelligence.py",),
        model_or_strategy_version=f"intraday_market_intel:{agent_version}",
        independent_before_collaboration=True,
    )


# ------------------------------------------------------------------ Pillar D: Execution Intelligence
def adapt_microstructure_message(
    msg: Any,
    *,
    horizon: HorizonName = "INTRADAY_BAR",
    market_regime: Optional[str] = None,
    agent_version: str = "1.0.0",
) -> AgentPredictionRecord:
    """Adapt ``trader.agents.contracts.MicrostructureMessage`` into Execution Intelligence record."""
    ts = _parse_iso_ts(getattr(msg, "timestamp", None), datetime.now(IST))
    symbol = str(getattr(msg, "symbol")).strip().upper()
    feasibility = str(getattr(msg, "execution_feasibility", "CAUTION")).upper()
    spread_bps = getattr(msg, "spread_bps", None)
    liquidity_tier = getattr(msg, "liquidity_tier", None)

    return AgentPredictionRecord(
        agent_id="execution_microstructure",
        agent_version=agent_version,
        pillar="EXECUTION",
        symbol=symbol,
        prediction_timestamp=ts,
        data_cutoff_timestamp=ts,
        observation_date=ts.astimezone(IST).date().isoformat(),
        horizon=horizon,
        direction="NEUTRAL",
        probability=None,
        confidence=None,
        confidence_calibration_status="UNCALIBRATED",
        action_recommendation=feasibility,
        supporting_evidence=(
            f"feasibility={feasibility}",
            f"liquidity_tier={liquidity_tier}",
            f"spread_bps={spread_bps}",
        ),
        features_and_indicators={
            "execution_feasibility": feasibility,
            "liquidity_tier": liquidity_tier,
            "spread_bps": spread_bps,
            "traded_volume_20m": getattr(msg, "traded_volume_20m", None),
        },
        market_regime=market_regime,
        validity_period_minutes=15,
        data_references=("trader/agents/microstructure_agent.py",),
        model_or_strategy_version=f"microstructure:{agent_version}",
        independent_before_collaboration=True,
    )


def adapt_execution_from_evidence(
    pkg: EvidencePackage,
    *,
    horizon: HorizonName = "1D",
    agent_version: str = "1.0.0",
) -> AgentPredictionRecord:
    """Derive a daily Execution Intelligence record from a frozen EvidencePackage."""
    pr = pkg.data.get("price_risk") if isinstance(pkg.data.get("price_risk"), dict) else {}
    reg = pkg.data.get("market_regime") if isinstance(pkg.data.get("market_regime"), dict) else {}
    turnover_cr = pr.get("avg_daily_value_cr") if pr.get("avg_daily_value_cr") is not None else pr.get("avg_daily_turnover_cr")
    amihud = pr.get("amihud")

    if turnover_cr is None:
        feasibility = "CAUTION"
    elif float(turnover_cr) >= 25.0:
        feasibility = "PASS"
    elif float(turnover_cr) >= 5.0:
        feasibility = "CAUTION"
    else:
        feasibility = "REJECT"

    return AgentPredictionRecord(
        agent_id="execution_daily_liquidity",
        agent_version=agent_version,
        pillar="EXECUTION",
        symbol=pkg.symbol,
        prediction_timestamp=pkg.analysis_timestamp,
        data_cutoff_timestamp=pkg.data_cutoff_timestamp,
        observation_date=pkg.as_of,
        horizon=horizon,
        direction="NEUTRAL",
        probability=None,
        confidence=None,
        confidence_calibration_status="UNCALIBRATED",
        action_recommendation=feasibility,
        supporting_evidence=(
            f"avg_daily_value_cr={turnover_cr}",
            f"amihud={amihud}",
            f"feasibility={feasibility}",
        ),
        features_and_indicators={
            "avg_daily_value_cr": turnover_cr,
            "amihud": amihud,
            "execution_feasibility": feasibility,
        },
        market_regime=str(reg.get("regime") or reg.get("label")) if (reg.get("regime") or reg.get("label")) else None,
        validity_period_minutes=1440,
        data_references=("data/processed/equities_daily.parquet",),
        model_or_strategy_version=f"execution_daily:{agent_version}",
        independent_before_collaboration=True,
    )


# ------------------------------------------------------------------ Pillar E: Risk Intelligence
def adapt_phase6_risk_assessment(
    assessment: RiskAssessment,
    *,
    horizon: HorizonName = "1D",
    market_regime: Optional[str] = None,
) -> AgentPredictionRecord:
    """Adapt a Phase 6 ``RiskAssessment`` into an immutable Risk Intelligence record."""
    return AgentPredictionRecord(
        agent_id="risk_manager_phase6",
        agent_version=assessment.agent_version,
        pillar="RISK",
        symbol=assessment.symbol,
        prediction_timestamp=assessment.analysis_timestamp,
        data_cutoff_timestamp=assessment.data_cutoff_timestamp,
        observation_date=assessment.analysis_timestamp.astimezone(IST).date().isoformat(),
        horizon=horizon,
        direction="NEUTRAL",
        probability=None,
        confidence=assessment.confidence,
        confidence_calibration_status="UNCALIBRATED",
        action_recommendation=assessment.verdict,
        supporting_evidence=tuple(assessment.rejection_reasons or assessment.findings[:4]),
        features_and_indicators={
            "verdict": assessment.verdict,
            "downside_risk": assessment.downside_risk.level,
            "volatility_risk": assessment.volatility_risk.level,
            "liquidity_risk": assessment.liquidity_risk.level,
            "concentration_risk": assessment.concentration_risk.level,
            "event_risk": assessment.event_risk.level,
            "drawdown_risk": assessment.drawdown_risk.level,
            "risk_reward": assessment.risk_reward.level,
        },
        market_regime=market_regime,
        validity_period_minutes=1440,
        data_references=tuple(r.source_id for r in assessment.evidence_refs[:8]),
        model_or_strategy_version=f"{assessment.agent_name}:{assessment.agent_version}",
        independent_before_collaboration=True,
    )


def adapt_deterministic_risk_from_evidence(
    pkg: EvidencePackage,
    *,
    horizon: HorizonName = "1D",
    agent_version: str = "1.0.0",
) -> AgentPredictionRecord:
    """Compute a 100% deterministic (zero-LLM) Risk Intelligence record from EvidencePackage."""
    dims = assess_dimensions(pkg.data, pkg.quantitative_predictions)
    pr_present = isinstance(pkg.data.get("price_risk"), dict) and bool(pkg.data["price_risk"])
    verdict, reasons = deterministic_verdict(dims, pkg.quantitative_predictions, pr_present)
    reg = pkg.data.get("market_regime") if isinstance(pkg.data.get("market_regime"), dict) else {}
    known = sum(1 for d in dims.values() if d.level != "UNKNOWN")

    return AgentPredictionRecord(
        agent_id="risk_manager_deterministic",
        agent_version=agent_version,
        pillar="RISK",
        symbol=pkg.symbol,
        prediction_timestamp=pkg.analysis_timestamp,
        data_cutoff_timestamp=pkg.data_cutoff_timestamp,
        observation_date=pkg.as_of,
        horizon=horizon,
        direction="NEUTRAL",
        probability=None,
        confidence=known / len(dims),
        confidence_calibration_status="UNCALIBRATED",
        action_recommendation=verdict,
        supporting_evidence=tuple(reasons) if reasons else tuple(f"{k}={d.level}" for k, d in dims.items()),
        features_and_indicators={
            "verdict": verdict,
            "known_dimensions": known,
            "dimensions": {k: d.level for k, d in dims.items()},
        },
        market_regime=str(reg.get("regime") or reg.get("label")) if (reg.get("regime") or reg.get("label")) else None,
        validity_period_minutes=1440,
        data_references=("backend/phase6/risk.py",),
        model_or_strategy_version=f"risk_deterministic:{agent_version}",
        independent_before_collaboration=True,
    )


# ------------------------------------------------------------------ Unified Collector
def collect_and_record_from_evidence(
    pkg: EvidencePackage,
    ledger: UnifiedPerformanceLedger,
    *,
    horizon: HorizonName = "1D",
) -> list[AgentPredictionRecord]:
    """Collect independent predictions across available daily pillars and persist FIRST.

    Records Quantitative, Market, Execution, and Deterministic Risk assessments into
    ``ledger`` before any Council collaboration occurs.
    """
    records: list[AgentPredictionRecord] = []
    reg = pkg.data.get("market_regime") if isinstance(pkg.data.get("market_regime"), dict) else {}
    regime_label = str(reg.get("regime") or reg.get("label")) if (reg.get("regime") or reg.get("label")) else None

    if pkg.quantitative_predictions:
        quant_payload = dict(pkg.quantitative_predictions)
        quant_payload.setdefault("symbol", pkg.symbol)
        quant_payload.setdefault("observation_date", pkg.as_of)
        records.extend(
            adapt_quant_prediction_payload(
                quant_payload,
                prediction_timestamp=pkg.analysis_timestamp,
                data_cutoff_timestamp=pkg.data_cutoff_timestamp,
                market_regime=regime_label,
            )
        )

    records.append(adapt_market_intelligence_from_evidence(pkg, horizon=horizon))
    records.append(adapt_execution_from_evidence(pkg, horizon=horizon))
    records.append(adapt_deterministic_risk_from_evidence(pkg, horizon=horizon))

    recorded = ledger.record_predictions(records)
    return [rec for rec, _ in recorded]
