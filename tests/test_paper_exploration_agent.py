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
        config=PaperExplorationConfig(enabled=True, min_adx=16.0),
        output_dir=tmp_path,
        session_id="test-session",
    )
    ts = datetime(2026, 12, 15, 10, 15, tzinfo=IST_TZ)
    # Neutral 5m MTF trend should NOT trigger CANDLE_COUNCIL_CONFLUENCE
    hold_prop = agent.evaluate(
        symbol="ITC",
        ts_close=ts,
        bars_count=25,
        eff_dir="BULLISH",
        mtf_5m_trend="NEUTRAL",
        overlays=_DummyOverlays(adx_14=17.0, supertrend_direction="BULLISH"),
        candle_signal={"decision": "ENTER_NOW", "candle_bias": "BULLISH"},
        council_signal={"central": "BULLISH", "posture": "NEUTRAL"},
        allow_long=True,
        allow_short=False,
    )
    assert not hold_prop.is_actionable

    # Aligned 5m MTF trend fires CANDLE_COUNCIL_CONFLUENCE
    prop = agent.evaluate(
        symbol="ITC",
        ts_close=ts,
        bars_count=25,
        eff_dir="BULLISH",
        mtf_5m_trend="BULLISH",
        overlays=_DummyOverlays(adx_14=17.0, supertrend_direction="BULLISH"),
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
        overlays=_DummyOverlays(adx_14=19.0, supertrend_direction="BULLISH"),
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


def test_ml_win_prob_floor_and_atr_volatility_gate(tmp_path: Path) -> None:
    agent = PaperExplorationAgent(
        config=PaperExplorationConfig(enabled=True, min_ml_win_prob=0.30, min_atr_pct=0.0010),
        output_dir=tmp_path,
    )
    ts = datetime(2026, 12, 15, 13, 30, tzinfo=IST_TZ)
    ov = _DummyOverlays(adx_14=19.0, supertrend_direction="BULLISH")

    # Blocked by low ATR% (quiet midday chop)
    low_vol = agent.evaluate(
        symbol="RELIANCE",
        ts_close=ts,
        bars_count=30,
        eff_dir="BULLISH",
        mtf_5m_trend="BULLISH",
        overlays=ov,
        ml_win_prob=0.45,
        atr_pct=0.0006,
    )
    assert not low_vol.is_actionable
    assert "LOW_VOLATILITY_ATR_BELOW_MIN" in low_vol.rationale

    # Blocked by ML probability floor (e.g. 19% < 30%)
    low_ml = agent.evaluate(
        symbol="RELIANCE",
        ts_close=ts,
        bars_count=30,
        eff_dir="BULLISH",
        mtf_5m_trend="BULLISH",
        overlays=ov,
        ml_win_prob=0.19,
        atr_pct=0.0015,
    )
    assert not low_ml.is_actionable
    assert "ML_PROB_BELOW_EXPLORATION_FLOOR" in low_ml.rationale

    # Passes both gates
    ok = agent.evaluate(
        symbol="RELIANCE",
        ts_close=ts,
        bars_count=30,
        eff_dir="BULLISH",
        mtf_5m_trend="BULLISH",
        overlays=ov,
        ml_win_prob=0.38,
        atr_pct=0.0015,
    )
    assert ok.is_actionable
    assert ok.rr_target == pytest.approx(2.0)
    assert ok.min_reward_to_friction == pytest.approx(2.5)


def test_rejection_debounce_prevents_consecutive_minute_spam(tmp_path: Path) -> None:
    from datetime import timedelta

    agent = PaperExplorationAgent(
        config=PaperExplorationConfig(enabled=True, min_adx=16.0, rejection_debounce_minutes=5.0),
        output_dir=tmp_path,
    )
    t0 = datetime(2026, 12, 15, 14, 4, tzinfo=IST_TZ)
    ov = _DummyOverlays(adx_14=17.0, supertrend_direction="NEUTRAL", recent_fvg=_DummyFVG(direction="BULLISH"))

    p0 = agent.evaluate(symbol="TATAELXSI", ts_close=t0, bars_count=30, eff_dir="BULLISH", mtf_5m_trend="NEUTRAL", overlays=ov)
    assert p0.is_actionable
    assert p0.strategy_tag == "LIQUIDITY_SWEEP_OR_FVG"
    agent.record_outcome(proposal=p0, executed=False, ts_close=t0, rejection_reason="PRE_GATE_REJECTED:MAX_CONCURRENT_POSITIONS")

    # 1 minute later -> debounced
    p1 = agent.evaluate(
        symbol="TATAELXSI",
        ts_close=t0 + timedelta(minutes=1),
        bars_count=31,
        eff_dir="BULLISH",
        mtf_5m_trend="NEUTRAL",
        overlays=ov,
    )
    assert not p1.is_actionable
    assert "REJECTION_DEBOUNCE_ACTIVE" in p1.rationale

    # 5 minutes later -> allowed again
    p5 = agent.evaluate(
        symbol="TATAELXSI",
        ts_close=t0 + timedelta(minutes=5),
        bars_count=35,
        eff_dir="BULLISH",
        mtf_5m_trend="NEUTRAL",
        overlays=ov,
    )
    assert p5.is_actionable


def test_symbol_loss_cap_and_restart_hydration(tmp_path: Path) -> None:
    ts = datetime(2026, 12, 15, 11, 30, tzinfo=IST_TZ)
    ov = _DummyOverlays(adx_14=19.0, supertrend_direction="BULLISH")

    agent1 = PaperExplorationAgent(
        config=PaperExplorationConfig(
            enabled=True,
            max_exploration_entries_per_day=2,
            max_exploration_per_symbol=2,
            max_losses_per_symbol_per_day=1,
        ),
        output_dir=tmp_path,
    )
    p1 = agent1.evaluate(symbol="ITC", ts_close=ts, bars_count=25, eff_dir="BULLISH", mtf_5m_trend="BULLISH", overlays=ov)
    assert p1.is_actionable
    agent1.record_outcome(proposal=p1, executed=True, ts_close=ts, quantity=12, entry_price=299.15)
    agent1.record_closed_trade_outcome(symbol="ITC", day=ts.date(), net_pnl_inr=-8.0)

    # ITC blocked for rest of day after 1 net loss
    p1_blocked = agent1.evaluate(symbol="ITC", ts_close=ts, bars_count=26, eff_dir="BULLISH", mtf_5m_trend="BULLISH", overlays=ov)
    assert not p1_blocked.is_actionable
    assert p1_blocked.rationale == "SYMBOL_LOSS_CAP_REACHED"

    # Simulate mid-day restart: new agent pointing to same output_dir hydrates executed count (1/2)
    agent2 = PaperExplorationAgent(
        config=PaperExplorationConfig(
            enabled=True,
            max_exploration_entries_per_day=2,
            max_exploration_per_symbol=2,
        ),
        output_dir=tmp_path,
    )
    assert agent2.get_summary()["proposals_executed"] == 1
    p2 = agent2.evaluate(symbol="TCS", ts_close=ts, bars_count=26, eff_dir="BULLISH", mtf_5m_trend="BULLISH", overlays=ov)
    assert p2.is_actionable
    agent2.record_outcome(proposal=p2, executed=True, ts_close=ts, quantity=1, entry_price=2665.0)

    # Daily cap (2) is now enforced across the restart
    p3 = agent2.evaluate(symbol="RELIANCE", ts_close=ts, bars_count=27, eff_dir="BULLISH", mtf_5m_trend="BULLISH", overlays=ov)
    assert not p3.is_actionable
    assert p3.rationale == "DAILY_EXPLORATION_BUDGET_REACHED"


def test_chandelier_arming_breakeven_buffer_and_trade_ledger_hydration(tmp_path: Path) -> None:
    from trader.data.tick_recorder import OfflineJsonlTickAdapter, RecordedBar
    from trader.portfolio.ledger import IntradayPaperPortfolio
    from trader.timing.live_paper_runner import LivePaperConfig, LivePaperTradingRunner

    ts_now = datetime(2026, 12, 15, 13, 25, tzinfo=IST_TZ)
    cfg = LivePaperConfig(enable_exploration_agent=True)
    assert cfg.breakeven_fee_buffer_pct == pytest.approx(0.0025)
    assert cfg.chandelier_arm_r_trigger == pytest.approx(0.8)
    assert cfg.post_loss_cooldown_bars == 15
    assert cfg.exploration_min_ml_win_prob == pytest.approx(0.30)

    ticks_file = tmp_path / "empty_ticks.jsonl"
    ticks_file.write_text("", encoding="utf-8")
    adapter = OfflineJsonlTickAdapter(jsonl_path=ticks_file)
    portfolio = IntradayPaperPortfolio(initial_capital=50_000.0)
    runner = LivePaperTradingRunner(
        adapter=adapter,
        output_dir=tmp_path,
        config=cfg,
        portfolio=portfolio,
        now_fn=lambda: ts_now,
    )

    # Open a LONG position at 1280.00 with initial_sl at 1275.50 (risk_u = 4.50)
    portfolio.submit_order(
        symbol="RELIANCE",
        side="BUY",
        quantity=2,
        price=1280.00,
        timestamp=ts_now,
        stop_loss=1275.50,
        target=1289.00,
    )
    runner._pos_meta["RELIANCE"] = {
        "initial_sl": 1275.50,
        "active_sl": 1275.50,
        "take_profit": 1289.00,
        "peak_price": 1280.00,
        "trough_price": 1280.00,
        "entry_time_ist": ts_now.isoformat(),
        "ml_win_prob": 0.40,
        "entry_source": "EXPLORATION:CANDLE_COUNCIL_CONFLUENCE",
    }

    # Feed a quiet 1m bar (peak 1280.40 = +0.09R < 0.8R arm trigger, tiny ATR ~0.60)
    # Previously Chandelier would jump active_sl up to ~1279.20 on bar 1!
    quiet_bar = RecordedBar(
        symbol="RELIANCE",
        timeframe="1m",
        ts_open_ist=datetime(2026, 12, 15, 13, 25, tzinfo=IST_TZ),
        ts_close_ist=datetime(2026, 12, 15, 13, 26, tzinfo=IST_TZ),
        open=1280.00,
        high=1280.40,
        low=1279.80,
        close=1280.10,
        volume=100,
        tick_count=5,
        source_provider="offline_replay",
    )
    runner._evaluate_closed_1m_bar(quiet_bar)
    assert runner._pos_meta["RELIANCE"]["active_sl"] == pytest.approx(1275.50)

    # Now close at a loss and verify post-loss cooldown (15 bars) + append-only ledger persistence
    portfolio.submit_order(
        symbol="RELIANCE",
        side="SELL",
        quantity=2,
        price=1275.50,
        timestamp=datetime(2026, 12, 15, 13, 28, tzinfo=IST_TZ),
    )
    runner._sync_closed_trades_from_portfolio("STOP_LOSS_HIT")
    assert runner._cooldown_left["RELIANCE"] == 15
    assert (tmp_path / "live_paper_trades.jsonl").exists()
    assert len(runner._trades) == 1

    # Simulate mid-day restart: new runner hydrates the 1 closed trade from live_paper_trades.jsonl
    runner2 = LivePaperTradingRunner(
        adapter=OfflineJsonlTickAdapter(jsonl_path=ticks_file),
        output_dir=tmp_path,
        config=cfg,
        now_fn=lambda: datetime(2026, 12, 15, 13, 30, tzinfo=IST_TZ),
    )
    assert len(runner2._trades) == 1
    assert runner2._trades[0].symbol == "RELIANCE"
    assert runner2._trades[0].exit_reason == "STOP_LOSS_HIT"

