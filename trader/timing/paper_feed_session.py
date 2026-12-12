"""Paper-Only Daily Signal Session wired to pluggable BaseMarketFeed.

Connects Research Agent (CentralDirectionalAgent), Candle Bar Agent
(CandleTimingAgent), and DeterministicRiskEngine to any BaseMarketFeed
(committed 1h archive, local CSV/Parquet, yfinance, or read-only Kite feed).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Sequence

import pandas as pd

from ..authority import ActionType, GateEvaluationOutcome, MandatoryExecutionGate
from ..config import DEFAULT_INITIAL_CAPITAL_INR, IST_TZ
from ..data.market_feed import BaseMarketFeed, TimeframeLiteral
from ..intelligence.data_contract import OHLCVEvidenceFrame, ProvenanceTier
from ..paper.cycle006c_snapshot import reconstruct_as_of_snapshot
from ..portfolio.ledger import IntradayPaperPortfolio
from ..risk.engine import DeterministicRiskEngine, RiskEvaluationResult
from .candle_timing_agent import CandleTimingAgent, TimingAssessment, TimingDecision
from .central_directional_agent import CentralDirectionalAgent, DirectionalHypothesis


@dataclass(frozen=True)
class PaperSignalCall:
    """Single symbol paper-only daily signal call."""

    symbol: str
    as_of_ist: str
    hypothesis: DirectionalHypothesis
    timing: TimingAssessment
    risk_evaluation: RiskEvaluationResult | None
    primary_provenance: str
    bars_5m_count: int
    bars_15m_count: int
    bars_1h_count: int
    gate_outcome: GateEvaluationOutcome | None = None


@dataclass(frozen=True)
class DailyPaperCallReport:
    """Aggregate paper-only daily call report across a symbol universe."""

    as_of_ist: str
    provider_name: str
    primary_timeframe: str
    paper_only: bool
    risk_state: str
    calls: tuple[PaperSignalCall, ...]


def evidence_to_agent_df(ev: OHLCVEvidenceFrame) -> pd.DataFrame | None:
    if ev.provenance_status == ProvenanceTier.UNAVAILABLE or ev.frame.empty:
        return None
    df = ev.frame.copy()
    df["timestamp"] = df["ts_open_ist"]
    return df[["timestamp", "open", "high", "low", "close", "volume"]].reset_index(drop=True)


_evidence_to_agent_df = evidence_to_agent_df


class PaperFeedSignalSession:
    """Runs Research Agent + Candle Bar Agent + RiskEngine over a BaseMarketFeed."""

    def __init__(
        self,
        feed: BaseMarketFeed,
        *,
        directional_agent: CentralDirectionalAgent | None = None,
        timing_agent: CandleTimingAgent | None = None,
        risk_engine: DeterministicRiskEngine | None = None,
        portfolio: IntradayPaperPortfolio | None = None,
        execution_gate: MandatoryExecutionGate | None = None,
        candle_bridge: Any | None = None,
        council_dir: str | Path | None = None,
        enable_learning: bool = True,
        record_source: str = "LIVE_PAPER",
    ) -> None:
        self.feed = feed
        self.directional_agent = directional_agent or CentralDirectionalAgent()
        self.timing_agent = timing_agent or CandleTimingAgent()
        self.learning_diagnostics: dict[str, Any] = {"learning_enabled": False, "startup_status": "DISABLED"}

        if candle_bridge is not None:
            self.candle_bridge = candle_bridge
            self.learning_diagnostics = (
                candle_bridge.diagnostics()
                if hasattr(candle_bridge, "diagnostics")
                else {"learning_enabled": True, "startup_status": "ENABLED_EXPLICIT"}
            )
        elif enable_learning:
            try:
                from backend.council.runtime import build_runtime_candle_bridge, resolve_default_council_dir

                resolved_dir = resolve_default_council_dir(council_dir)
                if resolved_dir is not None:
                    self.candle_bridge, self.learning_diagnostics = build_runtime_candle_bridge(
                        resolved_dir,
                        default_horizon="INTRADAY_BAR",
                        record_source=record_source,
                        session_type="paper_feed_session",
                    )
                else:
                    self.candle_bridge = None
            except Exception as exc:
                self.candle_bridge = None
                self.learning_diagnostics = {
                    "learning_enabled": False,
                    "startup_status": "DEGRADED_DISABLED",
                    "error": f"{type(exc).__name__}: {exc}",
                }
        else:
            self.candle_bridge = None

        if self.candle_bridge is not None and getattr(self.timing_agent, "_on_independent_report", None) is None:
            self.timing_agent._on_independent_report = self.candle_bridge.make_pre_central_hook(
                horizon="INTRADAY_BAR",
                record_source=record_source,
                session_type="paper_feed_session",
            )
        if execution_gate is not None:
            if risk_engine is not None and risk_engine is not execution_gate.risk_engine:
                raise ValueError(
                    "Conflicting risk_engine and execution_gate.risk_engine instances passed; "
                    "pass only execution_gate or ensure risk_engine is execution_gate.risk_engine."
                )
            self.execution_gate = execution_gate
            self.risk_engine = execution_gate.risk_engine
        else:
            self.risk_engine = risk_engine or DeterministicRiskEngine()
            self.execution_gate = MandatoryExecutionGate(risk_engine=self.risk_engine)
        self.portfolio = portfolio or IntradayPaperPortfolio(initial_capital=DEFAULT_INITIAL_CAPITAL_INR)

    def generate_daily_calls(
        self,
        *,
        symbols: Sequence[str],
        as_of_ist: datetime,
        primary_timeframe: TimeframeLiteral = "1h",
        predictions_payload: dict[str, Any] | None = None,
        intelligence_payload: dict[str, Any] | None = None,
        regime_payload: dict[str, Any] | None = None,
        snapshot_dir: Path | None = None,
        lookback_bars: int = 200,
        requested_quantity: int = 10,
        human_instruction: Any | None = None,
    ) -> DailyPaperCallReport:
        if as_of_ist.tzinfo is None:
            raise ValueError("as_of_ist must be timezone-aware")
        cutoff_ist = as_of_ist.astimezone(IST_TZ)
        syms = [s.strip().upper() for s in symbols]

        if predictions_payload is not None and intelligence_payload is not None and regime_payload is not None:
            batch = self.directional_agent.evaluate_from_payloads(
                symbols=syms,
                as_of_ist=cutoff_ist,
                predictions_payload=predictions_payload,
                intelligence_payload=intelligence_payload,
                regime_payload=regime_payload,
            )
        else:
            out_dir = snapshot_dir or Path("data/lab/paper_snapshots")
            snap = reconstruct_as_of_snapshot(
                cutoff_ist.date(),
                out_dir,
                as_of_time_ist=cutoff_ist.time(),
                symbols=syms,
            )
            out_files = snap["output_files"] if isinstance(snap, dict) and "output_files" in snap else snap
            pred_path = (
                out_files["predictions_path"]
                if isinstance(out_files, dict)
                else getattr(snap, "latest_predictions_path")
            )
            intel_path = (
                out_files["intelligence_path"]
                if isinstance(out_files, dict)
                else getattr(snap, "phase5_intelligence_path")
            )
            reg_path = (
                out_files["regime_path"]
                if isinstance(out_files, dict)
                else getattr(snap, "regime_path")
            )
            batch = self.directional_agent.evaluate_from_files(
                symbols=syms,
                as_of_ist=cutoff_ist,
                predictions_path=pred_path,
                intelligence_path=intel_path,
                regime_path=reg_path,
            )

        calls: list[PaperSignalCall] = []
        for sym in syms:
            hyp = batch.hypotheses[sym]
            ev_1h = self.feed.get_bars(sym, "1h", cutoff_ist, lookback_bars=lookback_bars)
            ev_15m = self.feed.get_bars(sym, "15m", cutoff_ist, lookback_bars=lookback_bars)
            ev_5m = self.feed.get_bars(sym, "5m", cutoff_ist, lookback_bars=lookback_bars)

            ev_map = {"1h": ev_1h, "15m": ev_15m, "5m": ev_5m}
            ev_primary = (
                ev_map[primary_timeframe]
                if primary_timeframe in ev_map
                else self.feed.get_bars(sym, primary_timeframe, cutoff_ist, lookback_bars=lookback_bars)
            )

            bars_primary = _evidence_to_agent_df(ev_primary)
            bars_15m = _evidence_to_agent_df(ev_15m)
            bars_5m = _evidence_to_agent_df(ev_5m)

            timing = self.timing_agent.evaluate(
                hypothesis=hyp,
                bars_primary=bars_primary,
                primary_timeframe=primary_timeframe,
                bars_15m=bars_15m,
                bars_5m=bars_5m,
                as_of_ist=cutoff_ist,
            )

            risk_eval: RiskEvaluationResult | None = None
            gate_outcome: GateEvaluationOutcome | None = None

            # Register Central Instruction from hypothesis
            central_instr = hyp.to_authority_instruction()
            self.execution_gate.set_central_instruction(central_instr, current_time=cutoff_ist)
            if human_instruction is not None and self.execution_gate.get_active_human_instruction(sym, cutoff_ist) is None:
                self.execution_gate.set_human_instruction(human_instruction, current_time=cutoff_ist)

            if (
                bars_primary is not None
                and not bars_primary.empty
            ):
                entry_price = float(bars_primary["close"].iloc[-1])
                is_bearish = hyp.direction.value == "BEARISH"
                action_type = ActionType.ENTRY_SHORT if is_bearish else ActionType.ENTRY_LONG
                default_sl = round(entry_price * (1.015 if is_bearish else 0.985), 2)
                default_tp = round(entry_price * (0.97 if is_bearish else 1.03), 2)
                stop_loss = getattr(timing, "invalidation_price", None) or default_sl
                target_price = getattr(timing, "target_price", None) or default_tp

                gate_outcome = self.execution_gate.evaluate_gate(
                    symbol=sym,
                    action_type=action_type,
                    current_time=cutoff_ist,
                    portfolio=self.portfolio,
                    candle_assessment=timing,
                    requested_quantity=requested_quantity,
                    entry_price=entry_price,
                    stop_loss_price=stop_loss,
                    target_price=target_price,
                    dry_run=True,
                )
                risk_eval = gate_outcome.risk_evaluation

            if self.candle_bridge is not None:
                self.candle_bridge.record_session_evaluation(
                    timing_assessment=timing,
                    central_hypothesis=hyp,
                    gate_outcome=gate_outcome,
                    prediction_timestamp=cutoff_ist,
                )

            calls.append(
                PaperSignalCall(
                    symbol=sym,
                    as_of_ist=cutoff_ist.isoformat(),
                    hypothesis=hyp,
                    timing=timing,
                    risk_evaluation=risk_eval,
                    primary_provenance=ev_primary.provenance_status.value,
                    bars_5m_count=ev_5m.bar_count,
                    bars_15m_count=ev_15m.bar_count,
                    bars_1h_count=ev_1h.bar_count,
                    gate_outcome=gate_outcome,
                )
            )

        return DailyPaperCallReport(
            as_of_ist=cutoff_ist.isoformat(),
            provider_name=self.feed.provider_name,
            primary_timeframe=primary_timeframe,
            paper_only=True,
            risk_state=self.risk_engine.state.value,
            calls=tuple(calls),
        )
