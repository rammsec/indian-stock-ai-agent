"""Paper-Only Exploration & Opportunity Monitor Agent for BharatAlpha.

Monitors all active intraday signal sources (baseline overlays, CandleTimingAgent,
CentralDirectionalAgent, CentralMarketCouncil, 1m ML Setup Scorer, and Ops Supervisor
inactivity state) and proposes bounded, smaller-sized PAPER-ONLY exploratory trades
when the strict baseline strategy stays idle so the system can gather live settled
paper outcomes and accelerate ML/council calibration.

HARD SAFETY INVARIANTS:
  - Strictly PAPER-ONLY. Refuses to propose trades if live trading or live orders
    are enabled in environment variables.
  - NEVER places orders or mutates portfolio state directly. Every proposal MUST
    be routed by LivePaperTradingRunner through MandatoryExecutionGate ->
    DeterministicRiskEngine -> IntradayPaperPortfolio.
  - Respects long-only standing mode, 14:00 IST short cutoff, 15:15 IST EOD
    square-off, per-symbol caps, and daily exploration budget caps.
  - Every evaluation and execution outcome is logged to an append-only JSONL
    audit trail (`paper_exploration_decisions.jsonl`) and live summary JSON
    (`paper_exploration_summary.json`).
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from trader.config import IST_TZ

AGENT_VERSION = "paper-exploration-agent-v1"


def _assert_paper_only_env() -> None:
    """Fail-closed guard ensuring the exploration agent can NEVER run in live mode."""
    live_orders = os.environ.get("LIVE_ORDERS_ENABLED", "false").strip().lower()
    live_trading = os.environ.get("LIVE_TRADING_ENABLED", "false").strip().lower()
    trading_mode = os.environ.get("TRADING_MODE", "PAPER").strip().upper()
    if live_orders in ("1", "true", "yes") or live_trading in ("1", "true", "yes"):
        raise RuntimeError(
            "PAPER_EXPLORATION_BLOCKED: PaperExplorationAgent is strictly PAPER-ONLY "
            "and cannot run when LIVE_ORDERS_ENABLED or LIVE_TRADING_ENABLED is true."
        )
    if trading_mode not in ("PAPER", ""):
        raise RuntimeError(
            f"PAPER_EXPLORATION_BLOCKED: Expected TRADING_MODE=PAPER, got {trading_mode!r}."
        )


@dataclass(frozen=True)
class PaperExplorationConfig:
    """Bounded configuration for paper-only exploratory opportunity generation."""

    enabled: bool = False
    max_exploration_entries_per_day: int = 6
    max_exploration_per_symbol: int = 2
    max_losses_per_symbol_per_day: int = 1
    size_scale: float = 0.5
    min_adx: float = 16.0
    min_reward_to_friction: float = 2.5
    rr_target: float = 2.0
    stop_loss_min_pct: float = 0.0035
    min_atr_pct: float = 0.0010
    min_ml_win_prob: float | None = 0.30
    inactivity_relax_minutes: float = 15.0
    rejection_debounce_minutes: float = 5.0
    min_bars_warmup: int = 10


@dataclass(frozen=True)
class ExplorationProposal:
    """Structured paper-only trade proposal returned to LivePaperTradingRunner."""

    symbol: str
    side: Literal["BUY", "SELL", "HOLD"]
    strategy_tag: str
    confidence: float
    rationale: str
    rr_target: float
    min_reward_to_friction: float
    size_scale: float
    timestamp_ist: str
    signal_snapshot: dict[str, Any] = field(default_factory=dict)

    @property
    def is_actionable(self) -> bool:
        return self.side in ("BUY", "SELL")

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "strategy_tag": self.strategy_tag,
            "confidence": round(float(self.confidence), 4),
            "rationale": self.rationale,
            "rr_target": float(self.rr_target),
            "min_reward_to_friction": float(self.min_reward_to_friction),
            "size_scale": float(self.size_scale),
            "timestamp_ist": self.timestamp_ist,
            "signal_snapshot": dict(self.signal_snapshot),
        }


class PaperExplorationAgent:
    """Monitors multi-agent & technical signals to generate governed paper learning trades."""

    def __init__(
        self,
        *,
        config: PaperExplorationConfig,
        output_dir: Path | None = None,
        session_id: str = "paper-exploration",
    ) -> None:
        _assert_paper_only_env()
        self.config = config
        self.session_id = session_id
        self.output_dir = Path(output_dir) if output_dir is not None else None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            self.decisions_path: Path | None = self.output_dir / "paper_exploration_decisions.jsonl"
            self.summary_path: Path | None = self.output_dir / "paper_exploration_summary.json"
        else:
            self.decisions_path = None
            self.summary_path = None

        self._invocations: int = 0
        self._proposals_made: int = 0
        self._proposals_executed: int = 0
        self._proposals_rejected: int = 0
        self._entries_by_day: dict[date, int] = defaultdict(int)
        self._entries_by_sym_day: dict[tuple[str, date], int] = defaultdict(int)
        self._losses_by_sym_day: dict[tuple[str, date], int] = defaultdict(int)
        self._last_rejection_by_sym_strat: dict[tuple[str, str], datetime] = {}
        self._by_strategy: dict[str, int] = defaultdict(int)
        self._latest_proposals: list[dict[str, Any]] = []
        self._last_eval_ist: str | None = None
        self._hydrate_from_decisions_log()

    def _hydrate_from_decisions_log(self) -> None:
        """Restore daily/per-symbol execution counters on mid-day restart."""
        if self.decisions_path is None or not self.decisions_path.exists():
            return
        try:
            for line in self.decisions_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                ev = json.loads(line)
                ts_raw = ev.get("timestamp_ist")
                prop = ev.get("proposal") or {}
                sym = str(prop.get("symbol") or "").upper()
                strat = str(prop.get("strategy_tag") or "NONE")
                if not ts_raw or not sym:
                    continue
                ts_dt = datetime.fromisoformat(str(ts_raw))
                if ts_dt.tzinfo is None:
                    ts_dt = ts_dt.replace(tzinfo=IST_TZ)
                else:
                    ts_dt = ts_dt.astimezone(IST_TZ)
                day = ts_dt.date()
                self._proposals_made += 1
                self._by_strategy[strat] += 1
                if bool(ev.get("executed")):
                    self._proposals_executed += 1
                    self._entries_by_day[day] += 1
                    self._entries_by_sym_day[(sym, day)] += 1
                else:
                    self._proposals_rejected += 1
                    self._last_rejection_by_sym_strat[(sym, strat)] = ts_dt
                self._latest_proposals.append(
                    {
                        "symbol": sym,
                        "side": prop.get("side"),
                        "strategy_tag": strat,
                        "confidence": prop.get("confidence"),
                        "executed": bool(ev.get("executed")),
                        "quantity": int(ev.get("quantity") or 0),
                        "entry_price": ev.get("entry_price"),
                        "ml_win_prob": ev.get("ml_win_prob"),
                        "rejection_reason": ev.get("rejection_reason"),
                        "ts_ist": ts_dt.isoformat(),
                    }
                )
            if len(self._latest_proposals) > 10:
                self._latest_proposals = self._latest_proposals[-10:]
        except Exception:
            pass

    def record_closed_trade_outcome(self, *, symbol: str, day: date, net_pnl_inr: float) -> None:
        """Track per-symbol net losses so losing symbols are not repeatedly re-entered."""
        if float(net_pnl_inr) < 0.0:
            self._losses_by_sym_day[(symbol.upper(), day)] += 1

    def _remaining_budget(self, symbol: str, day: date) -> tuple[bool, str]:
        if self._entries_by_day[day] >= self.config.max_exploration_entries_per_day:
            return False, "DAILY_EXPLORATION_BUDGET_REACHED"
        if self._entries_by_sym_day[(symbol, day)] >= self.config.max_exploration_per_symbol:
            return False, "SYMBOL_EXPLORATION_BUDGET_REACHED"
        if (
            self.config.max_losses_per_symbol_per_day > 0
            and self._losses_by_sym_day[(symbol, day)] >= self.config.max_losses_per_symbol_per_day
        ):
            return False, "SYMBOL_LOSS_CAP_REACHED"
        return True, "OK"

    def evaluate(
        self,
        *,
        symbol: str,
        ts_close: datetime,
        bars_count: int,
        eff_dir: str,
        mtf_5m_trend: str,
        overlays: Any,
        candle_signal: dict[str, Any] | None = None,
        council_signal: dict[str, Any] | None = None,
        ml_win_prob: float | None = None,
        atr_pct: float | None = None,
        inactivity_minutes: float = 0.0,
        allow_long: bool = True,
        allow_short: bool = True,
    ) -> ExplorationProposal:
        """Evaluate all available signals and optionally propose a governed paper entry."""
        _assert_paper_only_env()
        self._invocations += 1
        ts_ist = ts_close.astimezone(IST_TZ) if ts_close.tzinfo else ts_close.replace(tzinfo=IST_TZ)
        ts_str = ts_ist.isoformat()
        self._last_eval_ist = ts_str
        day = ts_ist.date()
        sym = symbol.upper()

        adx_val = float(getattr(overlays, "adx_14", None) or 0.0)
        supertrend = str(getattr(overlays, "supertrend_direction", None) or "NEUTRAL").upper()
        orb_state = str(getattr(overlays, "orb_state", None) or "NONE").upper()
        vwap_stretch = str(getattr(overlays, "vwap_stretch", None) or "NORMAL").upper()
        liq_sweep = str(getattr(overlays, "liquidity_sweep", None) or "NONE").upper()
        recent_fvg = getattr(overlays, "recent_fvg", None)
        fvg_dir = str(getattr(recent_fvg, "direction", "NONE")).upper() if recent_fvg is not None else "NONE"

        candle_dec = str((candle_signal or {}).get("decision") or "NONE").upper()
        candle_bias = str((candle_signal or {}).get("candle_bias") or "NEUTRAL").upper()
        council_central = str((council_signal or {}).get("central") or "NEUTRAL").upper()
        council_posture = str((council_signal or {}).get("posture") or "NEUTRAL").upper()

        snapshot = {
            "bars_count": int(bars_count),
            "eff_dir": eff_dir,
            "mtf_5m_trend": mtf_5m_trend,
            "adx_14": round(adx_val, 2),
            "supertrend": supertrend,
            "orb_state": orb_state,
            "vwap_stretch": vwap_stretch,
            "liquidity_sweep": liq_sweep,
            "fvg_dir": fvg_dir,
            "candle_decision": candle_dec,
            "candle_bias": candle_bias,
            "council_central": council_central,
            "council_posture": council_posture,
            "ml_win_prob": round(float(ml_win_prob), 4) if ml_win_prob is not None else None,
            "atr_pct": round(float(atr_pct), 5) if atr_pct is not None else None,
            "inactivity_minutes": round(float(inactivity_minutes), 1),
        }

        def _hold(reason: str) -> ExplorationProposal:
            return ExplorationProposal(
                symbol=sym,
                side="HOLD",
                strategy_tag="NONE",
                confidence=0.0,
                rationale=reason,
                rr_target=self.config.rr_target,
                min_reward_to_friction=self.config.min_reward_to_friction,
                size_scale=self.config.size_scale,
                timestamp_ist=ts_str,
                signal_snapshot=snapshot,
            )

        if not self.config.enabled:
            return _hold("EXPLORATION_DISABLED")

        if bars_count < self.config.min_bars_warmup:
            return _hold(f"WARMUP_INCOMPLETE ({bars_count}/{self.config.min_bars_warmup})")

        budget_ok, budget_reason = self._remaining_budget(sym, day)
        if not budget_ok:
            return _hold(budget_reason)

        if self.config.min_atr_pct > 0.0 and atr_pct is not None:
            if float(atr_pct) < self.config.min_atr_pct:
                return _hold(
                    f"LOW_VOLATILITY_ATR_BELOW_MIN ({atr_pct:.5f} < {self.config.min_atr_pct:.5f})"
                )

        if self.config.min_ml_win_prob is not None and ml_win_prob is not None:
            if float(ml_win_prob) < self.config.min_ml_win_prob:
                return _hold(
                    f"ML_PROB_BELOW_EXPLORATION_FLOOR ({ml_win_prob:.3f} < {self.config.min_ml_win_prob:.3f})"
                )

        def _stretch_ok(side: Literal["BUY", "SELL"]) -> bool:
            if side == "BUY" and vwap_stretch == "OVEREXTENDED_ABOVE_2SD":
                return False
            if side == "SELL" and vwap_stretch == "OVEREXTENDED_BELOW_2SD":
                return False
            return True

        def _side_allowed(side: Literal["BUY", "SELL"]) -> bool:
            return (side == "BUY" and allow_long) or (side == "SELL" and allow_short)

        candidate_side: Literal["BUY", "SELL"] | None = None
        strategy_tag = "NONE"
        confidence = 0.0
        rationale = ""

        # Priority 1: Candle + Council / Central Directional Confluence (requires 5m MTF alignment)
        if adx_val >= self.config.min_adx:
            bullish_candle = (candle_dec == "ENTER_NOW" and candle_bias != "BEARISH") or (
                candle_bias == "BULLISH" and council_posture == "BULLISH"
            )
            bearish_candle = (candle_dec == "ENTER_NOW" and candle_bias != "BULLISH") or (
                candle_bias == "BEARISH" and council_posture == "BEARISH"
            )
            if (
                bullish_candle
                and (council_central == "BULLISH" or council_posture == "BULLISH" or eff_dir == "BULLISH")
                and supertrend == "BULLISH"
                and mtf_5m_trend == "BULLISH"
                and _side_allowed("BUY")
                and _stretch_ok("BUY")
            ):
                candidate_side = "BUY"
                strategy_tag = "CANDLE_COUNCIL_CONFLUENCE"
                confidence = 0.72
                rationale = (
                    f"Bullish candle ({candle_dec}/{candle_bias}) aligned with 5m MTF, directional bias "
                    f"& Supertrend (ADX={adx_val:.1f})"
                )
            elif (
                bearish_candle
                and (council_central == "BEARISH" or council_posture == "BEARISH" or eff_dir == "BEARISH")
                and supertrend == "BEARISH"
                and mtf_5m_trend == "BEARISH"
                and _side_allowed("SELL")
                and _stretch_ok("SELL")
            ):
                candidate_side = "SELL"
                strategy_tag = "CANDLE_COUNCIL_CONFLUENCE"
                confidence = 0.72
                rationale = (
                    f"Bearish candle ({candle_dec}/{candle_bias}) aligned with 5m MTF, directional bias "
                    f"& Supertrend (ADX={adx_val:.1f})"
                )

        # Priority 2: Supertrend + 5m MTF Momentum Alignment (relaxed ADX vs strict 20)
        if candidate_side is None and adx_val >= (self.config.min_adx + 2.0):
            if (
                supertrend == "BULLISH"
                and mtf_5m_trend == "BULLISH"
                and eff_dir == "BULLISH"
                and _side_allowed("BUY")
                and _stretch_ok("BUY")
            ):
                candidate_side = "BUY"
                strategy_tag = "SUPERTREND_MTF_MOMENTUM"
                confidence = 0.66
                rationale = f"Bullish Supertrend + 5m MTF alignment (ADX={adx_val:.1f})"
            elif (
                supertrend == "BEARISH"
                and mtf_5m_trend == "BEARISH"
                and eff_dir == "BEARISH"
                and _side_allowed("SELL")
                and _stretch_ok("SELL")
            ):
                candidate_side = "SELL"
                strategy_tag = "SUPERTREND_MTF_MOMENTUM"
                confidence = 0.66
                rationale = f"Bearish Supertrend + 5m MTF alignment (ADX={adx_val:.1f})"

        # Priority 3: Liquidity Sweep or Aligned Fair Value Gap (FVG)
        if candidate_side is None and adx_val >= self.config.min_adx:
            if (
                (liq_sweep == "BULLISH_SWEEP" or fvg_dir == "BULLISH")
                and (eff_dir == "BULLISH" or supertrend == "BULLISH")
                and _side_allowed("BUY")
                and _stretch_ok("BUY")
            ):
                candidate_side = "BUY"
                strategy_tag = "LIQUIDITY_SWEEP_OR_FVG"
                confidence = 0.64
                rationale = f"Bullish microstructure setup (sweep={liq_sweep}, fvg={fvg_dir}, ADX={adx_val:.1f})"
            elif (
                (liq_sweep == "BEARISH_SWEEP" or fvg_dir == "BEARISH")
                and (eff_dir == "BEARISH" or supertrend == "BEARISH")
                and _side_allowed("SELL")
                and _stretch_ok("SELL")
            ):
                candidate_side = "SELL"
                strategy_tag = "LIQUIDITY_SWEEP_OR_FVG"
                confidence = 0.64
                rationale = f"Bearish microstructure setup (sweep={liq_sweep}, fvg={fvg_dir}, ADX={adx_val:.1f})"

        # Priority 4: Inactivity-Triggered Relaxed ORB / Trend Probe
        if (
            candidate_side is None
            and inactivity_minutes >= self.config.inactivity_relax_minutes
            and adx_val >= self.config.min_adx
        ):
            if (
                (orb_state == "ORB_BREAKOUT_UP" or (eff_dir == "BULLISH" and supertrend == "BULLISH"))
                and _side_allowed("BUY")
                and _stretch_ok("BUY")
            ):
                candidate_side = "BUY"
                strategy_tag = "INACTIVITY_TREND_PROBE"
                confidence = 0.58
                rationale = (
                    f"Inactivity probe ({inactivity_minutes:.0f}m idle): bullish "
                    f"(orb={orb_state}, st={supertrend}, ADX={adx_val:.1f})"
                )
            elif (
                (orb_state == "ORB_BREAKOUT_DOWN" or (eff_dir == "BEARISH" and supertrend == "BEARISH"))
                and _side_allowed("SELL")
                and _stretch_ok("SELL")
            ):
                candidate_side = "SELL"
                strategy_tag = "INACTIVITY_TREND_PROBE"
                confidence = 0.58
                rationale = (
                    f"Inactivity probe ({inactivity_minutes:.0f}m idle): bearish "
                    f"(orb={orb_state}, st={supertrend}, ADX={adx_val:.1f})"
                )

        if candidate_side is None:
            return _hold("NO_EXPLORATION_SETUP_QUALIFIED")

        # Debounce repeated consecutive-minute rejections for the same (symbol, strategy_tag)
        if self.config.rejection_debounce_minutes > 0.0:
            last_rej = self._last_rejection_by_sym_strat.get((sym, strategy_tag))
            if last_rej is not None and last_rej.date() == day:
                elapsed_min = (ts_ist - last_rej).total_seconds() / 60.0
                if 0.0 <= elapsed_min < self.config.rejection_debounce_minutes:
                    return _hold(
                        f"REJECTION_DEBOUNCE_ACTIVE ({strategy_tag}, {elapsed_min:.1f}m/{self.config.rejection_debounce_minutes:.1f}m)"
                    )

        self._proposals_made += 1
        self._by_strategy[strategy_tag] += 1
        return ExplorationProposal(
            symbol=sym,
            side=candidate_side,
            strategy_tag=strategy_tag,
            confidence=confidence,
            rationale=rationale,
            rr_target=self.config.rr_target,
            min_reward_to_friction=self.config.min_reward_to_friction,
            size_scale=self.config.size_scale,
            timestamp_ist=ts_str,
            signal_snapshot=snapshot,
        )

    def record_outcome(
        self,
        *,
        proposal: ExplorationProposal,
        executed: bool,
        ts_close: datetime,
        quantity: int = 0,
        entry_price: float | None = None,
        ml_win_prob: float | None = None,
        rejection_reason: str | None = None,
    ) -> None:
        """Record execution outcome, update budget counters, and persist telemetry."""
        ts_ist = ts_close.astimezone(IST_TZ) if ts_close.tzinfo else ts_close.replace(tzinfo=IST_TZ)
        day = ts_ist.date()
        if executed:
            self._proposals_executed += 1
            self._entries_by_day[day] += 1
            self._entries_by_sym_day[(proposal.symbol, day)] += 1
            self._last_rejection_by_sym_strat.pop((proposal.symbol, proposal.strategy_tag), None)
        else:
            self._proposals_rejected += 1
            self._last_rejection_by_sym_strat[(proposal.symbol, proposal.strategy_tag)] = ts_ist

        event = {
            "agent_version": AGENT_VERSION,
            "session_id": self.session_id,
            "trading_mode": "PAPER",
            "live_orders_enabled": False,
            "timestamp_ist": ts_ist.isoformat(),
            "proposal": proposal.to_dict(),
            "executed": bool(executed),
            "quantity": int(quantity),
            "entry_price": round(float(entry_price), 2) if entry_price is not None else None,
            "ml_win_prob": round(float(ml_win_prob), 4) if ml_win_prob is not None else None,
            "rejection_reason": rejection_reason,
        }
        self._latest_proposals.append(
            {
                "symbol": proposal.symbol,
                "side": proposal.side,
                "strategy_tag": proposal.strategy_tag,
                "confidence": round(proposal.confidence, 3),
                "executed": bool(executed),
                "quantity": int(quantity),
                "entry_price": event["entry_price"],
                "ml_win_prob": event["ml_win_prob"],
                "rejection_reason": rejection_reason,
                "ts_ist": ts_ist.isoformat(),
            }
        )
        if len(self._latest_proposals) > 10:
            self._latest_proposals = self._latest_proposals[-10:]

        if self.decisions_path is not None:
            try:
                with self.decisions_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(event) + "\n")
            except Exception:
                pass
        self._persist_summary()

    def _persist_summary(self) -> None:
        if self.summary_path is None:
            return
        try:
            tmp = self.summary_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.get_summary(), indent=2), encoding="utf-8")
            tmp.replace(self.summary_path)
        except Exception:
            pass

    def get_summary(self) -> dict[str, Any]:
        return {
            "agent_version": AGENT_VERSION,
            "enabled": bool(self.config.enabled),
            "status": "ACTIVE" if self.config.enabled else "DISABLED",
            "invocations": self._invocations,
            "proposals_made": self._proposals_made,
            "proposals_executed": self._proposals_executed,
            "proposals_rejected": self._proposals_rejected,
            "max_entries_per_day": self.config.max_exploration_entries_per_day,
            "max_entries_per_symbol": self.config.max_exploration_per_symbol,
            "max_losses_per_symbol_per_day": self.config.max_losses_per_symbol_per_day,
            "size_scale": self.config.size_scale,
            "min_adx": self.config.min_adx,
            "min_reward_to_friction": self.config.min_reward_to_friction,
            "rr_target": self.config.rr_target,
            "stop_loss_min_pct": self.config.stop_loss_min_pct,
            "min_atr_pct": self.config.min_atr_pct,
            "min_ml_win_prob": self.config.min_ml_win_prob,
            "inactivity_relax_minutes": self.config.inactivity_relax_minutes,
            "rejection_debounce_minutes": self.config.rejection_debounce_minutes,
            "proposals_by_strategy": dict(self._by_strategy),
            "latest_proposals": list(self._latest_proposals[-5:]),
            "last_eval_ist": self._last_eval_ist,
        }
