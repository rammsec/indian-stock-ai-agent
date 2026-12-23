"""Tests for BestExecutionVenueSelector (NSE vs. BSE) and shadow spread observation."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from trader.arbitrage.best_execution_router import (
    BestExecutionVenueSelector,
    ExchangeQuote,
    observe_cross_exchange_spread,
)
from trader.config import IST_TZ


def test_best_execution_buy_lowest_sell_highest_and_desync_guard(tmp_path: Path) -> None:
    ts = datetime(2026, 12, 24, 10, 15, 0, tzinfo=IST_TZ)
    router = BestExecutionVenueSelector(max_desync_seconds=5.0)

    nse = ExchangeQuote(exchange="NSE", symbol="RELIANCE", ltp=1280.0, bid=1279.8, ask=1280.2, timestamp_ist=ts)
    bse_cheaper = ExchangeQuote(exchange="BSE", symbol="RELIANCE", ltp=1279.0, bid=1278.9, ask=1279.1, timestamp_ist=ts)

    # BUY picks lower price (BSE 1279.1 < NSE 1280.2)
    buy_dec = router.select_venue(symbol="RELIANCE", side="BUY", nse_quote=nse, bse_quote=bse_cheaper)
    assert buy_dec.selected_exchange == "BSE"
    assert buy_dec.selected_price == 1279.1
    assert buy_dec.price_improvement_inr > 1.0

    # SELL picks higher price (BSE 1282.5 > NSE 1279.8) when not locked to intraday entry venue
    bse_higher = ExchangeQuote(exchange="BSE", symbol="RELIANCE", ltp=1282.6, bid=1282.5, ask=1282.8, timestamp_ist=ts)
    sell_dec = router.select_venue(
        symbol="RELIANCE", side="SELL", nse_quote=nse, bse_quote=bse_higher, is_intraday_mis=False
    )
    assert sell_dec.selected_exchange == "BSE"
    assert sell_dec.selected_price == 1282.5

    # Intraday MIS square-off locks to entry exchange (NSE)
    locked_sell = router.select_venue(
        symbol="RELIANCE", side="SELL", nse_quote=nse, bse_quote=bse_higher, is_intraday_mis=True, locked_entry_exchange="NSE"
    )
    assert locked_sell.selected_exchange == "NSE"

    # Cross-exchange desync (>5s) fails safe to NSE
    bse_stale = ExchangeQuote(exchange="BSE", symbol="RELIANCE", ltp=1270.0, bid=1269.9, ask=1270.1, timestamp_ist=ts - timedelta(seconds=12))
    desync_dec = router.select_venue(symbol="RELIANCE", side="BUY", nse_quote=nse, bse_quote=bse_stale)
    assert desync_dec.selected_exchange == "NSE"
    assert desync_dec.desync_or_stale is True

    # Shadow spread observation: small spread -> UNECONOMIC; large spread -> CANDIDATE_SHADOW
    small_obs = observe_cross_exchange_spread(nse_quote=nse, bse_quote=bse_cheaper, quantity=10, output_jsonl=tmp_path / "spreads.jsonl")
    assert small_obs["classification"] == "ARBITRAGE_UNECONOMIC"
    bse_wide = ExchangeQuote(exchange="BSE", symbol="RELIANCE", ltp=1286.0, bid=1285.8, ask=1286.2, timestamp_ist=ts)
    wide_obs = observe_cross_exchange_spread(nse_quote=nse, bse_quote=bse_wide, quantity=10, output_jsonl=tmp_path / "spreads.jsonl")
    assert wide_obs["classification"] == "ARBITRAGE_CANDIDATE_SHADOW"
    assert wide_obs["net_pnl_inr"] > 0
