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
def classify_market_session(dt: datetime) -> str:
    """Classify an IST timestamp into a standard NSE trading session bucket."""
    dt_ist = dt.astimezone(IST)
    hhmm = dt_ist.hour * 100 + dt_ist.minute
    if hhmm < 915:
        return "PRE_MARKET"
    if hhmm < 1000:
        return "OPENING_0915_1000"
    if hhmm < 1130:
        return "MORNING_1000_1130"
    if hhmm < 1330:
        return "MIDDAY_1130_1330"
    if hhmm < 1445:
        return "AFTERNOON_1330_1445"
    if hhmm <= 1530:
        return "CLOSING_1445_1530"
    return "POST_MARKET"


def _extract_structural_events(structure: Any, primary_tf_analysis: Any) -> tuple[str, ...]:
    events: list[str] = []
    if primary_tf_analysis is not None:
        bstate = getattr(primary_tf_analysis, "breakout_state", None)
        if bstate and str(bstate) not in ("INSIDE_RANGE", "UNAVAILABLE", "NONE"):
            events.append(str(bstate))
    if structure is not None:
        for attr in (
            "breakout_event",
            "pullback_event",
            "reversal_event",
            "vwap_event",
            "ema_cross_event",
            "sr_event",
            "chart_pattern",
            "consolidation_pattern",
            "orb_event",
        ):
            val = getattr(structure, attr, None)
            if val and str(val) not in ("NONE", "UNAVAILABLE", "FORMING", "INSIDE_OR", "ABOVE_VWAP", "BELOW_VWAP"):
                events.append(str(val))
    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[str] = []
    for e in events:
        if e not in seen:
            seen.add(e)
            out.append(e)
    return tuple(out)


def adapt_central_directional_hypothesis(
    hypothesis: Any,
    *,
    prediction_timestamp: Optional[datetime] = None,
    horizon: HorizonName = "INTRADAY_SESSION",
    agent_version: str = "1.0.0",
    record_source: str = "LIVE_PAPER",
    session_type: Optional[str] = None,
    data_references: tuple[str, ...] = ("trader/timing/central_directional_agent.py",),
) -> AgentPredictionRecord:
    """Adapt a ``CentralDirectionalAgent`` ``DirectionalHypothesis`` (read-only).

    If ``record_source == 'SYNTHETIC_BASELINE'``, uses ``agent_id='synthetic_central_baseline'``
    so synthetic baselines can NEVER contaminate genuine ``central_directional_agent`` statistics.
    """
    as_of = _parse_iso_ts(getattr(hypothesis, "as_of_ist", None), prediction_timestamp or datetime.now(IST))
    pred_ts = _to_tz(prediction_timestamp, as_of)
    cutoff_ts = min(as_of, pred_ts)
    symbol = str(getattr(hypothesis, "symbol")).strip().upper()
    raw_dir = getattr(hypothesis, "direction", None)
    if raw_dir is None:
        raw_dir = getattr(hypothesis, "bias", "NEUTRAL")
    direction = _normalize_direction(raw_dir)
    raw_conf = getattr(hypothesis, "confidence", None)
    conf = float(raw_conf) if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool) else None
    regime = getattr(hypothesis, "market_regime", None) or getattr(hypothesis, "regime", None)
    rationale = getattr(hypothesis, "rationale", None)
    if isinstance(rationale, (tuple, list)):
        evidence = tuple(str(r) for r in rationale if r)
    elif rationale:
        evidence = (str(rationale),)
    else:
        evidence = ()

    agent_id = "synthetic_central_baseline" if record_source == "SYNTHETIC_BASELINE" else "central_directional_agent"

    return AgentPredictionRecord(
        agent_id=agent_id,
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
        action_recommendation=f"SYNTHETIC_{direction}" if record_source == "SYNTHETIC_BASELINE" else f"CENTRAL_{direction}",
        supporting_evidence=evidence,
        features_and_indicators={
            "prob_next_day_up": getattr(hypothesis, "prob_next_day_up", None),
            "news_sentiment_score": getattr(hypothesis, "news_sentiment_score", None),
            "regime": regime,
        },
        market_regime=str(regime) if regime is not None else None,
        validity_period_minutes=480,
        data_references=data_references,
        model_or_strategy_version=f"{agent_id}:{agent_version}",
        record_source=record_source,  # type: ignore[arg-type]
        session_type=session_type,
        independent_before_collaboration=True,
    )


def adapt_independent_candle_report(
    report: Any,
    *,
    prediction_timestamp: Optional[datetime] = None,
    horizon: HorizonName = "INTRADAY_BAR",
    market_regime: Optional[str] = None,
    nifty_direction: Optional[DirectionAssessment] = None,
    structure: Any = None,
    record_source: str = "LIVE_PAPER",
    session_type: Optional[str] = None,
    agent_version: str = "1.0.0",
    data_references: tuple[str, ...] = ("trader/timing/candle_intelligence.py",),
) -> tuple[AgentPredictionRecord, CandleObservationRecord]:
    """Adapt a pure ``CandleIntelligenceReport`` BEFORE Central Agent comparison."""
    as_of = _parse_iso_ts(getattr(report, "as_of_ist", None), prediction_timestamp or datetime.now(IST))
    pred_ts = _to_tz(prediction_timestamp, as_of)
    cutoff_ts = min(as_of, pred_ts)
    symbol = str(getattr(report, "symbol")).strip().upper()
    candle_bias = _normalize_direction(getattr(report, "directional_lean", "NEUTRAL"))
    pa_score = getattr(report, "composite_price_action_score", None)
    conf_val = min(1.0, abs(float(pa_score))) if isinstance(pa_score, (int, float)) else None

    primary = getattr(report, "primary", None)
    primary_tf = str(getattr(report, "primary_timeframe", "1h"))
    confirming = getattr(report, "confirming_timeframes", None) or {}
    tfs_avail = [primary_tf] if (primary is not None and getattr(primary, "timeframe_status", "AVAILABLE") == "AVAILABLE") else []
    for tf_name, tf_obj in confirming.items():
        if getattr(tf_obj, "timeframe_status", None) == "AVAILABLE":
            tfs_avail.append(str(tf_name))

    patterns_raw = getattr(primary, "detected_patterns", ()) if primary is not None else ()
    patterns = tuple(str(getattr(p, "value", p)) for p in (patterns_raw or ()))
    structural_events = _extract_structural_events(structure, primary)

    rvol = getattr(primary, "relative_volume_ratio", None) if primary is not None else None
    vwap_pos = getattr(primary, "vwap_position", None) if primary is not None else None
    vwap_dist = getattr(primary, "vwap_distance_pct", None) if primary is not None else None
    ema_align = getattr(primary, "ema_alignment", None) if primary is not None else None
    atr_pct = getattr(primary, "atr_pct", None) if primary is not None else None
    latest = getattr(primary, "latest_candle", None) if primary is not None else None
    ref_price = float(getattr(latest, "close")) if latest is not None and getattr(latest, "close", None) is not None else None
    ema_med = getattr(primary, "ema_medium", None) if primary is not None else None
    above_ema_21 = (ref_price > float(ema_med)) if (ref_price is not None and ema_med is not None) else None
    rsi_14 = getattr(structure, "rsi_14", None) if structure is not None else None

    tf_15m = confirming.get("15m")
    trend_15m = None
    if tf_15m is not None and getattr(tf_15m, "timeframe_status", None) == "AVAILABLE":
        trend_15m = str(getattr(getattr(tf_15m, "directional_lean", None), "value", getattr(tf_15m, "directional_lean", ""))) or None

    evidence = tuple(str(e) for e in (getattr(report, "evidence", ()) or ()))
    session_bucket = classify_market_session(pred_ts)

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
        confidence=conf_val,
        confidence_calibration_status="UNCALIBRATED",
        action_recommendation=f"INDEPENDENT_{candle_bias}",
        supporting_evidence=evidence,
        features_and_indicators={
            "primary_timeframe": primary_tf,
            "timeframes_available": tfs_avail,
            "market_session": session_bucket,
            "patterns": list(patterns),
            "structural_events": list(structural_events),
            "rvol": rvol,
            "vwap_position": vwap_pos,
            "vwap_distance_pct": vwap_dist,
            "ema_alignment": ema_align,
            "rsi_14": rsi_14,
            "atr_pct": atr_pct,
            "trend_15m": trend_15m,
            "above_ema_21": above_ema_21,
            "price_action_score": pa_score,
            "reference_price": ref_price,
        },
        market_regime=market_regime,
        validity_period_minutes=60,
        data_references=data_references,
        model_or_strategy_version=f"candle_intelligence:{agent_version}",
        record_source=record_source,  # type: ignore[arg-type]
        session_type=session_type,
        independent_before_collaboration=True,
    )

    obs_rec = CandleObservationRecord(
        prediction_id=pred_rec.prediction_id,
        symbol=symbol,
        observation_timestamp=pred_ts,
        data_cutoff_timestamp=cutoff_ts,
        primary_timeframe=primary_tf,
        timeframes_available=tuple(tfs_avail),
        market_session=session_bucket,
        candle_bias=candle_bias,
        candle_decision=f"INDEPENDENT_{candle_bias}",
        central_direction=None,
        central_response_decision=None,
        final_execution_decision=None,
        alignment_status=None,
        patterns=patterns,
        structural_events=structural_events,
        rvol=float(rvol) if isinstance(rvol, (int, float)) and not isinstance(rvol, bool) else None,
        vwap_position=str(vwap_pos) if vwap_pos is not None else None,
        vwap_distance_pct=float(vwap_dist) if isinstance(vwap_dist, (int, float)) and not isinstance(vwap_dist, bool) else None,
        ema_alignment=str(ema_align) if ema_align is not None else None,
        rsi_14=float(rsi_14) if isinstance(rsi_14, (int, float)) and not isinstance(rsi_14, bool) else None,
        atr_pct=float(atr_pct) if isinstance(atr_pct, (int, float)) and not isinstance(atr_pct, bool) else None,
        trend_15m=trend_15m,
        nifty_direction=nifty_direction,
        market_regime=market_regime,
        above_ema_21=above_ema_21,
        quality_score=conf_val,
        reference_price=ref_price,
        record_source=record_source,  # type: ignore[arg-type]
    )
    return pred_rec, obs_rec


def adapt_candle_timing_assessment(
    assessment: Any,
    *,
    prediction_timestamp: Optional[datetime] = None,
    horizon: HorizonName = "INTRADAY_BAR",
    market_regime: Optional[str] = None,
    trend_15m: Optional[str] = None,
    above_ema_21: Optional[bool] = None,
    reference_price: Optional[float] = None,
    structure: Any = None,
    nifty_direction: Optional[DirectionAssessment] = None,
    final_execution_decision: Optional[str] = None,
    council_decision_id: Optional[str] = None,
    record_source: str = "LIVE_PAPER",
    session_type: Optional[str] = None,
    agent_version: str = "1.0.0",
    data_references: tuple[str, ...] = ("trader/timing/candle_timing_agent.py",),
) -> tuple[AgentPredictionRecord, CandleObservationRecord]:
    """Adapt a ``CandleTimingAgent`` ``TimingAssessment`` into immutable records.

    Critically preserves the Candle Agent's **independent** ``candle_bias`` without
    overwriting it with Central's direction, and explicitly distinguishes:
    - Independent Candle prediction (``candle_bias``)
    - Candle response to Central Agent (``candle_decision`` / ``central_response_decision``)
    - Final execution / Council decision (``final_execution_decision``)
    """
    as_of = _parse_iso_ts(getattr(assessment, "as_of_ist", None), prediction_timestamp or datetime.now(IST))
    pred_ts = _to_tz(prediction_timestamp, as_of)
    cutoff_ts = min(as_of, pred_ts)
    symbol = str(getattr(assessment, "symbol")).strip().upper()

    # Support both real TimingAssessment.intelligence_report and mock candle_report
    report = getattr(assessment, "intelligence_report", None) or getattr(assessment, "candle_report", None)
    primary = getattr(report, "primary", None) if report is not None else None
    confirming = (getattr(report, "confirming_timeframes", None) or {}) if report is not None else {}

    raw_candle_bias = (
        getattr(assessment, "candle_bias", None)
        or getattr(report, "directional_lean", None)
        or getattr(report, "overall_bias", "NEUTRAL")
    )
    candle_bias = _normalize_direction(raw_candle_bias)

    decision_raw = getattr(assessment, "decision", "NO_TRADE")
    decision_str = str(getattr(decision_raw, "value", decision_raw))

    alignment_raw = getattr(assessment, "alignment_status", None) or getattr(assessment, "alignment", None)
    alignment_str = str(getattr(alignment_raw, "value", alignment_raw)) if alignment_raw is not None else None

    central_dir_raw = getattr(assessment, "central_direction", None)
    if central_dir_raw is None:
        central_hyp = getattr(assessment, "central_hypothesis", None)
        if central_hyp is not None:
            central_dir_raw = getattr(central_hyp, "direction", None) or getattr(central_hyp, "bias", None)
    central_dir = _normalize_direction(central_dir_raw) if central_dir_raw is not None else None

    quality = getattr(assessment, "timing_quality_score", None)
    quality_f = float(quality) if isinstance(quality, (int, float)) and not isinstance(quality, bool) else None

    primary_tf = str(getattr(report, "primary_timeframe", "1h")) if report is not None else "1h"
    tf_statuses = getattr(assessment, "timeframe_statuses", None) or {}
    tfs_avail = tuple(sorted(k for k, v in tf_statuses.items() if str(v).upper() == "AVAILABLE"))
    if not tfs_avail and primary is not None:
        tfs_avail = (primary_tf,)

    patterns_raw = (
        getattr(assessment, "detected_patterns", None)
        or (getattr(primary, "detected_patterns", None) if primary is not None else None)
        or (getattr(report, "detected_patterns", ()) if report is not None else ())
    )
    patterns = tuple(str(getattr(p, "value", p)) for p in (patterns_raw or ()))
    structural_events = _extract_structural_events(structure, primary)

    rvol = getattr(primary, "relative_volume_ratio", None) if primary is not None else None
    if rvol is None and report is not None:
        rvol = getattr(report, "rvol", None)
        if rvol is None:
            tf_map = getattr(report, "timeframe_analyses", None) or {}
            pa = tf_map.get(primary_tf)
            if pa is not None:
                rvol = getattr(pa, "rvol", None)

    vwap_pos = getattr(primary, "vwap_position", None) if primary is not None else None
    vwap_dist = getattr(primary, "vwap_distance_pct", None) if primary is not None else None
    ema_align = getattr(primary, "ema_alignment", None) if primary is not None else None
    atr_pct = getattr(primary, "atr_pct", None) if primary is not None else None
    rsi_14 = getattr(structure, "rsi_14", None) if structure is not None else None

    if trend_15m is None:
        tf_15m = confirming.get("15m")
        if tf_15m is not None and getattr(tf_15m, "timeframe_status", None) == "AVAILABLE":
            trend_15m = str(getattr(getattr(tf_15m, "directional_lean", None), "value", getattr(tf_15m, "directional_lean", ""))) or None

    entry_price = getattr(assessment, "entry_price", None)
    ref_price = reference_price if reference_price is not None else entry_price
    if above_ema_21 is None and primary is not None and ref_price is not None:
        ema_med = getattr(primary, "ema_medium", None)
        if ema_med is not None:
            above_ema_21 = float(ref_price) > float(ema_med)

    stop_loss = getattr(assessment, "invalidation_price", None)
    if stop_loss is None:
        stop_loss = getattr(assessment, "stop_loss", None)
    target_price = getattr(assessment, "target_price", None)
    rr_ratio = getattr(assessment, "risk_reward_ratio", None)

    reasons = getattr(assessment, "rationale", None) or getattr(assessment, "reasons", None) or ()
    evidence = tuple(str(r) for r in reasons)
    session_bucket = classify_market_session(pred_ts)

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
            "timeframes_available": list(tfs_avail),
            "market_session": session_bucket,
            "patterns": list(patterns),
            "structural_events": list(structural_events),
            "rvol": rvol,
            "vwap_position": vwap_pos,
            "vwap_distance_pct": vwap_dist,
            "ema_alignment": ema_align,
            "rsi_14": rsi_14,
            "atr_pct": atr_pct,
            "trend_15m": trend_15m,
            "above_ema_21": above_ema_21,
            "alignment_status": alignment_str,
            "central_direction": central_dir,
            "entry_price": entry_price,
            "stop_loss": stop_loss,
            "target_price": target_price,
            "risk_reward_ratio": rr_ratio,
        },
        market_regime=market_regime,
        validity_period_minutes=60,
        data_references=data_references,
        model_or_strategy_version=f"candle_timing:{agent_version}",
        record_source=record_source,  # type: ignore[arg-type]
        session_type=session_type,
        independent_before_collaboration=True,
    )

    obs_rec = CandleObservationRecord(
        prediction_id=pred_rec.prediction_id,
        symbol=symbol,
        observation_timestamp=pred_ts,
        data_cutoff_timestamp=cutoff_ts,
        primary_timeframe=primary_tf,
        timeframes_available=tfs_avail,
        market_session=session_bucket,
        candle_bias=candle_bias,
        candle_decision=decision_str,
        central_direction=central_dir,
        central_response_decision=decision_str,
        final_execution_decision=final_execution_decision,
        council_decision_id=council_decision_id,
        alignment_status=alignment_str,
        patterns=patterns,
        structural_events=structural_events,
        rvol=float(rvol) if isinstance(rvol, (int, float)) and not isinstance(rvol, bool) else None,
        vwap_position=str(vwap_pos) if vwap_pos is not None else None,
        vwap_distance_pct=float(vwap_dist) if isinstance(vwap_dist, (int, float)) and not isinstance(vwap_dist, bool) else None,
        ema_alignment=str(ema_align) if ema_align is not None else None,
        rsi_14=float(rsi_14) if isinstance(rsi_14, (int, float)) and not isinstance(rsi_14, bool) else None,
        atr_pct=float(atr_pct) if isinstance(atr_pct, (int, float)) and not isinstance(atr_pct, bool) else None,
        trend_15m=trend_15m,
        nifty_direction=nifty_direction,
        market_regime=market_regime,
        above_ema_21=above_ema_21,
        quality_score=max(0.0, min(1.0, quality_f)) if quality_f is not None else None,
        reference_price=float(ref_price) if isinstance(ref_price, (int, float)) and not isinstance(ref_price, bool) else None,
        stop_loss=float(stop_loss) if isinstance(stop_loss, (int, float)) and not isinstance(stop_loss, bool) else None,
        target_price=float(target_price) if isinstance(target_price, (int, float)) and not isinstance(target_price, bool) else None,
        risk_reward_ratio=float(rr_ratio) if isinstance(rr_ratio, (int, float)) and not isinstance(rr_ratio, bool) else None,
        record_source=record_source,  # type: ignore[arg-type]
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
