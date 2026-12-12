"""Dedicated Candle Intelligence Learning Loop (read-only evidence analyzer).

Joins immutable ``CandleObservationRecord`` entries with their settled
``AgentOutcomeRecord``s in ``UnifiedPerformanceLedger`` to test hypotheses about
candle patterns under varying market conditions:
- Relative volume bucket (LOW / NORMAL / ELEVATED / UNKNOWN)
- 15-minute trend context
- Broader market regime
- Position relative to EMA-21 (ABOVE_EMA21 / BELOW_EMA21 / UNKNOWN)
- Standalone Candle Agent vs. Aligned (Candle + Central) vs. Contradicted decisions

Safeguard: Strictly read-only. Never modifies ``CandleTimingAgent`` thresholds or rules.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Optional

from backend.council.learning_engine import compute_metrics_for_outcomes
from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import AgentOutcomeRecord, CandleObservationRecord


def bucket_rvol(rvol: Optional[float]) -> str:
    if rvol is None:
        return "UNKNOWN"
    if rvol < 0.8:
        return "LOW"
    if rvol < 1.5:
        return "NORMAL"
    return "ELEVATED"


def bucket_ema_position(above_ema_21: Optional[bool]) -> str:
    if above_ema_21 is True:
        return "ABOVE_EMA21"
    if above_ema_21 is False:
        return "BELOW_EMA21"
    return "UNKNOWN"


def classify_central_alignment(obs: CandleObservationRecord) -> str:
    if obs.central_direction is None or obs.central_direction == "NEUTRAL":
        return "CENTRAL_NEUTRAL_OR_ABSENT"
    if obs.candle_bias == "NEUTRAL":
        return "CANDLE_NEUTRAL"
    if obs.candle_bias == obs.central_direction:
        return "ALIGNED_WITH_CENTRAL"
    return "CONTRADICTS_CENTRAL"


class CandleIntelligenceLearningLoop:
    """Evaluates Candle Intelligence performance across patterns, contexts, and Central alignment."""

    def __init__(self, ledger: UnifiedPerformanceLedger, *, min_samples: int = 15) -> None:
        self.ledger = ledger
        self.min_samples = min_samples

    def evaluate(self) -> dict[str, Any]:
        preds_by_id = {p.prediction_id: p for p in self.ledger.list_predictions()}
        outcomes_by_pred: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        for o in self.ledger.list_outcomes():
            if o.outcome_status == "MATURED":
                outcomes_by_pred[o.prediction_id].append(o)

        observations = self.ledger.list_candle_observations()

        standalone_outcomes: list[AgentOutcomeRecord] = []
        by_alignment: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_rvol: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_trend_15m: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_regime: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_ema: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_composite_condition: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)

        matched_obs_count = 0
        for obs in observations:
            matched = outcomes_by_pred.get(obs.prediction_id)
            if not matched:
                continue
            matched_obs_count += 1
            align_bucket = classify_central_alignment(obs)
            rvol_b = bucket_rvol(obs.rvol)
            trend_15m_b = str(obs.trend_15m or "UNKNOWN").upper()
            regime_b = str(obs.market_regime or "UNKNOWN")
            ema_b = bucket_ema_position(obs.above_ema_21)
            patterns = obs.patterns if obs.patterns else ("NO_PATTERN",)

            for out in matched:
                standalone_outcomes.append(out)
                by_alignment[align_bucket].append(out)
                for pat in patterns:
                    by_pattern[pat].append(out)
                    by_pattern_rvol[f"{pat}|rvol={rvol_b}"].append(out)
                    by_pattern_trend_15m[f"{pat}|trend15m={trend_15m_b}"].append(out)
                    by_pattern_regime[f"{pat}|regime={regime_b}"].append(out)
                    by_pattern_ema[f"{pat}|ema21={ema_b}"].append(out)
                    composite_key = (
                        f"{pat}|rvol={rvol_b}|trend15m={trend_15m_b}|ema21={ema_b}|regime={regime_b}"
                    )
                    by_composite_condition[composite_key].append(out)

        def _summarize(mapping: dict[str, list[AgentOutcomeRecord]]) -> dict[str, Any]:
            return {
                k: compute_metrics_for_outcomes(
                    k, v, predictions_by_id=preds_by_id, min_samples=self.min_samples
                ).to_dict()
                for k, v in sorted(mapping.items())
            }

        standalone_summary = compute_metrics_for_outcomes(
            "candle_standalone",
            standalone_outcomes,
            predictions_by_id=preds_by_id,
            min_samples=self.min_samples,
        ).to_dict()

        return {
            "total_candle_observations": len(observations),
            "settled_candle_observations": matched_obs_count,
            "min_samples_threshold": self.min_samples,
            "thresholds_auto_modified": False,  # Non-negotiable safeguard
            "standalone_candle": standalone_summary,
            "by_central_alignment": _summarize(by_alignment),
            "by_pattern": _summarize(by_pattern),
            "by_pattern_rvol": _summarize(by_pattern_rvol),
            "by_pattern_trend_15m": _summarize(by_pattern_trend_15m),
            "by_pattern_regime": _summarize(by_pattern_regime),
            "by_pattern_ema21": _summarize(by_pattern_ema),
            "by_composite_condition": _summarize(by_composite_condition),
        }
