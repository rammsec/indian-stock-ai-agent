"""Shared Learning Engine for evaluating BharatAlpha agents independently and collectively.

Computes strictly evidence-based, sample-size-aware performance metrics from
``UnifiedPerformanceLedger`` records — zero LLM-generated statistics:
- Directional accuracy + Wilson 95% confidence intervals
- Brier score, ROC-AUC (Mann-Whitney U), Expected Calibration Error (ECE)
- Precision & recall (bullish signals)
- Net returns after costs, profit factor, max drawdown %
- High-confidence accuracy (exposing uncalibrated overconfidence)
- Avoided losses (WAIT/NO_TRADE/REJECT) & missed opportunities
- Breakdowns by agent, horizon, market regime, and symbol
- Agreement vs. disagreement attribution and early-warning detection
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import AgentOutcomeRecord, AgentPredictionRecord


def wilson_confidence_interval(successes: int, total: int, z: float = 1.959963984540054) -> tuple[Optional[float], Optional[float]]:
    """Compute sample-size-aware Wilson score 95% confidence interval for a proportion."""
    if total <= 0:
        return None, None
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)


def compute_brier_score(probs: list[float], labels: list[int]) -> Optional[float]:
    if not probs or len(probs) != len(labels):
        return None
    return round(sum((p - y) ** 2 for p, y in zip(probs, labels)) / len(probs), 6)


def compute_roc_auc(probs: list[float], labels: list[int]) -> Optional[float]:
    """Compute exact ROC-AUC via Mann-Whitney U rank statistic (no sklearn dependency required)."""
    if not probs or len(probs) != len(labels):
        return None
    pos = [p for p, y in zip(probs, labels) if y == 1]
    neg = [p for p, y in zip(probs, labels) if y == 0]
    if not pos or not neg:
        return None
    wins = 0.0
    for p_pos in pos:
        for p_neg in neg:
            if p_pos > p_neg:
                wins += 1.0
            elif p_pos == p_neg:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 6)


def compute_calibration_ece(
    probs: list[float], labels: list[int], n_bins: int = 5
) -> tuple[Optional[float], list[dict[str, Any]]]:
    """Compute Expected Calibration Error (ECE) and per-bin reliability table."""
    if not probs or len(probs) != len(labels):
        return None, []
    bins: list[list[tuple[float, int]]] = [[] for _ in range(n_bins)]
    for p, y in zip(probs, labels):
        idx = min(n_bins - 1, max(0, int(p * n_bins)))
        bins[idx].append((p, y))

    total = len(probs)
    ece = 0.0
    bin_stats: list[dict[str, Any]] = []
    for i, bucket in enumerate(bins):
        low = round(i / n_bins, 2)
        high = round((i + 1) / n_bins, 2)
        if not bucket:
            continue
        avg_p = sum(x[0] for x in bucket) / len(bucket)
        emp_rate = sum(x[1] for x in bucket) / len(bucket)
        ece += (len(bucket) / total) * abs(avg_p - emp_rate)
        bin_stats.append(
            {
                "bin": f"[{low:.2f},{high:.2f})",
                "count": len(bucket),
                "mean_predicted_prob": round(avg_p, 4),
                "empirical_positive_rate": round(emp_rate, 4),
            }
        )
    return round(ece, 6), bin_stats


@dataclass(frozen=True)
class AgentMetricsSummary:
    group_key: str
    sample_size: int
    directional_sample_size: int
    actionable_count: int
    statistical_reliability: str
    directional_accuracy: Optional[float]
    accuracy_ci_low: Optional[float]
    accuracy_ci_high: Optional[float]
    precision_bullish: Optional[float]
    recall_bullish: Optional[float]
    brier_score: Optional[float]
    roc_auc: Optional[float]
    calibration_ece: Optional[float]
    calibration_bins: tuple[dict[str, Any], ...]
    mean_gross_return_pct: Optional[float]
    mean_net_return_after_costs_pct: Optional[float]
    profit_factor: Optional[float]
    max_drawdown_pct: Optional[float]
    mean_mfe_pct: Optional[float]
    mean_mae_pct: Optional[float]
    high_confidence_sample_size: int
    high_confidence_accuracy: Optional[float]
    avoided_loss_count: int
    avg_avoided_loss_pct: Optional[float]
    missed_opportunity_count: int
    avg_missed_opportunity_pct: Optional[float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_key": self.group_key,
            "sample_size": self.sample_size,
            "directional_sample_size": self.directional_sample_size,
            "actionable_count": self.actionable_count,
            "statistical_reliability": self.statistical_reliability,
            "directional_accuracy": self.directional_accuracy,
            "accuracy_ci_low": self.accuracy_ci_low,
            "accuracy_ci_high": self.accuracy_ci_high,
            "precision_bullish": self.precision_bullish,
            "recall_bullish": self.recall_bullish,
            "brier_score": self.brier_score,
            "roc_auc": self.roc_auc,
            "calibration_ece": self.calibration_ece,
            "calibration_bins": list(self.calibration_bins),
            "mean_gross_return_pct": self.mean_gross_return_pct,
            "mean_net_return_after_costs_pct": self.mean_net_return_after_costs_pct,
            "profit_factor": self.profit_factor,
            "max_drawdown_pct": self.max_drawdown_pct,
            "mean_mfe_pct": self.mean_mfe_pct,
            "mean_mae_pct": self.mean_mae_pct,
            "high_confidence_sample_size": self.high_confidence_sample_size,
            "high_confidence_accuracy": self.high_confidence_accuracy,
            "avoided_loss_count": self.avoided_loss_count,
            "avg_avoided_loss_pct": self.avg_avoided_loss_pct,
            "missed_opportunity_count": self.missed_opportunity_count,
            "avg_missed_opportunity_pct": self.avg_missed_opportunity_pct,
        }


def compute_metrics_for_outcomes(
    group_key: str,
    outcomes: list[AgentOutcomeRecord],
    *,
    predictions_by_id: Optional[dict[str, AgentPredictionRecord]] = None,
    min_samples: int = 20,
) -> AgentMetricsSummary:
    """Compute comprehensive, sample-size-aware metrics for a list of matured outcomes."""
    matured = [o for o in outcomes if o.outcome_status == "MATURED"]
    matured.sort(key=lambda o: (o.prediction_timestamp, o.outcome_id))
    n = len(matured)

    dir_outcomes = [o for o in matured if o.is_correct is not None]
    n_dir = len(dir_outcomes)
    correct_dir = sum(1 for o in dir_outcomes if o.is_correct is True)
    acc = round(correct_dir / n_dir, 4) if n_dir > 0 else None
    ci_low, ci_high = wilson_confidence_interval(correct_dir, n_dir)

    reliability = (
        "RELIABLE" if n_dir >= max(50, min_samples) else
        "PRELIMINARY" if n_dir >= min_samples else
        "INSUFFICIENT_SAMPLE"
    )

    # Precision & Recall for BULLISH calls vs positive realized return
    tp = sum(1 for o in dir_outcomes if o.predicted_direction == "BULLISH" and o.actual_return_pct > 0)
    fp = sum(1 for o in dir_outcomes if o.predicted_direction == "BULLISH" and o.actual_return_pct <= 0)
    fn = sum(1 for o in dir_outcomes if o.predicted_direction != "BULLISH" and o.actual_return_pct > 0)
    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None

    # Probability metrics (Brier, ROC-AUC, ECE)
    probs: list[float] = []
    labels: list[int] = []
    for o in matured:
        if o.predicted_probability is not None:
            probs.append(o.predicted_probability)
            labels.append(1 if o.actual_return_pct > 0 else 0)
    brier = compute_brier_score(probs, labels)
    roc_auc = compute_roc_auc(probs, labels)
    ece, cal_bins = compute_calibration_ece(probs, labels)

    # Return, Profit Factor & Max Drawdown over net returns after costs
    net_rets = [o.net_return_after_costs_pct for o in dir_outcomes if o.net_return_after_costs_pct is not None]
    gross_signed = [
        (o.actual_return_pct if o.predicted_direction == "BULLISH" else -o.actual_return_pct)
        for o in dir_outcomes
    ]
    mean_gross = round(sum(gross_signed) / len(gross_signed), 4) if gross_signed else None
    mean_net = round(sum(net_rets) / len(net_rets), 4) if net_rets else None

    gross_gains = sum(r for r in net_rets if r > 0)
    gross_losses = abs(sum(r for r in net_rets if r < 0))
    if net_rets:
        profit_factor = round(gross_gains / gross_losses, 4) if gross_losses > 0 else (999.0 if gross_gains > 0 else 0.0)
    else:
        profit_factor = None

    max_dd: Optional[float] = None
    if net_rets:
        equity = 1.0
        peak = 1.0
        worst_dd = 0.0
        for r in net_rets:
            equity *= (1.0 + r / 100.0)
            if equity > peak:
                peak = equity
            dd = ((equity / peak) - 1.0) * 100.0
            if dd < worst_dd:
                worst_dd = dd
        max_dd = round(abs(worst_dd), 4)

    mfes = [o.mfe_pct for o in matured if o.mfe_pct is not None]
    maes = [o.mae_pct for o in matured if o.mae_pct is not None]
    mean_mfe = round(sum(mfes) / len(mfes), 4) if mfes else None
    mean_mae = round(sum(maes) / len(maes), 4) if maes else None

    # High-confidence accuracy
    pred_map = predictions_by_id or {}
    hc_outcomes: list[AgentOutcomeRecord] = []
    for o in dir_outcomes:
        pred = pred_map.get(o.prediction_id)
        is_hc = False
        if o.predicted_probability is not None and (o.predicted_probability >= 0.65 or o.predicted_probability <= 0.35):
            is_hc = True
        elif pred is not None and pred.confidence is not None and pred.confidence >= 0.70:
            is_hc = True
        if is_hc:
            hc_outcomes.append(o)
    hc_n = len(hc_outcomes)
    hc_acc = round(sum(1 for o in hc_outcomes if o.is_correct) / hc_n, 4) if hc_n > 0 else None

    # Abstention value (avoided losses & missed opportunities)
    avoided = [o.avoided_loss_pct for o in matured if o.avoided_loss and o.avoided_loss_pct is not None]
    missed = [o.missed_opportunity_pct for o in matured if o.missed_opportunity and o.missed_opportunity_pct is not None]

    return AgentMetricsSummary(
        group_key=group_key,
        sample_size=n,
        directional_sample_size=n_dir,
        actionable_count=sum(1 for o in matured if o.is_actionable),
        statistical_reliability=reliability,
        directional_accuracy=acc,
        accuracy_ci_low=ci_low,
        accuracy_ci_high=ci_high,
        precision_bullish=precision,
        recall_bullish=recall,
        brier_score=brier,
        roc_auc=roc_auc,
        calibration_ece=ece,
        calibration_bins=tuple(cal_bins),
        mean_gross_return_pct=mean_gross,
        mean_net_return_after_costs_pct=mean_net,
        profit_factor=profit_factor,
        max_drawdown_pct=max_dd,
        mean_mfe_pct=mean_mfe,
        mean_mae_pct=mean_mae,
        high_confidence_sample_size=hc_n,
        high_confidence_accuracy=hc_acc,
        avoided_loss_count=len(avoided),
        avg_avoided_loss_pct=round(sum(avoided) / len(avoided), 4) if avoided else None,
        missed_opportunity_count=len(missed),
        avg_missed_opportunity_pct=round(sum(missed) / len(missed), 4) if missed else None,
    )


def evaluate_agreement_vs_disagreement(
    outcomes: list[AgentOutcomeRecord],
    predictions_by_id: dict[str, AgentPredictionRecord],
) -> dict[str, Any]:
    """Compare realized outcomes when multiple directional agents agree vs. disagree."""
    buckets: dict[tuple[str, str, str], list[AgentOutcomeRecord]] = defaultdict(list)
    for o in outcomes:
        if o.outcome_status != "MATURED" or o.is_correct is None:
            continue
        pred = predictions_by_id.get(o.prediction_id)
        obs_date = pred.observation_date if pred is not None else o.prediction_timestamp.date().isoformat()
        buckets[(o.symbol, obs_date, o.horizon)].append(o)

    agree_cases: list[float] = []
    agree_correct = 0
    disagree_cases: list[float] = []
    agent_disagree_stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {"disagreements": 0, "wins": 0, "minority_early_warnings": 0}
    )

    for _, grp in buckets.items():
        # Distinct agents only
        by_agent = {o.agent_id: o for o in grp}
        if len(by_agent) < 2:
            continue
        dirs = {o.predicted_direction for o in by_agent.values()}
        sample_ret = next(iter(by_agent.values())).actual_return_pct
        if len(dirs) == 1:
            agree_cases.append(sample_ret)
            if next(iter(by_agent.values())).is_correct:
                agree_correct += 1
        else:
            disagree_cases.append(sample_ret)
            bull_count = sum(1 for o in by_agent.values() if o.predicted_direction == "BULLISH")
            bear_count = sum(1 for o in by_agent.values() if o.predicted_direction == "BEARISH")
            majority_dir = "BULLISH" if bull_count > bear_count else "BEARISH" if bear_count > bull_count else None
            for agent_id, o in by_agent.items():
                st = agent_disagree_stats[agent_id]
                st["disagreements"] += 1
                if o.is_correct:
                    st["wins"] += 1
                    if majority_dir is not None and o.predicted_direction != majority_dir:
                        st["minority_early_warnings"] += 1

    per_agent_disagreement = {
        aid: {
            **st,
            "disagreement_win_rate": round(st["wins"] / st["disagreements"], 4) if st["disagreements"] > 0 else None,
        }
        for aid, st in sorted(agent_disagree_stats.items())
    }

    return {
        "agreement_count": len(agree_cases),
        "agreement_accuracy": round(agree_correct / len(agree_cases), 4) if agree_cases else None,
        "agreement_mean_abs_return_pct": round(sum(abs(r) for r in agree_cases) / len(agree_cases), 4)
        if agree_cases else None,
        "disagreement_count": len(disagree_cases),
        "disagreement_mean_abs_return_pct": round(sum(abs(r) for r in disagree_cases) / len(disagree_cases), 4)
        if disagree_cases else None,
        "per_agent_disagreement": per_agent_disagreement,
    }


def classify_agent_profiles(
    by_agent: dict[str, AgentMetricsSummary],
    by_agent_regime: dict[str, dict[str, AgentMetricsSummary]],
    disagreement_report: dict[str, Any],
    *,
    min_samples: int = 20,
) -> dict[str, list[str]]:
    """Assign evidence-backed diagnostic tags to each agent (never based on confidence alone)."""
    profiles: dict[str, list[str]] = {}
    disagree_map = disagreement_report.get("per_agent_disagreement", {})

    for agent_id, m in by_agent.items():
        tags: list[str] = []
        if m.directional_sample_size < min_samples:
            tags.append("INSUFFICIENT_DATA")
        else:
            if (
                m.directional_accuracy is not None
                and m.directional_accuracy >= 0.55
                and (m.mean_net_return_after_costs_pct or 0.0) > 0.0
                and (m.profit_factor or 0.0) > 1.15
            ):
                tags.append("STRONG")
            elif (
                (m.directional_accuracy is not None and m.directional_accuracy < 0.48)
                or (m.mean_net_return_after_costs_pct is not None and m.mean_net_return_after_costs_pct < -0.10)
            ):
                tags.append("WEAK")

            if (
                m.high_confidence_sample_size >= max(5, min_samples // 4)
                and m.high_confidence_accuracy is not None
                and m.directional_accuracy is not None
                and m.high_confidence_accuracy < m.directional_accuracy - 0.05
            ):
                tags.append("FALSE_SIGNAL_PRONE")

        # Regime specialist check
        regime_map = by_agent_regime.get(agent_id, {})
        qualified_regimes = [
            rm for rm in regime_map.values()
            if rm.directional_sample_size >= max(5, min_samples // 2) and rm.directional_accuracy is not None
        ]
        if len(qualified_regimes) >= 2:
            accs = [rm.directional_accuracy for rm in qualified_regimes if rm.directional_accuracy is not None]
            if max(accs) - min(accs) >= 0.15:
                tags.append("REGIME_SPECIALIST")

        # Early-warning check (accurate when opposing majority)
        dstat = disagree_map.get(agent_id)
        if dstat and dstat.get("minority_early_warnings", 0) >= 3 and (dstat.get("disagreement_win_rate") or 0.0) >= 0.55:
            tags.append("EARLY_WARNING")

        profiles[agent_id] = tags or ["NEUTRAL_BASELINE"]
    return profiles


class SharedLearningEngine:
    """Evaluates all agents in ``UnifiedPerformanceLedger`` independently and collectively.

    Strictly excludes ``SYNTHETIC_BASELINE`` records from genuine agent accuracy,
    calibration, and agreement statistics unless explicitly requested for diagnostics.
    """

    def __init__(
        self,
        ledger: UnifiedPerformanceLedger,
        *,
        min_samples: int = 20,
        include_synthetic: bool = False,
    ) -> None:
        self.ledger = ledger
        self.min_samples = min_samples
        self.include_synthetic = include_synthetic

    def evaluate(self) -> dict[str, Any]:
        all_preds = self.ledger.list_predictions()
        all_outcomes = self.ledger.list_outcomes()

        source_counts: dict[str, int] = defaultdict(int)
        for p in all_preds:
            source_counts[p.record_source] += 1

        if self.include_synthetic:
            preds = {p.prediction_id: p for p in all_preds}
            outcomes = all_outcomes
            excluded_synthetic = 0
        else:
            preds = {p.prediction_id: p for p in all_preds if p.record_source != "SYNTHETIC_BASELINE"}
            outcomes = [o for o in all_outcomes if o.record_source != "SYNTHETIC_BASELINE"]
            excluded_synthetic = len(all_outcomes) - len(outcomes)

        by_agent_raw: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_horizon_raw: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_regime_raw: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_symbol_raw: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        by_agent_regime_raw: dict[str, dict[str, list[AgentOutcomeRecord]]] = defaultdict(lambda: defaultdict(list))

        for o in outcomes:
            by_agent_raw[o.agent_id].append(o)
            by_horizon_raw[o.horizon].append(o)
            regime = o.market_regime or "UNKNOWN"
            by_regime_raw[regime].append(o)
            by_symbol_raw[o.symbol].append(o)
            by_agent_regime_raw[o.agent_id][regime].append(o)

        by_agent = {
            k: compute_metrics_for_outcomes(k, v, predictions_by_id=preds, min_samples=self.min_samples)
            for k, v in sorted(by_agent_raw.items())
        }
        by_horizon = {
            k: compute_metrics_for_outcomes(k, v, predictions_by_id=preds, min_samples=self.min_samples)
            for k, v in sorted(by_horizon_raw.items())
        }
        by_regime = {
            k: compute_metrics_for_outcomes(k, v, predictions_by_id=preds, min_samples=self.min_samples)
            for k, v in sorted(by_regime_raw.items())
        }
        by_symbol = {
            k: compute_metrics_for_outcomes(k, v, predictions_by_id=preds, min_samples=self.min_samples)
            for k, v in sorted(by_symbol_raw.items())
        }
        by_agent_regime = {
            aid: {
                reg: compute_metrics_for_outcomes(f"{aid}|{reg}", lst, predictions_by_id=preds, min_samples=self.min_samples)
                for reg, lst in sorted(rmap.items())
            }
            for aid, rmap in sorted(by_agent_regime_raw.items())
        }

        disagreement = evaluate_agreement_vs_disagreement(outcomes, preds)
        profiles = classify_agent_profiles(by_agent, by_agent_regime, disagreement, min_samples=self.min_samples)

        return {
            "total_predictions": len(preds),
            "total_outcomes": len(outcomes),
            "excluded_synthetic_outcomes": excluded_synthetic,
            "predictions_by_record_source": dict(sorted(source_counts.items())),
            "min_samples_threshold": self.min_samples,
            "by_agent": {k: v.to_dict() for k, v in by_agent.items()},
            "by_horizon": {k: v.to_dict() for k, v in by_horizon.items()},
            "by_regime": {k: v.to_dict() for k, v in by_regime.items()},
            "by_symbol": {k: v.to_dict() for k, v in by_symbol.items()},
            "by_agent_regime": {
                aid: {reg: m.to_dict() for reg, m in rmap.items()}
                for aid, rmap in by_agent_regime.items()
            },
            "agreement_vs_disagreement": disagreement,
            "agent_profiles": profiles,
        }
