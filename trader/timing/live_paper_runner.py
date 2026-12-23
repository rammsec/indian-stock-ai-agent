"""CYCLE-021 / REMED-01: Governed Live Market-Hours Read-Only Paper-Trading Runner.

Connects any `ReadOnlyTickAdapter` (Zerodha KiteTicker, Angel One SmartAPI WebSocket v2,
or `OfflineJsonlTickAdapter` for deterministic offline replay) through `CausalTickAggregator`
to the **mandatory 5-tier BharatAlpha governed paper execution stack**:
  1. Human Authority (strict fail-closed if missing/invalid for new entries)
  2. Central Agent directional instructions & AUTO regime mode (yields to explicit overrides)
  3. Candle Timing / Overlay recommendation (advisory only; never self-authorizing)
  4. Deterministic Risk Engine (15% per-stock cap, 80% portfolio cap, CashReservationLedger,
     2.5% daily / 3.0% MTM drawdown HALTED -> EXIT_ONLY)
  5. IntradayPaperPortfolio double-entry ledger with ₹0.05 NSE tick rounding & SHA-256 audit chains

HARD SAFETY INVARIANTS:
- Strictly READ-ONLY market-data ingestion (`LIVE_TRADING_ENABLED = False`, `READ_ONLY_MODE = True`).
- Zero broker order placement, modification, cancellation, or live execution routing.
- ZERO bypasses of `MandatoryExecutionGate`, `DeterministicRiskEngine`, or `IntradayPaperPortfolio`.
"""

from __future__ import annotations

import json
import math
import os
import threading
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from time import perf_counter as _perf_counter
from pathlib import Path
from typing import Any, Callable, Final, Iterable

import pandas as pd

from trader.authority.gate import InstructionRegistrationResult, MandatoryExecutionGate
from trader.authority.instructions import (
    ActionType,
    AuthorityInstruction,
    AuthoritySource,
    PermissionType,
)
from trader.config import (
    DEFAULT_INITIAL_CAPITAL_INR,
    INTRADAY_REDUCING_WIND_DOWN_TIME,
    IST_TZ,
)
from trader.data.tick_recorder import (
    CausalTickAggregator,
    ReadOnlyTickAdapter,
    RecordedBar,
    TickEvent,
    TickParquetArchive,
    TimeframeName,
    assert_read_only_recorder_config,
)
from trader.intelligence.chart_overlays import (
    StrategyProfileLiteral,
    compute_chart_overlays,
    infer_auto_market_direction,
)
from trader.portfolio.cost_calculator import calculate_intraday_costs
from trader.portfolio.ledger import IntradayPaperPortfolio, round_to_nse_tick
from trader.risk.engine import DeterministicRiskEngine, RiskState
import shutil

from trader.timing.autonomous_session_controller import (
    AutonomousLongOnlySessionController,
    CorruptCheckpointError,
    SUPPORTED_CHECKPOINT_SCHEMAS,
    SessionStage,
    load_and_validate_checkpoint_file,
)
from trader.timing.candle_timing_agent import (
    AlignmentStatus,
    TimingAssessment,
    TimingDecision,
)
from trader.agents.paper_exploration_agent import (
    PaperExplorationAgent,
    PaperExplorationConfig,
)
from trader.timing.autonomous_ops_supervisor import (
    AutonomousOpsSupervisor,
    SupervisorHealth,
    assess_feed_freshness,
    sanitize_error_text,
)
from trader.timing.shadow_ai_orchestrator import ShadowAIOrchestrator
from trader.timing.central_directional_agent import DirectionalBias
from trader.timing.monitoring_session import evaluate_causal_5m_mtf_trend

LIVE_TRADING_ENABLED: Final[bool] = False
READ_ONLY_MODE: Final[bool] = True

ENTRY_START_IST: Final[time] = time(9, 20)
ENTRY_END_IST: Final[time] = time(14, 45)
EOD_SQUAREOFF_IST: Final[time] = time(15, 15)


def assert_paper_only_live_runner(
    *,
    live_trading_enabled: bool = False,
    read_only: bool = True,
    trading_mode: str | None = None,
    live_orders_enabled: bool | None = None,
) -> None:
    """Fail-closed safety guard ensuring paper-only, read-only execution at all times."""
    assert_read_only_recorder_config(
        live_trading_enabled=live_trading_enabled,
        read_only=read_only,
    )
    if live_trading_enabled or LIVE_TRADING_ENABLED:
        raise RuntimeError(
            "SAFETY VIOLATION: LivePaperTradingRunner is strictly paper-only (LIVE_TRADING_ENABLED=False)."
        )
    if not read_only or not READ_ONLY_MODE:
        raise RuntimeError(
            "SAFETY VIOLATION: LivePaperTradingRunner requires READ_ONLY_MODE=True."
        )
    if trading_mode is not None and trading_mode.strip().upper() != "PAPER":
        raise RuntimeError(
            f"SAFETY VIOLATION: LivePaperTradingRunner requires TRADING_MODE='PAPER' (got {trading_mode!r})."
        )
    if live_orders_enabled:
        raise RuntimeError(
            "SAFETY VIOLATION: LivePaperTradingRunner prohibits LIVE_ORDERS_ENABLED=True."
        )


class UnresolvedEODPositionError(RuntimeError):
    """Raised on startup when an unresolved EOD or unclosed crash position requires reconciliation."""


ADAPTER_SHUTDOWN_IST: Final[time] = time(15, 31)
DEFAULT_EOD_MAX_OBSERVATION_AGE_SECONDS: Final[float] = 5.0
PAPER_SIMULATION_SOURCE_NOTE: Final[str] = "PAPER_SIMULATION_LAST_OBSERVED_MARKET_DATA"
RECONCILIATION_SCHEMA_VERSION: Final[str] = "bharatalpha_eod_reconciliation_v1"
ALLOWED_RECONCILIATION_TOP_LEVEL_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "operator_id",
        "reconciled_at_ist",
        "reason",
        "positions",
    }
)
ALLOWED_RECONCILIATION_POSITION_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "symbol",
        "quantity",
        "resolution_decision",
    }
)
# Explicit allowlist of operator attestation decisions (never implies a fabricated fill or exchange close)
ALLOWED_RECONCILIATION_DECISIONS: Final[frozenset[str]] = frozenset(
    {
        "MANUAL_AUDIT_ACKNOWLEDGED",
        "CONFIRMED_PAPER_CARRY_CLEARED",
        "OPERATOR_ACCEPTED_UNRESOLVED_EXPOSURE",
        "DEFERRED_FOR_MANUAL_REVIEW",
    }
)


@dataclass(frozen=True)
class LivePaperConfig:
    """Runtime parameters for the governed read-only live paper-trading runner."""

    strategy_profile: StrategyProfileLiteral = "BALANCED_ALL"
    initial_capital_inr: float = DEFAULT_INITIAL_CAPITAL_INR
    risk_pct: float = 0.01
    rr_target: float = 2.5
    adx_min: float = 20.0
    cooldown_bars: int = 5
    post_loss_cooldown_bars: int = 15
    max_entries_per_day: int = 4
    min_reward_to_friction: float = 3.0
    chandelier_atr_mult: float = 2.0
    chandelier_arm_r_trigger: float = 0.8
    chandelier_min_stop_pct: float = 0.0025
    breakeven_r_trigger: float = 1.2
    breakeven_fee_buffer_pct: float = 0.0025
    auto_direction: bool = True
    requested_quantity: int = 50
    min_ml_win_prob: float | None = None
    archive_timeframes: tuple[TimeframeName, ...] = ("1s", "1m", "5m")
    short_entry_end_ist: time | None = None
    eod_max_observation_age_seconds: float = DEFAULT_EOD_MAX_OBSERVATION_AGE_SECONDS
    watchdog_poll_interval_seconds: float = 1.0
    eod_persistence_max_retries: int = 3
    enable_exploration_agent: bool = False
    exploration_max_entries_per_day: int = 6
    exploration_size_scale: float = 0.5
    exploration_inactivity_minutes: float = 15.0
    exploration_min_ml_win_prob: float | None = 0.30
    candidate_ml_model_path: Path | None = None


@dataclass
class LivePaperTrade:
    """Completed paper trade booked through IntradayPaperPortfolio."""

    symbol: str
    side: str
    entry_time_ist: str
    exit_time_ist: str
    entry_price: float
    exit_price: float
    quantity: int
    gross_pnl_inr: float
    friction_inr: float
    net_pnl_inr: float
    exit_reason: str
    strategy_profile: str
    ml_win_prob: float | None = None
    execution_simulation_note: str | None = None
    market_observation_time_ist: str | None = None
    watchdog_trigger_time_ist: str | None = None
    observation_age_seconds: float | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "symbol": self.symbol,
            "side": self.side,
            "entry_time_ist": self.entry_time_ist,
            "exit_time_ist": self.exit_time_ist,
            "entry_price": round(self.entry_price, 2),
            "exit_price": round(self.exit_price, 2),
            "quantity": self.quantity,
            "gross_pnl_inr": round(self.gross_pnl_inr, 2),
            "friction_inr": round(self.friction_inr, 2),
            "net_pnl_inr": round(self.net_pnl_inr, 2),
            "exit_reason": self.exit_reason,
            "strategy_profile": self.strategy_profile,
            "ml_win_prob": round(self.ml_win_prob, 4) if self.ml_win_prob is not None else None,
        }
        if self.execution_simulation_note is not None:
            payload["execution_simulation_note"] = self.execution_simulation_note
        if self.market_observation_time_ist is not None:
            payload["market_observation_time_ist"] = self.market_observation_time_ist
        if self.watchdog_trigger_time_ist is not None:
            payload["watchdog_trigger_time_ist"] = self.watchdog_trigger_time_ist
        if self.observation_age_seconds is not None:
            payload["observation_age_seconds"] = round(self.observation_age_seconds, 4)
        return payload


@dataclass
class LivePaperSessionSummary:
    """Final audit summary of a governed read-only live paper-trading session."""

    provider: str
    symbols: list[str]
    strategy_profile: str
    live_trading_enabled: bool
    read_only_mode: bool
    ticks_accepted: int
    bars_1m_evaluated: int
    trades: list[LivePaperTrade] = field(default_factory=list)
    total_gross_pnl_inr: float = 0.0
    total_friction_inr: float = 0.0
    total_net_pnl_inr: float = 0.0
    archived_provenance_files: list[str] = field(default_factory=list)
    state_json_path: str | None = None
    authority_audit_verified: bool = False
    risk_audit_verified: bool = False
    ledger_integrity_verified: bool = False
    gate_rejections_count: int = 0
    final_risk_state: str = "ACTIVE"
    final_cash_inr: float = 0.0
    final_equity_inr: float = 0.0
    autonomous_controller_summary: dict[str, Any] | None = None
    session_date: str | None = None
    session_status: str = "COMPLETED"
    interrupted: bool = False
    initial_capital_inr: float = DEFAULT_INITIAL_CAPITAL_INR
    open_positions: list[dict[str, Any]] = field(default_factory=list)
    open_positions_count: int = 0
    margin_call_triggered: bool = False
    cap_breaches: int = 0
    max_single_stock_exposure_pct: float = 0.0
    max_portfolio_exposure_pct: float = 0.0
    max_intraday_drawdown_pct: float = 0.0
    eod_watchdog_started: bool = False
    eod_watchdog_triggered: bool = False
    eod_watchdog_triggered_at_ist: str | None = None
    eod_square_off_status: str = "NOT_TRIGGERED"
    eod_checkpoint_persisted: bool = False
    eod_persistence_error: str | None = None
    eod_positions_closed: int = 0
    eod_positions_unresolved: int = 0
    stale_market_observations: list[dict[str, Any]] = field(default_factory=list)
    last_valid_market_observation_timestamp: str | None = None
    adapter_stop_attempted_at_ist: str | None = None
    adapter_stopped_at_ist: str | None = None
    adapter_stop_status: str = "NOT_ATTEMPTED"
    adapter_stop_error: str | None = None
    session_interrupted: bool = False
    unresolved_position_details: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": "cycle021_remed02_live_paper_session_v3",
            "session_date": self.session_date,
            "session_status": self.session_status,
            "interrupted": self.interrupted,
            "session_interrupted": self.session_interrupted,
            "provider": self.provider,
            "symbols": self.symbols,
            "strategy_profile": self.strategy_profile,
            "live_trading_enabled": False,
            "read_only_mode": True,
            "ticks_accepted": self.ticks_accepted,
            "bars_1m_evaluated": self.bars_1m_evaluated,
            "trade_count": len(self.trades),
            "initial_capital_inr": round(self.initial_capital_inr, 2),
            "total_gross_pnl_inr": round(self.total_gross_pnl_inr, 2),
            "total_friction_inr": round(self.total_friction_inr, 2),
            "total_net_pnl_inr": round(self.total_net_pnl_inr, 2),
            "final_cash_inr": round(self.final_cash_inr, 2),
            "final_equity_inr": round(self.final_equity_inr, 2),
            "open_positions": list(self.open_positions),
            "open_positions_count": int(self.open_positions_count),
            "eod_watchdog_started": bool(self.eod_watchdog_started),
            "eod_watchdog_triggered": bool(self.eod_watchdog_triggered),
            "eod_watchdog_triggered_at_ist": self.eod_watchdog_triggered_at_ist,
            "eod_square_off_status": self.eod_square_off_status,
            "eod_checkpoint_persisted": bool(self.eod_checkpoint_persisted),
            "eod_persistence_error": self.eod_persistence_error,
            "eod_positions_closed": int(self.eod_positions_closed),
            "eod_positions_unresolved": int(self.eod_positions_unresolved),
            "stale_market_observations": list(self.stale_market_observations),
            "last_valid_market_observation_timestamp": self.last_valid_market_observation_timestamp,
            "adapter_stop_attempted_at_ist": self.adapter_stop_attempted_at_ist,
            "adapter_stopped_at_ist": self.adapter_stopped_at_ist,
            "adapter_stop_status": self.adapter_stop_status,
            "adapter_stop_error": self.adapter_stop_error,
            "unresolved_position_details": list(self.unresolved_position_details),
            "final_risk_state": self.final_risk_state,
            "gate_rejections_count": self.gate_rejections_count,
            "authority_audit_verified": self.authority_audit_verified,
            "risk_audit_verified": self.risk_audit_verified,
            "ledger_integrity_verified": self.ledger_integrity_verified,
            "margin_call_triggered": bool(self.margin_call_triggered),
            "cap_breaches": int(self.cap_breaches),
            "max_single_stock_exposure_pct": round(self.max_single_stock_exposure_pct, 4),
            "max_portfolio_exposure_pct": round(self.max_portfolio_exposure_pct, 4),
            "max_intraday_drawdown_pct": round(self.max_intraday_drawdown_pct, 4),
            "trades": [t.to_dict() for t in self.trades],
            "archived_provenance_files": self.archived_provenance_files,
            "state_json_path": self.state_json_path,
        }
        if self.autonomous_controller_summary is not None:
            payload["autonomous_controller_summary"] = self.autonomous_controller_summary
        return payload


def _build_advisory_timing_assessment(
    *,
    symbol: str,
    ts_close: datetime,
    want_side: str,
    entry_price: float,
    stop_loss: float,
    target: float,
    central_dir: str,
) -> TimingAssessment:
    """Build a typed advisory TimingAssessment for MandatoryExecutionGate Gate 3."""
    from trader.timing.candle_intelligence import CandleBias

    candle_bias = CandleBias.BULLISH if want_side == "BUY" else CandleBias.BEARISH
    central_bias = (
        DirectionalBias.BULLISH
        if central_dir == "BULLISH"
        else (DirectionalBias.BEARISH if central_dir == "BEARISH" else DirectionalBias.NEUTRAL)
    )
    alignment = (
        AlignmentStatus.CONFIRMED
        if (central_bias.value == candle_bias.value or central_bias == DirectionalBias.NEUTRAL)
        else AlignmentStatus.CONTRADICTED
    )
    risk_unit = max(abs(entry_price - stop_loss), 1e-6)
    rr = abs(target - entry_price) / risk_unit
    return TimingAssessment(
        symbol=symbol,
        as_of_ist=ts_close,
        decision=TimingDecision.ENTER_NOW,
        alignment_status=alignment,
        central_direction=central_bias,
        candle_bias=candle_bias,
        timing_quality_score=0.75,
        price_action_score=0.75,
        entry_price=entry_price,
        invalidation_price=stop_loss,
        target_price=target,
        risk_reward_ratio=round(rr, 2),
        detected_patterns=(),
        timeframe_statuses={"1m": "VALID"},
        contradiction_reasons=() if alignment != AlignmentStatus.CONTRADICTED else ("Opposing central bias",),
        rationale=(f"LivePaperRunner advisory {want_side} @ {entry_price:.2f}",),
    )


class LivePaperTradingRunner:
    """Strictly read-only live tick -> 1m bar paper runner governed by MandatoryExecutionGate."""

    def __init__(
        self,
        adapter: ReadOnlyTickAdapter,
        *,
        output_dir: str | Path = "data/live_paper",
        config: LivePaperConfig | None = None,
        portfolio: IntradayPaperPortfolio | None = None,
        risk_engine: DeterministicRiskEngine | None = None,
        execution_gate: MandatoryExecutionGate | None = None,
        human_instruction: AuthorityInstruction | None = None,
        central_instruction: AuthorityInstruction | None = None,
        ml_scorer: Callable[[dict[str, float]], float] | None = None,
        on_bar_evaluated: Callable[[dict[str, Any]], None] | None = None,
        session_controller: AutonomousLongOnlySessionController | None = None,
        long_only_standing_mode: bool = False,
        now_fn: Callable[[], datetime] | None = None,
        enable_watchdogs: bool | None = None,
        reconciliation_record: dict[str, Any] | Path | None = None,
        enable_ops_supervisor: bool | None = None,
    ) -> None:
        assert_paper_only_live_runner()
        self.adapter = adapter
        self.output_dir = Path(output_dir)
        self.config = config or LivePaperConfig()
        self.ml_scorer = ml_scorer
        self.on_bar_evaluated = on_bar_evaluated
        self.session_controller = session_controller
        self.long_only_standing_mode = bool(long_only_standing_mode or (session_controller is not None))
        self._now_fn: Callable[[], datetime] = now_fn or (lambda: datetime.now(IST_TZ))
        self._enable_watchdogs: bool = (
            bool(enable_watchdogs)
            if enable_watchdogs is not None
            else (self.adapter.provider_name != "offline_replay")
        )
        self._reconciliation_record_input: dict[str, Any] | Path | None = reconciliation_record
        self._reconciliation_audit_entry: dict[str, Any] | None = None
        self._last_entry_ts_ist: datetime | None = None
        self._session_entry_window_start_ist: datetime | None = None
        self._supervisor_health: SupervisorHealth = SupervisorHealth.UNAVAILABLE
        self.shadow_ai: ShadowAIOrchestrator | None = None
        self.ops_supervisor: AutonomousOpsSupervisor | None = None
        _enable_sup = (
            bool(enable_ops_supervisor)
            if enable_ops_supervisor is not None
            else (self.adapter.provider_name != "offline_replay")
        )
        if _enable_sup or self.adapter.provider_name != "offline_replay":
            try:
                _sess_id = f"{self._now_fn().date().isoformat()}-{self.adapter.provider_name}-{self.config.strategy_profile}"
                self.shadow_ai = ShadowAIOrchestrator(
                    session_id=_sess_id,
                    output_dir=self.output_dir,
                    symbols=getattr(self.adapter, "symbols", ()),
                    candidate_ml_model_path=self.config.candidate_ml_model_path,
                )
            except Exception as _sh_exc:
                self.shadow_ai = None
                self._record_unsupervised_incident("shadow_ai_init", "SHADOW_AI_UNAVAILABLE", _sh_exc)
        if _enable_sup:
            try:
                _sess_id = f"{self._now_fn().date().isoformat()}-{self.adapter.provider_name}-{self.config.strategy_profile}"
                self.ops_supervisor = AutonomousOpsSupervisor(
                    session_id=_sess_id,
                    session_dir=self.output_dir,
                    symbols=getattr(self.adapter, "symbols", ()),
                )
                self._supervisor_health = self.ops_supervisor.health
            except Exception as _sup_exc:
                self.ops_supervisor = None
                self._supervisor_health = SupervisorHealth.UNAVAILABLE
                self._record_unsupervised_incident("ops_supervisor_init", "SUPERVISOR_UNAVAILABLE", _sup_exc)

        self.exploration_agent: PaperExplorationAgent | None = None
        if self.config.enable_exploration_agent:
            _exp_sess_id = (
                f"{self._now_fn().date().isoformat()}-{self.adapter.provider_name}-{self.config.strategy_profile}"
            )
            self.exploration_agent = PaperExplorationAgent(
                config=PaperExplorationConfig(
                    enabled=True,
                    max_exploration_entries_per_day=int(self.config.exploration_max_entries_per_day),
                    size_scale=float(self.config.exploration_size_scale),
                    inactivity_relax_minutes=float(self.config.exploration_inactivity_minutes),
                    min_ml_win_prob=self.config.exploration_min_ml_win_prob,
                ),
                output_dir=self.output_dir,
                session_id=_exp_sess_id,
            )

        # Mandatory 5-tier governed stack (NO private _open_positions or _equity_inr bypass!)
        self.portfolio = portfolio or IntradayPaperPortfolio(initial_capital=float(self.config.initial_capital_inr))
        if execution_gate is not None:
            if risk_engine is not None and risk_engine is not execution_gate.risk_engine:
                raise ValueError(
                    "Conflicting risk_engine and execution_gate.risk_engine instances passed; "
                    "pass only execution_gate or ensure risk_engine is execution_gate.risk_engine."
                )
            self.execution_gate = execution_gate
            self.risk_engine = execution_gate.risk_engine
        else:
            self.risk_engine = risk_engine or DeterministicRiskEngine(
                max_risk_per_trade_pct=self.config.risk_pct,
            )
            self.execution_gate = MandatoryExecutionGate(risk_engine=self.risk_engine)

        # Decision 1: NO implicit Human permission. If caller omits human_instruction, Gate 1 fails closed!
        self._explicit_central_scopes: set[str] = set()
        if human_instruction is not None:
            self.execution_gate.set_human_instruction(human_instruction)
        if central_instruction is not None:
            reg = self.execution_gate.set_central_instruction(central_instruction)
            if reg.accepted:
                self._explicit_central_scopes.add(central_instruction.normalized_scope)

        tfs: tuple[TimeframeName, ...] = (
            self.config.archive_timeframes
            if "1m" in self.config.archive_timeframes
            else tuple(list(self.config.archive_timeframes) + ["1m"])
        )
        self.timeframes: tuple[TimeframeName, ...] = tfs
        self.aggregator = CausalTickAggregator(timeframes=self.timeframes)
        self.archive = TickParquetArchive(base_dir=self.output_dir / "ticks")

        # Per-symbol causal tracking (position state lives strictly in self.portfolio.positions)
        self._state_lock = threading.RLock()
        self._active_session_date: date | None = None
        self._raw_ticks_by_symbol_day: dict[tuple[str, date], list[TickEvent]] = defaultdict(list)
        self._archived_bars: dict[tuple[str, date], dict[TimeframeName, list[RecordedBar]]] = defaultdict(
            lambda: {tf: [] for tf in self.timeframes}
        )
        self._bars_1m_history: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._pos_meta: dict[str, dict[str, Any]] = {}
        self._cooldown_left: dict[str, int] = defaultdict(int)
        self._entries_today: dict[tuple[str, date], int] = defaultdict(int)
        self._trades: list[LivePaperTrade] = []
        self._trades_log_path: Path = self.output_dir / "live_paper_trades.jsonl"
        self._synced_portfolio_closed_count: int = len(self.portfolio.closed_trades)
        self._hydrate_prior_session_trades()
        self._bars_1m_evaluated: int = 0
        self._gate_rejections_count: int = 0
        self._last_direction_by_symbol: dict[str, str] = {}
        self._last_watermark_ist: datetime | None = None
        self._executed_signal_keys: set[str] = set()
        self._peak_equity_inr: float = float(self.portfolio.initial_capital)
        self._max_intraday_drawdown_pct: float = 0.0
        self._max_single_stock_exposure_pct: float = 0.0
        self._max_portfolio_exposure_pct: float = 0.0

        # Genuine observed market-data tracking (NEVER populated from entry_price or previous sessions)
        self._last_market_observation: dict[str, dict[str, Any]] = {}
        self._last_valid_market_observation_ts: datetime | None = None

        # Authoritative 15:15 EOD watchdog state machine & unresolved-position state
        self._eod_watchdog_started: bool = False
        self._eod_watchdog_triggered: bool = False
        self._eod_watchdog_triggered_at_ist: datetime | None = None
        self._eod_entries_blocked: bool = False
        self._eod_positions_processed: bool = False
        self._eod_checkpoint_persisted: bool = False
        self._eod_persistence_error: str | None = None
        self._eod_resolved_status: str = "NOT_TRIGGERED"
        self._eod_enforced: bool = False
        self._eod_square_off_status: str = "NOT_TRIGGERED"
        self._eod_positions_closed: int = 0
        self._eod_positions_unresolved: int = 0
        self._eod_exited_symbols: set[str] = set()
        self._unresolved_eod_positions: dict[str, dict[str, Any]] = {}
        self._stale_market_observations: list[dict[str, Any]] = []
        self._adapter_stop_attempted_at_ist: datetime | None = None
        self._adapter_stopped_at_ist: datetime | None = None
        self._adapter_stop_status: str = "NOT_ATTEMPTED"
        self._adapter_stop_error: str | None = None
        self._session_interrupted: bool = False

        # Startup checkpoint inspection (fails closed on corrupt/unreadable/unsupported checkpoints)
        self._startup_checkpoint_data: dict[str, Any] | None = None
        self._startup_unresolved_positions: list[dict[str, Any]] = []
        self._inspect_startup_checkpoint()
        if self.session_controller is not None:
            ckpt = self.session_controller.load_checkpoint()
            if ckpt is not None:
                self._executed_signal_keys.update(
                    str(k) for k in ckpt.get("executed_signal_keys", [])
                )

    def _checkpoint_path(self) -> Path:
        if self.session_controller is not None:
            return self.session_controller.output_dir / "session_checkpoint.json"
        return self.output_dir / "session_checkpoint.json"

    def _inspect_startup_checkpoint(self) -> None:
        """Inspect the latest persisted checkpoint; fails closed with CorruptCheckpointError on corruption."""
        if self.session_controller is not None:
            ckpt = self.session_controller.load_latest_checkpoint()
        else:
            ckpt = load_and_validate_checkpoint_file(self._checkpoint_path())

        if ckpt is None:
            return
        self._startup_checkpoint_data = ckpt

        unresolved: list[dict[str, Any]] = []
        seen_symbols: set[str] = set()

        for item in ckpt.get("unresolved_eod_positions", []) or []:
            if isinstance(item, dict):
                sym = str(item.get("symbol", "")).strip().upper()
                if sym:
                    seen_symbols.add(sym)
                unresolved.append(dict(item))

        open_pos = ckpt.get("open_positions", {})
        if isinstance(open_pos, dict):
            for _key, pos_data in open_pos.items():
                if not isinstance(pos_data, dict):
                    continue
                qty = int(pos_data.get("quantity", 0) or 0)
                if qty <= 0:
                    continue
                sym = str(pos_data.get("symbol", _key)).strip().upper()
                if sym in seen_symbols:
                    continue
                seen_symbols.add(sym)
                unresolved.append(
                    {
                        "symbol": sym,
                        "status": "UNRESOLVED_EOD_POSITION",
                        "side": str(pos_data.get("side", "LONG")),
                        "quantity": qty,
                        "entry_price": float(pos_data.get("entry_price", 0.0) or 0.0),
                        "reason": "OPEN_POSITION_FROM_PREVIOUS_SESSION_CHECKPOINT",
                        "session_date": ckpt.get("session_date"),
                    }
                )

        self._startup_unresolved_positions = unresolved

    def _archive_unresolved_checkpoint(self, ckpt_path: Path, archived_ckpt_path: Path) -> None:
        """Atomically archive the original unresolved checkpoint without modifying the original."""
        archived_ckpt_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = archived_ckpt_path.parent / f".{archived_ckpt_path.name}.{os.getpid()}.tmp"
        try:
            raw_bytes = ckpt_path.read_bytes()
            tmp_path.write_bytes(raw_bytes)
            os.replace(tmp_path, archived_ckpt_path)
        except Exception as exc:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise UnresolvedEODPositionError(
                f"RECONCILIATION_ARCHIVE_FAILED: Could not archive original checkpoint ({type(exc).__name__})."
            ) from exc

    def _append_reconciliation_audit(self, audit_log: Path, audit_entry: dict[str, Any]) -> None:
        """Atomically append an auditable reconciliation record (fail closed on write error)."""
        audit_log.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = audit_log.parent / f".{audit_log.name}.{os.getpid()}.tmp"
        try:
            existing = audit_log.read_text(encoding="utf-8") if audit_log.exists() else ""
            if existing and not existing.endswith("\n"):
                existing += "\n"
            tmp_path.write_text(existing + json.dumps(audit_entry) + "\n", encoding="utf-8")
            os.replace(tmp_path, audit_log)
        except Exception as exc:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise UnresolvedEODPositionError(
                f"RECONCILIATION_AUDIT_PERSISTENCE_FAILED: Could not persist audit record ({type(exc).__name__})."
            ) from exc

    def _validate_and_record_reconciliation(self) -> dict[str, Any]:
        """Validate an explicit, auditable operator reconciliation record for all unresolved positions.

        Enforces:
        - Strict top-level and per-position field allowlists (zero unexpected or price/fill fields).
        - Exact integer quantities (rejects bool, float, NaN, Infinity, strings, <= 0).
        - Exact canonical uppercase symbol set equality (rejects missing, extra, duplicate, lowercase).
        - Offset-aware ISO-8601 timestamp (rejects naive timestamps).
        - Explicit allowlist of operator attestation decisions.
        - Atomic archive copy and atomic audit persistence (original checkpoint preserved on failure).
        """
        if self._reconciliation_audit_entry is not None:
            raise UnresolvedEODPositionError(
                "RECONCILIATION_ALREADY_COMPLETED: Reconciliation was already processed for this runner instance."
            )

        if self._reconciliation_record_input is None:
            unresolved_syms = [
                f"{p.get('symbol', 'UNKNOWN')}({p.get('quantity', '?')})"
                for p in self._startup_unresolved_positions
            ]
            raise UnresolvedEODPositionError(
                "BLOCKED: Unresolved EOD or unclosed crash position(s) detected in previous "
                f"session checkpoint ({', '.join(unresolved_syms)}). An explicit, auditable "
                "reconciliation record matching every unresolved symbol and quantity is required."
            )

        raw_input = self._reconciliation_record_input
        if isinstance(raw_input, Path):
            if not raw_input.exists():
                raise UnresolvedEODPositionError(
                    f"RECONCILIATION_INVALID: Reconciliation record file not found: {raw_input}"
                )
            try:
                rec = json.loads(raw_input.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise UnresolvedEODPositionError(
                    f"RECONCILIATION_INVALID: Could not parse reconciliation file ({type(exc).__name__})"
                ) from exc
        else:
            rec = raw_input

        if not isinstance(rec, dict):
            raise UnresolvedEODPositionError("RECONCILIATION_INVALID: Record must be a JSON object.")

        # 3.1 Strict top-level allowlist
        extra_top = sorted(set(rec.keys()) - ALLOWED_RECONCILIATION_TOP_LEVEL_FIELDS)
        if extra_top:
            raise UnresolvedEODPositionError(
                f"RECONCILIATION_INVALID: Unexpected top-level field(s) rejected: {', '.join(extra_top)}."
            )

        if rec.get("schema_version") != RECONCILIATION_SCHEMA_VERSION:
            raise UnresolvedEODPositionError(
                f"RECONCILIATION_INVALID: schema_version must be {RECONCILIATION_SCHEMA_VERSION!r}."
            )

        raw_op = rec.get("operator_id")
        if not isinstance(raw_op, str) or not raw_op.strip():
            raise UnresolvedEODPositionError("RECONCILIATION_INVALID: Non-empty operator_id is required.")
        operator_id = raw_op.strip()

        # 3.4 Offset-aware ISO-8601 timestamp validation (rejects naive timestamps)
        raw_ts = rec.get("reconciled_at_ist")
        if not isinstance(raw_ts, str) or not raw_ts.strip():
            raise UnresolvedEODPositionError("RECONCILIATION_INVALID: reconciled_at_ist timestamp is required.")
        reconciled_at_raw = raw_ts.strip()
        try:
            parsed_ts = datetime.fromisoformat(reconciled_at_raw)
        except ValueError as exc:
            raise UnresolvedEODPositionError(
                "RECONCILIATION_INVALID: reconciled_at_ist must be a valid ISO-8601 timestamp."
            ) from exc
        if parsed_ts.tzinfo is None or parsed_ts.utcoffset() is None:
            raise UnresolvedEODPositionError(
                "RECONCILIATION_INVALID: reconciled_at_ist must include an explicit timezone offset (naive timestamp rejected)."
            )

        raw_reason = rec.get("reason")
        if not isinstance(raw_reason, str) or not raw_reason.strip():
            raise UnresolvedEODPositionError("RECONCILIATION_INVALID: Non-empty reason is required.")
        reason = raw_reason.strip()

        rec_positions = rec.get("positions")
        if not isinstance(rec_positions, list) or not rec_positions:
            raise UnresolvedEODPositionError(
                "RECONCILIATION_INVALID: positions list must explicitly cover every unresolved position."
            )

        provided_by_sym: dict[str, dict[str, Any]] = {}
        for entry in rec_positions:
            if not isinstance(entry, dict):
                raise UnresolvedEODPositionError("RECONCILIATION_INVALID: Each position entry must be an object.")

            # 3.1 Strict per-position allowlist (rejects fabricated_exit_price, synthetic_fill_price, or ANY extra field)
            extra_pos = sorted(set(entry.keys()) - ALLOWED_RECONCILIATION_POSITION_FIELDS)
            if extra_pos:
                raise UnresolvedEODPositionError(
                    f"RECONCILIATION_INVALID: Unexpected position field(s) rejected: {', '.join(extra_pos)}."
                )

            # 3.3 Canonical uppercase symbol check
            raw_sym = entry.get("symbol")
            if not isinstance(raw_sym, str) or not raw_sym.strip():
                raise UnresolvedEODPositionError("RECONCILIATION_INVALID: Position entry missing symbol.")
            if raw_sym != raw_sym.strip().upper():
                raise UnresolvedEODPositionError(
                    f"RECONCILIATION_INVALID: Symbol {raw_sym!r} must be canonical uppercase with no surrounding whitespace."
                )
            sym = raw_sym
            if sym in provided_by_sym:
                raise UnresolvedEODPositionError(f"RECONCILIATION_INVALID: Duplicate reconciliation entry for {sym}.")

            # 3.2 Exact integer quantity check (rejects bool, float, NaN, Infinity, strings, <= 0)
            raw_qty = entry.get("quantity")
            if isinstance(raw_qty, bool) or not isinstance(raw_qty, int):
                raise UnresolvedEODPositionError(
                    f"RECONCILIATION_INVALID: Quantity for {sym} must be an exact positive integer (got {type(raw_qty).__name__})."
                )
            if raw_qty <= 0:
                raise UnresolvedEODPositionError(
                    f"RECONCILIATION_INVALID: Quantity for {sym} must be > 0."
                )

            # 3.5 Explicit resolution_decision allowlist
            raw_decision = entry.get("resolution_decision")
            if not isinstance(raw_decision, str) or raw_decision not in ALLOWED_RECONCILIATION_DECISIONS:
                raise UnresolvedEODPositionError(
                    f"RECONCILIATION_INVALID: Unsupported resolution_decision {raw_decision!r} for {sym}."
                )

            provided_by_sym[sym] = {
                "symbol": sym,
                "quantity": raw_qty,
                "resolution_decision": raw_decision,
            }

        expected_by_sym: dict[str, int] = {}
        for upos in self._startup_unresolved_positions:
            sym = str(upos.get("symbol", "")).strip().upper()
            qty = int(upos.get("quantity", 0) or 0)
            expected_by_sym[sym] = qty

        # 3.3 Exact symbol set equality (reject both missing and unexpected extra symbols)
        missing_syms = sorted(set(expected_by_sym.keys()) - set(provided_by_sym.keys()))
        if missing_syms:
            raise UnresolvedEODPositionError(
                f"RECONCILIATION_INCOMPLETE: Missing reconciliation for unresolved symbol(s): {', '.join(missing_syms)}."
            )

        unexpected_syms = sorted(set(provided_by_sym.keys()) - set(expected_by_sym.keys()))
        if unexpected_syms:
            raise UnresolvedEODPositionError(
                f"RECONCILIATION_UNEXPECTED_SYMBOL: Unexpected symbol(s) not in unresolved checkpoint: {', '.join(unexpected_syms)}."
            )

        for sym, expected_qty in expected_by_sym.items():
            got_qty = provided_by_sym[sym]["quantity"]
            if got_qty != expected_qty:
                raise UnresolvedEODPositionError(
                    f"RECONCILIATION_MISMATCH: Quantity mismatch for {sym} (expected {expected_qty}, got {got_qty})."
                )

        # 3.6 Atomic archive copy + atomic audit persistence (original checkpoint preserved untouched on failure)
        ckpt_path = self._checkpoint_path()
        archive_dir = ckpt_path.parent / "reconciled_checkpoints"
        stamp = self._now_ist().strftime("%Y%m%d_%H%M%S_%f")
        archived_ckpt_path = archive_dir / f"session_checkpoint_{stamp}.json"
        if ckpt_path.exists():
            self._archive_unresolved_checkpoint(ckpt_path, archived_ckpt_path)

        audit_entry: dict[str, Any] = {
            "schema_version": RECONCILIATION_SCHEMA_VERSION,
            "operator_id": operator_id,
            "reconciled_at_ist": reconciled_at_raw,
            "recorded_at_ist": self._now_ist().isoformat(),
            "reason": reason,
            "reconciliation_outcome": "ACCEPTED_NO_FABRICATED_FILL",
            "expected_positions": [
                {"symbol": s, "quantity": expected_by_sym[s]} for s in sorted(expected_by_sym.keys())
            ],
            "positions": [provided_by_sym[s] for s in sorted(expected_by_sym.keys())],
            "original_checkpoint_path": str(ckpt_path),
            "original_checkpoint_archive_path": str(archived_ckpt_path),
        }
        audit_log = ckpt_path.parent / "reconciliation_audit.jsonl"
        self._append_reconciliation_audit(audit_log, audit_entry)

        self._reconciliation_audit_entry = audit_entry
        return audit_entry

    def _update_exposure_and_drawdown_metrics(self) -> None:
        """Update observed single-stock exposure %, gross portfolio exposure %, and MTM drawdown %."""
        init_cap = max(float(self.portfolio.initial_capital), 1e-6)
        eq = float(self.portfolio.total_equity)
        if eq > self._peak_equity_inr:
            self._peak_equity_inr = eq
        if self._peak_equity_inr > 0.0:
            dd_pct = ((self._peak_equity_inr - eq) / self._peak_equity_inr) * 100.0
            if dd_pct > self._max_intraday_drawdown_pct:
                self._max_intraday_drawdown_pct = dd_pct

        total_notional = 0.0
        for p in self.portfolio.positions.values():
            if p is not None and p.quantity > 0:
                px = float(getattr(p, "current_price", p.entry_price) or p.entry_price)
                stock_notional = abs(float(p.quantity) * px)
                total_notional += stock_notional
                stock_pct = (stock_notional / init_cap) * 100.0
                if stock_pct > self._max_single_stock_exposure_pct:
                    self._max_single_stock_exposure_pct = stock_pct
        port_pct = (total_notional / init_cap) * 100.0
        if port_pct > self._max_portfolio_exposure_pct:
            self._max_portfolio_exposure_pct = port_pct

    # ------------------------------------------------------------------
    # Governed Authority Controls (Decision 1, 2, 3)
    # ------------------------------------------------------------------

    def set_human_instruction(
        self,
        instruction: AuthorityInstruction,
        *,
        current_time: datetime | None = None,
    ) -> InstructionRegistrationResult:
        """Register Human Authority instruction via MandatoryExecutionGate (triggers safe mgmt on STOP_ALL)."""
        with self._state_lock:
            res = self.execution_gate.set_human_instruction(instruction, current_time=current_time)
            if res.accepted and instruction.permission == PermissionType.STOP_ALL:
                self.execution_gate.release_reservations_for_scope(instruction.normalized_scope)
                ts = current_time or self._last_watermark_ist or datetime.now(IST_TZ)
                self.execution_gate.invoke_safe_position_management(
                    symbol=instruction.normalized_scope,
                    portfolio=self.portfolio,
                    current_time=ts,
                )
                self._sync_closed_trades_from_portfolio("HUMAN_STOP_ALL_SAFE_MANAGEMENT")
            return res

    def set_central_instruction(
        self,
        instruction: AuthorityInstruction,
        *,
        current_time: datetime | None = None,
    ) -> InstructionRegistrationResult:
        """Register explicit Central Agent instruction (takes precedence over AUTO mode per Decision 3)."""
        with self._state_lock:
            res = self.execution_gate.set_central_instruction(instruction, current_time=current_time)
            if res.accepted:
                self._explicit_central_scopes.add(instruction.normalized_scope)
            return res

    def emergency_human_stop(self, *, reason: str = "HUMAN_EMERGENCY_STOP", current_time: datetime) -> AuthorityInstruction:
        """Issue immediate Human STOP_ALL and flatten open positions via audited RISK_EXIT."""
        with self._state_lock:
            instr = self.execution_gate.emergency_human_stop(
                reason=reason,
                current_time=current_time,
                scope="*",
                portfolio=self.portfolio,
            )
            self._sync_closed_trades_from_portfolio("HUMAN_EMERGENCY_STOP")
            return instr

    def _now_ist(self) -> datetime:
        """Return current IST datetime from injectable clock."""
        return self._now_fn().astimezone(IST_TZ)

    def _hydrate_prior_session_trades(self) -> None:
        """Restore same-day closed trades from append-only live_paper_trades.jsonl on restart."""
        if not self._trades_log_path.exists():
            return
        try:
            today = self._now_ist().date()
            for line in self._trades_log_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                exit_ts_raw = str(rec.get("exit_time_ist") or rec.get("entry_time_ist") or "")
                if not exit_ts_raw:
                    continue
                try:
                    t_dt = datetime.fromisoformat(exit_ts_raw)
                    t_day = (t_dt.astimezone(IST_TZ) if t_dt.tzinfo else t_dt.replace(tzinfo=IST_TZ)).date()
                except Exception:
                    continue
                if t_day != today:
                    continue
                sym = str(rec.get("symbol") or "").upper()
                if not sym:
                    continue
                trade = LivePaperTrade(
                    symbol=sym,
                    side=str(rec.get("side") or "BUY"),
                    entry_time_ist=str(rec.get("entry_time_ist") or ""),
                    exit_time_ist=str(rec.get("exit_time_ist") or ""),
                    entry_price=float(rec.get("entry_price") or 0.0),
                    exit_price=float(rec.get("exit_price") or 0.0),
                    quantity=int(rec.get("quantity") or 0),
                    gross_pnl_inr=float(rec.get("gross_pnl_inr") or 0.0),
                    friction_inr=float(rec.get("friction_inr") or 0.0),
                    net_pnl_inr=float(rec.get("net_pnl_inr") or 0.0),
                    exit_reason=str(rec.get("exit_reason") or "HYDRATED"),
                    strategy_profile=str(rec.get("strategy_profile") or self.config.strategy_profile),
                    ml_win_prob=rec.get("ml_win_prob"),
                    execution_simulation_note=rec.get("execution_simulation_note"),
                    market_observation_time_ist=rec.get("market_observation_time_ist"),
                    watchdog_trigger_time_ist=rec.get("watchdog_trigger_time_ist"),
                    observation_age_seconds=rec.get("observation_age_seconds"),
                )
                self._trades.append(trade)
                self._entries_today[(sym, t_day)] += 1
                if self.exploration_agent is not None and trade.net_pnl_inr < 0.0:
                    self.exploration_agent.record_closed_trade_outcome(
                        symbol=sym,
                        day=t_day,
                        net_pnl_inr=trade.net_pnl_inr,
                    )
        except Exception:
            pass

    def _append_trade_to_ledger(self, trade: LivePaperTrade) -> None:
        """Persist closed trade immediately to append-only live_paper_trades.jsonl."""
        try:
            self._trades_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._trades_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(trade.to_dict()) + "\n")
        except Exception:
            pass

    def _sync_closed_trades_from_portfolio(
        self,
        exit_reason: str,
        *,
        execution_simulation_note: str | None = None,
        market_observation_time_ist: str | None = None,
        watchdog_trigger_time_ist: str | None = None,
        observation_age_seconds: float | None = None,
    ) -> None:
        """Mirror newly closed trades from self.portfolio.closed_trades into self._trades."""
        while self._synced_portfolio_closed_count < len(self.portfolio.closed_trades):
            ct = self.portfolio.closed_trades[self._synced_portfolio_closed_count]
            self._synced_portfolio_closed_count += 1
            sym = str(ct.get("symbol", "")).upper()
            meta = self._pos_meta.pop(sym, {})
            trade = LivePaperTrade(
                symbol=sym,
                side="SELL" if str(ct.get("side", "LONG")).upper() == "SHORT" else "BUY",
                entry_time_ist=str(ct.get("entry_time", meta.get("entry_time_ist", ""))),
                exit_time_ist=str(ct.get("exit_time", "")),
                entry_price=float(ct.get("entry_price", 0.0)),
                exit_price=float(ct.get("exit_price", 0.0)),
                quantity=int(ct.get("quantity", 0)),
                gross_pnl_inr=float(ct.get("gross_pnl_inr", 0.0)),
                friction_inr=float(ct.get("total_friction_inr", 0.0)),
                net_pnl_inr=float(ct.get("net_pnl_inr", 0.0)),
                exit_reason=exit_reason,
                strategy_profile=self.config.strategy_profile,
                ml_win_prob=meta.get("ml_win_prob"),
                execution_simulation_note=execution_simulation_note,
                market_observation_time_ist=market_observation_time_ist,
                watchdog_trigger_time_ist=watchdog_trigger_time_ist,
                observation_age_seconds=observation_age_seconds,
            )
            self._trades.append(trade)
            self._append_trade_to_ledger(trade)
            self._cooldown_left[sym] = (
                self.config.post_loss_cooldown_bars
                if trade.net_pnl_inr < 0.0
                else self.config.cooldown_bars
            )
            if self.exploration_agent is not None:
                try:
                    _exit_ts_raw = trade.exit_time_ist or trade.entry_time_ist
                    _exit_day = (
                        datetime.fromisoformat(_exit_ts_raw).date()
                        if _exit_ts_raw
                        else self._now_ist().date()
                    )
                except Exception:
                    _exit_day = self._now_ist().date()
                if str(meta.get("entry_source", "")).startswith("EXPLORATION:"):
                    self.exploration_agent.record_closed_trade_outcome(
                        symbol=sym,
                        day=_exit_day,
                        net_pnl_inr=trade.net_pnl_inr,
                    )

    def _execute_governed_exit(
        self,
        sym: str,
        exit_price: float,
        exit_ts: datetime,
        reason: str,
        *,
        is_risk_exit: bool = True,
        execution_simulation_note: str | None = None,
        market_observation_time_ist: str | None = None,
        watchdog_trigger_time_ist: str | None = None,
        observation_age_seconds: float | None = None,
    ) -> bool:
        pos = self.portfolio.positions.get(sym)
        if pos is None or pos.quantity <= 0:
            return False
        if is_risk_exit:
            act = ActionType.RISK_EXIT
        else:
            act = ActionType.EXIT_SHORT if getattr(pos, "side", "LONG") == "SHORT" else ActionType.EXIT_LONG
        outcome, executed = self.execution_gate.execute_with_gate_protection(
            symbol=sym,
            action_type=act,
            current_time=exit_ts,
            portfolio=self.portfolio,
            requested_quantity=pos.quantity,
            price=round_to_nse_tick(exit_price),
        )
        if executed:
            self._sync_closed_trades_from_portfolio(
                reason,
                execution_simulation_note=execution_simulation_note,
                market_observation_time_ist=market_observation_time_ist,
                watchdog_trigger_time_ist=watchdog_trigger_time_ist,
                observation_age_seconds=observation_age_seconds,
            )
        else:
            self._gate_rejections_count += 1
        return executed

    def _get_fresh_market_observation(
        self,
        sym: str,
        reference_ts_ist: datetime,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Validate whether `sym` has a genuine, fresh, same-session observed market price.

        Never falls back to entry_price, unverified pos.current_price, previous session,
        or synthetic/zero values.
        """
        norm_sym = sym.strip().upper()
        ref_ist = reference_ts_ist.astimezone(IST_TZ)
        obs = self._last_market_observation.get(norm_sym)
        if obs is None:
            return None, "NO_MARKET_OBSERVATION"

        obs_sym = str(obs.get("symbol", "")).strip().upper()
        if obs_sym != norm_sym:
            return None, "SYMBOL_MISMATCH"

        raw_price = obs.get("price")
        try:
            price = float(raw_price)
        except (TypeError, ValueError):
            return None, "INVALID_OBSERVED_PRICE"
        if not math.isfinite(price) or price <= 0.0:
            return None, "INVALID_OBSERVED_PRICE"

        obs_ts = obs.get("timestamp_ist")
        if not isinstance(obs_ts, datetime):
            return None, "INVALID_OBSERVATION_TIMESTAMP"
        obs_ist = obs_ts.astimezone(IST_TZ)

        expected_session_date = (
            self._active_session_date
            or (self.session_controller.session_date if self.session_controller is not None else ref_ist.date())
        )
        if obs_ist.date() != expected_session_date:
            return None, "STALE_PREVIOUS_SESSION_OBSERVATION"

        age_seconds = (ref_ist - obs_ist).total_seconds()
        if age_seconds < 0.0:
            return None, "FUTURE_OBSERVATION_TIMESTAMP"

        max_age = max(0.0, float(self.config.eod_max_observation_age_seconds))
        if age_seconds > max_age:
            return None, f"STALE_MARKET_OBSERVATION:age={age_seconds:.3f}s>max={max_age:.3f}s"

        return (
            {
                "symbol": norm_sym,
                "price": price,
                "timestamp_ist": obs_ist,
                "age_seconds": age_seconds,
            },
            None,
        )

    def _record_unresolved_position(
        self,
        pos: Any,
        *,
        reason: str,
        trigger_ts_ist: datetime,
        trigger_source: str,
    ) -> dict[str, Any]:
        """Record an open paper position as UNRESOLVED_EOD_POSITION without fabricating a fill."""
        sym = pos.symbol.strip().upper()
        last_obs = self._last_market_observation.get(sym)
        last_px: float | None = None
        last_ts_iso: str | None = None
        age_sec: float | None = None
        if last_obs is not None:
            try:
                cand_px = float(last_obs.get("price", 0.0))
                if math.isfinite(cand_px) and cand_px > 0.0:
                    last_px = cand_px
            except (TypeError, ValueError):
                last_px = None
            obs_ts = last_obs.get("timestamp_ist")
            if isinstance(obs_ts, datetime):
                obs_ist = obs_ts.astimezone(IST_TZ)
                last_ts_iso = obs_ist.isoformat()
                age_sec = round((trigger_ts_ist.astimezone(IST_TZ) - obs_ist).total_seconds(), 4)

        record: dict[str, Any] = {
            "symbol": sym,
            "status": "UNRESOLVED_EOD_POSITION",
            "side": str(getattr(pos, "side", "LONG")),
            "quantity": int(pos.quantity),
            "entry_price": float(pos.entry_price),
            "stop_loss": float(pos.stop_loss) if pos.stop_loss is not None else None,
            "target": float(pos.target) if pos.target is not None else None,
            "reason": reason,
            "trigger_source": trigger_source,
            "watchdog_trigger_time_ist": trigger_ts_ist.astimezone(IST_TZ).isoformat(),
            "last_valid_market_price": last_px,
            "last_valid_market_observation_timestamp": last_ts_iso,
            "observation_age_seconds": age_sec,
        }
        if sym not in self._unresolved_eod_positions:
            self._unresolved_eod_positions[sym] = record
            self._eod_positions_unresolved = len(self._unresolved_eod_positions)
            self._stale_market_observations.append(
                {
                    "symbol": sym,
                    "reason": reason,
                    "last_valid_market_price": last_px,
                    "last_valid_market_observation_timestamp": last_ts_iso,
                    "observation_age_seconds": age_sec,
                    "evaluated_at_ist": trigger_ts_ist.astimezone(IST_TZ).isoformat(),
                }
            )
        return self._unresolved_eod_positions[sym]

    def _persist_runner_checkpoint(self) -> Path:
        """Atomically persist checkpoint including unresolved EOD positions for crash recovery."""
        unresolved_list = list(self._unresolved_eod_positions.values())
        triggered_iso = (
            self._eod_watchdog_triggered_at_ist.isoformat()
            if self._eod_watchdog_triggered_at_ist is not None
            else None
        )
        if self.session_controller is not None:
            return self.session_controller.save_checkpoint(
                self.portfolio,
                self._executed_signal_keys,
                len(self._trades),
                unresolved_eod_positions=unresolved_list,
                eod_square_off_status=self._eod_square_off_status,
                eod_watchdog_triggered_at_ist=triggered_iso,
            )

        self.output_dir.mkdir(parents=True, exist_ok=True)
        target_path = self.output_dir / "session_checkpoint.json"
        tmp_path = self.output_dir / f".session_checkpoint.{os.getpid()}.tmp"
        open_positions: dict[str, dict[str, Any]] = {}
        for sym_key, pos in self.portfolio.positions.items():
            if pos is not None and pos.quantity > 0:
                open_positions[sym_key] = {
                    "symbol": pos.symbol,
                    "side": getattr(pos, "side", "LONG"),
                    "quantity": int(pos.quantity),
                    "entry_price": float(pos.entry_price),
                    "stop_loss": float(pos.stop_loss) if pos.stop_loss is not None else None,
                    "target": float(pos.target) if pos.target is not None else None,
                }
        sess_date = (
            self._active_session_date.isoformat()
            if self._active_session_date is not None
            else self._now_ist().date().isoformat()
        )
        payload: dict[str, Any] = {
            "schema_version": "live_paper_runner_checkpoint_v2",
            "session_date": sess_date,
            "provider": self.adapter.provider_name,
            "interrupted": bool(self._session_interrupted),
            "trade_count": len(self._trades),
            "cash_inr": round(float(self.portfolio.cash), 2),
            "executed_signal_keys": sorted(str(k) for k in self._executed_signal_keys),
            "open_positions": open_positions,
            "unresolved_eod_positions": unresolved_list,
            "eod_square_off_status": self._eod_square_off_status,
            "eod_watchdog_triggered_at_ist": triggered_iso,
            "saved_at_ist": self._now_ist().isoformat(),
        }
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, target_path)
        return target_path

    def enforce_eod_square_off(
        self,
        *,
        trigger_source: str,
        trigger_ts_ist: datetime | None = None,
    ) -> dict[str, Any]:
        """Single authoritative, idempotent 15:15 IST EOD square-off enforcement state machine.

        State machine:
        - `NOT_TRIGGERED` -> `ENFORCEMENT_IN_PROGRESS`
        - Processes open positions at most ONCE (zero duplicate exits across retries/threads).
        - Blocks all new entries immediately (`_eod_entries_blocked = True`).
        - Attempts durable checkpoint persistence with bounded retries.
        - Transitions to `COMPLETED` / `COMPLETED_NO_OPEN_POSITIONS` / `EOD_SQUARE_OFF_INCOMPLETE`
          ONLY after checkpoint persistence succeeds; otherwise transitions to
          `EOD_CHECKPOINT_PERSISTENCE_FAILED` and allows safe persistence-only retry without
          re-executing any exits.
        """
        with self._state_lock:
            if self._eod_positions_processed and self._eod_checkpoint_persisted:
                return {
                    "already_enforced": True,
                    "eod_square_off_status": self._eod_square_off_status,
                    "eod_checkpoint_persisted": True,
                    "eod_positions_closed": self._eod_positions_closed,
                    "eod_positions_unresolved": self._eod_positions_unresolved,
                }

            ref_ts = (trigger_ts_ist or self._now_ist()).astimezone(IST_TZ)
            self._eod_entries_blocked = True
            self._eod_enforced = True
            self._eod_watchdog_triggered = True
            if self._eod_watchdog_triggered_at_ist is None:
                self._eod_watchdog_triggered_at_ist = ref_ts
            self._eod_square_off_status = "ENFORCEMENT_IN_PROGRESS"

            if not self._eod_positions_processed:
                self.execution_gate.clear_cash_reservations()

                for pos in list(self.portfolio.positions.values()):
                    if pos is None or pos.quantity <= 0:
                        continue
                    sym = pos.symbol.strip().upper()
                    if sym in self._eod_exited_symbols:
                        continue

                    fresh_obs, reject_reason = self._get_fresh_market_observation(sym, ref_ts)
                    if fresh_obs is not None:
                        obs_ts: datetime = fresh_obs["timestamp_ist"]
                        age_sec: float = float(fresh_obs["age_seconds"])
                        executed = self._execute_governed_exit(
                            sym,
                            float(fresh_obs["price"]),
                            ref_ts,
                            "EOD_SQUARE_OFF",
                            is_risk_exit=True,
                            execution_simulation_note=PAPER_SIMULATION_SOURCE_NOTE,
                            market_observation_time_ist=obs_ts.isoformat(),
                            watchdog_trigger_time_ist=ref_ts.isoformat(),
                            observation_age_seconds=age_sec,
                        )
                        if executed:
                            self._eod_exited_symbols.add(sym)
                            self._eod_positions_closed += 1
                        else:
                            self._record_unresolved_position(
                                pos,
                                reason="GOVERNED_EXIT_REJECTED",
                                trigger_ts_ist=ref_ts,
                                trigger_source=trigger_source,
                            )
                    else:
                        self._record_unresolved_position(
                            pos,
                            reason=reject_reason or "NO_FRESH_MARKET_OBSERVATION",
                            trigger_ts_ist=ref_ts,
                            trigger_source=trigger_source,
                        )

                if self._eod_positions_unresolved > 0:
                    self._eod_resolved_status = "EOD_SQUARE_OFF_INCOMPLETE"
                    self._session_interrupted = True
                elif self._eod_positions_closed > 0:
                    self._eod_resolved_status = "COMPLETED"
                else:
                    self._eod_resolved_status = "COMPLETED_NO_OPEN_POSITIONS"

                self._eod_positions_processed = True
                self._update_exposure_and_drawdown_metrics()

            # Bounded checkpoint persistence retry (NEVER reports COMPLETED before persistence succeeds)
            max_attempts = max(1, int(self.config.eod_persistence_max_retries))
            last_err: str | None = None
            persisted = False
            for _attempt in range(max_attempts):
                try:
                    # Write checkpoint with resolved outcome status
                    self._eod_square_off_status = self._eod_resolved_status
                    self._persist_runner_checkpoint()
                    persisted = True
                    last_err = None
                    break
                except Exception as exc:
                    last_err = type(exc).__name__

            if persisted:
                self._eod_checkpoint_persisted = True
                self._eod_persistence_error = None
                self._eod_square_off_status = self._eod_resolved_status
            else:
                self._eod_checkpoint_persisted = False
                self._eod_persistence_error = last_err or "CHECKPOINT_PERSISTENCE_ERROR"
                self._eod_square_off_status = "EOD_CHECKPOINT_PERSISTENCE_FAILED"
                self._session_interrupted = True

            return {
                "already_enforced": False,
                "trigger_source": trigger_source,
                "trigger_ts_ist": ref_ts.isoformat(),
                "eod_square_off_status": self._eod_square_off_status,
                "eod_checkpoint_persisted": self._eod_checkpoint_persisted,
                "eod_persistence_error": self._eod_persistence_error,
                "eod_positions_closed": self._eod_positions_closed,
                "eod_positions_unresolved": self._eod_positions_unresolved,
            }

    def _evaluate_closed_1m_bar(self, bar: RecordedBar) -> None:
        """Strictly causal evaluation of one newly closed 1-minute NSE bar via MandatoryExecutionGate."""
        sym = bar.symbol.strip().upper()
        ts_open = bar.ts_open_ist.astimezone(IST_TZ)
        ts_close = bar.ts_close_ist.astimezone(IST_TZ)
        t_ist = ts_open.time()
        day = ts_open.date()

        if self._bars_1m_history[sym] and ts_open <= self._bars_1m_history[sym][-1]["timestamp"]:
            return

        if self._active_session_date is None or day > self._active_session_date:
            self.portfolio.reset_daily_session(day)
            self.risk_engine.reset_daily_session(day)
            self._active_session_date = day

        self._bars_1m_history[sym].append(
            {
                "timestamp": ts_open,
                "open": float(bar.open),
                "high": float(bar.high),
                "low": float(bar.low),
                "close": float(bar.close),
                "volume": float(bar.volume),
            }
        )
        if len(self._bars_1m_history[sym]) > 450:
            self._bars_1m_history[sym] = self._bars_1m_history[sym][-450:]

        self._bars_1m_evaluated += 1
        if self.session_controller is not None:
            self.session_controller.record_completed_1m_bar(ts_close)
            self.session_controller.evaluate_0930_transition(
                execution_gate=self.execution_gate,
                risk_engine=self.risk_engine,
                portfolio=self.portfolio,
                current_time=ts_close,
            )
        df = pd.DataFrame(self._bars_1m_history[sym])
        overlays = compute_chart_overlays(df, session_date=day)

        if len(df) >= 2:
            hi = df["high"].to_numpy(dtype=float)
            lo = df["low"].to_numpy(dtype=float)
            cl = df["close"].to_numpy(dtype=float)
            tr = [hi[0] - lo[0]] + [
                max(hi[k] - lo[k], abs(hi[k] - cl[k - 1]), abs(lo[k] - cl[k - 1]))
                for k in range(1, len(df))
            ]
            atr = float(sum(tr[-14:]) / min(14, len(tr)))
        else:
            atr = max(bar.close * 0.002, 0.5)
        if atr <= 0.0:
            atr = max(bar.close * 0.002, 0.5)

        mtf_5m_trend = evaluate_causal_5m_mtf_trend(df)

        # Decision 3: Explicit Central instruction takes precedence over AUTO regime mode.
        has_explicit_central = (sym in self._explicit_central_scopes) or ("*" in self._explicit_central_scopes)
        active_central = self.execution_gate.get_active_central_instruction(sym, ts_close)

        if self.config.auto_direction and not has_explicit_central:
            eff_dir = infer_auto_market_direction(
                mtf_5m_trend=mtf_5m_trend,
                overlays=overlays,
                current_close=bar.close,
            )
            perm = (
                PermissionType.ALLOW_LONG
                if eff_dir == "BULLISH"
                else (PermissionType.ALLOW_SHORT if eff_dir == "BEARISH" else PermissionType.NO_NEW_ENTRIES)
            )
            if active_central is None or active_central.permission != perm:
                auto_instr = AuthorityInstruction(
                    instruction_id=f"CENTRAL-AUTO-{sym}-{uuid.uuid4().hex[:8]}",
                    authority=AuthoritySource.CENTRAL_AGENT,
                    scope=sym,
                    permission=perm,
                    valid_from=ts_close,
                    expires_at=ts_close + timedelta(hours=8),
                    reason=f"AUTO Central-authorized regime mode: {eff_dir}",
                    version="1.0",
                )
                self.execution_gate.set_central_instruction(auto_instr, current_time=ts_close)
        else:
            if active_central is None:
                eff_dir = "NEUTRAL"
            elif active_central.permission == PermissionType.ALLOW_LONG:
                eff_dir = "BULLISH"
            elif active_central.permission == PermissionType.ALLOW_SHORT:
                eff_dir = "BEARISH"
            elif active_central.permission == PermissionType.ALLOW_BOTH:
                eff_dir = infer_auto_market_direction(
                    mtf_5m_trend=mtf_5m_trend,
                    overlays=overlays,
                    current_close=bar.close,
                )
            else:
                eff_dir = "NEUTRAL"
        self._last_direction_by_symbol[sym] = eff_dir

        # Update MTM price & check drawdown circuit breaker (Decision 4: HALTED -> EXIT_ONLY)
        pos = self.portfolio.positions.get(sym)
        if pos is None:
            for p in self.portfolio.positions.values():
                if p.symbol.strip().upper() == sym:
                    pos = p
                    break
        if pos is not None and pos.quantity > 0:
            pos.current_price = round_to_nse_tick(bar.close)
        self._update_exposure_and_drawdown_metrics()
        self.risk_engine.check_daily_loss_limit(self.portfolio)
        if self.risk_engine.state == RiskState.ACTIVE and ts_close.time() >= INTRADAY_REDUCING_WIND_DOWN_TIME:
            self.risk_engine.state = RiskState.REDUCING

        # 1. Manage existing open position (always allowed under EXIT_ONLY / HALTED / PAUSE for RISK_EXIT)
        if pos is not None and pos.quantity > 0:
            is_short_pos = getattr(pos, "side", "LONG") == "SHORT"
            default_sl = round_to_nse_tick(bar.close * (1.015 if is_short_pos else 0.985))
            default_tp = round_to_nse_tick(bar.close * (0.97 if is_short_pos else 1.03))
            meta = self._pos_meta.setdefault(
                sym,
                {
                    "initial_sl": pos.stop_loss or default_sl,
                    "active_sl": pos.stop_loss or default_sl,
                    "take_profit": pos.target or default_tp,
                    "peak_price": pos.entry_price,
                    "trough_price": pos.entry_price,
                    "entry_time_ist": ts_close.isoformat(),
                    "ml_win_prob": None,
                },
            )
            if ts_close.time() >= EOD_SQUAREOFF_IST or self._eod_enforced:
                eval_ts = (
                    max(ts_close, self._last_watermark_ist)
                    if self._last_watermark_ist is not None
                    else ts_close
                )
                self.enforce_eod_square_off(
                    trigger_source="CANDLE_1515_CLOSE",
                    trigger_ts_ist=eval_ts,
                )
            elif getattr(pos, "side", "LONG") == "LONG":
                if bar.low <= meta["active_sl"]:
                    reason = "TRAILING_STOP_HIT" if meta["active_sl"] > meta["initial_sl"] else "STOP_LOSS_HIT"
                    fill_px = min(bar.open, meta["active_sl"])
                    self._execute_governed_exit(sym, fill_px, ts_close, reason, is_risk_exit=True)
                elif bar.high >= meta["take_profit"]:
                    fill_px = max(bar.open, meta["take_profit"])
                    self._execute_governed_exit(sym, fill_px, ts_close, "TARGET_HIT", is_risk_exit=True)
                else:
                    meta["peak_price"] = max(meta["peak_price"], bar.high)
                    risk_u = max(pos.entry_price - meta["initial_sl"], 1e-6)
                    favorable_r = (meta["peak_price"] - pos.entry_price) / risk_u
                    cand = meta["active_sl"]
                    if favorable_r >= self.config.breakeven_r_trigger:
                        cand = max(cand, pos.entry_price * (1.0 + self.config.breakeven_fee_buffer_pct))
                    if favorable_r >= self.config.chandelier_arm_r_trigger:
                        trail_dist = max(
                            self.config.chandelier_atr_mult * atr,
                            pos.entry_price * self.config.chandelier_min_stop_pct,
                        )
                        cand = max(cand, meta["peak_price"] - trail_dist)
                    cand_tick = round_to_nse_tick(cand)
                    if cand_tick < bar.close and cand_tick > meta["active_sl"]:
                        meta["active_sl"] = cand_tick
                        pos.stop_loss = cand_tick
            else:
                if bar.high >= meta["active_sl"]:
                    reason = "TRAILING_STOP_HIT" if meta["active_sl"] < meta["initial_sl"] else "STOP_LOSS_HIT"
                    fill_px = max(bar.open, meta["active_sl"])
                    self._execute_governed_exit(sym, fill_px, ts_close, reason, is_risk_exit=True)
                elif bar.low <= meta["take_profit"]:
                    fill_px = min(bar.open, meta["take_profit"])
                    self._execute_governed_exit(sym, fill_px, ts_close, "TARGET_HIT", is_risk_exit=True)
                else:
                    meta["trough_price"] = min(meta["trough_price"], bar.low)
                    risk_u = max(meta["initial_sl"] - pos.entry_price, 1e-6)
                    favorable_r = (pos.entry_price - meta["trough_price"]) / risk_u
                    cand = meta["active_sl"]
                    if favorable_r >= self.config.breakeven_r_trigger:
                        cand = min(cand, pos.entry_price * (1.0 - self.config.breakeven_fee_buffer_pct))
                    if favorable_r >= self.config.chandelier_arm_r_trigger:
                        trail_dist = max(
                            self.config.chandelier_atr_mult * atr,
                            pos.entry_price * self.config.chandelier_min_stop_pct,
                        )
                        cand = min(cand, meta["trough_price"] + trail_dist)
                    cand_tick = round_to_nse_tick(cand)
                    if cand_tick > bar.close and cand_tick < meta["active_sl"]:
                        meta["active_sl"] = cand_tick
                        pos.stop_loss = cand_tick
            self._update_exposure_and_drawdown_metrics()
            if self.session_controller is not None:
                self.session_controller.save_checkpoint(
                    self.portfolio, self._executed_signal_keys, len(self._trades)
                )
            if self.on_bar_evaluated is not None:
                self.on_bar_evaluated(self._build_bar_event(sym, bar, eff_dir, overlays.to_dict()))
            return

        # 2. Entry evaluation when flat (MUST pass MandatoryExecutionGate!)
        if self._eod_enforced or ts_close.time() >= EOD_SQUAREOFF_IST:
            pass
        elif self._cooldown_left[sym] > 0:
            self._cooldown_left[sym] -= 1
        elif (
            self._entries_today[(sym, day)] < self.config.max_entries_per_day
            and ENTRY_START_IST <= ts_close.time() < ENTRY_END_IST
            and len(df) >= 20
            and eff_dir in ("BULLISH", "BEARISH")
        ):
            adx_val = overlays.adx_14 if overlays.adx_14 is not None else 0.0
            adx_ok = (self.config.strategy_profile == "LIQUIDITY_REVERSAL") or (adx_val >= self.config.adx_min)
            stretch_ok = not (
                (eff_dir == "BULLISH" and overlays.vwap_stretch == "OVEREXTENDED_ABOVE_2SD")
                or (eff_dir == "BEARISH" and overlays.vwap_stretch == "OVEREXTENDED_BELOW_2SD")
            )
            if adx_ok and stretch_ok:
                want_side: str | None = None
                if self.config.strategy_profile == "ORB_BREAKOUT":
                    if eff_dir == "BULLISH" and overlays.orb_state == "ORB_BREAKOUT_UP" and overlays.supertrend_direction == "BULLISH":
                        want_side = "BUY"
                    elif eff_dir == "BEARISH" and overlays.orb_state == "ORB_BREAKOUT_DOWN" and overlays.supertrend_direction == "BEARISH":
                        want_side = "SELL"
                elif self.config.strategy_profile == "LIQUIDITY_REVERSAL":
                    if eff_dir == "BULLISH" and overlays.liquidity_sweep == "BULLISH_SWEEP":
                        want_side = "BUY"
                    elif eff_dir == "BEARISH" and overlays.liquidity_sweep == "BEARISH_SWEEP":
                        want_side = "SELL"
                else:
                    if eff_dir == "BULLISH" and overlays.supertrend_direction == "BULLISH":
                        want_side = "BUY"
                    elif eff_dir == "BEARISH" and overlays.supertrend_direction == "BEARISH":
                        want_side = "SELL"

                # Long-only standing mode or post-short-cutoff window: reject any short-opening entry candidate
                if want_side == "SELL" and self.long_only_standing_mode:
                    want_side = None
                if (
                    want_side == "SELL"
                    and self.config.short_entry_end_ist is not None
                    and ts_close.time() >= self.config.short_entry_end_ist
                ):
                    want_side = None

                signal_key = f"{sym}|{ts_open.isoformat()}|{want_side}" if want_side is not None else ""
                if want_side is not None and signal_key in self._executed_signal_keys:
                    want_side = None

                if want_side is not None:
                    assert_paper_only_live_runner()
                    entry_px = round_to_nse_tick(bar.close)
                    stop_dist = max(1.5 * atr, entry_px * 0.0025)
                    target_dist = self.config.rr_target * stop_dist
                    if want_side == "BUY":
                        sl = round_to_nse_tick(entry_px - stop_dist)
                        tp = round_to_nse_tick(entry_px + target_dist)
                        act = ActionType.ENTRY_LONG
                    else:
                        sl = round_to_nse_tick(entry_px + stop_dist)
                        tp = round_to_nse_tick(entry_px - target_dist)
                        act = ActionType.ENTRY_SHORT

                    advisory = _build_advisory_timing_assessment(
                        symbol=sym,
                        ts_close=ts_close,
                        want_side=want_side,
                        entry_price=entry_px,
                        stop_loss=sl,
                        target=tp,
                        central_dir=eff_dir,
                    )

                    # Dry-run gate check to obtain Risk-Engine-approved quantity (respects 15% cap, 80% cap, cash)
                    pre_gate = self.execution_gate.evaluate_gate(
                        symbol=sym,
                        action_type=act,
                        current_time=ts_close,
                        portfolio=self.portfolio,
                        candle_assessment=advisory,
                        requested_quantity=self.config.requested_quantity,
                        entry_price=entry_px,
                        stop_loss_price=sl,
                        target_price=tp,
                        dry_run=True,
                    )
                    if not pre_gate.approved or pre_gate.risk_evaluation is None:
                        self._gate_rejections_count += 1
                    else:
                        qty = pre_gate.risk_evaluation.approved_quantity
                        if qty > 0:
                            if want_side == "BUY":
                                rt_cost = (
                                    calculate_intraday_costs(price=entry_px, quantity=qty, side="BUY").total_friction_inr
                                    + calculate_intraday_costs(price=tp, quantity=qty, side="SELL").total_friction_inr
                                )
                            else:
                                rt_cost = (
                                    calculate_intraday_costs(price=entry_px, quantity=qty, side="SELL").total_friction_inr
                                    + calculate_intraday_costs(price=tp, quantity=qty, side="BUY").total_friction_inr
                                )
                            if rt_cost > 0.0 and ((target_dist * qty) / rt_cost) >= self.config.min_reward_to_friction:
                                ml_prob: float | None = None
                                allow_entry = True
                                if self.ml_scorer is not None:
                                    side_sign = 1.0 if want_side == "BUY" else -1.0
                                    want_dir = "BULLISH" if want_side == "BUY" else "BEARISH"
                                    close_s = df["close"].astype(float)
                                    ema9_val = float(close_s.ewm(span=9, adjust=False).mean().iloc[-1])
                                    ema21_val = float(close_s.ewm(span=21, adjust=False).mean().iloc[-1])
                                    ema_spread_bps = ((ema9_val - ema21_val) / bar.close) * 10_000.0
                                    deltas = close_s.diff().dropna()
                                    gains = deltas.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
                                    losses = (-deltas.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False).mean()
                                    if len(losses) > 0 and float(losses.iloc[-1]) > 1e-12:
                                        rs_val = float(gains.iloc[-1]) / float(losses.iloc[-1])
                                        rsi_val = 100.0 - 100.0 / (1.0 + rs_val)
                                    else:
                                        rsi_val = 50.0
                                    vwap_sd_est = (
                                        (overlays.vwap_upper_1sd - overlays.vwap)
                                        if (overlays.vwap is not None and overlays.vwap_upper_1sd is not None)
                                        else 0.0
                                    )
                                    vwap_z_val = (
                                        max(-4.0, min(4.0, (bar.close - overlays.vwap) / vwap_sd_est))
                                        if (overlays.vwap is not None and vwap_sd_est > 1e-6)
                                        else 0.0
                                    )
                                    feat = {
                                        "side_sign": side_sign,
                                        "adx_14": float(adx_val),
                                        "di_diff_aligned": side_sign
                                        * ((overlays.plus_di_14 or 0.0) - (overlays.minus_di_14 or 0.0)),
                                        "rsi_14_centered": side_sign * (rsi_val - 50.0),
                                        "ema_spread_aligned_bps": side_sign * ema_spread_bps,
                                        "vwap_z_aligned": side_sign * vwap_z_val,
                                        "atr_pct_bps": (atr / bar.close) * 10_000.0,
                                        "body_ratio": abs(bar.close - bar.open) / max(bar.high - bar.low, 1e-6),
                                        "mtf_5m_aligned": 1.0 if mtf_5m_trend == want_dir else 0.0,
                                        "orb_breakout_aligned": 1.0
                                        if (
                                            (want_side == "BUY" and overlays.orb_state == "ORB_BREAKOUT_UP")
                                            or (want_side == "SELL" and overlays.orb_state == "ORB_BREAKOUT_DOWN")
                                        )
                                        else 0.0,
                                        "sweep_aligned": 1.0
                                        if (
                                            (want_side == "BUY" and overlays.liquidity_sweep == "BULLISH_SWEEP")
                                            or (want_side == "SELL" and overlays.liquidity_sweep == "BEARISH_SWEEP")
                                        )
                                        else 0.0,
                                        "fvg_aligned": 1.0
                                        if (
                                            overlays.recent_fvg is not None
                                            and overlays.recent_fvg.direction == want_dir
                                        )
                                        else 0.0,
                                        "minutes_from_open": float((t_ist.hour - 9) * 60 + (t_ist.minute - 15)),
                                        "reward_to_friction": float((target_dist * qty) / rt_cost),
                                        "near_pdhl": 1.0 if overlays.near_key_level else 0.0,
                                    }
                                    _ml_t0 = _perf_counter()
                                    ml_prob = float(self.ml_scorer(feat))
                                    _ml_ms = (_perf_counter() - _ml_t0) * 1000.0
                                    if self.shadow_ai is not None:
                                        try:
                                            self.shadow_ai.record_ml_score(
                                                symbol=sym,
                                                ts_close=ts_close,
                                                features=feat,
                                                win_prob=ml_prob,
                                                execution_time_ms=_ml_ms,
                                                baseline_action=want_side,
                                                decision_id=signal_key,
                                            )
                                        except Exception:
                                            pass
                                    if self.config.min_ml_win_prob is not None and ml_prob < self.config.min_ml_win_prob:
                                        allow_entry = False

                                if allow_entry:
                                    res_id = f"LIVE-{sym}-{uuid.uuid4().hex[:8]}"
                                    entry_friction = calculate_intraday_costs(
                                        price=entry_px,
                                        quantity=qty,
                                        side=want_side,  # type: ignore[arg-type]
                                        cost_config=self.portfolio.cost_config,
                                    ).total_friction_inr
                                    self.execution_gate.reserve_cash_for_pending_order(
                                        res_id, sym, (entry_px * qty) + entry_friction
                                    )
                                    outcome, executed = self.execution_gate.execute_with_gate_protection(
                                        symbol=sym,
                                        action_type=act,
                                        current_time=ts_close,
                                        portfolio=self.portfolio,
                                        requested_quantity=qty,
                                        price=entry_px,
                                        candle_assessment=advisory,
                                        stop_loss_price=sl,
                                        target_price=tp,
                                        reservation_order_id=res_id,
                                    )
                                    if executed:
                                        self._executed_signal_keys.add(signal_key)
                                        self._last_entry_ts_ist = ts_close
                                        self._pos_meta[sym] = {
                                            "initial_sl": sl,
                                            "active_sl": sl,
                                            "take_profit": tp,
                                            "peak_price": entry_px,
                                            "trough_price": entry_px,
                                            "entry_time_ist": ts_close.isoformat(),
                                            "ml_win_prob": ml_prob,
                                            "entry_source": f"BASELINE:{self.config.strategy_profile}",
                                        }
                                        self._entries_today[(sym, day)] += 1
                                        self._last_entry_ts_ist = ts_close
                                        self._update_exposure_and_drawdown_metrics()
                                    else:
                                        self._gate_rejections_count += 1

        _bar_ml_prob: float | None = None
        if self.shadow_ai is not None:
            _base_act = "NONE"
            if self.ml_scorer is not None and len(df) >= 20:
                try:
                    _s_t0 = _perf_counter()
                    _s_atr = float(
                        getattr(overlays, "atr_14", None)
                        or (df["high"] - df["low"]).tail(14).mean()
                        or 0.0
                    )
                    _s_feat = {
                        "side_sign": 1.0 if eff_dir == "BULLISH" else -1.0,
                        "adx_14": float(overlays.adx_14 or 0.0),
                        "di_diff_aligned": float((overlays.plus_di_14 or 0.0) - (overlays.minus_di_14 or 0.0)),
                        "rsi_14_centered": 0.0,
                        "ema_spread_aligned_bps": 0.0,
                        "vwap_z_aligned": 0.0,
                        "atr_pct_bps": float(_s_atr / max(bar.close, 1e-6) * 10_000.0),
                        "body_ratio": abs(bar.close - bar.open) / max(bar.high - bar.low, 1e-6),
                        "mtf_5m_aligned": 1.0 if mtf_5m_trend == eff_dir else 0.0,
                        "orb_breakout_aligned": 1.0 if overlays.orb_state in ("ORB_BREAKOUT_UP", "ORB_BREAKOUT_DOWN") else 0.0,
                        "sweep_aligned": 0.0,
                        "fvg_aligned": 0.0,
                        "minutes_from_open": float((ts_close.hour - 9) * 60 + (ts_close.minute - 15)),
                        "reward_to_friction": 0.0,
                        "near_pdhl": 1.0 if overlays.near_key_level else 0.0,
                    }
                    _s_prob = float(self.ml_scorer(_s_feat))
                    _bar_ml_prob = _s_prob
                    self.shadow_ai.record_ml_score(
                        symbol=sym,
                        ts_close=ts_close,
                        features=_s_feat,
                        win_prob=_s_prob,
                        execution_time_ms=(_perf_counter() - _s_t0) * 1000.0,
                        baseline_action=_base_act,
                        decision_id=f"{sym}|{ts_close.isoformat()}|BAR_ML",
                    )
                except Exception:
                    pass
            try:
                self.shadow_ai.evaluate_1m_bar_shadow(
                    symbol=sym,
                    ts_close=ts_close,
                    df_1m=df,
                    baseline_direction=eff_dir,
                    baseline_action=_base_act,
                    overlays_summary=overlays.to_dict(),
                )
            except Exception:
                pass

        # 2b. Optional Paper-Only Exploration & Opportunity Monitor Agent
        _max_conc = int(getattr(self.risk_engine, "max_concurrent_positions", 3))
        if (
            self.exploration_agent is not None
            and not self._eod_enforced
            and ENTRY_START_IST <= ts_close.time() < ENTRY_END_IST
            and sym not in self.portfolio.positions
            and len(self.portfolio.positions) < _max_conc
            and self._cooldown_left[sym] <= 0
            and self._entries_today[(sym, day)] < self.config.max_entries_per_day
        ):
            assert_paper_only_live_runner()
            _c_sig, _co_sig = (
                self.shadow_ai.get_latest_symbol_signals(sym)
                if self.shadow_ai is not None
                else (None, None)
            )
            if self._last_entry_ts_ist is not None:
                _inact_min = max(0.0, (ts_close - self._last_entry_ts_ist).total_seconds() / 60.0)
            else:
                _open_dt = ts_close.replace(hour=9, minute=15, second=0, microsecond=0)
                _inact_min = max(0.0, (ts_close - _open_dt).total_seconds() / 60.0)
            _allow_short_exp = (not self.long_only_standing_mode) and (
                self.config.short_entry_end_ist is None or ts_close.time() < self.config.short_entry_end_ist
            )
            _atr_pct = (atr / bar.close) if bar.close > 0 else None
            _proposal = self.exploration_agent.evaluate(
                symbol=sym,
                ts_close=ts_close,
                bars_count=len(df),
                eff_dir=eff_dir,
                mtf_5m_trend=mtf_5m_trend,
                overlays=overlays,
                candle_signal=_c_sig,
                council_signal=_co_sig,
                ml_win_prob=_bar_ml_prob,
                atr_pct=_atr_pct,
                inactivity_minutes=_inact_min,
                allow_long=True,
                allow_short=_allow_short_exp,
            )
            if _proposal.is_actionable:
                _exp_side = _proposal.side
                _exp_key = f"{sym}|{ts_open.isoformat()}|{_exp_side}|EXP"
                if _exp_key not in self._executed_signal_keys:
                    _exp_entry_px = round_to_nse_tick(bar.close)
                    _exp_sl_floor_pct = float(self.exploration_agent.config.stop_loss_min_pct)
                    _exp_stop_dist = max(1.5 * atr, _exp_entry_px * _exp_sl_floor_pct)
                    _exp_target_dist = _proposal.rr_target * _exp_stop_dist
                    if _exp_side == "BUY":
                        _exp_sl = round_to_nse_tick(_exp_entry_px - _exp_stop_dist)
                        _exp_tp = round_to_nse_tick(_exp_entry_px + _exp_target_dist)
                        _exp_act = ActionType.ENTRY_LONG
                    else:
                        _exp_sl = round_to_nse_tick(_exp_entry_px + _exp_stop_dist)
                        _exp_tp = round_to_nse_tick(_exp_entry_px - _exp_target_dist)
                        _exp_act = ActionType.ENTRY_SHORT

                    _exp_advisory = _build_advisory_timing_assessment(
                        symbol=sym,
                        ts_close=ts_close,
                        want_side=_exp_side,
                        entry_price=_exp_entry_px,
                        stop_loss=_exp_sl,
                        target=_exp_tp,
                        central_dir="BULLISH" if _exp_side == "BUY" else "BEARISH",
                    )
                    _exp_pre = self.execution_gate.evaluate_gate(
                        symbol=sym,
                        action_type=_exp_act,
                        current_time=ts_close,
                        portfolio=self.portfolio,
                        candle_assessment=_exp_advisory,
                        requested_quantity=self.config.requested_quantity,
                        entry_price=_exp_entry_px,
                        stop_loss_price=_exp_sl,
                        target_price=_exp_tp,
                        dry_run=True,
                    )
                    if not _exp_pre.approved or _exp_pre.risk_evaluation is None:
                        self._gate_rejections_count += 1
                        _pre_reasons: list[str] = []
                        if getattr(_exp_pre, "rejection_reason", None):
                            _pre_reasons.append(str(_exp_pre.rejection_reason))
                        for _r in getattr(_exp_pre, "reasons", ()) or ():
                            _pre_reasons.append(str(_r))
                        if _exp_pre.risk_evaluation is not None:
                            for _r in getattr(_exp_pre.risk_evaluation, "reasons", ()) or ():
                                _pre_reasons.append(str(_r))
                        _unique_reasons = list(dict.fromkeys(r for r in _pre_reasons if r))
                        _rej_detail = (
                            "PRE_GATE_REJECTED:" + ",".join(_unique_reasons)
                            if _unique_reasons
                            else "PRE_GATE_REJECTED"
                        )
                        self.exploration_agent.record_outcome(
                            proposal=_proposal,
                            executed=False,
                            ts_close=ts_close,
                            ml_win_prob=_bar_ml_prob,
                            rejection_reason=_rej_detail,
                        )
                    else:
                        _exp_qty = max(1, int(_exp_pre.risk_evaluation.approved_quantity * _proposal.size_scale))
                        if _exp_side == "BUY":
                            _exp_rt_cost = (
                                calculate_intraday_costs(price=_exp_entry_px, quantity=_exp_qty, side="BUY").total_friction_inr
                                + calculate_intraday_costs(price=_exp_tp, quantity=_exp_qty, side="SELL").total_friction_inr
                            )
                        else:
                            _exp_rt_cost = (
                                calculate_intraday_costs(price=_exp_entry_px, quantity=_exp_qty, side="SELL").total_friction_inr
                                + calculate_intraday_costs(price=_exp_tp, quantity=_exp_qty, side="BUY").total_friction_inr
                            )
                        if _exp_rt_cost <= 0.0 or ((_exp_target_dist * _exp_qty) / _exp_rt_cost) < _proposal.min_reward_to_friction:
                            self.exploration_agent.record_outcome(
                                proposal=_proposal,
                                executed=False,
                                ts_close=ts_close,
                                quantity=_exp_qty,
                                entry_price=_exp_entry_px,
                                ml_win_prob=_bar_ml_prob,
                                rejection_reason="REWARD_TO_FRICTION_BELOW_MIN",
                            )
                        else:
                            _exp_res_id = f"EXP-{sym}-{uuid.uuid4().hex[:8]}"
                            _exp_entry_fric = calculate_intraday_costs(
                                price=_exp_entry_px,
                                quantity=_exp_qty,
                                side=_exp_side,  # type: ignore[arg-type]
                                cost_config=self.portfolio.cost_config,
                            ).total_friction_inr
                            self.execution_gate.reserve_cash_for_pending_order(
                                _exp_res_id, sym, (_exp_entry_px * _exp_qty) + _exp_entry_fric
                            )
                            _exp_outcome, _exp_executed = self.execution_gate.execute_with_gate_protection(
                                symbol=sym,
                                action_type=_exp_act,
                                current_time=ts_close,
                                portfolio=self.portfolio,
                                requested_quantity=_exp_qty,
                                price=_exp_entry_px,
                                candle_assessment=_exp_advisory,
                                stop_loss_price=_exp_sl,
                                target_price=_exp_tp,
                                reservation_order_id=_exp_res_id,
                            )
                            if _exp_executed:
                                self._executed_signal_keys.add(_exp_key)
                                self._pos_meta[sym] = {
                                    "initial_sl": _exp_sl,
                                    "active_sl": _exp_sl,
                                    "take_profit": _exp_tp,
                                    "peak_price": _exp_entry_px,
                                    "trough_price": _exp_entry_px,
                                    "entry_time_ist": ts_close.isoformat(),
                                    "ml_win_prob": _bar_ml_prob,
                                    "entry_source": f"EXPLORATION:{_proposal.strategy_tag}",
                                }
                                self._entries_today[(sym, day)] += 1
                                self._last_entry_ts_ist = ts_close
                                self._update_exposure_and_drawdown_metrics()
                                self.exploration_agent.record_outcome(
                                    proposal=_proposal,
                                    executed=True,
                                    ts_close=ts_close,
                                    quantity=_exp_qty,
                                    entry_price=_exp_entry_px,
                                    ml_win_prob=_bar_ml_prob,
                                )
                            else:
                                self._gate_rejections_count += 1
                                self.exploration_agent.record_outcome(
                                    proposal=_proposal,
                                    executed=False,
                                    ts_close=ts_close,
                                    quantity=_exp_qty,
                                    entry_price=_exp_entry_px,
                                    ml_win_prob=_bar_ml_prob,
                                    rejection_reason=str(getattr(_exp_outcome, "rejection_reason", "GATE_REJECTED")),
                                )
            else:
                self.exploration_agent._persist_summary()

        if self.ops_supervisor is not None:
            try:
                t_now = ts_close.time()
                entry_open = time(9, 30) <= t_now < time(14, 45)
                if entry_open and self._session_entry_window_start_ist is None:
                    self._session_entry_window_start_ist = ts_close
                _sock_connected = getattr(self.adapter, "is_connected", True)
                _feed_assess = assess_feed_freshness(
                    last_accepted_tick_ist=self._last_valid_market_observation_ts,
                    now_ist=ts_close,
                    socket_connected=bool(_sock_connected) if _sock_connected is not None else True,
                    threshold_sec=self.ops_supervisor.stale_tick_threshold_sec,
                )
                _sh_sum = self.shadow_ai.get_summary() if self.shadow_ai is not None else {}
                self.ops_supervisor.evaluate_inactivity_watchdog(
                    now_ist=ts_close,
                    last_entry_ts_ist=self._last_entry_ts_ist,
                    session_entry_window_start_ist=self._session_entry_window_start_ist,
                    ticks_fresh=_feed_assess.is_fresh,
                    feed_freshness=_feed_assess,
                    bars_1m_count=self._bars_1m_evaluated,
                    bars_5m_count=self._bars_1m_evaluated // 5,
                    ml_scorer_active=(self.ml_scorer is not None),
                    agent_summaries=_sh_sum.get("agents", {}),
                    council_decisions=list(_sh_sum.get("latest_council_by_symbol", {}).values()),
                    gate_rejections={"gate_rejections": self._gate_rejections_count},
                    market_session_active=(time(9, 15) <= t_now < time(15, 30)),
                    entry_window_open=entry_open,
                    safety_restriction_active=(self.risk_engine.state.value != "ACTIVE"),
                )
                self._supervisor_health = self.ops_supervisor.health
            except Exception as _mon_exc:
                self._supervisor_health = SupervisorHealth.DEGRADED
                try:
                    self.ops_supervisor.health = SupervisorHealth.DEGRADED
                    self.ops_supervisor.record_supervisor_incident(
                        component="inactivity_watchdog",
                        code="SUPERVISOR_MONITORING_FAILURE",
                        exc=_mon_exc,
                        outcome="DEGRADED",
                        now_ist=ts_close,
                    )
                except Exception:
                    self._record_unsupervised_incident("inactivity_watchdog", "SUPERVISOR_MONITORING_FAILURE", _mon_exc)

        if self.session_controller is not None:
            self.session_controller.save_checkpoint(
                self.portfolio, self._executed_signal_keys, len(self._trades)
            )
        if self.on_bar_evaluated is not None:
            self.on_bar_evaluated(self._build_bar_event(sym, bar, eff_dir, overlays.to_dict()))

    def _build_bar_event(
        self,
        sym: str,
        bar: RecordedBar,
        eff_dir: str,
        overlay_dict: dict[str, Any],
    ) -> dict[str, Any]:
        pos = self.portfolio.positions.get(sym)
        meta = self._pos_meta.get(sym, {})
        return {
            "symbol": sym,
            "ts_open_ist": bar.ts_open_ist.isoformat(),
            "ts_close_ist": bar.ts_close_ist.isoformat(),
            "close": bar.close,
            "auto_direction": eff_dir,
            "risk_state": self.risk_engine.state.value,
            "open_position": (
                {
                    "side": pos.side,
                    "quantity": pos.quantity,
                    "entry_price": pos.entry_price,
                    "active_sl": round(meta.get("active_sl", pos.stop_loss or 0.0), 2),
                    "take_profit": round(meta.get("take_profit", pos.target or 0.0), 2),
                }
                if pos is not None
                else None
            ),
            "cash_inr": round(self.portfolio.cash, 2),
            "equity_inr": round(self.portfolio.total_equity, 2),
            "overlays": overlay_dict,
        }

    def _handle_tick(self, tick: TickEvent) -> None:
        """Ingest one read-only tick, flush any causally closed bars, and evaluate 1m closes."""
        with self._state_lock:
            ts_ist = tick.timestamp_ist.astimezone(IST_TZ)
            sym = tick.symbol.strip().upper()
            ltp_val = float(tick.ltp)
            if not self.aggregator.ingest_tick(tick):
                expected_date = (
                    self.session_controller.session_date
                    if self.session_controller is not None
                    else (self._active_session_date or self._now_ist().date())
                )
                if (
                    self.adapter.provider_name != "offline_replay"
                    and ts_ist.date() == expected_date
                    and ts_ist.time() >= time(15, 30)
                ):
                    if self._adapter_stop_attempted_at_ist is None:
                        self._adapter_stop_attempted_at_ist = ts_ist
                    try:
                        self.adapter.stop()
                    except Exception as exc:
                        self._adapter_stop_status = "STOP_FAILED"
                        self._adapter_stop_error = type(exc).__name__
                    else:
                        self._adapter_stopped_at_ist = ts_ist
                        self._adapter_stop_status = "STOPPED"
                        self._adapter_stop_error = None
                return

            if self._active_session_date is None:
                self._active_session_date = ts_ist.date()

            if math.isfinite(ltp_val) and ltp_val > 0.0:
                prev_obs = self._last_market_observation.get(sym)
                if prev_obs is None or ts_ist >= prev_obs["timestamp_ist"]:
                    self._last_market_observation[sym] = {
                        "symbol": sym,
                        "price": ltp_val,
                        "timestamp_ist": ts_ist,
                    }
                if (
                    self._last_valid_market_observation_ts is None
                    or ts_ist > self._last_valid_market_observation_ts
                ):
                    self._last_valid_market_observation_ts = ts_ist

            if self.session_controller is not None:
                self.session_controller.record_tick_health(
                    ts_ist, execution_gate=self.execution_gate
                )
            self._raw_ticks_by_symbol_day[(tick.symbol, ts_ist.date())].append(tick)
            if self._last_watermark_ist is None or ts_ist > self._last_watermark_ist:
                self._last_watermark_ist = ts_ist

            closed_bars = self.aggregator.flush_closed_bars(self._last_watermark_ist)
            for bar in closed_bars:
                day = bar.ts_open_ist.astimezone(IST_TZ).date()
                self._archived_bars[(bar.symbol, day)][bar.timeframe].append(bar)
                if bar.timeframe == "1m":
                    self._evaluate_closed_1m_bar(bar)

    def _square_off_watchdog(self, stop_event: threading.Event) -> None:
        """Independent 15:15:00 IST square-off watchdog (does NOT depend on ticks/candles/agents/telemetry)."""
        poll_interval = max(0.005, float(self.config.watchdog_poll_interval_seconds))
        while not stop_event.wait(timeout=poll_interval):
            now_ist = self._now_ist()
            if now_ist.time() >= EOD_SQUAREOFF_IST:
                self.enforce_eod_square_off(
                    trigger_source="INDEPENDENT_1515_WATCHDOG",
                    trigger_ts_ist=now_ist,
                )
                return

    def _adapter_shutdown_watchdog(self, stop_event: threading.Event) -> None:
        """Independent 15:31:00 IST market-data adapter shutdown watchdog (separate from 15:15 square-off)."""
        poll_interval = max(0.005, float(self.config.watchdog_poll_interval_seconds))
        while not stop_event.wait(timeout=poll_interval):
            now_ist = self._now_ist()
            if now_ist.time() >= ADAPTER_SHUTDOWN_IST:
                with self._state_lock:
                    if self._adapter_stop_attempted_at_ist is None:
                        self._adapter_stop_attempted_at_ist = now_ist
                try:
                    self.adapter.stop()
                except Exception as exc:
                    with self._state_lock:
                        self._adapter_stop_status = "STOP_FAILED"
                        self._adapter_stop_error = type(exc).__name__
                    return
                stopped_at = self._now_ist()
                with self._state_lock:
                    self._adapter_stopped_at_ist = stopped_at
                    self._adapter_stop_status = "STOPPED"
                    self._adapter_stop_error = None
                return

    def run(self, symbols: Iterable[str]) -> LivePaperSessionSummary:
        """Stream read-only ticks, evaluate closed 1m bars via MandatoryExecutionGate, and archive."""
        assert_paper_only_live_runner()
        if self._startup_unresolved_positions:
            self._validate_and_record_reconciliation()

        clean_symbols = [
            part.strip().upper()
            for raw_sym in symbols
            for part in str(raw_sym).split(",")
            if part.strip()
        ]
        if not clean_symbols:
            raise ValueError("At least one NSE symbol is required")

        stop_watchdogs = threading.Event()
        squareoff_thread: threading.Thread | None = None
        adapter_shutdown_thread: threading.Thread | None = None

        if self._enable_watchdogs:
            self._eod_watchdog_started = True
            squareoff_thread = threading.Thread(
                target=self._square_off_watchdog,
                args=(stop_watchdogs,),
                name="bharatalpha-1515-squareoff-watchdog",
                daemon=True,
            )
            adapter_shutdown_thread = threading.Thread(
                target=self._adapter_shutdown_watchdog,
                args=(stop_watchdogs,),
                name="bharatalpha-1531-adapter-shutdown",
                daemon=True,
            )
            squareoff_thread.start()
            adapter_shutdown_thread.start()

        stream_error: BaseException | None = None
        try:
            self.adapter.stream(clean_symbols, self._handle_tick)
        except BaseException as exc:
            stream_error = exc
            self._session_interrupted = True
            raise
        finally:
            # Stop and join watchdog threads OUTSIDE self._state_lock to prevent deadlocks
            stop_watchdogs.set()
            if squareoff_thread is not None and squareoff_thread.is_alive():
                squareoff_thread.join(timeout=2.0)
            if adapter_shutdown_thread is not None and adapter_shutdown_thread.is_alive():
                adapter_shutdown_thread.join(timeout=2.0)

            with self._state_lock:
                remaining = self.aggregator.finalize_all()
                for bar in remaining:
                    day = bar.ts_open_ist.astimezone(IST_TZ).date()
                    self._archived_bars[(bar.symbol, day)][bar.timeframe].append(bar)
                    if (
                        bar.timeframe == "1m"
                        and self._last_watermark_ist is not None
                        and (
                            bar.ts_close_ist.astimezone(IST_TZ) <= self._last_watermark_ist
                            or self._last_watermark_ist.time() >= time(15, 30)
                        )
                    ):
                        self._evaluate_closed_1m_bar(bar)

                # Safe shutdown reconciliation: NEVER close an unresolved position with a stale/entry price
                self.execution_gate.clear_cash_reservations()
                now_ref = (
                    self._last_watermark_ist
                    if (
                        self.adapter.provider_name == "offline_replay"
                        and not self._enable_watchdogs
                        and self._last_watermark_ist is not None
                    )
                    else self._now_ist()
                )

                # If live clock is already >= 15:15 and watchdog did not yet run, invoke authoritative enforcement
                if self._enable_watchdogs and not self._eod_enforced and now_ref.time() >= EOD_SQUAREOFF_IST:
                    self.enforce_eod_square_off(
                        trigger_source="SHUTDOWN_POST_1515_ENFORCEMENT",
                        trigger_ts_ist=now_ref,
                    )

                for pos in list(self.portfolio.positions.values()):
                    if pos is None or pos.quantity <= 0:
                        continue
                    sym = pos.symbol.strip().upper()
                    if sym in self._unresolved_eod_positions or self._eod_enforced:
                        # Already marked unresolved or post-15:15: NEVER fabricate a stale-price close
                        if sym not in self._unresolved_eod_positions:
                            self._record_unresolved_position(
                                pos,
                                reason="REMAINING_OPEN_AFTER_EOD_ENFORCEMENT",
                                trigger_ts_ist=now_ref,
                                trigger_source="SHUTDOWN_RECONCILIATION",
                            )
                            self._eod_square_off_status = "EOD_SQUARE_OFF_INCOMPLETE"
                            self._session_interrupted = True
                        continue

                    fresh_obs, reject_reason = self._get_fresh_market_observation(sym, now_ref)
                    if fresh_obs is not None:
                        obs_ts: datetime = fresh_obs["timestamp_ist"]
                        age_sec: float = float(fresh_obs["age_seconds"])
                        executed = self._execute_governed_exit(
                            sym,
                            float(fresh_obs["price"]),
                            now_ref,
                            "SESSION_SHUTDOWN_SQUARE_OFF",
                            is_risk_exit=True,
                            execution_simulation_note=PAPER_SIMULATION_SOURCE_NOTE,
                            market_observation_time_ist=obs_ts.isoformat(),
                            watchdog_trigger_time_ist=now_ref.isoformat(),
                            observation_age_seconds=age_sec,
                        )
                        if not executed:
                            self._record_unresolved_position(
                                pos,
                                reason="SHUTDOWN_GOVERNED_EXIT_REJECTED",
                                trigger_ts_ist=now_ref,
                                trigger_source="SHUTDOWN_RECONCILIATION",
                            )
                            self._eod_square_off_status = "EOD_SQUARE_OFF_INCOMPLETE"
                            self._session_interrupted = True
                    else:
                        self._record_unresolved_position(
                            pos,
                            reason=reject_reason or "NO_FRESH_MARKET_OBSERVATION_ON_SHUTDOWN",
                            trigger_ts_ist=now_ref,
                            trigger_source="SHUTDOWN_RECONCILIATION",
                        )
                        self._eod_square_off_status = "EOD_SQUARE_OFF_INCOMPLETE"
                        self._session_interrupted = True

                self._update_exposure_and_drawdown_metrics()

                prov_files: list[str] = []
                for (sym, day), raw_ticks in sorted(self._raw_ticks_by_symbol_day.items()):
                    tf_map = self._archived_bars.get((sym, day), {tf: [] for tf in self.timeframes})
                    day_dir, _ = self.archive.write_day_archive(
                        symbol=sym,
                        trading_date=day,
                        provider=self.adapter.provider_name,
                        raw_ticks=raw_ticks,
                        bars_by_timeframe=tf_map,
                        out_of_order_ticks=self.aggregator.out_of_order_ticks,
                        rejected_outside_hours_ticks=self.aggregator.rejected_outside_hours_ticks,
                    )
                    prov_files.append(str(day_dir / "provenance.json"))

                ledger_ok, _ = self.portfolio.verify_ledger_integrity()
                risk_ok = bool(self.risk_engine.verify_audit_chain())
                auth_ok = self.execution_gate.verify_audit_chain()

                ctrl_summary: dict[str, Any] | None = None
                interrupted_flag = bool(self._session_interrupted or stream_error is not None)
                sess_status = "COMPLETED"
                sess_date_iso = (
                    self._active_session_date.isoformat()
                    if self._active_session_date is not None
                    else None
                )
                if self.session_controller is not None:
                    sess_date_iso = self.session_controller.session_date.isoformat()
                    if (
                        self.session_controller.stage != SessionStage.HALTED_OR_INTERRUPTED
                        and self._eod_positions_unresolved == 0
                        and self._eod_square_off_status != "EOD_CHECKPOINT_PERSISTENCE_FAILED"
                        and not interrupted_flag
                    ):
                        self.session_controller.stage = SessionStage.COMPLETED
                    elif (
                        self._eod_positions_unresolved > 0
                        or self._eod_square_off_status == "EOD_CHECKPOINT_PERSISTENCE_FAILED"
                    ):
                        self.session_controller.interrupted = True
                        self.session_controller.stage = SessionStage.HALTED_OR_INTERRUPTED
                    interrupted_flag = bool(
                        interrupted_flag
                        or self.session_controller.interrupted
                        or self.session_controller.stage == SessionStage.HALTED_OR_INTERRUPTED
                    )
                    try:
                        self._persist_runner_checkpoint()
                        if self._eod_enforced and not self._eod_checkpoint_persisted:
                            self._eod_checkpoint_persisted = True
                            self._eod_persistence_error = None
                            self._eod_square_off_status = self._eod_resolved_status
                    except Exception as exc:
                        self._eod_checkpoint_persisted = False
                        self._eod_persistence_error = type(exc).__name__
                        self._eod_square_off_status = "EOD_CHECKPOINT_PERSISTENCE_FAILED"
                        interrupted_flag = True
                    ctrl_summary = self.session_controller.summary_dict()
                    self.session_controller.release_lock()
                elif self._unresolved_eod_positions or self._eod_enforced:
                    try:
                        self._persist_runner_checkpoint()
                        if self._eod_enforced and not self._eod_checkpoint_persisted:
                            self._eod_checkpoint_persisted = True
                            self._eod_persistence_error = None
                            self._eod_square_off_status = self._eod_resolved_status
                    except Exception as exc:
                        self._eod_checkpoint_persisted = False
                        self._eod_persistence_error = type(exc).__name__
                        self._eod_square_off_status = "EOD_CHECKPOINT_PERSISTENCE_FAILED"
                        interrupted_flag = True

                if self._eod_square_off_status == "EOD_CHECKPOINT_PERSISTENCE_FAILED":
                    sess_status = "EOD_CHECKPOINT_PERSISTENCE_FAILED"
                    interrupted_flag = True
                elif self._eod_positions_unresolved > 0:
                    sess_status = "EOD_SQUARE_OFF_INCOMPLETE"
                    interrupted_flag = True
                elif interrupted_flag:
                    sess_status = "INTERRUPTED"

                remaining_open = [
                    {
                        "symbol": p.symbol,
                        "side": getattr(p, "side", "LONG"),
                        "quantity": int(p.quantity),
                        "entry_price": float(p.entry_price),
                        "status": (
                            "UNRESOLVED_EOD_POSITION"
                            if p.symbol.strip().upper() in self._unresolved_eod_positions
                            else "OPEN"
                        ),
                    }
                    for p in self.portfolio.positions.values()
                    if p is not None and p.quantity > 0
                ]

                summary = LivePaperSessionSummary(
                    provider=self.adapter.provider_name,
                    symbols=clean_symbols,
                    strategy_profile=self.config.strategy_profile,
                    live_trading_enabled=False,
                    read_only_mode=True,
                    ticks_accepted=self.aggregator.accepted_ticks,
                    bars_1m_evaluated=self._bars_1m_evaluated,
                    trades=list(self._trades),
                    total_gross_pnl_inr=sum(t.gross_pnl_inr for t in self._trades),
                    total_friction_inr=sum(t.friction_inr for t in self._trades),
                    total_net_pnl_inr=sum(t.net_pnl_inr for t in self._trades),
                    archived_provenance_files=prov_files,
                    authority_audit_verified=auth_ok,
                    risk_audit_verified=risk_ok,
                    ledger_integrity_verified=ledger_ok,
                    gate_rejections_count=self._gate_rejections_count,
                    final_risk_state=self.risk_engine.state.value,
                    final_cash_inr=self.portfolio.cash,
                    final_equity_inr=self.portfolio.total_equity,
                    autonomous_controller_summary=ctrl_summary,
                    session_date=sess_date_iso,
                    session_status=sess_status,
                    interrupted=interrupted_flag,
                    initial_capital_inr=float(self.portfolio.initial_capital),
                    open_positions=remaining_open,
                    open_positions_count=len(remaining_open),
                    margin_call_triggered=bool(getattr(self.portfolio, "margin_call_triggered", False)),
                    cap_breaches=0,
                    max_single_stock_exposure_pct=self._max_single_stock_exposure_pct,
                    max_portfolio_exposure_pct=self._max_portfolio_exposure_pct,
                    max_intraday_drawdown_pct=self._max_intraday_drawdown_pct,
                    eod_watchdog_started=self._eod_watchdog_started,
                    eod_watchdog_triggered=self._eod_watchdog_triggered,
                    eod_watchdog_triggered_at_ist=(
                        self._eod_watchdog_triggered_at_ist.isoformat()
                        if self._eod_watchdog_triggered_at_ist is not None
                        else None
                    ),
                    eod_square_off_status=self._eod_square_off_status,
                    eod_checkpoint_persisted=self._eod_checkpoint_persisted,
                    eod_persistence_error=self._eod_persistence_error,
                    eod_positions_closed=self._eod_positions_closed,
                    eod_positions_unresolved=self._eod_positions_unresolved,
                    stale_market_observations=list(self._stale_market_observations),
                    last_valid_market_observation_timestamp=(
                        self._last_valid_market_observation_ts.isoformat()
                        if self._last_valid_market_observation_ts is not None
                        else None
                    ),
                    adapter_stop_attempted_at_ist=(
                        self._adapter_stop_attempted_at_ist.isoformat()
                        if self._adapter_stop_attempted_at_ist is not None
                        else None
                    ),
                    adapter_stopped_at_ist=(
                        self._adapter_stopped_at_ist.isoformat()
                        if self._adapter_stopped_at_ist is not None
                        else None
                    ),
                    adapter_stop_status=self._adapter_stop_status,
                    adapter_stop_error=self._adapter_stop_error,
                    session_interrupted=interrupted_flag,
                    unresolved_position_details=list(self._unresolved_eod_positions.values()),
                )

                self.output_dir.mkdir(parents=True, exist_ok=True)
                state_path = self.output_dir / "live_paper_state.json"
                state_path.write_text(json.dumps(summary.to_dict(), indent=2), encoding="utf-8")
                summary.state_json_path = str(state_path)

                if self.ops_supervisor is not None:
                    try:
                        _sh_sum = self.shadow_ai.get_summary() if self.shadow_ai is not None else {}
                        _ohlc_by_sym = {
                            s: [
                                {
                                    "timestamp": b.ts_close_ist,
                                    "open": float(b.open),
                                    "high": float(b.high),
                                    "low": float(b.low),
                                    "close": float(b.close),
                                }
                                for b in bars
                            ]
                            for s, bars in getattr(self, "_bars_1m", {}).items()
                            if bars
                        }
                        self.ops_supervisor.generate_eod_learning_report(
                            actual_trades=[t.to_dict() for t in self._trades],
                            agent_summaries=_sh_sum.get("agents", {}),
                            council_decisions=list(_sh_sum.get("latest_council_by_symbol", {}).values()),
                            subsequent_ohlc_bars=_ohlc_by_sym,
                        )
                    except Exception as _eod_exc:
                        self._supervisor_health = SupervisorHealth.DEGRADED
                        try:
                            self.ops_supervisor.health = SupervisorHealth.DEGRADED
                            self.ops_supervisor.record_supervisor_incident(
                                component="eod_learning",
                                code="EOD_LEARNING_FAILURE",
                                exc=_eod_exc,
                                outcome="FAILED",
                            )
                        except Exception:
                            self._record_unsupervised_incident("eod_learning", "EOD_LEARNING_FAILURE", _eod_exc)
                    finally:
                        self.ops_supervisor.close()
                        self._supervisor_health = self.ops_supervisor.health
                if self.shadow_ai is not None:
                    try:
                        self.shadow_ai.close()
                    except Exception:
                        pass

        return summary

    def _record_unsupervised_incident(self, component: str, code: str, exc: Exception) -> None:
        """Fallback structured incident writer when AutonomousOpsSupervisor itself is unavailable."""
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            inc_path = self.output_dir / "ops_incidents.jsonl"
            rec = {
                "incident_id": f"INC-UNSUP-{uuid.uuid4().hex[:8]}",
                "timestamp_ist": self._now_fn().astimezone(IST_TZ).isoformat(),
                "component": component,
                "code": code,
                "exception_class": type(exc).__name__,
                "message": sanitize_error_text(str(exc)),
                "supervisor_health": self._supervisor_health.value,
                "operating_mode": "DEGRADED_SAFE_MODE",
            }
            with inc_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
                fh.flush()
        except Exception:
            pass
