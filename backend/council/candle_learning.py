"""Dedicated Candle Intelligence Learning Loop, Pattern Intelligence & Cross-Agent Attribution.

Joins immutable ``CandleObservationRecord`` entries with their settled
``AgentOutcomeRecord``s in ``UnifiedPerformanceLedger`` to evaluate:
- Individual candlestick patterns & structural events (breakouts, reversals, VWAP, EMA)
- Pattern + structural combinations across timeframes, market regimes, RVOL buckets,
  trend direction, Nifty direction, symbol, and trading session bucket
- Stop-loss effectiveness, false breakout frequency, and failed reversal frequency
- 8-case Cross-Agent learning matrix (Candle vs. Central, Quant, Market, Execution, Risk)
- Persistent auditable Candle Agent Memory (every conclusion includes sample size,
  evaluation period, Wilson 95% CI, and supporting outcome record IDs)

Safeguard: Strictly read-only. Never modifies ``CandleTimingAgent`` thresholds or rules
(``thresholds_auto_modified=False``).
"""
from __future__ import annotations

import json
import os
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from backend.council.learning_engine import compute_metrics_for_outcomes
from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import (
    AgentOutcomeRecord,
    AgentPredictionRecord,
    CandleObservationRecord,
    canonical_sha256,
)

IST = ZoneInfo("Asia/Kolkata")


def _atomic_write_json(payload: dict[str, Any], target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), encoding="utf-8")
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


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


def _compute_trade_diagnostics_summary(outcomes: list[AgentOutcomeRecord]) -> dict[str, Any]:
    sl_evaluated = [o for o in outcomes if o.stop_loss_hit is not None]
    sl_hits = [o for o in sl_evaluated if o.stop_loss_hit is True]
    sl_eff = [o for o in sl_hits if o.stop_loss_effective is True]

    brk_eval = [o for o in outcomes if o.false_breakout is not None]
    false_brk = [o for o in brk_eval if o.false_breakout is True]

    rev_eval = [o for o in outcomes if o.failed_reversal is not None]
    failed_rev = [o for o in rev_eval if o.failed_reversal is True]

    return {
        "stop_loss_evaluated_count": len(sl_evaluated),
        "stop_loss_hit_count": len(sl_hits),
        "stop_loss_effective_count": len(sl_eff),
        "stop_loss_effectiveness_rate": round(len(sl_eff) / len(sl_hits), 4) if sl_hits else None,
        "breakout_evaluated_count": len(brk_eval),
        "false_breakout_count": len(false_brk),
        "false_breakout_frequency": round(len(false_brk) / len(brk_eval), 4) if brk_eval else None,
        "reversal_evaluated_count": len(rev_eval),
        "failed_reversal_count": len(failed_rev),
        "failed_reversal_frequency": round(len(failed_rev) / len(rev_eval), 4) if rev_eval else None,
    }


def evaluate_candle_cross_agent_learning(ledger: UnifiedPerformanceLedger) -> dict[str, Any]:
    """Evaluate all 8 required cross-agent learning cases comparing Candle vs peer agents.

    Cases tracked per matured (symbol, observation_date, horizon) bucket:
    1. ``candle_correct_central_wrong``
    2. ``candle_wrong_central_correct``
    3. ``both_correct``
    4. ``both_wrong``
    5. ``candle_avoided_poor_entry_despite_bullish_central``
    6. ``candle_missed_profit_despite_correct_central``
    7. ``risk_agent_prevented_loss``
    8. ``execution_agent_rejected_unsuitable_entry``
    """
    preds = {p.prediction_id: p for p in ledger.list_predictions()}
    all_matured = [o for o in ledger.list_outcomes() if o.outcome_status == "MATURED"]

    genuine_buckets: dict[tuple[str, str, str], dict[str, tuple[AgentPredictionRecord, AgentOutcomeRecord]]] = defaultdict(dict)
    synthetic_baseline_outcomes = 0
    for o in all_matured:
        p = preds.get(o.prediction_id)
        if p is None:
            continue
        if p.record_source == "SYNTHETIC_BASELINE" or o.record_source == "SYNTHETIC_BASELINE":
            synthetic_baseline_outcomes += 1
            continue
        genuine_buckets[(o.symbol, p.observation_date, o.horizon)][p.agent_id] = (p, o)

    cases: dict[str, list[dict[str, Any]]] = {
        "candle_correct_central_wrong": [],
        "candle_wrong_central_correct": [],
        "both_correct": [],
        "both_wrong": [],
        "candle_avoided_poor_entry_despite_bullish_central": [],
        "candle_missed_profit_despite_correct_central": [],
        "risk_agent_prevented_loss": [],
        "execution_agent_rejected_unsuitable_entry": [],
    }
    peer_comparisons: dict[str, dict[str, int]] = defaultdict(
        lambda: {"co_evaluated": 0, "candle_right_peer_wrong": 0, "candle_wrong_peer_right": 0, "both_right": 0, "both_wrong": 0}
    )
    genuine_central_co_evals = 0

    for (sym, obs_date, horizon), agents_map in sorted(genuine_buckets.items()):
        candle_pair = agents_map.get("candle_timing_agent")
        central_pair = agents_map.get("central_directional_agent")

        if candle_pair is not None and central_pair is not None:
            genuine_central_co_evals += 1
            cp, co = candle_pair
            cent_p, cent_o = central_pair
            rec_ref = {
                "symbol": sym,
                "observation_date": obs_date,
                "horizon": horizon,
                "candle_outcome_id": co.outcome_id,
                "central_outcome_id": cent_o.outcome_id,
                "actual_return_pct": co.actual_return_pct,
            }
            if co.is_correct is True and cent_o.is_correct is False:
                cases["candle_correct_central_wrong"].append(rec_ref)
            elif co.is_correct is False and cent_o.is_correct is True:
                cases["candle_wrong_central_correct"].append(rec_ref)
            elif co.is_correct is True and cent_o.is_correct is True:
                cases["both_correct"].append(rec_ref)
            elif co.is_correct is False and cent_o.is_correct is False:
                cases["both_wrong"].append(rec_ref)

            candle_act = str(cp.action_recommendation or "").upper()
            candle_held_back = (
                candle_act in ("WAIT", "NO_TRADE", "NO TRADE", "CONTRADICT_CENTRAL", "REJECT")
                or cp.direction != "BULLISH"
            )
            if cent_p.direction == "BULLISH" and candle_held_back:
                if co.actual_return_pct <= -0.25 or co.avoided_loss:
                    cases["candle_avoided_poor_entry_despite_bullish_central"].append(rec_ref)
                elif (cent_o.is_correct is True and co.actual_return_pct >= 0.50) or co.missed_opportunity:
                    cases["candle_missed_profit_despite_correct_central"].append(rec_ref)

        # Pairwise comparison of Candle against every other genuine directional peer
        if candle_pair is not None:
            _, co = candle_pair
            for aid, (_, peer_o) in agents_map.items():
                if aid == "candle_timing_agent":
                    continue
                if co.is_correct is None or peer_o.is_correct is None:
                    continue
                st = peer_comparisons[aid]
                st["co_evaluated"] += 1
                if co.is_correct and not peer_o.is_correct:
                    st["candle_right_peer_wrong"] += 1
                elif not co.is_correct and peer_o.is_correct:
                    st["candle_wrong_peer_right"] += 1
                elif co.is_correct and peer_o.is_correct:
                    st["both_right"] += 1
                else:
                    st["both_wrong"] += 1

        # Case 7: Risk Agent prevented a loss
        for aid, (rp, ro) in agents_map.items():
            if rp.pillar == "RISK" and str(rp.action_recommendation or "").upper() in ("REJECT", "HALTED", "STOP_ALL"):
                if ro.actual_return_pct <= -0.25 or ro.avoided_loss:
                    cases["risk_agent_prevented_loss"].append(
                        {
                            "symbol": sym,
                            "observation_date": obs_date,
                            "horizon": horizon,
                            "agent_id": aid,
                            "outcome_id": ro.outcome_id,
                            "actual_return_pct": ro.actual_return_pct,
                        }
                    )

        # Case 8: Execution Agent rejected an unsuitable entry
        for aid, (ep, eo) in agents_map.items():
            if ep.pillar == "EXECUTION" and str(ep.action_recommendation or "").upper() == "REJECT":
                if eo.actual_return_pct <= 0.0 or eo.avoided_loss:
                    cases["execution_agent_rejected_unsuitable_entry"].append(
                        {
                            "symbol": sym,
                            "observation_date": obs_date,
                            "horizon": horizon,
                            "agent_id": aid,
                            "outcome_id": eo.outcome_id,
                            "actual_return_pct": eo.actual_return_pct,
                        }
                    )

    central_status = "AVAILABLE" if genuine_central_co_evals > 0 else "CENTRAL_COMPARISON_UNAVAILABLE"

    return {
        "central_comparison_status": central_status,
        "genuine_central_co_evaluations": genuine_central_co_evals,
        "excluded_synthetic_baseline_outcomes": synthetic_baseline_outcomes,
        "case_counts": {k: len(v) for k, v in cases.items()},
        "cases": cases,
        "peer_comparisons": dict(sorted(peer_comparisons.items())),
    }


class CandleIntelligenceLearningLoop:
    """Evaluates Candle Intelligence across patterns, structural events, contexts & peers."""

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
        by_timeframe: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_symbol: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_session: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_nifty: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_ema_alignment: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_structural: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_combo: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_rvol: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_trend_15m: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_regime: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_pattern_ema: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_composite_condition: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)

        matched_obs_count = 0
        eval_dates: list[str] = []
        for obs in observations:
            matched = outcomes_by_pred.get(obs.prediction_id)
            if not matched:
                continue
            matched_obs_count += 1
            eval_dates.append(obs.observation_timestamp.astimezone(IST).date().isoformat())
            align_bucket = classify_central_alignment(obs)
            rvol_b = bucket_rvol(obs.rvol)
            trend_15m_b = str(obs.trend_15m or "UNKNOWN").upper()
            regime_b = str(obs.market_regime or "UNKNOWN")
            ema_b = bucket_ema_position(obs.above_ema_21)
            ema_align_b = str(obs.ema_alignment or "UNKNOWN").upper()
            nifty_b = str(obs.nifty_direction or "UNKNOWN").upper()
            session_b = str(obs.market_session or "UNKNOWN")
            patterns = obs.patterns if obs.patterns else ("NO_PATTERN",)
            struct_events = obs.structural_events if obs.structural_events else ()

            for out in matched:
                standalone_outcomes.append(out)
                by_alignment[align_bucket].append(out)
                by_timeframe[obs.primary_timeframe].append(out)
                by_symbol[obs.symbol].append(out)
                by_session[session_b].append(out)
                by_nifty[nifty_b].append(out)
                by_ema_alignment[ema_align_b].append(out)

                for se in struct_events:
                    by_structural[se].append(out)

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
                    for se in struct_events:
                        by_pattern_combo[f"{pat}+{se}"].append(out)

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

        by_pattern_summary = _summarize(by_pattern)
        # Guard against confusing frequency with predictive value
        high_value_patterns: list[str] = []
        frequent_but_unproven: list[str] = []
        for pat, m in by_pattern_summary.items():
            if m["directional_sample_size"] >= self.min_samples:
                if (
                    (m["accuracy_ci_low"] or 0.0) >= 0.50
                    and (m["mean_net_return_after_costs_pct"] or 0.0) > 0.0
                ):
                    high_value_patterns.append(pat)
                else:
                    frequent_but_unproven.append(pat)

        cross_agent = evaluate_candle_cross_agent_learning(self.ledger)
        trade_diag = _compute_trade_diagnostics_summary(standalone_outcomes)
        eval_period = (
            {"start_date": min(eval_dates), "end_date": max(eval_dates)}
            if eval_dates else {"start_date": None, "end_date": None}
        )

        return {
            "total_candle_observations": len(observations),
            "settled_candle_observations": matched_obs_count,
            "unsettled_candle_observations": max(0, len(observations) - matched_obs_count),
            "evaluation_period": eval_period,
            "min_samples_threshold": self.min_samples,
            "thresholds_auto_modified": False,  # Non-negotiable safeguard
            "standalone_candle": standalone_summary,
            "trade_diagnostics": trade_diag,
            "high_value_patterns": high_value_patterns,
            "frequent_but_unproven_patterns": frequent_but_unproven,
            "by_central_alignment": _summarize(by_alignment),
            "by_timeframe": _summarize(by_timeframe),
            "by_symbol": _summarize(by_symbol),
            "by_market_session": _summarize(by_session),
            "by_nifty_direction": _summarize(by_nifty),
            "by_ema_alignment": _summarize(by_ema_alignment),
            "by_pattern": by_pattern_summary,
            "by_structural_event": _summarize(by_structural),
            "by_pattern_combination": _summarize(by_pattern_combo),
            "by_pattern_rvol": _summarize(by_pattern_rvol),
            "by_pattern_trend_15m": _summarize(by_pattern_trend_15m),
            "by_pattern_regime": _summarize(by_pattern_regime),
            "by_pattern_ema21": _summarize(by_pattern_ema),
            "by_composite_condition": _summarize(by_composite_condition),
            "cross_agent_learning": cross_agent,
        }


class CandleAgentMemoryStore:
    """Persistent, auditable evidence-based memory specifically for Candle Agent retrieval."""

    def __init__(
        self,
        ledger: UnifiedPerformanceLedger,
        memory_path: str | Path = "data/council/memory/candle_agent_memory.json",
        *,
        min_samples: int = 10,
    ) -> None:
        self.ledger = ledger
        self.memory_path = Path(memory_path)
        self.min_samples = min_samples

    def build_and_persist(self) -> dict[str, Any]:
        loop = CandleIntelligenceLearningLoop(self.ledger, min_samples=self.min_samples)
        report = loop.evaluate()
        eval_period = report["evaluation_period"]

        outcomes_by_pred = {
            o.prediction_id: o for o in self.ledger.list_outcomes() if o.outcome_status == "MATURED"
        }
        observations = self.ledger.list_candle_observations()

        # Index supporting outcome IDs for auditability
        pat_regime_ids: dict[str, list[str]] = defaultdict(list)
        pat_rvol_ids: dict[str, list[str]] = defaultdict(list)
        false_brk_by_pat: dict[str, list[str]] = defaultdict(list)
        pat_total_brk: dict[str, int] = defaultdict(int)
        successful_waits: list[dict[str, Any]] = []

        for obs in observations:
            out = outcomes_by_pred.get(obs.prediction_id)
            if out is None:
                continue
            rvol_b = bucket_rvol(obs.rvol)
            reg = obs.market_regime or "UNKNOWN"
            for pat in (obs.patterns or ("NO_PATTERN",)):
                pat_regime_ids[f"{pat}|regime={reg}"].append(out.outcome_id)
                pat_rvol_ids[f"{pat}|rvol={rvol_b}"].append(out.outcome_id)
                if out.false_breakout is not None:
                    pat_total_brk[pat] += 1
                    if out.false_breakout:
                        false_brk_by_pat[pat].append(out.outcome_id)
            if out.avoided_loss and str(obs.candle_decision).upper() in ("WAIT", "NO_TRADE", "REJECT", "CONTRADICT_CENTRAL"):
                successful_waits.append(
                    {
                        "symbol": obs.symbol,
                        "observation_timestamp": obs.observation_timestamp.isoformat(),
                        "candle_decision": obs.candle_decision,
                        "avoided_loss_pct": out.avoided_loss_pct,
                        "outcome_id": out.outcome_id,
                    }
                )

        def _extract_regime_patterns(regime_keyword: str, *, want_working: bool) -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            for key, m in report["by_pattern_regime"].items():
                if regime_keyword not in key.upper():
                    continue
                n = m["directional_sample_size"]
                if n < self.min_samples:
                    continue
                acc = m["directional_accuracy"] or 0.0
                net = m["mean_net_return_after_costs_pct"] or 0.0
                if want_working and (m["accuracy_ci_low"] or 0.0) >= 0.50 and net > 0.0:
                    found.append(
                        {
                            "pattern_regime": key,
                            "sample_size": n,
                            "evaluation_period": eval_period,
                            "directional_accuracy": acc,
                            "confidence_ci_95": [m["accuracy_ci_low"], m["accuracy_ci_high"]],
                            "mean_net_return_pct": net,
                            "supporting_outcome_ids": pat_regime_ids.get(key, [])[:25],
                        }
                    )
                elif (not want_working) and (acc < 0.48 or net < 0.0):
                    found.append(
                        {
                            "pattern_regime": key,
                            "sample_size": n,
                            "evaluation_period": eval_period,
                            "directional_accuracy": acc,
                            "confidence_ci_95": [m["accuracy_ci_low"], m["accuracy_ci_high"]],
                            "mean_net_return_pct": net,
                            "supporting_outcome_ids": pat_regime_ids.get(key, [])[:25],
                        }
                    )
            return found

        volume_dependent: list[dict[str, Any]] = []
        for pat in report["by_pattern"]:
            elev = report["by_pattern_rvol"].get(f"{pat}|rvol=ELEVATED")
            low = report["by_pattern_rvol"].get(f"{pat}|rvol=LOW")
            if elev and elev["directional_sample_size"] >= self.min_samples:
                elev_acc = elev["directional_accuracy"] or 0.0
                low_acc = low["directional_accuracy"] if (low and low["directional_sample_size"] >= 3) else None
                if elev_acc >= 0.55 and (low_acc is None or elev_acc - low_acc >= 0.10):
                    volume_dependent.append(
                        {
                            "pattern": pat,
                            "elevated_rvol_accuracy": elev_acc,
                            "low_rvol_accuracy": low_acc,
                            "sample_size": elev["directional_sample_size"],
                            "evaluation_period": eval_period,
                            "confidence_ci_95": [elev["accuracy_ci_low"], elev["accuracy_ci_high"]],
                            "supporting_outcome_ids": pat_rvol_ids.get(f"{pat}|rvol=ELEVATED", [])[:25],
                        }
                    )

        false_breakout_prone: list[dict[str, Any]] = []
        for pat, tot in sorted(pat_total_brk.items()):
            fb_ids = false_brk_by_pat.get(pat, [])
            if tot >= self.min_samples and (len(fb_ids) / tot) >= 0.40:
                false_breakout_prone.append(
                    {
                        "pattern": pat,
                        "sample_size": tot,
                        "false_breakout_rate": round(len(fb_ids) / tot, 4),
                        "evaluation_period": eval_period,
                        "supporting_outcome_ids": fb_ids[:25],
                    }
                )

        payload: dict[str, Any] = {
            "layer": "candle_agent_memory",
            "generated_at": datetime.now(IST).isoformat(),
            "evidence_based_only": True,
            "min_samples_threshold": self.min_samples,
            "evaluation_period": eval_period,
            "historical_pattern_performance": report["by_pattern"],
            "patterns_working_in_bullish_markets": _extract_regime_patterns("BULL", want_working=True),
            "patterns_working_in_bearish_markets": _extract_regime_patterns("BEAR", want_working=True),
            "patterns_failing_in_sideways_markets": _extract_regime_patterns("SIDEWAYS", want_working=False),
            "patterns_requiring_volume_confirmation": volume_dependent,
            "patterns_prone_to_false_breakouts": false_breakout_prone,
            "central_disagreement_history": report["cross_agent_learning"]["case_counts"],
            "successful_wait_and_rejected_entries": successful_waits,
        }
        payload["sha256"] = canonical_sha256(payload)
        _atomic_write_json(payload, self.memory_path)
        return payload

    def load(self) -> Optional[dict[str, Any]]:
        if not self.memory_path.is_file():
            return None
        return json.loads(self.memory_path.read_text(encoding="utf-8"))
