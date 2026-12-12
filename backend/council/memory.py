"""Three-layer evidence-based memory for the BharatAlpha Intelligence Council.

Layers:
1. **Individual Agent Memory**: Per-agent historical metrics, regime strengths/weaknesses,
   and diagnostic profiles derived strictly from ``UnifiedPerformanceLedger``.
2. **Collective Intelligence Memory**: Pairwise cross-agent and agent×regime interaction
   outcomes (e.g., ``candle_timing_agent:BEARISH + central_directional_agent:BULLISH``,
   ``quant_ml_ensemble:BULLISH + execution_microstructure:REJECT``), measuring whether
   each combination improves or degrades decision quality relative to standalone baselines.
3. **Strategy Memory**: Only agent/condition combinations that pass strict sample-size,
   confidence-interval, net-return, profit-factor, and chronological out-of-sample (OOS)
   validation gates.

Safeguard: Memory is computed 100% from recorded ledger evidence — zero LLM assumptions.
"""
from __future__ import annotations

import json
import os
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from backend.council.learning_engine import (
    SharedLearningEngine,
    wilson_confidence_interval,
)
from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import (
    AgentOutcomeRecord,
    AgentPredictionRecord,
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


def _agent_state_token(pred: AgentPredictionRecord) -> str:
    """Canonical compact state label for an agent prediction."""
    if pred.pillar in ("EXECUTION", "RISK"):
        act = str(pred.action_recommendation or "UNKNOWN").strip().upper()
        return f"{pred.agent_id}:{act}"
    return f"{pred.agent_id}:{pred.direction}"


@dataclass(frozen=True)
class InteractionMemoryEntry:
    combination_key: str
    horizon: str
    sample_size: int
    positive_return_rate: Optional[float]
    ci_low: Optional[float]
    ci_high: Optional[float]
    mean_actual_return_pct: Optional[float]
    mean_net_return_pct: Optional[float]
    mean_mfe_pct: Optional[float]
    mean_mae_pct: Optional[float]
    baseline_return_pct: Optional[float]
    delta_vs_baseline_pct: Optional[float]
    effect_verdict: str  # "IMPROVES" | "DEGRADES" | "NEUTRAL" | "INSUFFICIENT_SAMPLE"

    def to_dict(self) -> dict[str, Any]:
        return {
            "combination_key": self.combination_key,
            "horizon": self.horizon,
            "sample_size": self.sample_size,
            "positive_return_rate": self.positive_return_rate,
            "ci_low": self.ci_low,
            "ci_high": self.ci_high,
            "mean_actual_return_pct": self.mean_actual_return_pct,
            "mean_net_return_pct": self.mean_net_return_pct,
            "mean_mfe_pct": self.mean_mfe_pct,
            "mean_mae_pct": self.mean_mae_pct,
            "baseline_return_pct": self.baseline_return_pct,
            "delta_vs_baseline_pct": self.delta_vs_baseline_pct,
            "effect_verdict": self.effect_verdict,
        }


@dataclass(frozen=True)
class StrategyMemoryEntry:
    strategy_key: str
    combination_key: str
    horizon: str
    market_regime: str
    total_samples: int
    in_sample_count: int
    oos_count: int
    oos_positive_rate: Optional[float]
    oos_ci_low: Optional[float]
    oos_mean_net_return_pct: Optional[float]
    oos_profit_factor: Optional[float]
    validated_oos: bool
    rejection_reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_key": self.strategy_key,
            "combination_key": self.combination_key,
            "horizon": self.horizon,
            "market_regime": self.market_regime,
            "total_samples": self.total_samples,
            "in_sample_count": self.in_sample_count,
            "oos_count": self.oos_count,
            "oos_positive_rate": self.oos_positive_rate,
            "oos_ci_low": self.oos_ci_low,
            "oos_mean_net_return_pct": self.oos_mean_net_return_pct,
            "oos_profit_factor": self.oos_profit_factor,
            "validated_oos": self.validated_oos,
            "rejection_reasons": list(self.rejection_reasons),
        }


def _profit_factor(returns: list[float]) -> Optional[float]:
    if not returns:
        return None
    gains = sum(r for r in returns if r > 0)
    losses = abs(sum(r for r in returns if r < 0))
    if losses == 0.0:
        return 999.0 if gains > 0 else 0.0
    return round(gains / losses, 4)


class CollectiveMemoryStore:
    """Computes, persists, and loads BharatAlpha's 3 evidence-based memory layers."""

    def __init__(
        self,
        ledger: UnifiedPerformanceLedger,
        memory_dir: str | Path = "data/council/memory",
        *,
        min_agent_samples: int = 20,
        min_interaction_samples: int = 5,
        min_strategy_oos_samples: int = 10,
    ) -> None:
        self.ledger = ledger
        self.memory_dir = Path(memory_dir)
        self.min_agent_samples = min_agent_samples
        self.min_interaction_samples = min_interaction_samples
        self.min_strategy_oos_samples = min_strategy_oos_samples

    def build_individual_memory(self) -> dict[str, Any]:
        """Layer 1: Per-agent historical performance and validated observations."""
        engine = SharedLearningEngine(self.ledger, min_samples=self.min_agent_samples)
        eval_report = engine.evaluate()

        agents_mem: dict[str, Any] = {}
        for agent_id, metrics in eval_report["by_agent"].items():
            regime_map = eval_report["by_agent_regime"].get(agent_id, {})
            best_regime = None
            worst_regime = None
            qualified = [
                (reg, m) for reg, m in regime_map.items()
                if m.get("directional_accuracy") is not None and m.get("directional_sample_size", 0) >= 3
            ]
            if qualified:
                qualified.sort(key=lambda x: x[1]["directional_accuracy"], reverse=True)
                best_regime = {"regime": qualified[0][0], "accuracy": qualified[0][1]["directional_accuracy"],
                               "samples": qualified[0][1]["directional_sample_size"]}
                worst_regime = {"regime": qualified[-1][0], "accuracy": qualified[-1][1]["directional_accuracy"],
                                "samples": qualified[-1][1]["directional_sample_size"]}

            agents_mem[agent_id] = {
                "metrics": metrics,
                "profiles": eval_report["agent_profiles"].get(agent_id, []),
                "best_regime": best_regime,
                "worst_regime": worst_regime,
                "disagreement_stats": eval_report["agreement_vs_disagreement"]["per_agent_disagreement"].get(agent_id),
            }

        payload = {
            "layer": "individual_agent_memory",
            "generated_at": datetime.now(IST).isoformat(),
            "evidence_based_only": True,
            "agents": agents_mem,
        }
        payload["sha256"] = canonical_sha256(payload)
        return payload

    def build_collective_memory(self) -> dict[str, Any]:
        """Layer 2: Pairwise cross-agent and agent×regime interaction outcomes."""
        preds = {p.prediction_id: p for p in self.ledger.list_predictions()}
        outcomes = [o for o in self.ledger.list_outcomes() if o.outcome_status == "MATURED"]

        # Group settled outcomes by (symbol, observation_date, horizon)
        buckets: dict[tuple[str, str, str], list[tuple[AgentPredictionRecord, AgentOutcomeRecord]]] = defaultdict(list)
        single_agent_returns: dict[tuple[str, str], list[float]] = defaultdict(list)

        for o in outcomes:
            p = preds.get(o.prediction_id)
            if p is None:
                continue
            buckets[(o.symbol, p.observation_date, o.horizon)].append((p, o))
            single_agent_returns[(_agent_state_token(p), o.horizon)].append(o.actual_return_pct)

        # Collect pairwise combinations AND (agent_state + market_regime) combinations
        pair_samples: dict[tuple[str, str], list[AgentOutcomeRecord]] = defaultdict(list)
        pair_primary_token: dict[tuple[str, str], str] = {}

        for (_, _, horizon), items in buckets.items():
            # Deduplicate by agent_id within a single (symbol, date, horizon)
            by_agent: dict[str, tuple[AgentPredictionRecord, AgentOutcomeRecord]] = {}
            for p, o in items:
                by_agent[p.agent_id] = (p, o)

            tokens = sorted((_agent_state_token(p), p, o) for p, o in by_agent.values())
            for (tok_a, _, out_a), (tok_b, _, _) in combinations(tokens, 2):
                combo = f"{tok_a} + {tok_b}"
                pair_samples[(combo, horizon)].append(out_a)
                pair_primary_token[(combo, horizon)] = tok_a

            # Also record agent_state + market_regime interaction
            for tok, p, out in tokens:
                if p.market_regime:
                    combo = f"{tok} + regime:{p.market_regime}"
                    pair_samples[(combo, horizon)].append(out)
                    pair_primary_token[(combo, horizon)] = tok

        entries: list[dict[str, Any]] = []
        for (combo, horizon), outs in sorted(pair_samples.items()):
            n = len(outs)
            pos_count = sum(1 for o in outs if o.actual_return_pct > 0)
            pos_rate = round(pos_count / n, 4) if n > 0 else None
            ci_low, ci_high = wilson_confidence_interval(pos_count, n)
            mean_ret = round(sum(o.actual_return_pct for o in outs) / n, 4) if n > 0 else None
            net_rets = [o.net_return_after_costs_pct for o in outs if o.net_return_after_costs_pct is not None]
            mean_net = round(sum(net_rets) / len(net_rets), 4) if net_rets else None
            mfes = [o.mfe_pct for o in outs if o.mfe_pct is not None]
            maes = [o.mae_pct for o in outs if o.mae_pct is not None]
            mean_mfe = round(sum(mfes) / len(mfes), 4) if mfes else None
            mean_mae = round(sum(maes) / len(maes), 4) if maes else None

            base_tok = pair_primary_token[(combo, horizon)]
            base_rets = single_agent_returns.get((base_tok, horizon), [])
            base_mean = round(sum(base_rets) / len(base_rets), 4) if base_rets else None
            delta = round(mean_ret - base_mean, 4) if (mean_ret is not None and base_mean is not None) else None

            if n < self.min_interaction_samples:
                verdict = "INSUFFICIENT_SAMPLE"
            elif delta is not None and delta >= 0.25:
                verdict = "IMPROVES"
            elif delta is not None and delta <= -0.25:
                verdict = "DEGRADES"
            else:
                verdict = "NEUTRAL"

            entries.append(
                InteractionMemoryEntry(
                    combination_key=combo,
                    horizon=horizon,
                    sample_size=n,
                    positive_return_rate=pos_rate,
                    ci_low=ci_low,
                    ci_high=ci_high,
                    mean_actual_return_pct=mean_ret,
                    mean_net_return_pct=mean_net,
                    mean_mfe_pct=mean_mfe,
                    mean_mae_pct=mean_mae,
                    baseline_return_pct=base_mean,
                    delta_vs_baseline_pct=delta,
                    effect_verdict=verdict,
                ).to_dict()
            )

        payload = {
            "layer": "collective_intelligence_memory",
            "generated_at": datetime.now(IST).isoformat(),
            "evidence_based_only": True,
            "min_interaction_samples": self.min_interaction_samples,
            "interactions": entries,
        }
        payload["sha256"] = canonical_sha256(payload)
        return payload

    def build_strategy_memory(
        self,
        *,
        oos_fraction: float = 0.40,
        min_oos_ci_low: float = 0.45,
        min_oos_profit_factor: float = 1.15,
    ) -> dict[str, Any]:
        """Layer 3: Combinations that demonstrate reliable chronological OOS performance."""
        preds = {p.prediction_id: p for p in self.ledger.list_predictions()}
        outcomes = [o for o in self.ledger.list_outcomes() if o.outcome_status == "MATURED"]

        buckets: dict[tuple[str, str, str], list[tuple[AgentPredictionRecord, AgentOutcomeRecord]]] = defaultdict(list)
        for o in outcomes:
            p = preds.get(o.prediction_id)
            if p is not None:
                buckets[(o.symbol, p.observation_date, o.horizon)].append((p, o))

        # Group by (combination_key, horizon, market_regime) chronologically
        grouped: dict[tuple[str, str, str], list[tuple[datetime, AgentOutcomeRecord]]] = defaultdict(list)
        for (_, _, horizon), items in buckets.items():
            by_agent = {p.agent_id: (p, o) for p, o in items}
            tokens = sorted((_agent_state_token(p), p, o) for p, o in by_agent.values())
            for (tok_a, p_a, out_a), (tok_b, _, _) in combinations(tokens, 2):
                combo = f"{tok_a} + {tok_b}"
                regime = p_a.market_regime or "UNKNOWN"
                grouped[(combo, horizon, regime)].append((out_a.prediction_timestamp, out_a))

        validated_strategies: list[dict[str, Any]] = []
        rejected_candidates: list[dict[str, Any]] = []

        for (combo, horizon, regime), ts_outs in sorted(grouped.items()):
            ts_outs.sort(key=lambda x: x[0])
            total = len(ts_outs)
            split_idx = max(1, int(round(total * (1.0 - oos_fraction))))
            oos_outs = [o for _, o in ts_outs[split_idx:]]
            in_sample_n = split_idx
            oos_n = len(oos_outs)

            oos_pos = sum(1 for o in oos_outs if o.actual_return_pct > 0)
            oos_rate = round(oos_pos / oos_n, 4) if oos_n > 0 else None
            oos_ci_low, _ = wilson_confidence_interval(oos_pos, oos_n)
            oos_net_rets = [
                o.net_return_after_costs_pct if o.net_return_after_costs_pct is not None else o.actual_return_pct
                for o in oos_outs
            ]
            oos_mean_net = round(sum(oos_net_rets) / len(oos_net_rets), 4) if oos_net_rets else None
            oos_pf = _profit_factor(oos_net_rets)

            reasons: list[str] = []
            if oos_n < self.min_strategy_oos_samples:
                reasons.append(f"OOS sample size {oos_n} < {self.min_strategy_oos_samples}")
            if oos_ci_low is None or oos_ci_low < min_oos_ci_low:
                reasons.append(f"OOS Wilson CI low ({oos_ci_low}) < {min_oos_ci_low}")
            if oos_mean_net is None or oos_mean_net <= 0.0:
                reasons.append(f"OOS mean net return ({oos_mean_net}%) <= 0%")
            if oos_pf is None or oos_pf < min_oos_profit_factor:
                reasons.append(f"OOS profit factor ({oos_pf}) < {min_oos_profit_factor}")

            entry = StrategyMemoryEntry(
                strategy_key=f"{combo}|{horizon}|{regime}",
                combination_key=combo,
                horizon=horizon,
                market_regime=regime,
                total_samples=total,
                in_sample_count=in_sample_n,
                oos_count=oos_n,
                oos_positive_rate=oos_rate,
                oos_ci_low=oos_ci_low,
                oos_mean_net_return_pct=oos_mean_net,
                oos_profit_factor=oos_pf,
                validated_oos=(len(reasons) == 0),
                rejection_reasons=tuple(reasons),
            ).to_dict()

            if entry["validated_oos"]:
                validated_strategies.append(entry)
            else:
                rejected_candidates.append(entry)

        payload = {
            "layer": "strategy_memory",
            "generated_at": datetime.now(IST).isoformat(),
            "evidence_based_only": True,
            "min_strategy_oos_samples": self.min_strategy_oos_samples,
            "validated_strategies": validated_strategies,
            "rejected_or_insufficient_count": len(rejected_candidates),
            "rejected_or_insufficient": rejected_candidates,
        }
        payload["sha256"] = canonical_sha256(payload)
        return payload

    def rebuild_and_persist_all(self) -> dict[str, Any]:
        """Rebuild all 3 memory layers from ledger evidence and persist atomically."""
        indiv = self.build_individual_memory()
        coll = self.build_collective_memory()
        strat = self.build_strategy_memory()

        _atomic_write_json(indiv, self.memory_dir / "individual_memory.json")
        _atomic_write_json(coll, self.memory_dir / "collective_memory.json")
        _atomic_write_json(strat, self.memory_dir / "strategy_memory.json")

        return {
            "individual_memory": indiv,
            "collective_memory": coll,
            "strategy_memory": strat,
        }

    def load_all(self) -> dict[str, Optional[dict[str, Any]]]:
        """Load persisted memory snapshots from disk (read-only)."""
        out: dict[str, Optional[dict[str, Any]]] = {}
        for key, fname in (
            ("individual_memory", "individual_memory.json"),
            ("collective_memory", "collective_memory.json"),
            ("strategy_memory", "strategy_memory.json"),
        ):
            p = self.memory_dir / fname
            out[key] = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        return out
