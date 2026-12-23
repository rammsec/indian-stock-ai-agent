"""Independent Bear Agent for BharatAlpha Shadow Multi-Agent Intelligence.

Evaluates bearish market evidence independently from BullAgent.
Strictly rule-based analytical assessment (NOT a trained ML prediction).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from trader.config import IST_TZ


@dataclass(frozen=True)
class BearAssessment:
    """Typed, structured output from BearAgent."""

    symbol: str
    timestamp_ist: datetime
    recommendation: Literal["BEARISH", "NEUTRAL"]
    confidence: float
    analytical_basis: Literal["RULE_BASED_ANALYTICAL"]
    supporting_evidence: tuple[str, ...]
    contradictory_evidence: tuple[str, ...]
    missing_inputs: tuple[str, ...]
    data_quality: Literal["COMPLETE", "PARTIAL", "DEGRADED"]
    execution_time_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timestamp_ist": self.timestamp_ist.astimezone(IST_TZ).isoformat(),
            "recommendation": self.recommendation,
            "confidence": round(self.confidence, 4),
            "analytical_basis": self.analytical_basis,
            "supporting_evidence": list(self.supporting_evidence),
            "contradictory_evidence": list(self.contradictory_evidence),
            "missing_inputs": list(self.missing_inputs),
            "data_quality": self.data_quality,
            "execution_time_ms": round(self.execution_time_ms, 3),
        }


class BearAgent:
    """Independently evaluates bearish market structure, breakdown pressure, and liquidity."""

    VERSION = "bear-agent-v1"

    def evaluate(
        self,
        *,
        symbol: str,
        timestamp_ist: datetime,
        snapshot: dict[str, Any],
    ) -> BearAssessment:
        t0 = time.perf_counter()
        ts = timestamp_ist.astimezone(IST_TZ) if timestamp_ist.tzinfo else timestamp_ist.replace(tzinfo=IST_TZ)

        supporting: list[str] = []
        contradictory: list[str] = []
        missing: list[str] = []

        candle_bias = snapshot.get("candle_bias")
        tech_bias = snapshot.get("technical_bias")
        micro_feas = snapshot.get("microstructure_feasibility")
        supertrend = snapshot.get("supertrend_direction")
        orb_state = snapshot.get("orb_state")
        vwap_stretch = snapshot.get("vwap_stretch")
        rsi_14 = snapshot.get("rsi_14")
        adx_14 = snapshot.get("adx_14")

        for key, val in (
            ("candle_bias", candle_bias),
            ("technical_bias", tech_bias),
            ("microstructure_feasibility", micro_feas),
            ("supertrend_direction", supertrend),
            ("orb_state", orb_state),
        ):
            if val is None or val == "UNKNOWN":
                missing.append(key)

        score = 0.0
        # 1. Candle structure
        if candle_bias == "BEARISH":
            score += 0.25
            supporting.append("CandleTimingAgent bias is BEARISH")
        elif candle_bias == "BULLISH":
            contradictory.append("CandleTimingAgent bias is BULLISH")

        # 2. Technical confluence
        if tech_bias == "BEARISH":
            score += 0.25
            supporting.append("TechnicalAnalysisAgent 5m setup bias is BEARISH")
        elif tech_bias == "BULLISH":
            contradictory.append("TechnicalAnalysisAgent 5m setup bias is BULLISH")

        # 3. Breakdown structure
        if supertrend == "BEARISH":
            score += 0.15
            supporting.append("Supertrend direction is BEARISH")
        elif supertrend == "BULLISH":
            contradictory.append("Supertrend direction is BULLISH")

        if orb_state == "ORB_BREAKOUT_DOWN":
            score += 0.15
            supporting.append("Opening Range Breakdown DOWN confirmed")
        elif orb_state == "ORB_BREAKOUT_UP":
            contradictory.append("Opening Range Breakout UP opposes bearish thesis")

        # 4. Momentum & stretch
        if isinstance(rsi_14, (int, float)):
            if 28.0 <= rsi_14 <= 45.0:
                score += 0.10
                supporting.append(f"RSI-14 bearish momentum ({rsi_14:.1f})")
            elif rsi_14 < 25.0:
                contradictory.append(f"RSI-14 oversold snapback risk ({rsi_14:.1f})")
            elif rsi_14 > 60.0:
                contradictory.append(f"RSI-14 strong bullish momentum ({rsi_14:.1f})")

        if isinstance(adx_14, (int, float)) and adx_14 >= 20.0 and supporting:
            score += 0.10
            supporting.append(f"ADX-14 trend strength confirmed ({adx_14:.1f})")

        if vwap_stretch == "OVEREXTENDED_BELOW_2SD":
            score = max(0.0, score - 0.15)
            contradictory.append("Price overextended >2SD below VWAP (short-squeeze risk)")

        if micro_feas == "REJECT":
            score = max(0.0, score - 0.20)
            contradictory.append("MicrostructureAgent rejected liquidity/spread feasibility")

        penalty = 0.08 * len(contradictory) + 0.05 * len(missing)
        confidence = max(0.0, min(1.0, score - penalty))

        data_quality: Literal["COMPLETE", "PARTIAL", "DEGRADED"] = (
            "COMPLETE" if len(missing) == 0 else ("PARTIAL" if len(missing) <= 2 else "DEGRADED")
        )
        recommendation: Literal["BEARISH", "NEUTRAL"] = (
            "BEARISH" if (confidence >= 0.45 and len(supporting) >= 2 and data_quality != "DEGRADED") else "NEUTRAL"
        )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return BearAssessment(
            symbol=symbol,
            timestamp_ist=ts,
            recommendation=recommendation,
            confidence=confidence,
            analytical_basis="RULE_BASED_ANALYTICAL",
            supporting_evidence=tuple(supporting),
            contradictory_evidence=tuple(contradictory),
            missing_inputs=tuple(missing),
            data_quality=data_quality,
            execution_time_ms=elapsed_ms,
        )
