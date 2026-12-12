"""BharatAlpha Intelligence Council — Structured Debate, Bull/Bear Challenge & Risk Veto.

Workflow (enforced in code):
1. Every participating agent's independent ``AgentPredictionRecord`` MUST be recorded
   in ``UnifiedPerformanceLedger`` BEFORE collaboration starts (never overwritten).
2. The Council inspects agreements, disagreements, missing pillars, and evidence.
3. Bull and Bear challenge cases are constructed deterministically from the immutable
   independent predictions (with optional Phase 6 LLM enrichment when supplied).
4. Final recommendation (``BUY``, ``HOLD``, ``WAIT``, ``NO TRADE``, ``EXIT``) is
   produced without forcing consensus:
   - Risk Management has **absolute veto authority** (never overridden by consensus).
   - Execution ``REJECT`` blocks new entries.
   - Long-only restriction is preserved (never recommends shorting).
   - Central Directional & Candle Agent authority constraints are respected.
   - Runs in ``shadow_mode=True`` by default (advisory; never bypasses
     ``MandatoryExecutionGate`` or Human Authority).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from backend.council.adapters import collect_and_record_from_evidence
from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import (
    AgentPredictionRecord,
    CouncilDecisionAction,
    CouncilDecisionRecord,
    DirectionAssessment,
    HorizonName,
    PillarName,
)
from backend.phase6.agents_base import EvidencePackage

IST = ZoneInfo("Asia/Kolkata")
ALL_PILLARS: tuple[PillarName, ...] = ("QUANTITATIVE", "PRICE_ACTION", "MARKET", "EXECUTION", "RISK")

_HORIZON_HOLDING_MAP: dict[str, str] = {
    "INTRADAY_BAR": "15m-60m intraday",
    "INTRADAY_SESSION": "Same-day intraday (square-off by 15:15 IST)",
    "1D": "1 trading session",
    "3D": "3 trading sessions",
    "5D": "5 trading sessions",
    "10D": "10 trading sessions",
}


@dataclass(frozen=True)
class DebateCase:
    side: str  # "BULL" | "BEAR"
    thesis: str
    supporting_agents: tuple[str, ...]
    evidence_points: tuple[str, ...]
    challenges_to_opposing_side: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "side": self.side,
            "thesis": self.thesis,
            "supporting_agents": list(self.supporting_agents),
            "evidence_points": list(self.evidence_points),
            "challenges_to_opposing_side": list(self.challenges_to_opposing_side),
        }


@dataclass(frozen=True)
class CouncilDeliberationResult:
    decision: CouncilDecisionRecord
    independent_predictions: tuple[AgentPredictionRecord, ...]
    bull_case: DebateCase
    bear_case: DebateCase
    agreements: tuple[str, ...]
    disagreements: tuple[str, ...]
    missing_pillars: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.model_dump(mode="json"),
            "input_prediction_ids": [p.prediction_id for p in self.independent_predictions],
            "bull_case": self.bull_case.to_dict(),
            "bear_case": self.bear_case.to_dict(),
            "agreements": list(self.agreements),
            "disagreements": list(self.disagreements),
            "missing_pillars": list(self.missing_pillars),
        }


def _build_bull_bear_cases(
    predictions: list[AgentPredictionRecord],
) -> tuple[DebateCase, DebateCase]:
    bull_preds = [p for p in predictions if p.direction == "BULLISH"]
    bear_preds = [p for p in predictions if p.direction == "BEARISH"]
    risk_warnings = [
        f"{p.agent_id}:{p.action_recommendation}"
        for p in predictions
        if p.pillar == "RISK" and str(p.action_recommendation or "").upper() in ("REDUCE", "REJECT")
    ]
    exec_warnings = [
        f"{p.agent_id}:{p.action_recommendation}"
        for p in predictions
        if p.pillar == "EXECUTION" and str(p.action_recommendation or "").upper() in ("CAUTION", "REJECT")
    ]

    bull_evidence: list[str] = []
    for p in bull_preds:
        prob_txt = f" (p={p.probability:.2f})" if p.probability is not None else ""
        ret_txt = f" (exp={p.expected_return_pct:+.2f}%)" if p.expected_return_pct is not None else ""
        bull_evidence.append(f"{p.agent_id}[{p.pillar}]: BULLISH{prob_txt}{ret_txt}")
        bull_evidence.extend(p.supporting_evidence[:2])

    bear_evidence: list[str] = []
    for p in bear_preds:
        prob_txt = f" (p={p.probability:.2f})" if p.probability is not None else ""
        ret_txt = f" (exp={p.expected_return_pct:+.2f}%)" if p.expected_return_pct is not None else ""
        bear_evidence.append(f"{p.agent_id}[{p.pillar}]: BEARISH{prob_txt}{ret_txt}")
        bear_evidence.extend(p.supporting_evidence[:2])
    bear_evidence.extend(risk_warnings)
    bear_evidence.extend(exec_warnings)

    bull_challenges: list[str] = []
    if bear_preds:
        bull_challenges.append(
            f"Opposes bearish view from {', '.join(p.agent_id for p in bear_preds)} "
            f"using {len(bull_preds)} independent bullish signal(s)."
        )
    if not bull_preds:
        bull_thesis = "No independent agent supports a bullish case."
    else:
        bull_thesis = (
            f"{len(bull_preds)} agent(s) ({', '.join(p.agent_id for p in bull_preds)}) "
            f"assess BULLISH direction."
        )

    bear_challenges: list[str] = []
    if bull_preds:
        bear_challenges.append(
            f"Challenges bullish case from {', '.join(p.agent_id for p in bull_preds)} "
            f"citing {len(bear_preds)} bearish signal(s) and {len(risk_warnings) + len(exec_warnings)} risk/execution warning(s)."
        )
    if not bear_preds and not risk_warnings and not exec_warnings:
        bear_thesis = "No independent bearish or risk/execution warning signals recorded."
    else:
        bear_thesis = (
            f"{len(bear_preds)} bearish agent(s) and {len(risk_warnings) + len(exec_warnings)} "
            f"risk/execution caution(s) argue against long exposure."
        )

    return (
        DebateCase(
            side="BULL",
            thesis=bull_thesis,
            supporting_agents=tuple(p.agent_id for p in bull_preds),
            evidence_points=tuple(bull_evidence),
            challenges_to_opposing_side=tuple(bull_challenges),
        ),
        DebateCase(
            side="BEAR",
            thesis=bear_thesis,
            supporting_agents=tuple(p.agent_id for p in bear_preds),
            evidence_points=tuple(bear_evidence),
            challenges_to_opposing_side=tuple(bear_challenges),
        ),
    )


class BharatAlphaIntelligenceCouncil:
    """Coordinates independent agent assessments into an audited shadow Council decision."""

    def __init__(
        self,
        ledger: UnifiedPerformanceLedger,
        *,
        shadow_mode: bool = True,
        agent_weights: Optional[dict[str, float]] = None,
        weights_validated: bool = False,
    ) -> None:
        self.ledger = ledger
        self.shadow_mode = shadow_mode
        # Phase 5 adaptive weights are ONLY used when explicitly provided and validated;
        # default is equal weight (1.0) per directional agent.
        self.agent_weights = dict(agent_weights) if agent_weights else {}
        self.weights_validated = weights_validated

    def _weight_for(self, agent_id: str) -> float:
        if not self.weights_validated:
            return 1.0
        return max(0.0, float(self.agent_weights.get(agent_id, 1.0)))

    def deliberate(
        self,
        *,
        symbol: str,
        horizon: HorizonName,
        independent_predictions: list[AgentPredictionRecord],
        decision_timestamp: Optional[datetime] = None,
        has_open_position: bool = False,
    ) -> CouncilDeliberationResult:
        """Record independent predictions FIRST, then run structured debate and Risk veto."""
        sym = symbol.strip().upper()
        if not independent_predictions:
            raise ValueError("Cannot convene Intelligence Council without independent predictions")

        matching = [p for p in independent_predictions if p.symbol == sym]
        if not matching:
            raise ValueError(f"No independent predictions match symbol '{sym}'")

        # Step 1: Persist every independent prediction FIRST (immutable, never overwritten)
        recorded_pairs = self.ledger.record_predictions(matching)
        recorded_preds = [rec for rec, _ in recorded_pairs]

        # Step 2: Analyze pillar coverage, agreements, and disagreements
        present_pillars = {p.pillar for p in recorded_preds}
        missing_pillars = tuple(p for p in ALL_PILLARS if p not in present_pillars)

        directional_preds = [p for p in recorded_preds if p.pillar in ("QUANTITATIVE", "PRICE_ACTION", "MARKET")]
        bull_preds = [p for p in directional_preds if p.direction == "BULLISH"]
        bear_preds = [p for p in directional_preds if p.direction == "BEARISH"]
        neutral_preds = [p for p in directional_preds if p.direction == "NEUTRAL"]

        risk_preds = [p for p in recorded_preds if p.pillar == "RISK"]
        exec_preds = [p for p in recorded_preds if p.pillar == "EXECUTION"]

        agreements: list[str] = []
        disagreements: list[str] = []
        abstention_reasons: list[str] = []

        if len(bull_preds) >= 2 and not bear_preds:
            agreements.append(
                f"Bullish alignment across {len(bull_preds)} agents: {', '.join(p.agent_id for p in bull_preds)}"
            )
        if len(bear_preds) >= 2 and not bull_preds:
            agreements.append(
                f"Bearish alignment across {len(bear_preds)} agents: {', '.join(p.agent_id for p in bear_preds)}"
            )
        if bull_preds and bear_preds:
            disagreements.append(
                f"Directional conflict: BULLISH ({', '.join(p.agent_id for p in bull_preds)}) "
                f"vs BEARISH ({', '.join(p.agent_id for p in bear_preds)})"
            )

        # Check specific authority/timing signals (without altering their rules)
        central_pred = next((p for p in recorded_preds if p.agent_id == "central_directional_agent"), None)
        candle_pred = next((p for p in recorded_preds if p.agent_id == "candle_timing_agent"), None)
        if candle_pred is not None and str(candle_pred.action_recommendation or "").upper() in ("CONTRADICT_CENTRAL", "WAIT"):
            disagreements.append(
                f"CandleTimingAgent issued {candle_pred.action_recommendation} (candle_bias={candle_pred.direction})"
            )

        # Step 3: Bull & Bear challenge cases
        bull_case, bear_case = _build_bull_bear_cases(recorded_preds)

        # Step 4: Risk & Execution absolute checks
        risk_veto = any(
            str(p.action_recommendation or "").upper() in ("REJECT", "HALTED", "STOP_ALL")
            for p in risk_preds
        )
        risk_reduce = any(
            str(p.action_recommendation or "").upper() == "REDUCE"
            for p in risk_preds
        )
        exec_reject = any(
            str(p.action_recommendation or "").upper() == "REJECT"
            for p in exec_preds
        )

        if risk_veto:
            risk_assessment = "VETO_REJECT: " + "; ".join(
                "; ".join(p.supporting_evidence[:2]) or str(p.action_recommendation)
                for p in risk_preds
                if str(p.action_recommendation or "").upper() in ("REJECT", "HALTED", "STOP_ALL")
            )
        elif risk_reduce:
            risk_assessment = "REDUCE: Elevated risk dimensions flagged by Risk Intelligence."
        elif risk_preds:
            risk_assessment = "APPROVE: Risk Intelligence checks passed."
        else:
            risk_assessment = "UNKNOWN: No Risk Intelligence agent participated."

        # Step 5: Resolve final directional assessment & Council action (NEVER force consensus; long-only!)
        bull_weight = sum(self._weight_for(p.agent_id) for p in bull_preds)
        bear_weight = sum(self._weight_for(p.agent_id) for p in bear_preds)

        if bull_weight > bear_weight and not bear_preds:
            final_direction: DirectionAssessment = "BULLISH"
        elif bear_weight > bull_weight and not bull_preds:
            final_direction = "BEARISH"
        else:
            final_direction = "NEUTRAL"

        action: CouncilDecisionAction
        entry_conditions: list[str] = []
        invalidation_conditions: list[str] = []

        if risk_veto:
            action = "EXIT" if has_open_position else "NO TRADE"
            abstention_reasons.append("Risk Intelligence exercised absolute veto (REJECT).")
        elif exec_reject and not has_open_position:
            action = "NO TRADE"
            abstention_reasons.append("Execution Intelligence rejected feasibility (illiquid/high spread).")
        elif central_pred is not None and central_pred.direction != "BULLISH" and not has_open_position:
            action = "NO TRADE" if central_pred.direction == "BEARISH" else "WAIT"
            abstention_reasons.append(
                f"CentralDirectionalAgent is {central_pred.direction}; long-only entry blocked."
            )
        elif candle_pred is not None and str(candle_pred.action_recommendation or "").upper() in ("CONTRADICT_CENTRAL", "WAIT") and not has_open_position:
            action = "WAIT"
            abstention_reasons.append(
                f"CandleTimingAgent advised {candle_pred.action_recommendation}; waiting for price-action confirmation."
            )
        elif bull_preds and bear_preds:
            # Preserve disagreement — do NOT force consensus
            action = "HOLD" if has_open_position else "WAIT"
            abstention_reasons.append("Unresolved disagreement between directional agents.")
        elif final_direction == "BEARISH":
            # Long-only safeguard: bearish -> EXIT if holding, NO TRADE if flat
            action = "EXIT" if has_open_position else "NO TRADE"
            if not has_open_position:
                abstention_reasons.append("Bearish consensus under long-only restriction -> NO TRADE.")
        elif final_direction == "BULLISH":
            if has_open_position:
                action = "HOLD"
            else:
                action = "BUY"
                entry_conditions.append("Requires MandatoryExecutionGate (Human + Central + Risk) approval.")
                if risk_reduce:
                    entry_conditions.append("Apply reduced position sizing per Risk Intelligence REDUCE flag.")
                invalidation_conditions.append("Invalidate if Risk Intelligence flips to REJECT or Central flips BEARISH.")
                if candle_pred is not None and candle_pred.features_and_indicators.get("stop_loss") is not None:
                    invalidation_conditions.append(
                        f"Stop-loss invalidation at {candle_pred.features_and_indicators['stop_loss']}"
                    )
        else:
            action = "HOLD" if has_open_position else "WAIT"
            abstention_reasons.append("Insufficient directional edge (all directional agents neutral/absent).")

        # Confidence is only populated if statistically justified (calibrated probs + no conflict)
        calibrated_probs = [
            p.probability
            for p in bull_preds
            if p.probability is not None and p.confidence_calibration_status != "UNCALIBRATED"
        ]
        confidence: Optional[float] = None
        stat_justified = False
        if action == "BUY" and calibrated_probs and not disagreements and self.weights_validated:
            confidence = round(sum(calibrated_probs) / len(calibrated_probs), 4)
            stat_justified = True

        max_cutoff = max(p.data_cutoff_timestamp for p in recorded_preds)
        max_pred_ts = max(p.prediction_timestamp for p in recorded_preds)
        dec_ts = decision_timestamp if decision_timestamp is not None else max_pred_ts
        if dec_ts < max_cutoff:
            dec_ts = max_cutoff

        regimes = [p.market_regime for p in recorded_preds if p.market_regime]
        market_regime = regimes[0] if regimes else None

        if final_direction == "BULLISH":
            supporting = tuple(p.agent_id for p in bull_preds)
            opposing = tuple(p.agent_id for p in bear_preds)
        elif final_direction == "BEARISH":
            supporting = tuple(p.agent_id for p in bear_preds)
            opposing = tuple(p.agent_id for p in bull_preds)
        else:
            supporting = tuple(p.agent_id for p in bull_preds)
            opposing = tuple(p.agent_id for p in bear_preds)

        decision_record = CouncilDecisionRecord(
            symbol=sym,
            decision_timestamp=dec_ts,
            data_cutoff_timestamp=max_cutoff,
            horizon=horizon,
            action=action,
            final_direction=final_direction,
            confidence=confidence,
            confidence_statistically_justified=stat_justified,
            supporting_agents=supporting,
            opposing_agents=opposing,
            abstaining_agents=tuple(p.agent_id for p in neutral_preds),
            disagreement_reasons=tuple(disagreements),
            risk_assessment=risk_assessment,
            risk_veto_applied=risk_veto,
            entry_conditions=tuple(entry_conditions),
            invalidation_conditions=tuple(invalidation_conditions),
            expected_holding_horizon=_HORIZON_HOLDING_MAP.get(horizon) if action in ("BUY", "HOLD") else None,
            abstention_reasons=tuple(abstention_reasons),
            input_prediction_ids=tuple(p.prediction_id for p in recorded_preds),
            market_regime=market_regime,
            shadow_mode=self.shadow_mode,
        )

        # Persist Council decision audit trail (linked to immutable independent predictions)
        stored_decision, _ = self.ledger.record_council_decision(decision_record)

        return CouncilDeliberationResult(
            decision=stored_decision,
            independent_predictions=tuple(recorded_preds),
            bull_case=bull_case,
            bear_case=bear_case,
            agreements=tuple(agreements),
            disagreements=tuple(disagreements),
            missing_pillars=missing_pillars,
        )

    def deliberate_from_evidence(
        self,
        pkg: EvidencePackage,
        *,
        horizon: HorizonName = "1D",
        extra_predictions: Optional[list[AgentPredictionRecord]] = None,
        has_open_position: bool = False,
    ) -> CouncilDeliberationResult:
        """Collect independent predictions from a frozen EvidencePackage, persist FIRST, and deliberate."""
        base_preds = collect_and_record_from_evidence(pkg, self.ledger, horizon=horizon)
        # Filter to the target horizon (keeping non-quant pillars which already match horizon)
        horizon_preds = [p for p in base_preds if p.horizon == horizon]
        if extra_predictions:
            horizon_preds.extend(extra_predictions)
        return self.deliberate(
            symbol=pkg.symbol,
            horizon=horizon,
            independent_predictions=horizon_preds,
            decision_timestamp=pkg.analysis_timestamp,
            has_open_position=has_open_position,
        )


def run_shadow_council_replay(
    council: BharatAlphaIntelligenceCouncil,
    sessions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Replay a chronological list of sessions in shadow mode and summarize Council decisions.

    Each item in ``sessions`` must have keys:
    ``symbol``, ``horizon``, ``predictions`` (list of ``AgentPredictionRecord``),
    and optional ``has_open_position`` (bool) and ``decision_timestamp`` (datetime).
    """
    results: list[CouncilDeliberationResult] = []
    action_counts: dict[str, int] = {"BUY": 0, "HOLD": 0, "WAIT": 0, "NO TRADE": 0, "EXIT": 0}
    risk_veto_count = 0
    disagreement_count = 0

    for item in sessions:
        res = council.deliberate(
            symbol=item["symbol"],
            horizon=item["horizon"],
            independent_predictions=item["predictions"],
            decision_timestamp=item.get("decision_timestamp"),
            has_open_position=bool(item.get("has_open_position", False)),
        )
        results.append(res)
        action_counts[res.decision.action] = action_counts.get(res.decision.action, 0) + 1
        if res.decision.risk_veto_applied:
            risk_veto_count += 1
        if res.disagreements:
            disagreement_count += 1

    return {
        "total_sessions": len(results),
        "shadow_mode": council.shadow_mode,
        "action_counts": action_counts,
        "risk_veto_count": risk_veto_count,
        "disagreement_count": disagreement_count,
        "decision_ids": [r.decision.decision_id for r in results],
        "results": [r.to_dict() for r in results],
    }
