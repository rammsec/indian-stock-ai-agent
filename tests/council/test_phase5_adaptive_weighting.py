"""Phase 5 automated test suite: Walk-Forward Adaptive Weighting, Human Approval Gate & Rollback."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from backend.council import (
    AdaptiveWeightOptimizer,
    AgentPredictionRecord,
    BharatAlphaIntelligenceCouncil,
    UnifiedPerformanceLedger,
    WeightConfigRegistry,
    settle_daily_predictions,
)

IST = ZoneInfo("Asia/Kolkata")


def _seed_walk_forward_ledger(tmp_path: Path, n_days: int = 24) -> UnifiedPerformanceLedger:
    """Seed chronological sessions with 1 strong agent and 2 weak noisy agents.

    Under equal weights (1.0 each), the 2 weak agents outvote the 1 strong agent.
    Under walk-forward adaptive weights, the strong agent gets upweighted and the
    weak agents get downweighted, beating the equal-weight baseline on OOS data!
    """
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    start = datetime(2026, 10, 1, 18, 0, tzinfo=IST)

    eq_rows = [
        {
            "symbol": "RELIANCE",
            "observation_date": start.date().isoformat(),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "adj_close": 100.0,
        }
    ]

    for i in range(n_days):
        day_dt = start + timedelta(days=i)
        next_dt = start + timedelta(days=i + 1)
        is_up = (i % 2 == 0)
        next_close = 102.5 if is_up else 97.5
        eq_rows.append(
            {
                "symbol": "RELIANCE",
                "observation_date": next_dt.date().isoformat(),
                "open": 100.0,
                "high": max(100.0, next_close) + 0.8,
                "low": min(100.0, next_close) - 0.8,
                "close": next_close,
                "adj_close": next_close,
            }
        )
        true_dir = "BULLISH" if is_up else "BEARISH"
        wrong_dir = "BEARISH" if is_up else "BULLISH"

        preds = [
            AgentPredictionRecord(
                agent_id="strong_quant_agent",
                agent_version="1.0.0",
                pillar="QUANTITATIVE",
                symbol="RELIANCE",
                prediction_timestamp=day_dt,
                data_cutoff_timestamp=day_dt,
                observation_date=day_dt.date().isoformat(),
                horizon="1D",
                direction=true_dir,
                probability=0.68 if is_up else 0.32,
                market_regime="Weak Bull",
                model_or_strategy_version="strong:1.0.0",
            ),
            AgentPredictionRecord(
                agent_id="weak_noise_a",
                agent_version="1.0.0",
                pillar="MARKET",
                symbol="RELIANCE",
                prediction_timestamp=day_dt,
                data_cutoff_timestamp=day_dt,
                observation_date=day_dt.date().isoformat(),
                horizon="1D",
                direction=wrong_dir,
                confidence=0.95,  # High confidence MUST NOT boost weight!
                market_regime="Weak Bull",
                model_or_strategy_version="weak_a:1.0.0",
            ),
            AgentPredictionRecord(
                agent_id="weak_noise_b",
                agent_version="1.0.0",
                pillar="PRICE_ACTION",
                symbol="RELIANCE",
                prediction_timestamp=day_dt,
                data_cutoff_timestamp=day_dt,
                observation_date=day_dt.date().isoformat(),
                horizon="1D",
                direction=wrong_dir,
                confidence=0.95,  # High confidence MUST NOT boost weight!
                market_regime="Weak Bull",
                model_or_strategy_version="weak_b:1.0.0",
            ),
        ]
        ledger.record_predictions(preds)

    eq_df = pd.DataFrame(eq_rows)
    settle_daily_predictions(ledger, eq_df, evaluated_at=start + timedelta(days=n_days + 5))
    return ledger


def test_walk_forward_weighting_beats_equal_baseline_and_enforces_approval_and_rollback(tmp_path: Path):
    ledger = _seed_walk_forward_ledger(tmp_path, n_days=24)
    optimizer = AdaptiveWeightOptimizer(ledger, min_samples=10, shrinkage_prior=5.0)

    proposal = optimizer.propose_walk_forward_weights(horizon="1D", train_fraction=0.65, version_id="v1")

    # Strict chronological split
    assert proposal.train_cutoff_iso < proposal.oos_start_iso
    assert proposal.approval_status == "PENDING_HUMAN_APPROVAL"
    assert proposal.approved_by is None
    assert proposal.verify_hash() is True

    # Strong agent upweighted, overconfident weak agents downweighted
    assert proposal.global_weights["strong_quant_agent"] > 1.2
    assert proposal.global_weights["weak_noise_a"] < 0.8
    assert proposal.global_weights["weak_noise_b"] < 0.8

    # Adaptive weights beat equal-weight OOS baseline
    assert proposal.walk_forward_passed is True
    assert proposal.adaptive_oos_accuracy > proposal.equal_baseline_oos_accuracy  # type: ignore[operator]
    assert proposal.adaptive_oos_net_return_pct > proposal.equal_baseline_oos_net_return_pct  # type: ignore[operator]

    # Registry: proposal persisted but NOT auto-activated
    registry = WeightConfigRegistry(tmp_path / "weights")
    registry.register_proposal(proposal)
    assert registry.get_active_config() is None

    # Empty approver rejected
    with pytest.raises(ValueError, match="approved_by"):
        registry.approve_and_activate("v1", approved_by="   ")

    # Human approval activates v1
    active = registry.approve_and_activate("v1", approved_by="rammsec")
    assert active.approval_status == "APPROVED"
    assert active.approved_by == "rammsec"
    assert registry.get_active_config().version_id == "v1"  # type: ignore[union-attr]

    # Register & approve v2, then rollback to v1, then rollback to equal-weight default (None)
    proposal_v2 = optimizer.propose_walk_forward_weights(horizon="1D", train_fraction=0.65, version_id="v2")
    registry.register_proposal(proposal_v2)
    registry.approve_and_activate("v2", approved_by="rammsec")
    assert registry.get_active_config().version_id == "v2"  # type: ignore[union-attr]

    restored_v1 = registry.rollback(reason="Regression test rollback", rolled_back_by="rammsec")
    assert restored_v1 is not None and restored_v1.version_id == "v1"

    restored_none = registry.rollback(reason="Back to equal baseline", rolled_back_by="rammsec")
    assert restored_none is None
    assert registry.get_active_config() is None

    # Feed validated weights into Intelligence Council cleanly
    council = BharatAlphaIntelligenceCouncil(
        ledger,
        shadow_mode=True,
        agent_weights=active.global_weights,
        weights_validated=True,
    )
    assert council._weight_for("strong_quant_agent") == active.global_weights["strong_quant_agent"]


def test_small_sample_shrinkage_and_failed_walk_forward_blocked_from_activation(tmp_path: Path):
    ledger = _seed_walk_forward_ledger(tmp_path, n_days=6)
    # High min_samples=20 -> all agents stay at equal weight 1.0 -> cannot beat equal baseline -> walk_forward_passed=False
    optimizer = AdaptiveWeightOptimizer(ledger, min_samples=20)
    proposal = optimizer.propose_walk_forward_weights(horizon="1D", version_id="v_small")

    assert all(w == 1.0 for w in proposal.global_weights.values())
    assert proposal.walk_forward_passed is False

    registry = WeightConfigRegistry(tmp_path / "weights")
    registry.register_proposal(proposal)
    with pytest.raises(ValueError, match="walk_forward_passed is False"):
        registry.approve_and_activate("v_small", approved_by="rammsec")
