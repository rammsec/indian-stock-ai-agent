"""Targeted Data-Quality Regression Suite (Complete, Incomplete, Closing/Opening Bars, Duplicates, Timezones & Fixture)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from trader.config import IST_TZ, LAB_DEFAULT_UNIVERSE
from trader.data.loader import generate_synthetic_5m_session
from trader.data.schema import Candle5M, DataProvenance, DataSourceMode
from trader.intelligence.parsing import compute_candle_series_hash
from trader.lab.data_service import (
    EXPECTED_SESSION_BARS,
    _classify_stock_quality,
    compute_data_quality_analytics,
    get_available_historical_dates,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DQ_FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "historical_lab_5m_dq_fixture.json"


def build_fixture_candle_loader(fixture_path: Path = DQ_FIXTURE_PATH):
    """Build a deterministic offline candle_loader from the committed JSON fixture specification."""
    if not fixture_path.exists():
        raise FileNotFoundError(f"Committed data-quality fixture missing: {fixture_path}")
    spec = json.loads(fixture_path.read_text(encoding="utf-8"))
    if spec.get("schema_version") != "bharatalpha_historical_dq_fixture_v1":
        raise ValueError(f"Unsupported fixture schema_version: {spec.get('schema_version')!r}")

    candles_by_symbol: dict[str, list[Candle5M]] = {sym: [] for sym in spec["universe"]}
    base_prices = {
        "RELIANCE": 1300.0,
        "TCS": 3500.0,
        "BIRLACABLE": 240.0,
        "ITC": 450.0,
        "TATAELXSI": 7200.0,
    }

    for sess in spec["sessions"]:
        sess_date = date.fromisoformat(sess["trading_date"])
        for sym, cfg in sess["stocks"].items():
            full = generate_synthetic_5m_session(
                sym,
                session_date=sess_date,
                base_price=base_prices.get(sym, 1000.0),
                num_bars=EXPECTED_SESSION_BARS,
            )
            mode = cfg["mode"]
            if mode == "complete_75":
                bars = list(full)
            elif mode == "drop_closing_1":
                bars = list(full[:-1])  # Missing 15:25 closing bar (74/75)
            elif mode == "drop_closing_2":
                bars = list(full[:-2])  # Missing 15:20 and 15:25 closing bars (73/75)
            elif mode == "drop_interior_10":
                bars = list(full[:20]) + list(full[30:])  # Missing 10 interior bars (65/75)
            elif mode == "duplicate_plus_missing_close":
                # 74 unique bars (missing 15:25) + 1 duplicate bar at index 5 -> raw len == 75!
                bars = list(full[:-1]) + [full[5]]
            else:
                raise ValueError(f"Unknown fixture mode: {mode!r}")
            candles_by_symbol[sym].extend(bars)

    prov_name = spec["provenance"]["source_name"]
    ingested_at = datetime(2026, 11, 21, 9, 25, 0, tzinfo=IST_TZ)

    def _loader(sym: str) -> tuple[list[Candle5M], DataProvenance]:
        bars = candles_by_symbol[sym]
        prov = DataProvenance(
            source_mode=DataSourceMode.SYNTHETIC_TEST,
            source_name=f"{prov_name}:{sym}",
            ingested_at=ingested_at,
            symbol=sym,
            exchange="NSE",
            bars_count=len(bars),
            start_timestamp=bars[0].timestamp,
            end_timestamp=bars[-1].timestamp,
            sha256_hash=compute_candle_series_hash(bars),
            notes=["Committed deterministic Phase 8 data-quality fixture"],
        )
        return bars, prov

    return spec, _loader


def test_dq_01_committed_fixture_exact_counts_and_per_symbol_statuses() -> None:
    """Permanent diagnostic regression: compute_data_quality_analytics on committed deterministic fixture."""
    spec, loader = build_fixture_candle_loader()
    universe = tuple(spec["universe"])
    min_bars = int(spec["provenance"]["min_bars_for_research"])

    avail = get_available_historical_dates(symbols=universe, max_dates=90, candle_loader=loader)
    dq = compute_data_quality_analytics(symbols=universe, min_bars_for_research=min_bars, candle_loader=loader)

    exp = spec["expected_summary"]
    assert dq["total_available_days"] == exp["total_available_days"]
    assert dq["fully_ready_sessions"] == exp["fully_ready_sessions"]
    assert dq["partial_sessions"] == exp["partial_sessions"]
    assert dq["unavailable_sessions"] == exp["unavailable_sessions"]
    assert dq["research_eligible_sessions"] == exp["research_eligible_sessions"]
    assert dq["fully_ready_sessions"] + dq["partial_sessions"] + dq["unavailable_sessions"] == dq["total_available_days"]

    avail_by_date = {d.date: d for d in avail}
    for sess in spec["sessions"]:
        td = sess["trading_date"]
        d_obj = avail_by_date[td]
        assert d_obj.date_status == sess["expected_date_status"], f"Date {td} status mismatch"
        stocks_by_sym = {s.symbol: s for s in d_obj.stocks}
        for sym, scfg in sess["stocks"].items():
            sq = stocks_by_sym[sym]
            assert sq.status == scfg["expected_status"], f"{td}/{sym} expected {scfg['expected_status']}, got {sq.status}"
            assert sq.candles_count == scfg["expected_bars"], f"{td}/{sym} expected {scfg['expected_bars']}, got {sq.candles_count}"


def test_dq_02_complete_75_bar_session_is_ready() -> None:
    d = date(2026, 12, 11)
    bars = generate_synthetic_5m_session("RELIANCE", session_date=d, num_bars=75)
    q = _classify_stock_quality("RELIANCE", d, bars, 0, "Cached Historical", "HISTORICAL_REAL", "Fixture", "2026-12-11T16:00:00+05:30")
    assert q.status == "Ready"
    assert q.candles_count == 75
    assert q.missing_intervals_count == 0


def test_dq_03_missing_closing_bar_1525_is_incomplete() -> None:
    d = date(2026, 12, 11)
    bars = generate_synthetic_5m_session("RELIANCE", session_date=d, num_bars=75)[:-1]
    q = _classify_stock_quality("RELIANCE", d, bars, 0, "Cached Historical", "HISTORICAL_REAL", "Fixture", "2026-12-11T16:00:00+05:30")
    assert q.status == "Incomplete"
    assert q.candles_count == 74
    assert q.missing_intervals_count == 1
    assert any("Closing bar(s) missing" in m for m in q.missing_intervals_detail)


def test_dq_04_missing_opening_bar_0915_is_incomplete() -> None:
    d = date(2026, 12, 11)
    bars = generate_synthetic_5m_session("RELIANCE", session_date=d, num_bars=75)[1:]
    q = _classify_stock_quality("RELIANCE", d, bars, 0, "Cached Historical", "HISTORICAL_REAL", "Fixture", "2026-12-11T16:00:00+05:30")
    assert q.status == "Incomplete"
    assert q.candles_count == 74
    assert q.missing_intervals_count == 1
    assert any("Opening bar(s) missing" in m for m in q.missing_intervals_detail)


def test_dq_05_duplicate_bar_masking_missing_closing_bar_never_marked_ready() -> None:
    """Critical edge case: 74 unique bars (missing 15:25) + 1 duplicate bar has raw len==75; MUST be Incomplete."""
    d = date(2026, 12, 11)
    full = generate_synthetic_5m_session("TCS", session_date=d, num_bars=75)
    tricky = list(full[:-1]) + [full[10]]
    assert len(tricky) == 75

    q = _classify_stock_quality("TCS", d, tricky, 0, "Cached Historical", "HISTORICAL_REAL", "Fixture", "2026-12-11T16:00:00+05:30")
    assert q.status == "Incomplete"
    assert q.candles_count == 74
    assert "duplicate" in q.quality_reason.lower()
    assert any("Closing bar(s) missing" in m for m in q.missing_intervals_detail)


def test_dq_06_duplicate_bar_on_otherwise_complete_session_is_incomplete() -> None:
    d = date(2026, 12, 11)
    full = generate_synthetic_5m_session("ITC", session_date=d, num_bars=75)
    with_dup = list(full) + [full[0]]
    q = _classify_stock_quality("ITC", d, with_dup, 0, "Cached Historical", "HISTORICAL_REAL", "Fixture", "2026-12-11T16:00:00+05:30")
    assert q.status == "Incomplete"
    assert "duplicate" in q.quality_reason.lower()


def test_dq_07_utc_timestamps_converted_to_ist_session_boundaries() -> None:
    """Bars encoded in UTC (03:45..09:55 UTC == 09:15..15:25 IST) must classify identically as Ready."""
    d = date(2026, 12, 11)
    ist_bars = generate_synthetic_5m_session("TATAELXSI", session_date=d, num_bars=75)
    utc_bars = [
        Candle5M(
            symbol=c.symbol,
            exchange=c.exchange,
            timestamp=c.timestamp.astimezone(timezone.utc),
            open=c.open,
            high=c.high,
            low=c.low,
            close=c.close,
            volume=c.volume,
        )
        for c in ist_bars
    ]
    q = _classify_stock_quality("TATAELXSI", d, utc_bars, 0, "Cached Historical", "HISTORICAL_REAL", "Fixture", "2026-12-11T16:00:00+05:30")
    assert q.status == "Ready"
    assert q.candles_count == 75
    assert q.missing_intervals_count == 0


def test_dq_08_outside_hours_bar_masking_missing_closing_bar_is_incomplete() -> None:
    """74 in-session bars + 1 post-close 15:30 bar (raw len==75) must NOT classify as Ready."""
    d = date(2026, 12, 11)
    full = generate_synthetic_5m_session("RELIANCE", session_date=d, num_bars=75)
    post_close = Candle5M(
        symbol="RELIANCE",
        exchange="NSE",
        timestamp=datetime(2026, 12, 11, 15, 30, tzinfo=IST_TZ),
        open=1300.0,
        high=1301.0,
        low=1299.0,
        close=1300.5,
        volume=100.0,
    )
    bad = list(full[:-1]) + [post_close]
    q = _classify_stock_quality("RELIANCE", d, bad, 0, "Cached Historical", "HISTORICAL_REAL", "Fixture", "2026-12-11T16:00:00+05:30")
    assert q.status == "Incomplete"
    assert q.candles_count == 74
    assert "outside-session" in q.quality_reason.lower()


def test_dq_09_holiday_session_always_unavailable() -> None:
    holiday = date(2026, 1, 26)
    bars = generate_synthetic_5m_session("RELIANCE", session_date=holiday, num_bars=75)
    q = _classify_stock_quality("RELIANCE", holiday, bars, 0, "Cached Historical", "HISTORICAL_REAL", "Fixture", "2026-01-26T16:00:00+05:30")
    assert q.status == "Unavailable"
    assert q.sha256_hash == "EXCHANGE_HOLIDAY"
