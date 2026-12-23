"""Read-only Global & Indian Macro Brief Fetcher (Shadow Intelligence Only).

Fetches latest available closing/intraday context for:
  - India: NIFTY 50 (^NSEI), BANK NIFTY (^NSEBANK), SENSEX (^BSESN), India VIX (^INDIAVIX)
  - Asia / Singapore: Singapore STI (^STI), Nikkei 225 (^N225), Hang Seng (^HSI)
  - US Overnight: S&P 500 (^GSPC), Nasdaq (^IXIC)

STRICT INTEGRITY INVARIANT:
  - Never fabricates missing market data; unavailable tickers are marked MISSING.
  - Embeds timezone-aware `published_at` in Asia/Kolkata (+05:30) for ResearchCacheAgent v2.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal

from trader.config import IST_TZ

MACRO_TICKERS: dict[str, str] = {
    "nifty_50": "^NSEI",
    "bank_nifty": "^NSEBANK",
    "sensex": "^BSESN",
    "india_vix": "^INDIAVIX",
    "singapore_sti": "^STI",
    "nikkei_225": "^N225",
    "hang_seng": "^HSI",
    "sp500": "^GSPC",
    "nasdaq": "^IXIC",
}


def _pct_to_trend(pct: float | None, threshold_pct: float = 0.25) -> Literal["BULLISH", "BEARISH", "SIDEWAYS"]:
    if pct is None:
        return "SIDEWAYS"
    if pct >= threshold_pct:
        return "BULLISH"
    if pct <= -threshold_pct:
        return "BEARISH"
    return "SIDEWAYS"


def _default_yf_fetch(ticker: str) -> tuple[float | None, float | None]:
    """Return (last_close, pct_change_1d) using yfinance, or (None, None) on error."""
    try:
        import yfinance as yf

        hist = yf.Ticker(ticker).history(period="5d", interval="1d")
        if hist is None or "Close" not in hist.columns:
            return None, None
        closes = hist["Close"].dropna()
        if len(closes) < 1:
            return None, None
        last_close = float(closes.iloc[-1])
        if len(closes) >= 2:
            prev_close = float(closes.iloc[-2])
            pct = ((last_close - prev_close) / prev_close) * 100.0 if prev_close > 0 else None
        else:
            pct = None
        return round(last_close, 2), (round(pct, 3) if pct is not None else None)
    except Exception:
        return None, None


@dataclass(frozen=True)
class GlobalMacroBrief:
    published_at: str
    nifty_trend: Literal["BULLISH", "BEARISH", "SIDEWAYS"]
    bank_nifty_trend: Literal["BULLISH", "BEARISH", "SIDEWAYS"]
    india_vix: float | None
    vix_regime: Literal["LOW", "NORMAL", "HIGH_VOLATILITY", "UNKNOWN"]
    global_risk_bias: Literal["RISK_ON", "RISK_OFF", "MIXED", "UNKNOWN"]
    provenance: dict[str, str]
    quotes: dict[str, dict[str, float | None]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "bharatalpha_global_macro_brief_v1",
            "published_at": self.published_at,
            "nifty_trend": self.nifty_trend,
            "bank_nifty_trend": self.bank_nifty_trend,
            "india_vix": self.india_vix,
            "vix_regime": self.vix_regime,
            "global_risk_bias": self.global_risk_bias,
            "regime": self.global_risk_bias,
            "provenance": self.provenance,
            "quotes": self.quotes,
            "symbols": ["RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE"],
            "summary": (
                f"NIFTY={self.nifty_trend}, BANKNIFTY={self.bank_nifty_trend}, "
                f"VIX={self.india_vix} ({self.vix_regime}), Global={self.global_risk_bias}"
            ),
        }


def fetch_global_macro_brief(
    *,
    as_of_ist: datetime | None = None,
    output_path: Path | None = None,
    quote_fetcher: Callable[[str], tuple[float | None, float | None]] | None = None,
) -> GlobalMacroBrief:
    """Fetch read-only India + Global macro snapshot without fabricating missing values."""
    now_ist = (as_of_ist or datetime.now(IST_TZ)).astimezone(IST_TZ)
    fetcher = quote_fetcher or _default_yf_fetch

    quotes: dict[str, dict[str, float | None]] = {}
    provenance: dict[str, str] = {}
    for name, ticker in MACRO_TICKERS.items():
        price, pct = fetcher(ticker)
        quotes[name] = {"price": price, "pct_change_1d": pct}
        provenance[name] = "CACHED" if price is not None else "MISSING"

    nifty_pct = quotes["nifty_50"]["pct_change_1d"]
    bn_pct = quotes["bank_nifty"]["pct_change_1d"]
    nifty_trend = _pct_to_trend(nifty_pct)
    bank_nifty_trend = _pct_to_trend(bn_pct)

    vix_val = quotes["india_vix"]["price"]
    if vix_val is None:
        vix_regime: Literal["LOW", "NORMAL", "HIGH_VOLATILITY", "UNKNOWN"] = "UNKNOWN"
    elif vix_val >= 22.0:
        vix_regime = "HIGH_VOLATILITY"
    elif vix_val <= 12.5:
        vix_regime = "LOW"
    else:
        vix_regime = "NORMAL"

    # Global risk bias across US + Asia + Singapore STI
    global_pcts = [
        quotes[k]["pct_change_1d"]
        for k in ("sp500", "nasdaq", "singapore_sti", "nikkei_225", "hang_seng")
        if quotes[k]["pct_change_1d"] is not None
    ]
    if not global_pcts:
        global_bias: Literal["RISK_ON", "RISK_OFF", "MIXED", "UNKNOWN"] = "UNKNOWN"
    else:
        pos = sum(1 for p in global_pcts if p >= 0.25)
        neg = sum(1 for p in global_pcts if p <= -0.25)
        if pos >= 2 and neg == 0:
            global_bias = "RISK_ON"
        elif neg >= 2 and pos == 0:
            global_bias = "RISK_OFF"
        else:
            global_bias = "MIXED"

    brief = GlobalMacroBrief(
        published_at=now_ist.isoformat(),
        nifty_trend=nifty_trend,
        bank_nifty_trend=bank_nifty_trend,
        india_vix=vix_val,
        vix_regime=vix_regime,
        global_risk_bias=global_bias,
        provenance={
            "nifty_trend": "CACHED" if nifty_pct is not None else "MISSING",
            "bank_nifty_trend": "CACHED" if bn_pct is not None else "MISSING",
            "india_vix": "CACHED" if vix_val is not None else "MISSING",
            "fii_dii_bias": "STATIC_DEFAULT",
            "global_macro": "CACHED" if global_pcts else "MISSING",
        },
        quotes=quotes,
    )

    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(brief.to_dict(), indent=2), encoding="utf-8")

    return brief
