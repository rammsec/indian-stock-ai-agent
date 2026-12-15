"""Unit and integration tests for PaperExplorationAgent (paper-only learning agent)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from trader.agents.paper_exploration_agent import (
    PaperExplorationAgent,
    PaperExplorationConfig,
)
from trader.config import IST_TZ


@dataclass
class _DummyFVG:
    direction: str


@dataclass
class _DummyOverlays:
    adx_14: float = 15.0
    supertrend_direction: str = "BULLISH"
    orb_state: str = "INSIDE_ORB"
    vwap_stretch: str = "NORMAL"
    liquidity_sweep: str = "NONE"
    recent_fvg: Any = None


def test_paper_only_env_guard_blocks_live_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_ORDERS_ENABLED", "true")
    with pytest.raises(RuntimeError, match="PAPER_EXPLORATION_BLOCKED"):
        PaperExplorationAgent(config=PaperExplorationConfig(enabled=True))

    monkeypatch.setenv("LIVE_ORDERS_ENABLED", "false")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    with pytest.raises(RuntimeError, match="PAPER_EXPLORATION_BLOCKED"):
        PaperExplorationAgent(config=PaperExplorationConfig(enabled=True))

    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("TRADING_MODE", "LIVE")
    with pytest.raises(RuntimeError, match="PAPER_EXPLORATION_BLOCKED"):
        PaperExplorationAgent(config=PaperExplorationConfig(enabled=True))


def test_candle_council_confluence_proposes_buy(tmp_path: Path) -> None:
    agent = PaperExplorationAgent(
        config=PaperExplorationConfig(enabled=True, min_adx=12.0),
        output_dir=tmp_path,
        session_id="test-session",
    )
    ts = datetime(2026, 12, 15, 10, 15, tzinfo=IST_TZ)
    prop = agent.evaluate(
        symbol="ITC",
        ts_close=ts,
        bars_count=25,
        eff_dir="BULLISH",
        mtf_5m_trend="NEUTRAL",
        overlays=_DummyOverlays(adx_14=14.0, supertrend_direction="BULLISH"),
        candle_signal={"decision": "ENTER_NOW", "candle_bias": "BULLISH"},
        council_signal={"central": "BULLISH", "posture": "NEUTRAL"},
        allow_long=True,
        allow_short=False,
    )
    assert prop.is_actionable
    assert prop.side == "BUY"
    assert prop.strategy_tag == "CANDLE_COUNCIL_CONFLUENCE"
    assert prop.confidence == pytest.approx(0.72)


def test_supertrend_mtf_momentum_and_long_only_enforcement(tmp_path: Path) -> None:
    agent = PaperExplorationAgent(
        config=PaperExplorationConfig(enabled=True, min_adx=12.0),
        output_dir=tmp_path,
    )
    ts = datetime(2026, 12, 15, 10, 20, tzinfo=IST_TZ)
    # Bearish setup blocked when allow_short=False
    hold_prop = agent.evaluate(
        symbol="RELIANCE",
        ts_close=ts,
        bars_count=30,
        eff_dir="BEARISH",
        mtf_5m_trend="BEARISH",
        overlays=_DummyOverlays(adx_14=16.0, supertrend_direction="BEARISH"),
        allow_long=True,
        allow_short=False,
    )
    assert not hold_prop.is_actionable
    assert hold_prop.side == "HOLD"

    # Same bearish setup fires SELL when allow_short=True
    sell_prop = agent.evaluate(
        symbol="RELIANCE",
        ts_close=ts,
        bars_count=30,
        eff_dir="BEARISH",
        mtf_5m_trend="BEARISH",
        overlays=_DummyOverlays(adx_14=16.0, supertrend_direction="BEARISH"),
        allow_long=True,
        allow_short=True,
    )
    assert sell_prop.is_actionable
    assert sell_prop.side == "SELL"
    assert sell_prop.strategy_tag == "SUPERTREND_MTF_MOMENTUM"


def test_liquidity_sweep_fvg_and_inactivity_probe(tmp_path: Path) -> None:
    agent = PaperExplorationAgent(
        config=PaperExplorationConfig(enabled=True, min_adx=12.0, inactivity_relax_minutes=15.0),
        output_dir=tmp_path,
    )
    ts = datetime(2026, 12, 15, 10, 35, tzinfo=IST_TZ)

    fvg_prop = agent.evaluate(
        symbol="TCS",
        ts_close=ts,
        bars_count=25,
        eff_dir="BULLISH",
        mtf_5m_trend="NEUTRAL",
        overlays=_DummyOverlays(
            adx_14=13.0,
            supertrend_direction="NEUTRAL",
            recent_fvg=_DummyFVG(direction="BULLISH"),
        ),
        allow_long=True,
        allow_short=True,
    )
    assert fvg_prop.is_actionable
    assert fvg_prop.strategy_tag == "LIQUIDITY_SWEEP_OR_FVG"

    # Inactivity probe fires after 20m idle when ADX is below baseline 20 but >= 12
    probe_prop = agent.evaluate(
        symbol="BIRLACABLE",
        ts_close=ts,
        bars_count=25,
        eff_dir="BULLISH",
        mtf_5m_trend="NEUTRAL",
        overlays=_DummyOverlays(adx_14=13.0, supertrend_direction="BULLISH", orb_state="ORB_BREAKOUT_UP"),
        inactivity_minutes=20.0,
        allow_long=True,
        allow_short=True,
    )
    assert probe_prop.is_actionable
    assert probe_prop.strategy_tag == "INACTIVITY_TREND_PROBE"


def test_vwap_overextended_blocks_entry(tmp_path: Path) -> None:
    agent = PaperExplorationAgent(
        config=PaperExplorationConfig(enabled=True, min_adx=12.0),
        output_dir=tmp_path,
    )
    ts = datetime(2026, 12, 15, 10, 25, tzinfo=IST_TZ)
    prop = agent.evaluate(
        symbol="ITC",
        ts_close=ts,
        bars_count=25,
        eff_dir="BULLISH",
        mtf_5m_trend="BULLISH",
        overlays=_DummyOverlays(
            adx_14=18.0,
            supertrend_direction="BULLISH",
            vwap_stretch="OVEREXTENDED_ABOVE_2SD",
        ),
        inactivity_minutes=30.0,
    )
    assert not prop.is_actionable


def test_budget_caps_and_audit_persistence(tmp_path: Path) -> None:
    agent = PaperExplorationAgent(
        config=PaperExplorationConfig(
            enabled=True,
            max_exploration_entries_per_day=2,
            max_exploration_per_symbol=1,
            min_adx=12.0,
        ),
        output_dir=tmp_path,
        session_id="budget-test",
    )
    ts = datetime(2026, 12, 15, 10, 30, tzinfo=IST_TZ)
    ov = _DummyOverlays(adx_14=16.0, supertrend_direction="BULLISH")

    p1 = agent.evaluate(symbol="ITC", ts_close=ts, bars_count=20, eff_dir="BULLISH", mtf_5m_trend="BULLISH", overlays=ov)
    assert p1.is_actionable
    agent.record_outcome(proposal=p1, executed=True, ts_close=ts, quantity=10, entry_price=450.0, ml_win_prob=0.55)

    # Per-symbol cap reached for ITC
    p1_again = agent.evaluate(symbol="ITC", ts_close=ts, bars_count=20, eff_dir="BULLISH", mtf_5m_trend="BULLISH", overlays=ov)
    assert not p1_again.is_actionable
    assert p1_again.rationale == "SYMBOL_EXPLORATION_BUDGET_REACHED"

    # Second symbol succeeds up to daily cap
    p2 = agent.evaluate(symbol="TCS", ts_close=ts, bars_count=20, eff_dir="BULLISH", mtf_5m_trend="BULLISH", overlays=ov)
    assert p2.is_actionable
    agent.record_outcome(proposal=p2, executed=True, ts_close=ts, quantity=2, entry_price=4100.0, ml_win_prob=0.52)

    # Daily cap reached for third symbol
    p3 = agent.evaluate(symbol="RELIANCE", ts_close=ts, bars_count=20, eff_dir="BULLISH", mtf_5m_trend="BULLISH", overlays=ov)
    assert not p3.is_actionable
    assert p3.rationale == "DAILY_EXPLORATION_BUDGET_REACHED"

    # Verify JSONL audit trail and summary JSON
    decisions_lines = (tmp_path / "paper_exploration_decisions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(decisions_lines) == 2
    summary = json.loads((tmp_path / "paper_exploration_summary.json").read_text(encoding="utf-8"))
    assert summary["proposals_executed"] == 2
    assert summary["proposals_made"] == 2
    assert summary["status"] == "ACTIVE"


def test_publish_soak_status_surfaces_exploration_summary(tmp_path: Path) -> None:
    from scripts.publish_soak_status import build_status_payload

    agent = PaperExplorationAgent(
        config=PaperExplorationConfig(enabled=True, max_exploration_entries_per_day=6),
        output_dir=tmp_path,
        session_id="telemetry-test",
    )
    ts = datetime(2026, 12, 15, 10, 40, tzinfo=IST_TZ)
    prop = agent.evaluate(
        symbol="ITC",
        ts_close=ts,
        bars_count=20,
        eff_dir="BULLISH",
        mtf_5m_trend="BULLISH",
        overlays=_DummyOverlays(adx_14=16.0, supertrend_direction="BULLISH"),
    )
    assert prop.is_actionable
    agent.record_outcome(proposal=prop, executed=True, ts_close=ts, quantity=5, entry_price=450.0)

    payload = build_status_payload(
        job_name="BharatAlpha-ForwardPaperSoak-LongOnly",
        session_date="2026-12-15",
        phase="RUNNING",
        provider="upstox",
        profile="ORB_BREAKOUT",
        symbols=["ITC"],
        capital_inr=50_000.0,
        soak_root=tmp_path.parent,
        session_dir=tmp_path,
        log_file=None,
    )
    rh = payload["runtime_health"]
    assert rh["exploration_agent_status"] == "ACTIVE (executed=1/1)"
    assert rh["exploration_agent_summary"]["proposals_executed"] == 1
    assert rh["exploration_agent_summary"]["latest_proposals"][-1]["symbol"] == "ITC"

