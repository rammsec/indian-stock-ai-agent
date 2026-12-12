"""Walk-forward validated Adaptive Agent Weighting & Versioned Rollback Registry.

Design safeguards (non-negotiable):
- No predefined hardcoded weights: baseline is equal weight (``1.0``) for every agent.
- Minimum sample sizes, Wilson 95% confidence intervals, Empirical Bayes shrinkage
  toward ``1.0``, and strict weight clamping ``[min_weight, max_weight]`` protect
  against overfitting and small-sample noise.
- Never increases an agent's weight merely because the agent reports high confidence.
- Strict chronological walk-forward validation (``max(train_ts) < min(test_ts)``)
  comparing adaptive weights against equal-weight baseline on out-of-sample (OOS) data.
- **No self-modification in production**: every candidate weight config starts as
  ``PENDING_HUMAN_APPROVAL`` and cannot be activated without explicit human approval
  and passing walk-forward validation. Full versioned rollback is always supported.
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

from pydantic import BaseModel, ConfigDict, Field

from backend.council.learning_engine import (
    compute_metrics_for_outcomes,
    wilson_confidence_interval,
)
from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import AgentOutcomeRecord, canonical_sha256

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


class WeightConfig(BaseModel):
    """Immutable versioned agent weight configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version_id: str = Field(min_length=1)
    created_at: str
    horizon: str
    global_weights: dict[str, float]
    regime_weights: dict[str, dict[str, float]] = Field(default_factory=dict)
    min_samples: int
    shrinkage_prior: float
    train_samples: int
    oos_samples: int
    train_cutoff_iso: str
    oos_start_iso: str
    equal_baseline_oos_accuracy: Optional[float] = None
    equal_baseline_oos_net_return_pct: Optional[float] = None
    adaptive_oos_accuracy: Optional[float] = None
    adaptive_oos_net_return_pct: Optional[float] = None
    walk_forward_passed: bool = False
    approval_status: str = "PENDING_HUMAN_APPROVAL"
    approved_by: Optional[str] = None
    content_hash: str = ""

    def compute_hash(self) -> str:
        return canonical_sha256(self.model_dump(mode="json", exclude={"content_hash"}))

    def verify_hash(self) -> bool:
        return self.content_hash == self.compute_hash()


def _fit_weights_on_outcomes(
    outcomes: list[AgentOutcomeRecord],
    *,
    min_samples: int = 15,
    shrinkage_prior: float = 15.0,
    min_weight: float = 0.25,
    max_weight: float = 2.00,
) -> dict[str, float]:
    """Derive shrunk, CI-gated agent weights strictly from realized outcomes."""
    by_agent: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
    for o in outcomes:
        if o.outcome_status == "MATURED" and o.is_correct is not None:
            by_agent[o.agent_id].append(o)

    weights: dict[str, float] = {}
    for agent_id, outs in sorted(by_agent.items()):
        n = len(outs)
        if n < min_samples:
            weights[agent_id] = 1.0
            continue

        correct = sum(1 for o in outs if o.is_correct is True)
        acc = correct / n
        ci_low, ci_high = wilson_confidence_interval(correct, n)
        net_rets = [
            o.net_return_after_costs_pct if o.net_return_after_costs_pct is not None else o.actual_return_pct
            for o in outs
        ]
        mean_net = sum(net_rets) / len(net_rets) if net_rets else 0.0

        # Only depart from equal weight (1.0) when statistically justified by CI + net return
        if ci_low is not None and ci_low >= 0.50 and mean_net > 0.0:
            raw_target = 1.0 + (acc - 0.50) * 2.0 + min(0.5, mean_net / 5.0)
        elif ci_high is not None and ci_high <= 0.48 and mean_net <= 0.0:
            raw_target = max(min_weight, 1.0 - (0.50 - acc) * 2.0)
        else:
            raw_target = 1.0

        # Empirical Bayes shrinkage toward 1.0 to prevent small-sample overfitting
        shrink = n / (n + shrinkage_prior)
        shrunk = 1.0 + shrink * (raw_target - 1.0)
        weights[agent_id] = round(max(min_weight, min(max_weight, shrunk)), 4)

    return weights


def _evaluate_weighted_consensus_oos(
    oos_outcomes: list[AgentOutcomeRecord],
    global_weights: dict[str, float],
    regime_weights: dict[str, dict[str, float]],
) -> tuple[Optional[float], Optional[float], int]:
    """Evaluate weighted directional consensus on OOS sessions (one vote per (symbol, date, horizon))."""
    buckets: dict[tuple[str, str, str], list[AgentOutcomeRecord]] = defaultdict(list)
    for o in oos_outcomes:
        if o.outcome_status == "MATURED" and o.is_correct is not None:
            key = (o.symbol, o.prediction_timestamp.astimezone(IST).date().isoformat(), o.horizon)
            buckets[key].append(o)

    correct_sessions = 0
    evaluated_sessions = 0
    net_returns: list[float] = []

    for _, outs in sorted(buckets.items()):
        bull_w = 0.0
        bear_w = 0.0
        for o in outs:
            reg = o.market_regime or "UNKNOWN"
            w = regime_weights.get(reg, {}).get(o.agent_id, global_weights.get(o.agent_id, 1.0))
            if o.predicted_direction == "BULLISH":
                bull_w += w
            elif o.predicted_direction == "BEARISH":
                bear_w += w

        if bull_w == bear_w:
            continue  # Tie -> abstention

        pred_dir = "BULLISH" if bull_w > bear_w else "BEARISH"
        sample = outs[0]
        raw_ret = sample.actual_return_pct
        is_hit = (raw_ret > 0.0) if pred_dir == "BULLISH" else (raw_ret < 0.0)
        evaluated_sessions += 1
        if is_hit:
            correct_sessions += 1
        # Estimate signed net return using sample's friction delta when available
        friction = 0.0
        if sample.net_return_after_costs_pct is not None:
            signed_sample = sample.actual_return_pct if sample.predicted_direction == "BULLISH" else -sample.actual_return_pct
            friction = max(0.0, signed_sample - sample.net_return_after_costs_pct)
        signed_ret = raw_ret if pred_dir == "BULLISH" else -raw_ret
        net_returns.append(signed_ret - friction)

    if evaluated_sessions == 0:
        return None, None, 0
    acc = round(correct_sessions / evaluated_sessions, 4)
    mean_net = round(sum(net_returns) / len(net_returns), 4)
    return acc, mean_net, evaluated_sessions


class AdaptiveWeightOptimizer:
    """Chronological walk-forward optimizer producing candidate ``WeightConfig`` proposals."""

    def __init__(
        self,
        ledger: UnifiedPerformanceLedger,
        *,
        min_samples: int = 15,
        shrinkage_prior: float = 15.0,
        min_weight: float = 0.25,
        max_weight: float = 2.00,
    ) -> None:
        self.ledger = ledger
        self.min_samples = min_samples
        self.shrinkage_prior = shrinkage_prior
        self.min_weight = min_weight
        self.max_weight = max_weight

    def propose_walk_forward_weights(
        self,
        *,
        horizon: str = "1D",
        train_fraction: float = 0.65,
        version_id: Optional[str] = None,
    ) -> WeightConfig:
        """Fit regime-aware weights strictly on train split and validate on chronological OOS split."""
        matured = [
            o for o in self.ledger.list_outcomes(horizon=horizon)
            if o.outcome_status == "MATURED" and o.is_correct is not None
        ]
        if not matured:
            raise ValueError(f"No matured directional outcomes found for horizon '{horizon}'")

        # Group by unique chronological timestamps so no timestamp straddles train/test!
        unique_ts = sorted({o.prediction_timestamp for o in matured})
        if len(unique_ts) < 2:
            raise ValueError("Need at least 2 distinct chronological timestamps for walk-forward split")

        split_idx = max(1, min(len(unique_ts) - 1, int(round(len(unique_ts) * train_fraction))))
        train_cutoff = unique_ts[split_idx - 1]
        oos_start = unique_ts[split_idx]
        assert train_cutoff < oos_start, "Chronological split invariant violated"

        train_outs = [o for o in matured if o.prediction_timestamp <= train_cutoff]
        oos_outs = [o for o in matured if o.prediction_timestamp >= oos_start]

        # Fit global & per-regime weights strictly on train_outs
        global_w = _fit_weights_on_outcomes(
            train_outs,
            min_samples=self.min_samples,
            shrinkage_prior=self.shrinkage_prior,
            min_weight=self.min_weight,
            max_weight=self.max_weight,
        )

        by_regime: dict[str, list[AgentOutcomeRecord]] = defaultdict(list)
        for o in train_outs:
            by_regime[o.market_regime or "UNKNOWN"].append(o)
        regime_w: dict[str, dict[str, float]] = {}
        for reg, r_outs in sorted(by_regime.items()):
            rw = _fit_weights_on_outcomes(
                r_outs,
                min_samples=self.min_samples,
                shrinkage_prior=self.shrinkage_prior,
                min_weight=self.min_weight,
                max_weight=self.max_weight,
            )
            if rw:
                regime_w[reg] = rw

        # Compare adaptive vs equal-weight baseline on OOS split
        equal_w = {aid: 1.0 for aid in global_w}
        eq_acc, eq_net, eq_n = _evaluate_weighted_consensus_oos(oos_outs, equal_w, {})
        ad_acc, ad_net, ad_n = _evaluate_weighted_consensus_oos(oos_outs, global_w, regime_w)

        wf_passed = (
            ad_n >= max(3, self.min_samples // 3)
            and ad_acc is not None
            and eq_acc is not None
            and ad_net is not None
            and eq_net is not None
            and ad_net > eq_net
            and ad_acc >= eq_acc
        )

        now_iso = datetime.now(IST).isoformat()
        vid = version_id or f"w_{horizon}_{datetime.now(IST).strftime('%Y%m%dT%H%M%S')}"
        cfg = WeightConfig(
            version_id=vid,
            created_at=now_iso,
            horizon=horizon,
            global_weights=global_w,
            regime_weights=regime_w,
            min_samples=self.min_samples,
            shrinkage_prior=self.shrinkage_prior,
            train_samples=len(train_outs),
            oos_samples=len(oos_outs),
            train_cutoff_iso=train_cutoff.isoformat(),
            oos_start_iso=oos_start.isoformat(),
            equal_baseline_oos_accuracy=eq_acc,
            equal_baseline_oos_net_return_pct=eq_net,
            adaptive_oos_accuracy=ad_acc,
            adaptive_oos_net_return_pct=ad_net,
            walk_forward_passed=wf_passed,
            approval_status="PENDING_HUMAN_APPROVAL",
            approved_by=None,
        )
        return cfg.model_copy(update={"content_hash": cfg.compute_hash()})


class WeightConfigRegistry:
    """Versioned weight store with human-approval gate and instant rollback."""

    def __init__(self, weights_dir: str | Path = "data/council/weights") -> None:
        self.weights_dir = Path(weights_dir)
        self.pointer_path = self.weights_dir / "active_pointer.json"
        self.audit_path = self.weights_dir / "weight_audit.jsonl"

    def _append_audit(self, event: dict[str, Any]) -> None:
        self.weights_dir.mkdir(parents=True, exist_ok=True)
        entry = {"timestamp": datetime.now(IST).isoformat(), **event}
        with self.audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def register_proposal(self, config: WeightConfig) -> Path:
        """Persist a candidate WeightConfig without activating it (requires human approval)."""
        if config.approval_status != "PENDING_HUMAN_APPROVAL":
            raise ValueError("Newly registered proposals must have approval_status='PENDING_HUMAN_APPROVAL'")
        if not config.verify_hash():
            raise ValueError("WeightConfig content_hash mismatch")
        target = self.weights_dir / f"{config.version_id}.json"
        if target.exists():
            raise FileExistsError(f"Weight version '{config.version_id}' already exists (immutable)")
        _atomic_write_json(config.model_dump(mode="json"), target)
        self._append_audit(
            {
                "action": "REGISTER_PROPOSAL",
                "version_id": config.version_id,
                "walk_forward_passed": config.walk_forward_passed,
                "content_hash": config.content_hash,
            }
        )
        return target

    def load_version(self, version_id: str) -> WeightConfig:
        target = self.weights_dir / f"{version_id}.json"
        if not target.is_file():
            raise FileNotFoundError(f"Weight version '{version_id}' not found")
        cfg = WeightConfig.model_validate(json.loads(target.read_text(encoding="utf-8")))
        if not cfg.verify_hash():
            raise ValueError(f"Weight version '{version_id}' failed SHA-256 integrity check")
        return cfg

    def get_active_config(self) -> Optional[WeightConfig]:
        if not self.pointer_path.is_file():
            return None
        ptr = json.loads(self.pointer_path.read_text(encoding="utf-8"))
        active_id = ptr.get("active_version_id")
        if not active_id:
            return None
        return self.load_version(active_id)

    def approve_and_activate(self, version_id: str, *, approved_by: str) -> WeightConfig:
        """Activate a validated weight config ONLY with explicit human approval."""
        approver = approved_by.strip()
        if not approver:
            raise ValueError("approved_by must be a non-empty human identifier")
        cfg = self.load_version(version_id)
        if not cfg.walk_forward_passed:
            raise ValueError(
                f"Cannot activate '{version_id}': walk_forward_passed is False "
                "(adaptive weights did not beat equal-weight OOS baseline)"
            )

        approved_cfg = cfg.model_copy(
            update={"approval_status": "APPROVED", "approved_by": approver}
        )
        approved_cfg = approved_cfg.model_copy(update={"content_hash": approved_cfg.compute_hash()})
        _atomic_write_json(approved_cfg.model_dump(mode="json"), self.weights_dir / f"{version_id}.json")

        prev_active = None
        history: list[str] = []
        if self.pointer_path.is_file():
            ptr = json.loads(self.pointer_path.read_text(encoding="utf-8"))
            prev_active = ptr.get("active_version_id")
            history = list(ptr.get("history", []))
        if prev_active:
            history.append(prev_active)

        _atomic_write_json(
            {
                "active_version_id": version_id,
                "previous_version_id": prev_active,
                "approved_by": approver,
                "activated_at": datetime.now(IST).isoformat(),
                "history": history,
            },
            self.pointer_path,
        )
        self._append_audit(
            {
                "action": "APPROVE_AND_ACTIVATE",
                "version_id": version_id,
                "previous_version_id": prev_active,
                "approved_by": approver,
            }
        )
        return approved_cfg

    def rollback(self, *, reason: str, rolled_back_by: str) -> Optional[WeightConfig]:
        """Instantly roll back to the previous active version (or equal-weight default if none)."""
        if not self.pointer_path.is_file():
            return None
        ptr = json.loads(self.pointer_path.read_text(encoding="utf-8"))
        current = ptr.get("active_version_id")
        history: list[str] = list(ptr.get("history", []))
        restored_id = history.pop() if history else None

        _atomic_write_json(
            {
                "active_version_id": restored_id,
                "previous_version_id": current,
                "rolled_back_by": rolled_back_by,
                "rollback_reason": reason,
                "rolled_back_at": datetime.now(IST).isoformat(),
                "history": history,
            },
            self.pointer_path,
        )
        self._append_audit(
            {
                "action": "ROLLBACK",
                "from_version_id": current,
                "to_version_id": restored_id,
                "reason": reason,
                "rolled_back_by": rolled_back_by,
            }
        )
        return self.load_version(restored_id) if restored_id else None


class AdaptiveCandleProposal(BaseModel):
    """Non-activated, approval-gated Candle adaptive learning proposal."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    proposal_id: str
    category: str  # PATTERN_RELIABILITY | CONFIDENCE_CALIBRATION | REGIME_PREFERENCE | ENTRY_TIMING
    target_key: str
    recommendation: str
    evidence_status: str  # VALIDATED_OOS | EXPERIMENTAL_HYPOTHESIS | INSUFFICIENT_DATA
    sample_size: int
    oos_sample_size: int = 0
    baseline_metric: Optional[float] = None
    proposed_metric: Optional[float] = None
    approval_status: str = "PENDING_HUMAN_APPROVAL"
    thresholds_auto_modified: bool = False


def propose_candle_adaptive_improvements(
    ledger: UnifiedPerformanceLedger,
    *,
    min_samples: int = 15,
    oos_fraction: float = 0.35,
) -> dict[str, Any]:
    """Generate evidence-based, approval-gated Candle improvement proposals without activating them.

    Strictly preserves ``thresholds_auto_modified=False`` and requires explicit human
    approval + walk-forward OOS validation before any proposal can be promoted.
    """
    from backend.council.candle_learning import CandleIntelligenceLearningLoop

    loop = CandleIntelligenceLearningLoop(ledger, min_samples=min_samples)
    report = loop.evaluate()

    outcomes_by_pred = {
        o.prediction_id: o for o in ledger.list_outcomes() if o.outcome_status == "MATURED"
    }
    observations = ledger.list_candle_observations()

    # Chronological OOS check per pattern
    pat_ts_outcomes: dict[str, list[tuple[datetime, AgentOutcomeRecord]]] = defaultdict(list)
    for obs in observations:
        out = outcomes_by_pred.get(obs.prediction_id)
        if out is None or out.is_correct is None:
            continue
        for pat in (obs.patterns or ("NO_PATTERN",)):
            pat_ts_outcomes[pat].append((obs.observation_timestamp, out))

    proposals: list[dict[str, Any]] = []
    idx = 0
    standalone_acc = report["standalone_candle"].get("directional_accuracy")

    # 1. Pattern reliability adjustments (walk-forward OOS checked)
    for pat, ts_list in sorted(pat_ts_outcomes.items()):
        ts_list.sort(key=lambda x: x[0])
        n = len(ts_list)
        if n < min_samples:
            continue
        split = max(1, int(round(n * (1.0 - oos_fraction))))
        oos_outs = [o for _, o in ts_list[split:]]
        oos_n = len(oos_outs)
        oos_hits = sum(1 for o in oos_outs if o.is_correct is True)
        oos_acc = round(oos_hits / oos_n, 4) if oos_n > 0 else None
        oos_ci_low, oos_ci_high = wilson_confidence_interval(oos_hits, oos_n)
        oos_nets = [
            o.net_return_after_costs_pct if o.net_return_after_costs_pct is not None else o.actual_return_pct
            for o in oos_outs
        ]
        oos_mean_net = round(sum(oos_nets) / len(oos_nets), 4) if oos_nets else None

        if oos_n >= max(5, min_samples // 3) and oos_ci_low is not None and oos_ci_low >= 0.50 and (oos_mean_net or 0.0) > 0.0:
            idx += 1
            proposals.append(
                AdaptiveCandleProposal(
                    proposal_id=f"cprop_{idx:03d}_{pat}",
                    category="PATTERN_RELIABILITY",
                    target_key=pat,
                    recommendation=f"Increase reliability weight for {pat} (OOS acc={oos_acc}, net={oos_mean_net}%)",
                    evidence_status="VALIDATED_OOS",
                    sample_size=n,
                    oos_sample_size=oos_n,
                    baseline_metric=standalone_acc,
                    proposed_metric=oos_acc,
                ).model_dump()
            )
        elif oos_n >= max(5, min_samples // 3) and oos_ci_high is not None and oos_ci_high <= 0.48 and (oos_mean_net or 0.0) <= 0.0:
            idx += 1
            proposals.append(
                AdaptiveCandleProposal(
                    proposal_id=f"cprop_{idx:03d}_{pat}",
                    category="PATTERN_RELIABILITY",
                    target_key=pat,
                    recommendation=f"Demote or require extra confirmation for {pat} (OOS acc={oos_acc}, net={oos_mean_net}%)",
                    evidence_status="VALIDATED_OOS",
                    sample_size=n,
                    oos_sample_size=oos_n,
                    baseline_metric=standalone_acc,
                    proposed_metric=oos_acc,
                ).model_dump()
            )

    # 2. Confidence calibration adjustment check
    hc_n = report["standalone_candle"].get("high_confidence_sample_size", 0)
    hc_acc = report["standalone_candle"].get("high_confidence_accuracy")
    if hc_n >= max(5, min_samples // 2) and hc_acc is not None and hc_acc < 0.60:
        idx += 1
        proposals.append(
            AdaptiveCandleProposal(
                proposal_id=f"cprop_{idx:03d}_calibration",
                category="CONFIDENCE_CALIBRATION",
                target_key="timing_quality_score",
                recommendation=f"Recalibrate high-confidence threshold: high-conf empirical accuracy is {hc_acc} (n={hc_n})",
                evidence_status="EXPERIMENTAL_HYPOTHESIS",
                sample_size=hc_n,
                baseline_metric=0.70,
                proposed_metric=hc_acc,
            ).model_dump()
        )

    # 3. Market-regime-specific pattern preferences
    for key, m in sorted(report["by_pattern_regime"].items()):
        if m["directional_sample_size"] >= min_samples and (m["accuracy_ci_low"] or 0.0) >= 0.50 and (m["mean_net_return_after_costs_pct"] or 0.0) > 0.0:
            idx += 1
            proposals.append(
                AdaptiveCandleProposal(
                    proposal_id=f"cprop_{idx:03d}_regime",
                    category="REGIME_PREFERENCE",
                    target_key=key,
                    recommendation=f"Prefer {key} (acc={m['directional_accuracy']}, net={m['mean_net_return_after_costs_pct']}%)",
                    evidence_status="EXPERIMENTAL_HYPOTHESIS",
                    sample_size=m["directional_sample_size"],
                    baseline_metric=standalone_acc,
                    proposed_metric=m["directional_accuracy"],
                ).model_dump()
            )

    # 4. Entry timing improvements by market session
    for sess, m in sorted(report["by_market_session"].items()):
        if m["directional_sample_size"] >= min_samples and (m["directional_accuracy"] or 1.0) < 0.45 and (m["mean_net_return_after_costs_pct"] or 0.0) < 0.0:
            idx += 1
            proposals.append(
                AdaptiveCandleProposal(
                    proposal_id=f"cprop_{idx:03d}_timing_{sess}",
                    category="ENTRY_TIMING",
                    target_key=sess,
                    recommendation=f"Tighten entry filter during {sess} (acc={m['directional_accuracy']}, net={m['mean_net_return_after_costs_pct']}%)",
                    evidence_status="EXPERIMENTAL_HYPOTHESIS",
                    sample_size=m["directional_sample_size"],
                    baseline_metric=standalone_acc,
                    proposed_metric=m["directional_accuracy"],
                ).model_dump()
            )

    return {
        "generated_at": datetime.now(IST).isoformat(),
        "thresholds_auto_modified": False,
        "approval_required": True,
        "min_samples_threshold": min_samples,
        "proposal_count": len(proposals),
        "proposals": proposals,
    }
