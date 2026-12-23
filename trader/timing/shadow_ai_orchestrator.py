"""Active Shadow Multi-Agent Orchestrator for BharatAlpha Live Paper Sessions.

HARD SAFETY INVARIANTS:
  - Strictly SHADOW / NON-EXECUTABLE.
  - NEVER modifies deterministic entry/exit decisions, position sizing, risk checks,
    or the 15:15 IST square-off watchdog.
  - Instantiates and invokes genuine independent agent classes:
      CandleTimingAgent, TechnicalAnalysisAgent, MicrostructureAgent,
      BullAgent, BearAgent, CentralDirectionalAgent, CentralMarketCouncil,
      ResearchCacheAgent, and instrumented CausalSetupScorerModel.
  - Explicitly tags static/missing market-intelligence fields (never fabricates live VIX/FII).
  - Bounded local execution with per-invocation timeouts and exception isolation.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from trader.agents.bear_agent import BearAgent
from trader.agents.bull_agent import BullAgent
from trader.agents.contracts import MarketIntelligenceMessage
from trader.agents.council import CentralMarketCouncil
from trader.agents.microstructure_agent import MicrostructureAgent
from trader.agents.research_cache_agent import ResearchCacheAgent
from trader.agents.technical_agent import TechnicalAnalysisAgent
from trader.config import IST_TZ
from trader.data.schema import Candle5M
from trader.timing.candle_timing_agent import CandleTimingAgent
from trader.timing.central_directional_agent import (
    CentralDirectionalAgent,
    DirectionalBias,
    DirectionalHypothesis,
)

AGENT_VERSION = "shadow-orchestrator-v2"


class ShadowAIOrchestrator:
    """Runs BharatAlpha's real specialist AI agents in bounded shadow mode."""

    def __init__(
        self,
        *,
        session_id: str,
        output_dir: Path,
        symbols: tuple[str, ...] | list[str],
        agent_timeout_sec: float = 1.5,
        max_workers: int = 2,
        research_dirs: tuple[Path, ...] | list[Path] | None = None,
        session_segment: str = "live",
        candidate_ml_model_path: Path | None = None,
        candidate_ml_scorer: Any | None = None,
        candidate_ml_model_id: str = "setup_scorer_5m_candidate",
    ) -> None:
        self.session_id = session_id
        self.session_segment = session_segment
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.symbols = tuple(s.upper() for s in symbols)
        self.agent_timeout_sec = float(agent_timeout_sec)

        self.invocations_path = self.output_dir / "ai_invocations.jsonl"
        self.council_path = self.output_dir / "council_decisions.jsonl"
        self.candidate_ml_shadow_path = self.output_dir / "candidate_ml_shadow.jsonl"
        self.candidate_ml_model_id = candidate_ml_model_id
        self.candidate_ml_model_path = Path(candidate_ml_model_path) if candidate_ml_model_path is not None else None
        self.candidate_ml_scorer = candidate_ml_scorer
        self.candidate_ml_sha256: str | None = None
        self.candidate_ml_load_error: str | None = None
        if self.candidate_ml_scorer is None and self.candidate_ml_model_path is not None:
            try:
                from trader.intelligence.ml_setup_scorer import CausalSetupScorerModel

                _cand = CausalSetupScorerModel.load_json(self.candidate_ml_model_path)
                self.candidate_ml_scorer = _cand.predict_proba
                self.candidate_ml_sha256 = _cand.weights_sha256 or _cand.compute_weights_sha256()
            except Exception as exc:
                self.candidate_ml_load_error = f"{type(exc).__name__}: {exc}"

        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bharatalpha-shadow-ai")

        # Real independent agent instances
        self.candle_agent = CandleTimingAgent()
        self.technical_agent = TechnicalAnalysisAgent()
        self.microstructure_agent = MicrostructureAgent()
        self.bull_agent = BullAgent()
        self.bear_agent = BearAgent()
        self.central_directional_agent = CentralDirectionalAgent()
        self.council = CentralMarketCouncil()
        repo_root = Path(__file__).resolve().parent.parent.parent
        default_research_dirs = (
            repo_root / "data" / "phase6",
            repo_root / "data" / "predictions",
        )
        self.research_agent = ResearchCacheAgent(
            search_dirs=research_dirs if research_dirs is not None else default_research_dirs
        )

        self._agent_stats: dict[str, dict[str, Any]] = {}
        self._latest_council_by_symbol: dict[str, dict[str, Any]] = {}
        self._latest_candle_by_symbol: dict[str, dict[str, Any]] = {}
        self._disagreement_count: int = 0
        self._research_windows_done: set[str] = set()
        self._latest_research: dict[str, Any] | None = None
        self._macro_context: dict[str, Any] | None = None

    def update_macro_context(
        self,
        *,
        nifty_trend: str | None = None,
        bank_nifty_trend: str | None = None,
        india_vix: float | None = None,
        vix_regime: str | None = None,
        source: str = "LIVE",
        timestamp_ist: datetime | None = None,
    ) -> None:
        """Supply genuine macro index context (NIFTY 50, BANK NIFTY, India VIX) — never stock signals."""
        with self._lock:
            self._macro_context = {
                "nifty_trend": nifty_trend if nifty_trend in ("BULLISH", "BEARISH", "SIDEWAYS") else None,
                "bank_nifty_trend": bank_nifty_trend if bank_nifty_trend in ("BULLISH", "BEARISH", "SIDEWAYS") else None,
                "india_vix": float(india_vix) if india_vix is not None else None,
                "vix_regime": vix_regime if vix_regime in ("LOW", "NORMAL", "HIGH_VOLATILITY") else None,
                "source": source,
                "timestamp_ist": (timestamp_ist or datetime.now(IST_TZ)).astimezone(IST_TZ).isoformat(),
            }

    def close(self) -> None:
        """Gracefully shut down the shadow worker pool without blocking EOD."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------
    # Persistent Event Recording
    # ------------------------------------------------------------------

    def _record_event(
        self,
        *,
        timestamp_ist: datetime,
        instrument: str,
        agent_name: str,
        agent_class: str,
        method_called: str,
        timeframe: str,
        invocation_reason: str,
        input_reference: str,
        input_provenance: dict[str, str],
        input_summary: dict[str, Any],
        output_summary: dict[str, Any],
        confidence: float | None,
        recommendation: str,
        execution_time_ms: float,
        status: str,
        fallback_used: bool,
        downstream_consumer: str,
        decision_id: str,
        data_quality: str = "COMPLETE",
        consumed_by_downstream: bool = True,
        decision_influence: str = "SHADOW_ONLY",
        rejection_reason: str | None = None,
    ) -> dict[str, Any]:
        ts_iso = timestamp_ist.astimezone(IST_TZ).isoformat()
        event = {
            "session_id": self.session_id,
            "session_segment": self.session_segment,
            "event_id": uuid.uuid4().hex,
            "timestamp_ist": ts_iso,
            "instrument": instrument,
            "timeframe": timeframe,
            "agent_name": agent_name,
            "agent_class": agent_class,
            "method_called": method_called,
            "agent_version": AGENT_VERSION,
            "invocation_reason": invocation_reason,
            "input_reference": input_reference,
            "input_provenance": input_provenance,
            "input_summary": input_summary,
            "output_summary": output_summary,
            "confidence": round(float(confidence), 4) if confidence is not None else None,
            "recommendation": recommendation,
            "execution_time_ms": round(float(execution_time_ms), 3),
            "status": status,
            "fallback_used": bool(fallback_used),
            "data_quality": data_quality,
            "downstream_consumer": downstream_consumer,
            "consumed_by_downstream": bool(consumed_by_downstream),
            "decision_id": decision_id,
            "decision_influence": decision_influence,
            "rejection_reason": rejection_reason,
        }
        line = json.dumps(event, separators=(",", ":")) + "\n"
        with self._lock:
            with self.invocations_path.open("a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
            st = self._agent_stats.setdefault(
                agent_name,
                {
                    "agent_class": agent_class,
                    "invocations": 0,
                    "successes": 0,
                    "errors": 0,
                    "timeouts": 0,
                    "total_ms": 0.0,
                    "max_ms": 0.0,
                    "instruments": set(),
                    "timeframes": set(),
                    "last_invocation_ist": None,
                    "last_recommendation": None,
                },
            )
            st["invocations"] += 1
            if status == "SUCCESS":
                st["successes"] += 1
            elif status == "TIMEOUT":
                st["timeouts"] += 1
            elif status in ("ERROR", "FAILED"):
                st["errors"] += 1
            st["total_ms"] += float(execution_time_ms)
            st["max_ms"] = max(st["max_ms"], float(execution_time_ms))
            if instrument and instrument != "*":
                st["instruments"].add(instrument)
            st["timeframes"].add(timeframe)
            st["last_invocation_ist"] = ts_iso
            st["last_recommendation"] = recommendation
        return event

    def _run_bounded(self, fn: Callable[[], Any]) -> tuple[str, Any, float, str | None]:
        t0 = time.perf_counter()
        fut = self._executor.submit(fn)
        try:
            res = fut.result(timeout=self.agent_timeout_sec)
            return "SUCCESS", res, (time.perf_counter() - t0) * 1000.0, None
        except FuturesTimeoutError:
            fut.cancel()
            return "TIMEOUT", None, (time.perf_counter() - t0) * 1000.0, f"TIMEOUT>{self.agent_timeout_sec}s"
        except Exception as exc:
            return "ERROR", None, (time.perf_counter() - t0) * 1000.0, f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------------------
    # 1. ML Setup Scorer Instrumentation
    # ------------------------------------------------------------------

    def record_ml_score(
        self,
        *,
        symbol: str,
        ts_close: datetime,
        features: dict[str, Any],
        win_prob: float | None,
        execution_time_ms: float,
        baseline_action: str,
        decision_id: str,
        bars_count: int = 20,
        model_id: str = "setup_scorer_1m",
        status: str = "SUCCESS",
        error_reason: str | None = None,
    ) -> None:
        if bars_count < 20 and status == "SUCCESS" and win_prob is None:
            status = "INSUFFICIENT_HISTORY"
        missing_feats = [k for k, v in features.items() if v is None]
        rec = "INSUFFICIENT_HISTORY" if status == "INSUFFICIENT_HISTORY" else (
            "FAVORABLE" if (win_prob is not None and win_prob >= 0.55) else "UNFAVORABLE"
        )
        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name="setup_scorer_1m",
            agent_class="CausalSetupScorerModel",
            method_called="predict_proba",
            timeframe="1m",
            invocation_reason="BAR_1M_ML_SCORING",
            input_reference=f"1m_bar:{symbol}:{ts_close.isoformat()}",
            input_provenance={"bars_1m": "LIVE", "model": "CACHED"},
            input_summary={
                "model_id": model_id,
                "bars_count": bars_count,
                "missing_features": missing_feats,
                "adx_14": round(float(features.get("adx_14") or 0.0), 2),
            },
            output_summary={"win_prob": round(float(win_prob), 4) if win_prob is not None else None},
            confidence=win_prob,
            recommendation=rec,
            execution_time_ms=execution_time_ms,
            status=status,
            fallback_used=(status not in ("SUCCESS", "INSUFFICIENT_HISTORY")),
            data_quality="PARTIAL" if missing_feats else ("DEGRADED" if status == "INSUFFICIENT_HISTORY" else "COMPLETE"),
            downstream_consumer="LivePaperTradingRunner.ml_shadow_audit",
            consumed_by_downstream=False,
            decision_id=decision_id,
            decision_influence="SHADOW_ONLY",
            rejection_reason=error_reason or f"baseline={baseline_action}",
        )
        if self.candidate_ml_scorer is not None:
            self._record_candidate_ml_shadow(
                symbol=symbol,
                ts_close=ts_close,
                features=features,
                baseline_win_prob=win_prob,
                baseline_model_id=model_id,
                baseline_action=baseline_action,
                decision_id=decision_id,
                bars_count=bars_count,
                missing_feats=missing_feats,
            )

    def _record_candidate_ml_shadow(
        self,
        *,
        symbol: str,
        ts_close: datetime,
        features: dict[str, Any],
        baseline_win_prob: float | None,
        baseline_model_id: str,
        baseline_action: str,
        decision_id: str,
        bars_count: int,
        missing_feats: list[str],
    ) -> None:
        """Score the opt-in candidate ML model strictly in SHADOW_ONLY mode with full error containment."""
        t0 = time.perf_counter()
        cand_prob: float | None = None
        cand_status = "SUCCESS"
        cand_error: str | None = None
        try:
            cand_prob = float(self.candidate_ml_scorer(features))
        except Exception as exc:
            cand_status = "ERROR"
            cand_error = f"{type(exc).__name__}: {exc}"
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        delta_prob = (
            round(float(cand_prob) - float(baseline_win_prob), 6)
            if (cand_prob is not None and baseline_win_prob is not None)
            else None
        )
        shadow_rec = {
            "session_id": self.session_id,
            "session_segment": self.session_segment,
            "timestamp_ist": ts_close.astimezone(IST_TZ).isoformat(),
            "symbol": symbol,
            "decision_id": decision_id,
            "baseline_action": baseline_action,
            "baseline_model_id": baseline_model_id,
            "baseline_win_prob": round(float(baseline_win_prob), 6) if baseline_win_prob is not None else None,
            "candidate_model_id": self.candidate_ml_model_id,
            "candidate_weights_sha256": self.candidate_ml_sha256,
            "candidate_win_prob": round(float(cand_prob), 6) if cand_prob is not None else None,
            "delta_prob": delta_prob,
            "execution_time_ms": elapsed_ms,
            "status": cand_status,
            "error": cand_error,
            "decision_influence": "SHADOW_ONLY",
        }
        try:
            with self._lock:
                with self.candidate_ml_shadow_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(shadow_rec, default=str) + "\n")
        except Exception:
            pass

        cand_rec = (
            "ERROR"
            if cand_status != "SUCCESS"
            else ("FAVORABLE" if (cand_prob is not None and cand_prob >= 0.55) else "UNFAVORABLE")
        )
        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name=self.candidate_ml_model_id,
            agent_class="CausalSetupScorerModel",
            method_called="predict_proba",
            timeframe="5m_candidate_shadow",
            invocation_reason="CANDIDATE_ML_SHADOW_SCORING",
            input_reference=f"1m_bar:{symbol}:{ts_close.isoformat()}",
            input_provenance={"bars_1m": "LIVE", "model": "CANDIDATE_SHADOW"},
            input_summary={
                "model_id": self.candidate_ml_model_id,
                "bars_count": bars_count,
                "missing_features": missing_feats,
            },
            output_summary={
                "candidate_win_prob": round(float(cand_prob), 4) if cand_prob is not None else None,
                "delta_prob": delta_prob,
            },
            confidence=cand_prob,
            recommendation=cand_rec,
            execution_time_ms=elapsed_ms,
            status=cand_status,
            fallback_used=(cand_status != "SUCCESS"),
            data_quality="PARTIAL" if missing_feats else "COMPLETE",
            downstream_consumer="ShadowAIOrchestrator.candidate_ml_shadow",
            consumed_by_downstream=False,
            decision_id=decision_id,
            decision_influence="SHADOW_ONLY",
            rejection_reason=cand_error or f"baseline={baseline_action}",
        )

    # ------------------------------------------------------------------
    # 2. Per-1m-Bar Candle Agent + Per-5m-Bar Full Council Cycle
    # ------------------------------------------------------------------

    def evaluate_1m_bar_shadow(
        self,
        *,
        symbol: str,
        ts_close: datetime,
        df_1m: pd.DataFrame,
        baseline_direction: str,
        baseline_action: str,
        overlays_summary: dict[str, Any],
    ) -> None:
        """Run real CandleTimingAgent on every closed 1m bar; full multi-agent council every 5m."""
        decision_id = f"{symbol}|{ts_close.isoformat()}|SHADOW"
        input_ref = f"1m_bar:{symbol}:{ts_close.isoformat()}"

        # --- A. Real CandleTimingAgent (every closed 1m bar) ---
        bias_enum = (
            DirectionalBias.BULLISH
            if baseline_direction == "BULLISH"
            else (DirectionalBias.BEARISH if baseline_direction == "BEARISH" else DirectionalBias.NEUTRAL)
        )
        hyp = DirectionalHypothesis(
            symbol=symbol,
            direction=bias_enum,
            confidence=0.60,
            prob_next_day_up=0.60 if bias_enum == DirectionalBias.BULLISH else (0.40 if bias_enum == DirectionalBias.BEARISH else 0.50),
            expected_next_day_return_pct=0.0,
            news_sentiment_score=0.0,
            market_regime="NORMAL",
            observation_date=ts_close.date(),
            as_of_ist=ts_close,
            rationale=("Shadow candle evaluation hypothesis",),
        )

        def _run_candle() -> Any:
            return self.candle_agent.evaluate(
                hypothesis=hyp,
                bars_primary=df_1m,
                primary_timeframe="1m",
                as_of_ist=ts_close,
            )

        c_status, c_res, c_ms, c_err = self._run_bounded(_run_candle)
        c_rec = str(getattr(getattr(c_res, "decision", None), "value", "REJECT")) if c_res is not None else "ERROR"
        c_conf = float(getattr(c_res, "confidence", 0.0)) if c_res is not None else None
        c_bias = str(getattr(getattr(c_res, "candle_bias", None), "value", "NEUTRAL")) if c_res is not None else "UNKNOWN"
        with self._lock:
            self._latest_candle_by_symbol[symbol.upper()] = {
                "decision": c_rec,
                "candle_bias": c_bias,
                "confidence": c_conf,
                "ts_ist": ts_close.isoformat(),
            }
        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name="candle_timing_agent",
            agent_class="CandleTimingAgent",
            method_called="evaluate",
            timeframe="1m",
            invocation_reason="BAR_1M_CLOSE",
            input_reference=input_ref,
            input_provenance={"bars_1m": "LIVE"},
            input_summary={"bars": len(df_1m), "baseline_dir": baseline_direction},
            output_summary={"decision": c_rec, "candle_bias": c_bias},
            confidence=c_conf,
            recommendation=c_rec,
            execution_time_ms=c_ms,
            status=c_status,
            fallback_used=(c_status != "SUCCESS"),
            downstream_consumer="BullAgent+BearAgent+CentralDirectionalAgent",
            decision_id=decision_id,
            rejection_reason=c_err,
        )

        # --- B. Scheduled Real ResearchCacheAgent (09:00 / 12:00 / 14:00 IST, never per-minute) ---
        window_key = f"{ts_close.strftime('%Y-%m-%d')}-{ts_close.hour:02d}"
        if ts_close.hour in (9, 12, 14) and window_key not in self._research_windows_done:
            self._research_windows_done.add(window_key)
            r_status, r_res, r_ms, r_err = self._run_bounded(
                lambda: self.research_agent.evaluate(symbols=self.symbols, as_of_ist=ts_close)
            )
            r_dict = r_res.to_dict() if r_res is not None else {}
            self._latest_research = r_dict
            r_rec = r_dict.get("status", "NO_RESEARCH_DATA")
            self._record_event(
                timestamp_ist=ts_close,
                instrument="*",
                agent_name="research_agent",
                agent_class="ResearchCacheAgent",
                method_called="evaluate",
                timeframe="session",
                invocation_reason=f"SCHEDULED_RESEARCH_WINDOW_{ts_close.hour:02d}00_IST",
                input_reference=f"research_cache:{window_key}",
                input_provenance={"research_artefacts": "CACHED" if r_rec == "VALID_RESEARCH" else ("STALE" if r_rec == "STALE_RESEARCH" else "MISSING")},
                input_summary={"symbols": list(self.symbols), "source_files": r_dict.get("source_files", [])},
                output_summary=r_dict,
                confidence=1.0 if r_rec == "VALID_RESEARCH" else 0.0,
                recommendation=r_rec,
                execution_time_ms=r_ms,
                status=r_status,
                fallback_used=(r_rec != "VALID_RESEARCH"),
                data_quality="COMPLETE" if r_rec == "VALID_RESEARCH" else ("STALE" if r_rec == "STALE_RESEARCH" else "MISSING"),
                downstream_consumer="CentralMarketCouncil",
                decision_id=f"RESEARCH|{window_key}",
                rejection_reason=r_err,
            )

        # --- C. Full 5-minute Specialist + Bull/Bear + CentralDirectional + Council Cycle ---
        if ts_close.minute % 5 != 0 or len(df_1m) < 10:
            return

        candles_5m = self._build_5m_candles(symbol, df_1m)
        last_close = float(df_1m["close"].iloc[-1])
        vol_20m = float(df_1m["volume"].tail(20).sum()) if "volume" in df_1m.columns else 0.0
        est_half_spread = max(0.05, round(last_close * 0.0002, 2))

        # 1. Real TechnicalAnalysisAgent
        t_status, t_res, t_ms, t_err = self._run_bounded(lambda: self.technical_agent.analyze_candles(candles_5m))
        t_bias = str(getattr(t_res, "signal", "NEUTRAL")) if t_res is not None else "UNKNOWN"
        t_conf = float(getattr(t_res, "confidence", 0.0)) if t_res is not None else None
        t_rsi = getattr(t_res, "rsi_14", None) if t_res is not None else None
        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name="technical_agent",
            agent_class="TechnicalAnalysisAgent",
            method_called="analyze_candles",
            timeframe="5m",
            invocation_reason="BAR_5M_CLOSE",
            input_reference=f"5m_bars:{symbol}:{len(candles_5m)}",
            input_provenance={"bars_5m": "LIVE"},
            input_summary={"candles_5m": len(candles_5m), "last_close": round(last_close, 2)},
            output_summary={"signal": t_bias, "rsi_14": t_rsi},
            confidence=t_conf,
            recommendation=t_bias,
            execution_time_ms=t_ms,
            status=t_status,
            fallback_used=(t_status != "SUCCESS"),
            downstream_consumer="BullAgent+BearAgent+CentralDirectionalAgent",
            decision_id=decision_id,
            rejection_reason=t_err,
        )

        # 2. Real MicrostructureAgent
        m_status, m_res, m_ms, m_err = self._run_bounded(
            lambda: self.microstructure_agent.analyze_microstructure(
                symbol=symbol,
                exchange="NSE",
                best_bid=last_close - est_half_spread,
                best_ask=last_close + est_half_spread,
                traded_volume_20m=vol_20m,
                timestamp=ts_close,
            )
        )
        m_feas = str(getattr(m_res, "execution_feasibility", "UNKNOWN")) if m_res is not None else "ERROR"
        m_liq = str(getattr(m_res, "liquidity_status", "UNKNOWN")) if m_res is not None else "UNKNOWN"
        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name="microstructure_agent",
            agent_class="MicrostructureAgent",
            method_called="analyze_microstructure",
            timeframe="5m",
            invocation_reason="BAR_5M_CLOSE",
            input_reference=input_ref,
            input_provenance={"volume_20m": "LIVE", "bid_ask_spread": "STATIC_DEFAULT"},
            input_summary={"vol_20m": round(vol_20m, 1), "est_spread_abs": round(est_half_spread * 2, 2)},
            output_summary={"liquidity": m_liq, "feasibility": m_feas},
            confidence=1.0 if m_feas == "PASS" else 0.4,
            recommendation=m_feas,
            execution_time_ms=m_ms,
            status=m_status,
            fallback_used=(m_status != "SUCCESS"),
            downstream_consumer="BullAgent+BearAgent+CentralDirectionalAgent",
            decision_id=decision_id,
            rejection_reason=m_err,
        )

        # 3. Independent Real BullAgent & BearAgent
        shared_snapshot = {
            "candle_bias": c_bias if c_status == "SUCCESS" else None,
            "technical_bias": t_bias if t_status == "SUCCESS" else None,
            "microstructure_feasibility": m_feas if m_status == "SUCCESS" else None,
            "supertrend_direction": overlays_summary.get("supertrend_direction"),
            "orb_state": overlays_summary.get("orb_state"),
            "vwap_stretch": overlays_summary.get("vwap_stretch"),
            "rsi_14": t_rsi,
            "adx_14": overlays_summary.get("adx_14"),
        }
        bu_status, bu_res, bu_ms, bu_err = self._run_bounded(
            lambda: self.bull_agent.evaluate(symbol=symbol, timestamp_ist=ts_close, snapshot=shared_snapshot)
        )
        be_status, be_res, be_ms, be_err = self._run_bounded(
            lambda: self.bear_agent.evaluate(symbol=symbol, timestamp_ist=ts_close, snapshot=shared_snapshot)
        )

        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name="bull_agent",
            agent_class="BullAgent",
            method_called="evaluate",
            timeframe="5m",
            invocation_reason="BAR_5M_DEBATE",
            input_reference=input_ref,
            input_provenance={"specialist_snapshot": "LIVE"},
            input_summary=shared_snapshot,
            output_summary=bu_res.to_dict() if bu_res is not None else {},
            confidence=bu_res.confidence if bu_res is not None else None,
            recommendation=bu_res.recommendation if bu_res is not None else "ERROR",
            execution_time_ms=bu_ms,
            status=bu_status,
            fallback_used=(bu_status != "SUCCESS"),
            data_quality=bu_res.data_quality if bu_res is not None else "DEGRADED",
            downstream_consumer="CentralDirectionalAgent+Council",
            decision_id=decision_id,
            rejection_reason=bu_err,
        )
        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name="bear_agent",
            agent_class="BearAgent",
            method_called="evaluate",
            timeframe="5m",
            invocation_reason="BAR_5M_DEBATE",
            input_reference=input_ref,
            input_provenance={"specialist_snapshot": "LIVE"},
            input_summary=shared_snapshot,
            output_summary=be_res.to_dict() if be_res is not None else {},
            confidence=be_res.confidence if be_res is not None else None,
            recommendation=be_res.recommendation if be_res is not None else "ERROR",
            execution_time_ms=be_ms,
            status=be_status,
            fallback_used=(be_status != "SUCCESS"),
            data_quality=be_res.data_quality if be_res is not None else "DEGRADED",
            downstream_consumer="CentralDirectionalAgent+Council",
            decision_id=decision_id,
            rejection_reason=be_err,
        )

        # 4. Real CentralDirectionalAgent.evaluate_intraday()
        # Use genuine macro index context ONLY when supplied (never manufacture from individual stock signals).
        mc = self._macro_context or {}
        mc_src = str(mc.get("source") or "MISSING")
        eff_nifty = mc.get("nifty_trend") or "SIDEWAYS"
        eff_bn = mc.get("bank_nifty_trend") or "SIDEWAYS"
        eff_vix = mc.get("india_vix") if mc.get("india_vix") is not None else 14.0
        eff_vix_reg = mc.get("vix_regime") or "NORMAL"
        market_intel_provenance = {
            "nifty_trend": mc_src if mc.get("nifty_trend") else "MISSING",
            "bank_nifty_trend": mc_src if mc.get("bank_nifty_trend") else "MISSING",
            "india_vix": mc_src if mc.get("india_vix") is not None else "STATIC_DEFAULT",
            "fii_dii_bias": "STATIC_DEFAULT",
        }
        cd_status, cd_res, cd_ms, cd_err = self._run_bounded(
            lambda: self.central_directional_agent.evaluate_intraday(
                symbol=symbol,
                as_of_ist=ts_close,
                candle_assessment=c_res if c_status == "SUCCESS" else None,
                technical_assessment=t_res if t_status == "SUCCESS" else None,
                microstructure_assessment=m_res if m_status == "SUCCESS" else None,
                bull_assessment=bu_res if bu_status == "SUCCESS" else None,
                bear_assessment=be_res if be_status == "SUCCESS" else None,
                market_intel_provenance=market_intel_provenance,
            )
        )
        central_rec = cd_res["recommendation"] if isinstance(cd_res, dict) else "NEUTRAL"
        central_conf = float(cd_res["confidence"]) if isinstance(cd_res, dict) else 0.0
        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name="central_directional_agent",
            agent_class="CentralDirectionalAgent",
            method_called="evaluate_intraday",
            timeframe="5m",
            invocation_reason="BAR_5M_CONSOLIDATION",
            input_reference=input_ref,
            input_provenance=market_intel_provenance,
            input_summary={"missing_inputs": cd_res.get("missing_inputs", []) if isinstance(cd_res, dict) else []},
            output_summary=cd_res if isinstance(cd_res, dict) else {},
            confidence=central_conf,
            recommendation=central_rec,
            execution_time_ms=cd_ms,
            status=cd_status,
            fallback_used=(cd_status != "SUCCESS"),
            data_quality=cd_res.get("data_quality", "DEGRADED") if isinstance(cd_res, dict) else "DEGRADED",
            downstream_consumer="CentralMarketCouncil",
            decision_id=decision_id,
            rejection_reason=cd_err,
        )

        # 5. Real CentralMarketCouncil.evaluate_council()
        missing_agents = [
            name
            for name, st in (
                ("candle_timing_agent", c_status),
                ("technical_agent", t_status),
                ("microstructure_agent", m_status),
                ("bull_agent", bu_status),
                ("bear_agent", be_status),
                ("central_directional_agent", cd_status),
            )
            if st != "SUCCESS"
        ]
        # Genuine macro index feeds when supplied via update_macro_context(); otherwise SIDEWAYS + MISSING.
        macro_dir = (
            "BULLISH"
            if (eff_nifty == "BULLISH" and eff_bn == "BULLISH")
            else ("BEARISH" if (eff_nifty == "BEARISH" and eff_bn == "BEARISH") else "NEUTRAL")
        )
        market_intel = MarketIntelligenceMessage(
            timestamp=ts_close,
            nifty_trend=eff_nifty,
            bank_nifty_trend=eff_bn,
            india_vix=eff_vix,
            vix_regime=eff_vix_reg,
            advance_decline_ratio=1.2 if macro_dir == "BULLISH" else (0.8 if macro_dir == "BEARISH" else 1.0),
            fii_dii_bias="NEUTRAL",
            market_direction=macro_dir,
            confidence=0.70 if macro_dir != "NEUTRAL" else 0.0,
        )
        co_status, co_res, co_ms, co_err = self._run_bounded(
            lambda: self.council.evaluate_council(market_intel, news_intel=None, session_id=self.session_id)
        )
        co_posture = str(getattr(getattr(co_res, "posture", None), "value", "NEUTRAL")) if co_res is not None else "ERROR"
        disagrees_with_baseline = (
            (central_rec == "BULLISH" and baseline_action in ("SELL", "NONE"))
            or (central_rec == "BEARISH" and baseline_action in ("BUY", "NONE"))
        )
        self._record_event(
            timestamp_ist=ts_close,
            instrument=symbol,
            agent_name="central_market_council",
            agent_class="CentralMarketCouncil",
            method_called="evaluate_council",
            timeframe="5m",
            invocation_reason="BAR_5M_COUNCIL",
            input_reference=input_ref,
            input_provenance=market_intel_provenance,
            input_summary={"central_rec": central_rec, "missing_agents": missing_agents},
            output_summary={"posture": co_posture, "disagrees_with_baseline": disagrees_with_baseline},
            confidence=central_conf,
            recommendation=co_posture,
            execution_time_ms=co_ms,
            status=co_status,
            fallback_used=(co_status != "SUCCESS"),
            data_quality="COMPLETE" if not missing_agents else "PARTIAL",
            downstream_consumer="ShadowAuditLedger",
            consumed_by_downstream=False,
            decision_id=decision_id,
            rejection_reason=co_err,
        )

        council_record = {
            "session_id": self.session_id,
            "session_segment": self.session_segment,
            "timestamp_ist": ts_close.astimezone(IST_TZ).isoformat(),
            "instrument": symbol,
            "individual_recommendations": {
                "candle_timing_agent": c_bias if c_status == "SUCCESS" else "MISSING",
                "technical_agent": t_bias if t_status == "SUCCESS" else "MISSING",
                "microstructure_agent": m_feas if m_status == "SUCCESS" else "MISSING",
                "bull_agent": bu_res.recommendation if bu_res is not None else "MISSING",
                "bear_agent": be_res.recommendation if be_res is not None else "MISSING",
                "central_directional_agent": central_rec if cd_status == "SUCCESS" else "MISSING",
            },
            "bull_confidence": round(bu_res.confidence, 4) if bu_res is not None else None,
            "bear_confidence": round(be_res.confidence, 4) if be_res is not None else None,
            "disagreements": cd_res.get("disagreements", []) if isinstance(cd_res, dict) else [],
            "missing_agents": missing_agents,
            "market_intel_provenance": market_intel_provenance,
            "data_quality": cd_res.get("data_quality", "DEGRADED") if isinstance(cd_res, dict) else "DEGRADED",
            "central_recommendation": central_rec,
            "council_posture": co_posture,
            "baseline_action": baseline_action,
            "disagrees_with_baseline": disagrees_with_baseline,
        }
        with self._lock:
            with self.council_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(council_record, separators=(",", ":")) + "\n")
                fh.flush()
            self._latest_council_by_symbol[symbol] = council_record
            if disagrees_with_baseline:
                self._disagreement_count += 1

    # ------------------------------------------------------------------
    # Helpers & Summary
    # ------------------------------------------------------------------

    @staticmethod
    def _build_5m_candles(symbol: str, df_1m: pd.DataFrame) -> list[Candle5M]:
        work = df_1m.copy()
        if "timestamp" in work.columns:
            idx = pd.to_datetime(work["timestamp"])
            work = work.set_index(idx)
        agg = work.resample("5min").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        ).dropna()
        out: list[Candle5M] = []
        for ts, row in agg.iterrows():
            ts_dt = ts.to_pydatetime()
            if ts_dt.tzinfo is None:
                ts_dt = ts_dt.replace(tzinfo=IST_TZ)
            out.append(
                Candle5M(
                    symbol=symbol,
                    exchange="NSE",
                    timestamp=ts_dt,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                )
            )
        return out

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            agents_out: dict[str, Any] = {}
            for name, st in self._agent_stats.items():
                inv = st["invocations"]
                status = (
                    "SUCCESS"
                    if st["successes"] > 0 and st["errors"] == 0 and st["timeouts"] == 0
                    else ("TIMED_OUT" if st["timeouts"] > 0 else ("FAILED" if st["errors"] > 0 else "INVOKED"))
                )
                agents_out[name] = {
                    "agent_class": st["agent_class"],
                    "status": status,
                    "invocations": inv,
                    "successes": st["successes"],
                    "errors": st["errors"],
                    "timeouts": st["timeouts"],
                    "avg_ms": round(st["total_ms"] / inv, 2) if inv > 0 else 0.0,
                    "max_ms": round(st["max_ms"], 2),
                    "instruments_evaluated": sorted(st["instruments"]),
                    "timeframes": sorted(st["timeframes"]),
                    "last_invocation_ist": st["last_invocation_ist"],
                    "last_recommendation": st["last_recommendation"],
                }
            return {
                "shadow_only": True,
                "agents": agents_out,
                "latest_council_by_symbol": dict(self._latest_council_by_symbol),
                "latest_candle_by_symbol": dict(self._latest_candle_by_symbol),
                "disagreement_count": self._disagreement_count,
                "latest_research": self._latest_research,
            }

    def get_latest_symbol_signals(self, symbol: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Return (latest_candle_signal, latest_council_signal) for a symbol (read-only snapshot)."""
        sym = symbol.upper()
        with self._lock:
            candle = self._latest_candle_by_symbol.get(sym)
            council = self._latest_council_by_symbol.get(sym)
            return (dict(candle) if candle else None, dict(council) if council else None)
