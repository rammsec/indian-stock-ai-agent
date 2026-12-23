"""Best-Execution Venue Selector (NSE vs. BSE) & Shadow Cross-Exchange Spread Observer.

STRICT SAFETY & MARKET RULES:
  - Strictly PAPER / SHADOW / ADVISORY (never places or transmits real broker orders).
  - For BUY: selects lowest effective ask/LTP between NSE and BSE.
  - For SELL: selects highest effective bid/LTP between NSE and BSE.
  - Enforces cross-exchange timestamp sync guard (falls back to NSE if BSE is stale/missing).
  - Explicitly flags Indian market rule: intraday MIS positions must square off on the same
    exchange; cross-exchange Buy-BSE / Sell-NSE requires CNC delivery or existing holdings.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from trader.config import IST_TZ
from trader.portfolio.cost_calculator import calculate_intraday_costs


@dataclass(frozen=True)
class ExchangeQuote:
    exchange: Literal["NSE", "BSE"]
    symbol: str
    ltp: float
    bid: float | None
    ask: float | None
    timestamp_ist: datetime

    @property
    def buy_price(self) -> float:
        return float(self.ask) if (self.ask is not None and self.ask > 0) else float(self.ltp)

    @property
    def sell_price(self) -> float:
        return float(self.bid) if (self.bid is not None and self.bid > 0) else float(self.ltp)


@dataclass(frozen=True)
class VenueRoutingDecision:
    symbol: str
    side: Literal["BUY", "SELL"]
    selected_exchange: Literal["NSE", "BSE"]
    selected_price: float
    nse_price: float | None
    bse_price: float | None
    price_improvement_inr: float
    price_improvement_bps: float
    reason: str
    desync_or_stale: bool
    intraday_same_exchange_note: str
    timestamp_ist: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "selected_exchange": self.selected_exchange,
            "selected_price": round(self.selected_price, 2),
            "nse_price": round(self.nse_price, 2) if self.nse_price is not None else None,
            "bse_price": round(self.bse_price, 2) if self.bse_price is not None else None,
            "price_improvement_inr": round(self.price_improvement_inr, 4),
            "price_improvement_bps": round(self.price_improvement_bps, 2),
            "reason": self.reason,
            "desync_or_stale": self.desync_or_stale,
            "intraday_same_exchange_note": self.intraday_same_exchange_note,
            "timestamp_ist": self.timestamp_ist,
        }


class BestExecutionVenueSelector:
    """Selects lowest buy price or highest sell price across NSE and BSE with sync guards."""

    def __init__(self, *, max_desync_seconds: float = 5.0) -> None:
        self.max_desync_seconds = float(max_desync_seconds)

    def select_venue(
        self,
        *,
        symbol: str,
        side: Literal["BUY", "SELL"],
        nse_quote: ExchangeQuote | None,
        bse_quote: ExchangeQuote | None,
        is_intraday_mis: bool = True,
        locked_entry_exchange: Literal["NSE", "BSE"] | None = None,
    ) -> VenueRoutingDecision:
        sym = symbol.upper()
        note = (
            "INTRADAY_MIS_SAME_EXCHANGE_REQUIRED"
            if is_intraday_mis
            else "CNC_DELIVERY_CROSS_EXCHANGE_ELIGIBLE"
        )

        # If closing an intraday MIS position, must exit on the same exchange where opened
        if is_intraday_mis and locked_entry_exchange is not None:
            q = nse_quote if locked_entry_exchange == "NSE" else bse_quote
            px = (q.buy_price if side == "BUY" else q.sell_price) if q is not None else 0.0
            ts = q.timestamp_ist.astimezone(IST_TZ).isoformat() if q is not None else datetime.now(IST_TZ).isoformat()
            return VenueRoutingDecision(
                symbol=sym,
                side=side,
                selected_exchange=locked_entry_exchange,
                selected_price=px,
                nse_price=(nse_quote.buy_price if side == "BUY" else nse_quote.sell_price) if nse_quote else None,
                bse_price=(bse_quote.buy_price if side == "BUY" else bse_quote.sell_price) if bse_quote else None,
                price_improvement_inr=0.0,
                price_improvement_bps=0.0,
                reason=f"Locked to entry exchange {locked_entry_exchange} for intraday MIS square-off",
                desync_or_stale=False,
                intraday_same_exchange_note=note,
                timestamp_ist=ts,
            )

        if nse_quote is None and bse_quote is None:
            raise ValueError(f"No NSE or BSE quote supplied for {sym}")

        if bse_quote is None:
            px = nse_quote.buy_price if side == "BUY" else nse_quote.sell_price  # type: ignore[union-attr]
            return VenueRoutingDecision(
                symbol=sym,
                side=side,
                selected_exchange="NSE",
                selected_price=px,
                nse_price=px,
                bse_price=None,
                price_improvement_inr=0.0,
                price_improvement_bps=0.0,
                reason="BSE quote unavailable; routed to NSE",
                desync_or_stale=False,
                intraday_same_exchange_note=note,
                timestamp_ist=nse_quote.timestamp_ist.astimezone(IST_TZ).isoformat(),  # type: ignore[union-attr]
            )

        if nse_quote is None:
            px = bse_quote.buy_price if side == "BUY" else bse_quote.sell_price
            return VenueRoutingDecision(
                symbol=sym,
                side=side,
                selected_exchange="BSE",
                selected_price=px,
                nse_price=None,
                bse_price=px,
                price_improvement_inr=0.0,
                price_improvement_bps=0.0,
                reason="NSE quote unavailable; routed to BSE",
                desync_or_stale=False,
                intraday_same_exchange_note=note,
                timestamp_ist=bse_quote.timestamp_ist.astimezone(IST_TZ).isoformat(),
            )

        # Cross-exchange timestamp sync check
        desync_sec = abs((nse_quote.timestamp_ist.astimezone(IST_TZ) - bse_quote.timestamp_ist.astimezone(IST_TZ)).total_seconds())
        nse_px = nse_quote.buy_price if side == "BUY" else nse_quote.sell_price
        bse_px = bse_quote.buy_price if side == "BUY" else bse_quote.sell_price
        ref_ts = max(nse_quote.timestamp_ist.astimezone(IST_TZ), bse_quote.timestamp_ist.astimezone(IST_TZ)).isoformat()

        if desync_sec > self.max_desync_seconds:
            return VenueRoutingDecision(
                symbol=sym,
                side=side,
                selected_exchange="NSE",
                selected_price=nse_px,
                nse_price=nse_px,
                bse_price=bse_px,
                price_improvement_inr=0.0,
                price_improvement_bps=0.0,
                reason=f"Cross-exchange desync ({desync_sec:.2f}s > {self.max_desync_seconds}s); fail-safe NSE",
                desync_or_stale=True,
                intraday_same_exchange_note=note,
                timestamp_ist=ref_ts,
            )

        if side == "BUY":
            if bse_px < nse_px:
                impr = nse_px - bse_px
                bps = (impr / nse_px) * 10_000.0 if nse_px > 0 else 0.0
                return VenueRoutingDecision(
                    symbol=sym, side=side, selected_exchange="BSE", selected_price=bse_px,
                    nse_price=nse_px, bse_price=bse_px, price_improvement_inr=impr, price_improvement_bps=bps,
                    reason=f"BSE offers lower BUY price ({bse_px:.2f} < NSE {nse_px:.2f})",
                    desync_or_stale=False, intraday_same_exchange_note=note, timestamp_ist=ref_ts,
                )
            impr = max(0.0, bse_px - nse_px)
            bps = (impr / bse_px) * 10_000.0 if bse_px > 0 else 0.0
            return VenueRoutingDecision(
                symbol=sym, side=side, selected_exchange="NSE", selected_price=nse_px,
                nse_price=nse_px, bse_price=bse_px, price_improvement_inr=impr, price_improvement_bps=bps,
                reason=f"NSE offers lowest or equal BUY price ({nse_px:.2f} <= BSE {bse_px:.2f})",
                desync_or_stale=False, intraday_same_exchange_note=note, timestamp_ist=ref_ts,
            )

        # SELL: choose highest price
        if bse_px > nse_px:
            impr = bse_px - nse_px
            bps = (impr / nse_px) * 10_000.0 if nse_px > 0 else 0.0
            return VenueRoutingDecision(
                symbol=sym, side=side, selected_exchange="BSE", selected_price=bse_px,
                nse_price=nse_px, bse_price=bse_px, price_improvement_inr=impr, price_improvement_bps=bps,
                reason=f"BSE offers higher SELL price ({bse_px:.2f} > NSE {nse_px:.2f})",
                desync_or_stale=False, intraday_same_exchange_note=note, timestamp_ist=ref_ts,
            )
        impr = max(0.0, nse_px - bse_px)
        bps = (impr / bse_px) * 10_000.0 if bse_px > 0 else 0.0
        return VenueRoutingDecision(
            symbol=sym, side=side, selected_exchange="NSE", selected_price=nse_px,
            nse_price=nse_px, bse_price=bse_px, price_improvement_inr=impr, price_improvement_bps=bps,
            reason=f"NSE offers highest or equal SELL price ({nse_px:.2f} >= BSE {bse_px:.2f})",
            desync_or_stale=False, intraday_same_exchange_note=note, timestamp_ist=ref_ts,
        )


def observe_cross_exchange_spread(
    *,
    nse_quote: ExchangeQuote,
    bse_quote: ExchangeQuote,
    quantity: int = 10,
    output_jsonl: Path | None = None,
) -> dict[str, Any]:
    """Evaluate whether NSE vs. BSE spread exceeds statutory friction (shadow observation only)."""
    buy_ex, buy_px, sell_ex, sell_px = (
        ("BSE", bse_quote.buy_price, "NSE", nse_quote.sell_price)
        if (nse_quote.sell_price - bse_quote.buy_price) >= (bse_quote.sell_price - nse_quote.buy_price)
        else ("NSE", nse_quote.buy_price, "BSE", bse_quote.sell_price)
    )
    gross_spread_per_share = sell_px - buy_px
    gross_pnl = gross_spread_per_share * quantity
    friction = (
        calculate_intraday_costs(price=buy_px, quantity=quantity, side="BUY").total_friction_inr
        + calculate_intraday_costs(price=sell_px, quantity=quantity, side="SELL").total_friction_inr
    )
    net_pnl = gross_pnl - friction
    spread_bps = (gross_spread_per_share / buy_px) * 10_000.0 if buy_px > 0 else 0.0
    rec = {
        "mode": "SHADOW_CROSS_EXCHANGE_OBSERVATION",
        "symbol": nse_quote.symbol.upper(),
        "timestamp_ist": max(nse_quote.timestamp_ist, bse_quote.timestamp_ist).astimezone(IST_TZ).isoformat(),
        "buy_venue": buy_ex,
        "buy_price": round(buy_px, 2),
        "sell_venue": sell_ex,
        "sell_price": round(sell_px, 2),
        "quantity": quantity,
        "gross_spread_bps": round(spread_bps, 2),
        "gross_pnl_inr": round(gross_pnl, 2),
        "estimated_friction_inr": round(friction, 2),
        "net_pnl_inr": round(net_pnl, 2),
        "classification": "ARBITRAGE_CANDIDATE_SHADOW" if net_pnl > 0 else "ARBITRAGE_UNECONOMIC",
    }
    if output_jsonl is not None:
        output_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with output_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
            fh.flush()
    return rec
