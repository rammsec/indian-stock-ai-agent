"""Bridge connecting CandleTimingAgent, CentralDirectionalAgent, and the Unified Ledger.

Guarantees strict chronological & cognitive separation:
1. Independent Candle assessment (``CandleIntelligenceReport``) is recorded BEFORE
   comparing with or reacting to ``CentralDirectionalAgent``.
2. Central Directional Agent's independent hypothesis is recorded separately.
3. Candle's response to Central (``TimingAssessment`` / ``LifecycleAssessment``) and
   final execution / shadow Council decision are recorded without ever overwriting
   the original independent prediction.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from backend.council.adapters import (
    adapt_candle_timing_assessment,
    adapt_central_directional_hypothesis,
    adapt_independent_candle_report,
)
from backend.council.council import BharatAlphaIntelligenceCouncil, CouncilDeliberationResult
from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import (
    AgentPredictionRecord,
    CandleObservationRecord,
    DirectionAssessment,
    HorizonName,
)


@dataclass(frozen=True)
class BridgedEvaluationRecords:
    """Immutable audit bundle returned after bridging a live/replay Candle evaluation."""

    independent_candle_prediction: AgentPredictionRecord
    candle_observation: CandleObservationRecord
    central_prediction: Optional[AgentPredictionRecord] = None
    council_result: Optional[CouncilDeliberationResult] = None


class CandleLedgerBridge:
    """Non-invasive bridge wiring CandleTimingAgent & sessions into UnifiedPerformanceLedger."""

    def __init__(
        self,
        ledger: UnifiedPerformanceLedger,
        *,
        council: Optional[BharatAlphaIntelligenceCouncil] = None,
        default_horizon: HorizonName = "INTRADAY_BAR",
    ) -> None:
        self.ledger = ledger
        self.council = council
        self.default_horizon = default_horizon

    def make_pre_central_hook(
        self,
        *,
        horizon: Optional[HorizonName] = None,
        market_regime: Optional[str] = None,
        nifty_direction: Optional[DirectionAssessment] = None,
        record_observation: bool = False,
    ):
        """Return a callback suitable for ``CandleTimingAgent(on_independent_report=...)``.

        Records the pure independent ``AgentPredictionRecord`` to the ledger BEFORE
        ``CandleTimingAgent`` compares it against ``DirectionalHypothesis``.
        """
        h = horizon or self.default_horizon

        def _hook(report: Any) -> None:
            pred, obs = adapt_independent_candle_report(
                report,
                horizon=h,
                market_regime=market_regime,
                nifty_direction=nifty_direction,
            )
            self.ledger.record_prediction(pred)
            if record_observation:
                self.ledger.record_candle_observation(obs)

        return _hook

    def record_session_evaluation(
        self,
        *,
        timing_assessment: Any,
        central_hypothesis: Any = None,
        structure: Any = None,
        gate_outcome: Any = None,
        extra_predictions: Optional[list[AgentPredictionRecord]] = None,
        horizon: Optional[HorizonName] = None,
        market_regime: Optional[str] = None,
        nifty_direction: Optional[DirectionAssessment] = None,
        convene_council: bool = True,
        has_open_position: bool = False,
        prediction_timestamp: Optional[datetime] = None,
    ) -> BridgedEvaluationRecords:
        """Persist independent Central + Candle records, observation context, and optional shadow Council decision."""
        h = horizon or self.default_horizon
        regime = market_regime
        if regime is None and central_hypothesis is not None:
            regime = getattr(central_hypothesis, "market_regime", None) or getattr(central_hypothesis, "regime", None)

        final_exec_str: Optional[str] = None
        if gate_outcome is not None:
            approved = getattr(gate_outcome, "approved", None)
            if approved is True:
                final_exec_str = "GATE_APPROVED"
            elif approved is False:
                final_exec_str = "GATE_REJECTED"

        central_pred: Optional[AgentPredictionRecord] = None
        if central_hypothesis is not None:
            central_pred = adapt_central_directional_hypothesis(
                central_hypothesis,
                prediction_timestamp=prediction_timestamp,
                horizon=h,
            )
            central_pred, _ = self.ledger.record_prediction(central_pred)

        candle_pred, candle_obs = adapt_candle_timing_assessment(
            timing_assessment,
            prediction_timestamp=prediction_timestamp,
            horizon=h,
            market_regime=str(regime) if regime is not None else None,
            structure=structure,
            nifty_direction=nifty_direction,
            final_execution_decision=final_exec_str,
        )
        # Note: if pre-central hook already recorded the independent prediction at the exact
        # same (agent_id, version, symbol, ts, horizon), preserve that original immutable record!
        existing = self.ledger.get_prediction(candle_pred.prediction_id)
        if existing is not None:
            stored_candle_pred = existing
            # Link observation to the immutable original prediction_id
            candle_obs = candle_obs.model_copy(
                update={"prediction_id": existing.prediction_id, "observation_id": "", "content_hash": ""}
            )
            candle_obs = CandleObservationRecord.model_validate(candle_obs.model_dump(exclude={"observation_id", "content_hash"}))
        else:
            stored_candle_pred, _ = self.ledger.record_prediction(candle_pred)

        council_res: Optional[CouncilDeliberationResult] = None
        if convene_council and self.council is not None:
            inputs: list[AgentPredictionRecord] = [stored_candle_pred]
            if central_pred is not None:
                inputs.append(central_pred)
            if extra_predictions:
                inputs.extend(extra_predictions)
            council_res = self.council.deliberate(
                symbol=stored_candle_pred.symbol,
                horizon=h,
                independent_predictions=inputs,
                decision_timestamp=stored_candle_pred.prediction_timestamp,
                has_open_position=has_open_position,
            )
            # Attach council_decision_id onto the observation record (without mutating prediction)
            candle_obs = CandleObservationRecord.model_validate(
                {
                    **candle_obs.model_dump(exclude={"observation_id", "content_hash"}),
                    "council_decision_id": council_res.decision.decision_id,
                    "final_execution_decision": final_exec_str or council_res.decision.action,
                }
            )

        stored_obs, _ = self.ledger.record_candle_observation(candle_obs)

        return BridgedEvaluationRecords(
            independent_candle_prediction=stored_candle_pred,
            candle_observation=stored_obs,
            central_prediction=central_pred,
            council_result=council_res,
        )
