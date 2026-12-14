"""Comprehensive tests for real multi-agent shadow intelligence, isolation, and parity."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from scripts.publish_soak_status import build_status_payload
from trader.agents.bear_agent import BearAgent
from trader.agents.bull_agent import BullAgent
from trader.agents.research_cache_agent import ResearchCacheAgent
from trader.config import IST_TZ
from trader.timing.central_directional_agent import CentralDirectionalAgent
from trader.timing.shadow_ai_orchestrator import ShadowAIOrchestrator

SYMBOLS = ("RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE")


def _make_1m_df(end_ts: datetime, n: int = 30, trend: float = 0.5) -> pd.DataFrame:
    rows = []
    px = 1000.0
    for i in range(n):
        ts = end_ts - timedelta(minutes=(n - 1 - i))
        c = px + trend
        rows.append(
            {
                "timestamp": ts,
                "open": px,
                "high": max(px, c) + 1.0,
                "low": min(px, c) - 1.0,
                "close": c,
                "volume": 5000.0,
            }
        )
        px += trend
    return pd.DataFrame(rows)


# A. Independent Bull & Bear Agent Tests
def test_bull_and_bear_agents_independent_and_honest() -> None:
    ts = datetime(2026, 12, 14, 14, 35, 0, tzinfo=IST_TZ)
    bull = BullAgent()
    bear = BearAgent()

    bull_snap = {
        "candle_bias": "BULLISH",
        "technical_bias": "BULLISH",
        "microstructure_feasibility": "PASS",
        "supertrend_direction": "BULLISH",
        "orb_state": "ORB_BREAKOUT_UP",
        "vwap_stretch": "NORMAL",
        "rsi_14": 62.0,
        "adx_14": 25.0,
    }
    b_res = bull.evaluate(symbol="RELIANCE", timestamp_ist=ts, snapshot=bull_snap)
    s_res = bear.evaluate(symbol="RELIANCE", timestamp_ist=ts, snapshot=bull_snap)
    assert b_res.recommendation == "BULLISH"
    assert s_res.recommendation == "NEUTRAL"
    assert b_res.analytical_basis == "RULE_BASED_ANALYTICAL"
    assert s_res.analytical_basis == "RULE_BASED_ANALYTICAL"
    assert len(b_res.supporting_evidence) >= 3
    assert len(s_res.contradictory_evidence) >= 3

    # Missing data degrades honestly
    missing_snap = {"candle_bias": None, "technical_bias": None, "microstructure_feasibility": None}
    b_miss = bull.evaluate(symbol="TCS", timestamp_ist=ts, snapshot=missing_snap)
    assert b_miss.data_quality == "DEGRADED"
    assert b_miss.recommendation == "NEUTRAL"
    assert len(b_miss.missing_inputs) >= 3


# B. CentralDirectionalAgent.evaluate_intraday Tests
def test_central_directional_agent_intraday_scenarios() -> None:
    ts = datetime(2026, 12, 14, 14, 35, 0, tzinfo=IST_TZ)
    cda = CentralDirectionalAgent()
    bull = BullAgent()
    bear = BearAgent()

    bull_snap = {
        "candle_bias": "BULLISH",
        "technical_bias": "BULLISH",
        "microstructure_feasibility": "PASS",
        "supertrend_direction": "BULLISH",
        "orb_state": "ORB_BREAKOUT_UP",
        "rsi_14": 62.0,
        "adx_14": 25.0,
    }
    bear_snap = {
        "candle_bias": "BEARISH",
        "technical_bias": "BEARISH",
        "microstructure_feasibility": "PASS",
        "supertrend_direction": "BEARISH",
        "orb_state": "ORB_BREAKOUT_DOWN",
        "rsi_14": 36.0,
        "adx_14": 26.0,
    }
    # Bull/Bear disagreement
    res_disagree = cda.evaluate_intraday(
        symbol="ITC",
        as_of_ist=ts,
        bull_assessment=bull.evaluate(symbol="ITC", timestamp_ist=ts, snapshot=bull_snap),
        bear_assessment=bear.evaluate(symbol="ITC", timestamp_ist=ts, snapshot=bear_snap),
    )
    assert any("simultaneously active" in d for d in res_disagree["disagreements"])
    assert "candle_timing_agent" in res_disagree["missing_inputs"]

    # Stale input fails closed to NEUTRAL
    stale_bull = bull.evaluate(symbol="ITC", timestamp_ist=ts - timedelta(minutes=20), snapshot=bull_snap)
    res_stale = cda.evaluate_intraday(symbol="ITC", as_of_ist=ts, bull_assessment=stale_bull)
    assert res_stale["data_quality"] == "STALE"
    assert res_stale["recommendation"] == "NEUTRAL"

    # Future timestamp fails closed with INVALID_TIMESTAMPS
    future_bull = bull.evaluate(symbol="ITC", timestamp_ist=ts + timedelta(minutes=5), snapshot=bull_snap)
    res_future = cda.evaluate_intraday(symbol="ITC", as_of_ist=ts, bull_assessment=future_bull)
    assert res_future["data_quality"] == "INVALID_TIMESTAMPS"
    assert res_future["recommendation"] == "NEUTRAL"


# D. ResearchCacheAgent Strict As-Of-Time Causality Tests
def test_research_cache_agent_valid_missing_stale_invalid(tmp_path: Path) -> None:
    now = datetime(2026, 12, 14, 14, 35, 0, tzinfo=IST_TZ)
    causal_dt = now - timedelta(minutes=10)
    causal_ts = causal_dt.timestamp()

    # 1. Missing research artefact
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    r_miss = ResearchCacheAgent(search_dirs=[empty_dir]).evaluate(symbols=SYMBOLS, as_of_ist=now)
    assert r_miss.status == "NO_RESEARCH_DATA"

    # 2. Invalid JSON (causal mtime)
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    bad_file = bad_dir / "corrupt.json"
    bad_file.write_text("{not valid json", encoding="utf-8")
    os.utime(bad_file, (causal_ts, causal_ts))
    r_bad = ResearchCacheAgent(search_dirs=[bad_dir]).evaluate(symbols=SYMBOLS, as_of_ist=now)
    assert r_bad.status == "INVALID_ARTEFACT"
    assert any("INVALID_JSON" in r["reason"] for r in r_bad.rejected_artefacts)

    # 3. Missing embedded publication timestamp -> INVALID_ARTEFACT
    nots_dir = tmp_path / "nots"
    nots_dir.mkdir()
    nots_file = nots_dir / "no_ts.json"
    nots_file.write_text(json.dumps({"regime": "BULL_TREND"}), encoding="utf-8")
    os.utime(nots_file, (causal_ts, causal_ts))
    r_nots = ResearchCacheAgent(search_dirs=[nots_dir]).evaluate(symbols=SYMBOLS, as_of_ist=now)
    assert r_nots.status == "INVALID_ARTEFACT"
    assert any("MISSING_PUBLICATION_TIMESTAMP" in r["reason"] for r in r_nots.rejected_artefacts)

    # 4. Valid causal research (including UTC->IST timezone-aware comparison)
    good_dir = tmp_path / "good"
    good_dir.mkdir()
    good_file = good_dir / "weekly.json"
    utc_pub = (now - timedelta(hours=1)).astimezone(ZoneInfo("UTC")).isoformat()
    good_file.write_text(
        json.dumps({"published_at": utc_pub, "regime": "BULL_TREND", "symbols": ["RELIANCE", "TCS"]}),
        encoding="utf-8",
    )
    os.utime(good_file, (causal_ts, causal_ts))
    r_good = ResearchCacheAgent(search_dirs=[good_dir], max_age_hours=168.0).evaluate(symbols=SYMBOLS, as_of_ist=now)
    assert r_good.status == "VALID_RESEARCH"
    assert r_good.age_hours is not None and 0.9 <= r_good.age_hours <= 1.1
    assert set(r_good.symbols_covered) == {"RELIANCE", "TCS"}
    assert "ITC" in r_good.missing_symbols

    # 5. Stale research
    stale_pub = (now - timedelta(days=10)).isoformat()
    good_file.write_text(json.dumps({"published_at": stale_pub, "regime": "BULL_TREND"}), encoding="utf-8")
    old_ts = (now - timedelta(days=10)).timestamp()
    os.utime(good_file, (old_ts, old_ts))
    r_stale = ResearchCacheAgent(search_dirs=[good_dir], max_age_hours=168.0).evaluate(symbols=SYMBOLS, as_of_ist=now)
    assert r_stale.status == "STALE_RESEARCH"
    assert r_stale.age_hours is not None and r_stale.age_hours > 168.0

    # 6. Research created AFTER evaluation (future publication timestamp)
    fut_pub_dir = tmp_path / "fut_pub"
    fut_pub_dir.mkdir()
    fut_pub_file = fut_pub_dir / "future_pub.json"
    fut_pub_file.write_text(
        json.dumps({"published_at": (now + timedelta(hours=2)).isoformat(), "regime": "BULL"}),
        encoding="utf-8",
    )
    os.utime(fut_pub_file, (causal_ts, causal_ts))
    r_fut_pub = ResearchCacheAgent(search_dirs=[fut_pub_dir]).evaluate(symbols=SYMBOLS, as_of_ist=now)
    assert r_fut_pub.status == "NO_RESEARCH_DATA"
    assert any("FUTURE_PUBLICATION_TIME" in r["reason"] for r in r_fut_pub.rejected_artefacts)

    # 7. Research with future modification time
    fut_mt_dir = tmp_path / "fut_mt"
    fut_mt_dir.mkdir()
    fut_mt_file = fut_mt_dir / "future_mt.json"
    fut_mt_file.write_text(json.dumps({"published_at": causal_dt.isoformat()}), encoding="utf-8")
    future_ts = (now + timedelta(hours=2)).timestamp()
    os.utime(fut_mt_file, (future_ts, future_ts))
    r_fut_mt = ResearchCacheAgent(search_dirs=[fut_mt_dir]).evaluate(symbols=SYMBOLS, as_of_ist=now)
    assert r_fut_mt.status == "NO_RESEARCH_DATA"
    assert any("FUTURE_MODIFICATION_TIME" in r["reason"] for r in r_fut_mt.rejected_artefacts)

    # 8. Conflicting creation/publication vs modification timestamps (pub > mtime + 60s)
    conf_dir = tmp_path / "conflict"
    conf_dir.mkdir()
    conf_file = conf_dir / "conflict.json"
    conf_file.write_text(
        json.dumps({"published_at": (now - timedelta(minutes=2)).isoformat(), "regime": "BULL"}),
        encoding="utf-8",
    )
    earlier_mtime = (now - timedelta(hours=2)).timestamp()
    os.utime(conf_file, (earlier_mtime, earlier_mtime))
    r_conf = ResearchCacheAgent(search_dirs=[conf_dir]).evaluate(symbols=SYMBOLS, as_of_ist=now)
    assert r_conf.status == "INVALID_ARTEFACT"
    assert any("CONFLICTING_TIMESTAMPS" in r["reason"] for r in r_conf.rejected_artefacts)


# C, E, F, G. Full 5-Symbol Orchestration, ML Instrumentation, Isolation & Telemetry
def test_shadow_orchestrator_all_5_symbols_and_telemetry(tmp_path: Path) -> None:
    session_dir = tmp_path / "2026-12-14"
    session_dir.mkdir(parents=True)
    ts_close = datetime(2026, 12, 14, 14, 35, 0, tzinfo=IST_TZ)

    orch = ShadowAIOrchestrator(
        session_id="2026-12-14-replay-ORB_BREAKOUT",
        output_dir=session_dir,
        symbols=SYMBOLS,
        research_dirs=[tmp_path / "no_research"],
        session_segment="historical_replay",
    )
    try:
        # Insufficient history ML test
        orch.record_ml_score(
            symbol="RELIANCE",
            ts_close=ts_close,
            features={"adx_14": None},
            win_prob=None,
            execution_time_ms=0.1,
            baseline_action="NONE",
            decision_id="RELIANCE|SHORT_HIST",
            bars_count=5,
        )
        for sym in SYMBOLS:
            df = _make_1m_df(ts_close, n=30)
            orch.record_ml_score(
                symbol=sym,
                ts_close=ts_close,
                features={"adx_14": 25.0, "vwap_z_aligned": 0.5, "orb_breakout_aligned": 1.0},
                win_prob=0.62,
                execution_time_ms=0.4,
                baseline_action="NONE",
                decision_id=f"{sym}|TEST",
                bars_count=30,
            )
            orch.evaluate_1m_bar_shadow(
                symbol=sym,
                ts_close=ts_close,
                df_1m=df,
                baseline_direction="BULLISH",
                baseline_action="NONE",
                overlays_summary={"supertrend_direction": "BULLISH", "orb_state": "ORB_BREAKOUT_UP", "adx_14": 25.0},
            )
        summary = orch.get_summary()
    finally:
        orch.close()

    assert summary["shadow_only"] is True
    for expected_agent in (
        "setup_scorer_1m",
        "candle_timing_agent",
        "technical_agent",
        "microstructure_agent",
        "bull_agent",
        "bear_agent",
        "central_directional_agent",
        "central_market_council",
        "research_agent",
    ):
        assert expected_agent in summary["agents"], f"Missing agent: {expected_agent}"
        assert summary["agents"][expected_agent]["invocations"] >= 1

    assert summary["agents"]["bull_agent"]["agent_class"] == "BullAgent"
    assert summary["agents"]["bear_agent"]["agent_class"] == "BearAgent"
    assert summary["agents"]["central_directional_agent"]["agent_class"] == "CentralDirectionalAgent"
    assert summary["agents"]["research_agent"]["agent_class"] == "ResearchCacheAgent"
    assert summary["latest_research"]["status"] == "NO_RESEARCH_DATA"
    assert set(summary["latest_council_by_symbol"].keys()) == set(SYMBOLS)

    # Verify market_intel_provenance explicitly tags STATIC_DEFAULT
    council_lines = [
        json.loads(l) for l in (session_dir / "council_decisions.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(council_lines) == 5
    assert council_lines[0]["market_intel_provenance"]["india_vix"] == "STATIC_DEFAULT"

    # Verify publish_soak_status reads session_checkpoint.json + shadow JSONL
    (session_dir / "session_checkpoint.json").write_text(
        json.dumps(
            {
                "stage": "AUTONOMOUS_ALLOW_LONG",
                "ticks_observed": 12345,
                "completed_1m_bars": 500,
                "trade_count": 0,
                "cash_inr": 50000.0,
            }
        ),
        encoding="utf-8",
    )
    payload = build_status_payload(
        job_name="TestJob",
        session_date="2026-12-14",
        phase="RUNNING",
        provider="upstox",
        profile="ORB_BREAKOUT",
        symbols=list(SYMBOLS),
        capital_inr=50000.0,
        soak_root=tmp_path,
        session_dir=session_dir,
        log_file=None,
        preflight_json_path=None,
        pid=None,
        exit_code=None,
        note="test",
        observation_only=False,
        dry_run=False,
        heartbeat_seq=1,
    )
    rt = payload["runtime_health"]
    assert rt["live_state_present"] is True
    assert rt["fresh_ticks_received"] is True
    assert rt["ticks_accepted"] == 12345
    assert rt["bars_1m_evaluated"] == 500
    assert rt["shadow_council_status"].startswith("ACTIVE_SHADOW")
    assert len(rt["shadow_ai_summary"]["latest_council"]) == 5


# F. Fault & Timeout Isolation Test
def test_shadow_timeout_and_exception_isolation(tmp_path: Path) -> None:
    session_dir = tmp_path / "iso"
    session_dir.mkdir()
    orch = ShadowAIOrchestrator(
        session_id="iso-test",
        output_dir=session_dir,
        symbols=("RELIANCE",),
        agent_timeout_sec=0.05,
    )
    try:
        st_to, _, _, err_to = orch._run_bounded(lambda: time.sleep(0.2))
        st_ex, _, _, err_ex = orch._run_bounded(lambda: 1 / 0)
        assert st_to == "TIMEOUT" and "TIMEOUT" in (err_to or "")
        assert st_ex == "ERROR" and "ZeroDivisionError" in (err_ex or "")
    finally:
        orch.close()


# G. TechnicalAnalysisMessage.signal Propagation & No Index Misclassification Tests
def test_technical_signal_propagation_and_no_index_misclassification(tmp_path: Path) -> None:
    from trader.agents.contracts import TechnicalAnalysisMessage

    ts = datetime(2026, 12, 14, 14, 50, 0, tzinfo=IST_TZ)
    cda = CentralDirectionalAgent()

    def _make_tech(sym: str, sig: str) -> TechnicalAnalysisMessage:
        return TechnicalAnalysisMessage(
            symbol=sym,
            exchange="NSE",
            timeframe="5m",
            timestamp=ts,
            signal=sig,  # type: ignore[arg-type]
            confidence=0.75,
            current_price=1000.0,
            vwap=1005.0,
            above_vwap=(sig == "BULLISH"),
            ema_9=1001.0,
            ema_21=1002.0,
            ema_50=1003.0,
            rsi_14=35.0 if sig == "BEARISH" else (65.0 if sig == "BULLISH" else 50.0),
            macd_signal="BEARISH_CROSS" if sig == "BEARISH" else ("BULLISH_CROSS" if sig == "BULLISH" else "NEUTRAL"),
            atr_14=5.0,
            volume_ratio=1.2,
        )

    # 1. RELIANCE BEARISH, TCS BULLISH, ITC NEUTRAL preserved independently without leakage
    res_rel = cda.evaluate_intraday(
        symbol="RELIANCE",
        as_of_ist=ts,
        technical_assessment=_make_tech("RELIANCE", "BEARISH"),
        candle_assessment=None,
        microstructure_assessment=None,
        bull_assessment=BullAgent().evaluate(symbol="RELIANCE", timestamp_ist=ts, snapshot={"technical_bias": "BEARISH"}),
        bear_assessment=BearAgent().evaluate(symbol="RELIANCE", timestamp_ist=ts, snapshot={"technical_bias": "BEARISH"}),
        market_intel_provenance={"nifty_trend": "MISSING", "bank_nifty_trend": "MISSING"},
    )
    res_tcs = cda.evaluate_intraday(
        symbol="TCS",
        as_of_ist=ts,
        technical_assessment=_make_tech("TCS", "BULLISH"),
        candle_assessment=None,
        microstructure_assessment=None,
        bull_assessment=BullAgent().evaluate(symbol="TCS", timestamp_ist=ts, snapshot={"technical_bias": "BULLISH"}),
        bear_assessment=BearAgent().evaluate(symbol="TCS", timestamp_ist=ts, snapshot={"technical_bias": "BULLISH"}),
        market_intel_provenance={"nifty_trend": "MISSING", "bank_nifty_trend": "MISSING"},
    )
    res_itc = cda.evaluate_intraday(
        symbol="ITC",
        as_of_ist=ts,
        technical_assessment=_make_tech("ITC", "NEUTRAL"),
        candle_assessment=None,
        microstructure_assessment=None,
        bull_assessment=BullAgent().evaluate(symbol="ITC", timestamp_ist=ts, snapshot={"technical_bias": "NEUTRAL"}),
        bear_assessment=BearAgent().evaluate(symbol="ITC", timestamp_ist=ts, snapshot={"technical_bias": "NEUTRAL"}),
        market_intel_provenance={"nifty_trend": "MISSING", "bank_nifty_trend": "MISSING"},
    )

    assert "TechnicalAnalysisAgent=BEARISH" in res_rel["supporting_evidence"]
    assert res_rel["recommendation"] == "BEARISH"
    assert "TechnicalAnalysisAgent=BULLISH" in res_tcs["supporting_evidence"]
    assert res_tcs["recommendation"] == "BULLISH"
    assert res_itc["recommendation"] == "NEUTRAL"
    assert res_rel["market_intel_provenance"]["bank_nifty_trend"] == "MISSING"
    assert res_rel["market_intel_provenance"]["nifty_trend"] == "MISSING"

    # 2. Explicit orchestrator check: RELIANCE BEARISH must NEVER populate Bank NIFTY / NIFTY as BEARISH
    orch = ShadowAIOrchestrator(
        session_id="no-index-leak-test",
        output_dir=tmp_path / "no_leak",
        symbols=("RELIANCE",),
        research_dirs=[tmp_path / "empty"],
    )
    captured_mi = []
    orig_eval = orch.council.evaluate_council

    def _spy_council(market_intel, news_intel=None, session_id="s"):
        captured_mi.append(market_intel)
        return orig_eval(market_intel, news_intel=news_intel, session_id=session_id)

    orch.council.evaluate_council = _spy_council  # type: ignore[method-assign]
    try:
        df_down = _make_1m_df(ts, n=30, trend=-2.0)
        orch.evaluate_1m_bar_shadow(
            symbol="RELIANCE",
            ts_close=ts,
            df_1m=df_down,
            baseline_direction="BEARISH",
            baseline_action="NONE",
            overlays_summary={"supertrend_direction": "BEARISH", "orb_state": "ORB_BREAKOUT_DOWN", "adx_14": 28.0},
        )
    finally:
        orch.close()

    assert len(captured_mi) == 1
    assert captured_mi[0].nifty_trend == "SIDEWAYS"
    assert captured_mi[0].bank_nifty_trend == "SIDEWAYS"
    assert captured_mi[0].market_direction == "NEUTRAL"
    co_rec = json.loads((tmp_path / "no_leak" / "council_decisions.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert co_rec["market_intel_provenance"]["nifty_trend"] == "MISSING"
    assert co_rec["market_intel_provenance"]["bank_nifty_trend"] == "MISSING"
    assert co_rec["individual_recommendations"]["technical_agent"] in ("BEARISH", "BULLISH", "NEUTRAL")
