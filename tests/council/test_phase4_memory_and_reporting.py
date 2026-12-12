"""Phase 4 automated test suite: 3-Layer Collective Memory & Intelligence Reporting Dashboard."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from backend.council import (
    AgentPredictionRecord,
    BharatAlphaIntelligenceCouncil,
    CollectiveMemoryStore,
    IntelligenceReportBuilder,
    UnifiedPerformanceLedger,
    settle_daily_predictions,
)

IST = ZoneInfo("Asia/Kolkata")


def _pred(
    *,
    agent_id: str,
    pillar: str,
    symbol: str,
    day: int,
    direction: str,
    action: str | None = None,
    prob: float | None = None,
    regime: str = "Weak Bull",
) -> AgentPredictionRecord:
    ts = datetime(2026, 11, day, 18, 0, tzinfo=IST)
    return AgentPredictionRecord(
        agent_id=agent_id,
        agent_version="1.0.0",
        pillar=pillar,  # type: ignore[arg-type]
        symbol=symbol,
        prediction_timestamp=ts,
        data_cutoff_timestamp=ts,
        observation_date=f"2026-11-{day:02d}",
        horizon="1D",
        direction=direction,  # type: ignore[arg-type]
        probability=prob,
        action_recommendation=action,
        market_regime=regime,
        model_or_strategy_version=f"{agent_id}:1.0.0",
        independent_before_collaboration=True,
    )


def _seed_multi_day_ledger(tmp_path: Path) -> UnifiedPerformanceLedger:
    ledger = UnifiedPerformanceLedger(tmp_path / "ledger")
    council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)

    # 14 trading days (Nov 1..15) where:
    # - Days 1..10: quant BULLISH + candle BULLISH -> strong positive open->close (+3%)
    #   (40% OOS = 4/4 positive, Wilson 95% CI low = 0.5101 >= 0.45)
    # - Days 11..14: quant BULLISH + candle BEARISH (disagreement -> Council WAIT) -> negative open->close (-2.5%)
    eq_rows = [
        {"symbol": "RELIANCE", "observation_date": "2026-11-01", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "adj_close": 100.0}
    ]
    for d in range(1, 15):
        is_aligned_up = d <= 10
        next_close = 103.0 if is_aligned_up else 97.5
        eq_rows.append(
            {
                "symbol": "RELIANCE",
                "observation_date": f"2026-11-{d + 1:02d}",
                "open": 100.0,
                "high": max(100.0, next_close) + 1.0,
                "low": min(100.0, next_close) - 1.0,
                "close": next_close,
                "adj_close": next_close,
            }
        )
        preds = [
            _pred(agent_id="quant_ml_ensemble", pillar="QUANTITATIVE", symbol="RELIANCE", day=d,
                  direction="BULLISH", prob=0.66, action="BUY"),
            _pred(agent_id="candle_timing_agent", pillar="PRICE_ACTION", symbol="RELIANCE", day=d,
                  direction="BULLISH" if is_aligned_up else "BEARISH",
                  action="ENTER_NOW" if is_aligned_up else "CONTRADICT_CENTRAL"),
            _pred(agent_id="risk_manager_deterministic", pillar="RISK", symbol="RELIANCE", day=d,
                  direction="NEUTRAL", action="APPROVE"),
        ]
        council.deliberate(symbol="RELIANCE", horizon="1D", independent_predictions=preds)

    eq_df = pd.DataFrame(eq_rows)
    settle_daily_predictions(ledger, eq_df, evaluated_at=datetime(2026, 11, 20, 18, 0, tzinfo=IST))
    return ledger


def test_three_layer_memory_build_persist_and_oos_validation(tmp_path: Path):
    ledger = _seed_multi_day_ledger(tmp_path)
    mem_store = CollectiveMemoryStore(
        ledger,
        memory_dir=tmp_path / "memory",
        min_agent_samples=5,
        min_interaction_samples=3,
        min_strategy_oos_samples=4,
    )

    all_mem = mem_store.rebuild_and_persist_all()

    # Layer 1: Individual Agent Memory
    indiv = all_mem["individual_memory"]
    assert indiv["evidence_based_only"] is True
    assert "candle_timing_agent" in indiv["agents"]
    assert indiv["agents"]["candle_timing_agent"]["metrics"]["directional_accuracy"] == pytest.approx(1.0)

    # Layer 2: Collective Intelligence Memory (captures both aligned & conflicting interactions)
    coll = all_mem["collective_memory"]
    combos = {row["combination_key"]: row for row in coll["interactions"]}
    aligned_key = "candle_timing_agent:BULLISH + quant_ml_ensemble:BULLISH"
    conflict_key = "candle_timing_agent:BEARISH + quant_ml_ensemble:BULLISH"
    assert aligned_key in combos
    assert conflict_key in combos
    assert combos[aligned_key]["sample_size"] == 10
    assert combos[aligned_key]["mean_actual_return_pct"] == pytest.approx(3.0, abs=0.05)
    assert combos[conflict_key]["sample_size"] == 4
    assert combos[conflict_key]["mean_actual_return_pct"] == pytest.approx(-2.5, abs=0.05)

    # Layer 3: Strategy Memory (only OOS-validated combination promoted; conflict rejected)
    strat = all_mem["strategy_memory"]
    validated_keys = {s["combination_key"] for s in strat["validated_strategies"]}
    assert aligned_key in validated_keys
    assert conflict_key not in validated_keys

    # Verify persistence on disk & reload
    reloaded = mem_store.load_all()
    assert reloaded["individual_memory"]["sha256"] == indiv["sha256"]
    assert reloaded["collective_memory"]["sha256"] == coll["sha256"]
    assert reloaded["strategy_memory"]["sha256"] == strat["sha256"]


def test_intelligence_reporting_dashboard_and_markdown_artifacts(tmp_path: Path):
    ledger = _seed_multi_day_ledger(tmp_path)
    mem_store = CollectiveMemoryStore(
        ledger,
        memory_dir=tmp_path / "memory",
        min_agent_samples=5,
        min_interaction_samples=3,
        min_strategy_oos_samples=4,
    )
    builder = IntelligenceReportBuilder(ledger, memory_store=mem_store, min_samples=5)

    artifacts = builder.write_report_artifacts(output_dir=tmp_path / "reports", persist_memory=True)
    assert artifacts["json"].is_file()
    assert artifacts["markdown"].is_file()

    payload = json.loads(artifacts["json"].read_text(encoding="utf-8"))
    # Verify all required dashboard sections exist and reflect real ledger outcomes
    assert payload["ledger_integrity"]["all_valid"] is True
    assert "quant_ml_ensemble" in payload["agent_performance_comparison"]
    assert "1D" in payload["agent_performance_by_horizon"]
    assert "Weak Bull" in payload["agent_performance_by_regime"]
    assert payload["agreement_vs_disagreement"]["agreement_count"] == 10
    assert payload["agreement_vs_disagreement"]["disagreement_count"] == 4

    # Council BUY won on all 10 aligned days, and WAIT avoided losses on all 4 conflicting days!
    cs = payload["council_vs_individuals"]
    assert cs["action_counts"]["BUY"] == 10
    assert cs["action_counts"]["WAIT"] == 4
    assert cs["buy_win_rate"] == pytest.approx(1.0)
    assert cs["wait_decisions_avoided_loss_count"] == 4
    assert cs["wait_decisions_avg_avoided_loss_pct"] == pytest.approx(2.5, abs=0.05)
    assert len(payload["performance_over_time"]) == 14

    md_text = artifacts["markdown"].read_text(encoding="utf-8")
    assert "# BharatAlpha Intelligence Council" in md_text
    assert "WAIT Decisions Avoiding Losses" in md_text
    assert "3-Layer Collective Memory Summary" in md_text
