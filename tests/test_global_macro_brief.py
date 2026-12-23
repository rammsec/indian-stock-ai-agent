"""Tests for GlobalMacroBrief and ShadowAIOrchestrator live/cached macro context."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from trader.config import IST_TZ
from trader.intelligence.global_macro_brief import fetch_global_macro_brief
from trader.timing.shadow_ai_orchestrator import ShadowAIOrchestrator


def _make_1m_df(end_ts: datetime, n: int = 30) -> pd.DataFrame:
    rows = []
    px = 1000.0
    for i in range(n):
        ts = end_ts - timedelta(minutes=(n - 1 - i))
        c = px + 0.5
        rows.append({"timestamp": ts, "open": px, "high": c + 1.0, "low": px - 1.0, "close": c, "volume": 5000.0})
        px = c
    return pd.DataFrame(rows)


def test_global_macro_brief_and_council_integration(tmp_path: Path) -> None:
    ts = datetime(2026, 12, 24, 9, 35, 0, tzinfo=IST_TZ)
    mock_quotes = {
        "^NSEI": (24500.0, 0.85),
        "^NSEBANK": (52100.0, 0.70),
        "^BSESN": (80800.0, 0.80),
        "^INDIAVIX": (13.4, -2.1),
        "^STI": (3810.0, 0.45),
        "^N225": (39500.0, 0.60),
        "^HSI": (20100.0, 0.30),
        "^GSPC": (6050.0, 0.55),
        "^IXIC": (19800.0, 0.90),
    }
    out_file = tmp_path / "preopen_macro_brief.json"
    brief = fetch_global_macro_brief(
        as_of_ist=ts - timedelta(minutes=15),
        output_path=out_file,
        quote_fetcher=lambda t: mock_quotes.get(t, (None, None)),
    )
    assert brief.nifty_trend == "BULLISH"
    assert brief.bank_nifty_trend == "BULLISH"
    assert brief.india_vix == 13.4
    assert brief.vix_regime == "NORMAL"
    assert brief.global_risk_bias == "RISK_ON"
    assert out_file.exists()

    # Feed real macro context into ShadowAIOrchestrator -> CentralMarketCouncil emits BUY_BULLISH
    orch = ShadowAIOrchestrator(
        session_id="macro-test",
        output_dir=tmp_path / "sess",
        symbols=("RELIANCE",),
        research_dirs=[tmp_path],
    )
    try:
        orch.update_macro_context(
            nifty_trend=brief.nifty_trend,
            bank_nifty_trend=brief.bank_nifty_trend,
            india_vix=brief.india_vix,
            vix_regime=brief.vix_regime,
            source="LIVE",
            timestamp_ist=ts,
        )
        orch.evaluate_1m_bar_shadow(
            symbol="RELIANCE",
            ts_close=ts,
            df_1m=_make_1m_df(ts, n=30),
            baseline_direction="BULLISH",
            baseline_action="NONE",
            overlays_summary={"supertrend_direction": "BULLISH", "orb_state": "ORB_BREAKOUT_UP", "adx_14": 25.0},
        )
    finally:
        orch.close()

    co_rec = json.loads((tmp_path / "sess" / "council_decisions.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert co_rec["council_posture"] == "BUY_BULLISH"
    assert co_rec["market_intel_provenance"]["nifty_trend"] == "LIVE"
    assert co_rec["market_intel_provenance"]["bank_nifty_trend"] == "LIVE"
    assert co_rec["market_intel_provenance"]["india_vix"] == "LIVE"
