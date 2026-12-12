"""Immutable Pydantic v2 contracts for the BharatAlpha Unified Performance Ledger.

Design invariants:
1. All timestamps must be timezone-aware (naive datetimes are rejected fail-closed).
2. Look-ahead prevention: ``data_cutoff_timestamp <= prediction_timestamp``,
   ``maturity_timestamp > prediction_timestamp``, and ``evaluated_at >= maturity_timestamp``.
3. Original agent predictions are immutable (``frozen=True``) and content-hashed
   with canonical SHA-256 so tampering or post-hoc overwriting is detectable.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

COUNCIL_SCHEMA_VERSION = "council-1.0.0"

PillarName = Literal["QUANTITATIVE", "PRICE_ACTION", "MARKET", "EXECUTION", "RISK"]
HorizonName = Literal["INTRADAY_BAR", "INTRADAY_SESSION", "1D", "3D", "5D", "10D"]
DirectionAssessment = Literal["BULLISH", "BEARISH", "NEUTRAL"]
CouncilDecisionAction = Literal["BUY", "HOLD", "WAIT", "NO TRADE", "EXIT"]
OutcomeStatus = Literal["MATURED", "INVALID", "UNAVAILABLE", "NOT_SETTLED", "DATA_UNAVAILABLE"]
RecordSource = Literal["LIVE_PAPER", "HISTORICAL_REAL_AGENT", "OFFLINE_REPLAY", "SYNTHETIC_BASELINE"]
LifecycleState = Literal[
    "CREATED",
    "RECORDED",
    "PENDING_SETTLEMENT",
    "MATURED",
    "SETTLED",
    "EVALUATED",
    "DATA_UNAVAILABLE",
]


def _require_tz_aware(dt: datetime, field_name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware; naive datetime rejected")
    return dt


def canonical_sha256(payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest over a JSON-serializable dict."""
    encoded = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def make_prediction_id(
    agent_id: str,
    agent_version: str,
    symbol: str,
    prediction_timestamp: datetime,
    horizon: str,
) -> str:
    """Build a deterministic deduplication key for an independent agent prediction."""
    ts_utc = _require_tz_aware(prediction_timestamp, "prediction_timestamp").astimezone(timezone.utc)
    raw = f"{agent_id.strip()}|{agent_version.strip()}|{symbol.strip().upper()}|{ts_utc.isoformat()}|{horizon.strip()}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"pred_{symbol.strip().upper()}_{agent_id.strip()}_{horizon.strip()}_{digest}"


def make_outcome_id(prediction_id: str, horizon: str) -> str:
    """Build a deterministic deduplication key for a settled prediction outcome."""
    raw = f"{prediction_id.strip()}|{horizon.strip()}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"out_{horizon.strip()}_{digest}"


class AgentPredictionRecord(BaseModel):
    """Immutable record of a single agent's independent assessment BEFORE collaboration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default=COUNCIL_SCHEMA_VERSION)
    prediction_id: str = Field(default="")
    agent_id: str = Field(min_length=1)
    agent_version: str = Field(min_length=1)
    pillar: PillarName
    symbol: str = Field(min_length=1)
    prediction_timestamp: datetime
    data_cutoff_timestamp: datetime
    observation_date: str = Field(min_length=10, max_length=10)
    horizon: HorizonName
    direction: DirectionAssessment
    probability: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    confidence_calibration_status: str = Field(default="UNCALIBRATED")
    expected_return_pct: Optional[float] = None
    action_recommendation: Optional[str] = None
    supporting_evidence: tuple[str, ...] = Field(default_factory=tuple)
    features_and_indicators: dict[str, Any] = Field(default_factory=dict)
    market_regime: Optional[str] = None
    validity_period_minutes: Optional[int] = Field(default=None, gt=0)
    expires_at: Optional[datetime] = None
    data_references: tuple[str, ...] = Field(default_factory=tuple)
    model_or_strategy_version: str = Field(min_length=1)
    record_source: RecordSource = Field(default="LIVE_PAPER")
    session_type: Optional[str] = None
    data_version: Optional[str] = None
    independent_before_collaboration: bool = Field(default=True)
    content_hash: str = Field(default="")

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, v: str) -> str:
        s = v.strip().upper()
        if not s:
            raise ValueError("symbol must be non-empty")
        return s

    @field_validator("prediction_timestamp", "data_cutoff_timestamp")
    @classmethod
    def _check_tz(cls, v: datetime, info) -> datetime:
        return _require_tz_aware(v, info.field_name)

    @field_validator("expires_at")
    @classmethod
    def _check_expires_tz(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None:
            return _require_tz_aware(v, "expires_at")
        return v

    @model_validator(mode="after")
    def _validate_invariants_and_hash(self) -> "AgentPredictionRecord":
        if self.data_cutoff_timestamp > self.prediction_timestamp:
            raise ValueError(
                f"Look-ahead violation: data_cutoff_timestamp ({self.data_cutoff_timestamp.isoformat()}) "
                f"> prediction_timestamp ({self.prediction_timestamp.isoformat()})"
            )
        if self.expires_at is not None and self.expires_at <= self.prediction_timestamp:
            raise ValueError("expires_at must be strictly after prediction_timestamp")
        if not self.independent_before_collaboration:
            raise ValueError(
                "AgentPredictionRecord must be generated independently before collaboration "
                "(independent_before_collaboration=True)"
            )
        if not self.prediction_id:
            pid = make_prediction_id(
                self.agent_id,
                self.agent_version,
                self.symbol,
                self.prediction_timestamp,
                self.horizon,
            )
            object.__setattr__(self, "prediction_id", pid)
        if not self.content_hash:
            dump = self.model_dump(mode="json", exclude={"content_hash"})
            object.__setattr__(self, "content_hash", canonical_sha256(dump))
        return self

    def verify_content_hash(self) -> bool:
        dump = self.model_dump(mode="json", exclude={"content_hash"})
        return self.content_hash == canonical_sha256(dump)


class AgentOutcomeRecord(BaseModel):
    """Immutable settled outcome for a previously recorded AgentPredictionRecord."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default=COUNCIL_SCHEMA_VERSION)
    outcome_id: str = Field(default="")
    prediction_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    agent_version: str = Field(min_length=1)
    pillar: PillarName
    symbol: str = Field(min_length=1)
    prediction_timestamp: datetime
    horizon: HorizonName
    maturity_timestamp: datetime
    evaluated_at: datetime
    predicted_direction: DirectionAssessment
    predicted_probability: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    actual_direction: DirectionAssessment
    actual_return_pct: float
    net_return_after_costs_pct: Optional[float] = None
    mfe_pct: Optional[float] = None
    mae_pct: Optional[float] = None
    is_correct: Optional[bool] = None
    is_actionable: bool = False
    avoided_loss: bool = False
    avoided_loss_pct: Optional[float] = None
    missed_opportunity: bool = False
    missed_opportunity_pct: Optional[float] = None
    market_regime: Optional[str] = None
    data_references: tuple[str, ...] = Field(default_factory=tuple)
    council_decision_id: Optional[str] = None
    council_decision: Optional[CouncilDecisionAction] = None
    subsequent_trade_pnl_pct: Optional[float] = None
    subsequent_trade_pnl_inr: Optional[float] = None
    stop_loss_hit: Optional[bool] = None
    target_hit: Optional[bool] = None
    stop_loss_effective: Optional[bool] = None
    false_breakout: Optional[bool] = None
    failed_reversal: Optional[bool] = None
    record_source: RecordSource = Field(default="LIVE_PAPER")
    data_version: Optional[str] = None
    outcome_status: OutcomeStatus = "MATURED"
    content_hash: str = Field(default="")

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("prediction_timestamp", "maturity_timestamp", "evaluated_at")
    @classmethod
    def _check_tz(cls, v: datetime, info) -> datetime:
        return _require_tz_aware(v, info.field_name)

    @model_validator(mode="after")
    def _validate_maturity_and_hash(self) -> "AgentOutcomeRecord":
        if self.maturity_timestamp <= self.prediction_timestamp:
            raise ValueError(
                f"Look-ahead violation: maturity_timestamp ({self.maturity_timestamp.isoformat()}) "
                f"<= prediction_timestamp ({self.prediction_timestamp.isoformat()})"
            )
        if self.evaluated_at < self.maturity_timestamp:
            raise ValueError(
                f"Premature evaluation: evaluated_at ({self.evaluated_at.isoformat()}) "
                f"< maturity_timestamp ({self.maturity_timestamp.isoformat()})"
            )
        if not self.outcome_id:
            object.__setattr__(self, "outcome_id", make_outcome_id(self.prediction_id, self.horizon))
        if not self.content_hash:
            dump = self.model_dump(mode="json", exclude={"content_hash"})
            object.__setattr__(self, "content_hash", canonical_sha256(dump))
        return self

    def verify_content_hash(self) -> bool:
        dump = self.model_dump(mode="json", exclude={"content_hash"})
        return self.content_hash == canonical_sha256(dump)


class CouncilDecisionRecord(BaseModel):
    """Immutable Intelligence Council decision audit record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default=COUNCIL_SCHEMA_VERSION)
    decision_id: str = Field(default="")
    symbol: str = Field(min_length=1)
    decision_timestamp: datetime
    data_cutoff_timestamp: datetime
    horizon: HorizonName
    action: CouncilDecisionAction
    final_direction: DirectionAssessment
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    confidence_statistically_justified: bool = False
    supporting_agents: tuple[str, ...] = Field(default_factory=tuple)
    opposing_agents: tuple[str, ...] = Field(default_factory=tuple)
    abstaining_agents: tuple[str, ...] = Field(default_factory=tuple)
    disagreement_reasons: tuple[str, ...] = Field(default_factory=tuple)
    risk_assessment: str = Field(default="")
    risk_veto_applied: bool = False
    entry_conditions: tuple[str, ...] = Field(default_factory=tuple)
    invalidation_conditions: tuple[str, ...] = Field(default_factory=tuple)
    expected_holding_horizon: Optional[str] = None
    abstention_reasons: tuple[str, ...] = Field(default_factory=tuple)
    input_prediction_ids: tuple[str, ...] = Field(default_factory=tuple)
    market_regime: Optional[str] = None
    shadow_mode: bool = True
    content_hash: str = Field(default="")

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("decision_timestamp", "data_cutoff_timestamp")
    @classmethod
    def _check_tz(cls, v: datetime, info) -> datetime:
        return _require_tz_aware(v, info.field_name)

    @model_validator(mode="after")
    def _validate_and_hash(self) -> "CouncilDecisionRecord":
        if self.data_cutoff_timestamp > self.decision_timestamp:
            raise ValueError("Look-ahead violation: data_cutoff_timestamp > decision_timestamp")
        if self.risk_veto_applied and self.action == "BUY":
            raise ValueError("Risk veto violation: Council cannot output BUY when risk_veto_applied=True")
        if not self.decision_id:
            ts_utc = self.decision_timestamp.astimezone(timezone.utc).isoformat()
            raw = f"{self.symbol}|{ts_utc}|{self.horizon}|{','.join(sorted(self.input_prediction_ids))}"
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
            object.__setattr__(self, "decision_id", f"cdec_{self.symbol}_{self.horizon}_{digest}")
        if not self.content_hash:
            dump = self.model_dump(mode="json", exclude={"content_hash"})
            object.__setattr__(self, "content_hash", canonical_sha256(dump))
        return self

    def verify_content_hash(self) -> bool:
        dump = self.model_dump(mode="json", exclude={"content_hash"})
        return self.content_hash == canonical_sha256(dump)


class CandleObservationRecord(BaseModel):
    """Immutable Candle Intelligence observation for the Candle learning loop.

    Explicitly separates:
    - Independent Candle prediction (``candle_bias``)
    - Candle response to Central Agent (``candle_decision`` / ``central_response_decision``)
    - Final execution / Council decision (``final_execution_decision``)
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default=COUNCIL_SCHEMA_VERSION)
    observation_id: str = Field(default="")
    prediction_id: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    observation_timestamp: datetime
    data_cutoff_timestamp: datetime
    primary_timeframe: str = Field(default="1h")
    timeframes_available: tuple[str, ...] = Field(default_factory=tuple)
    market_session: Optional[str] = None
    candle_bias: DirectionAssessment
    candle_decision: str = Field(min_length=1)
    central_direction: Optional[DirectionAssessment] = None
    central_response_decision: Optional[str] = None
    final_execution_decision: Optional[str] = None
    council_decision_id: Optional[str] = None
    alignment_status: Optional[str] = None
    patterns: tuple[str, ...] = Field(default_factory=tuple)
    structural_events: tuple[str, ...] = Field(default_factory=tuple)
    rvol: Optional[float] = None
    vwap_position: Optional[str] = None
    vwap_distance_pct: Optional[float] = None
    ema_alignment: Optional[str] = None
    rsi_14: Optional[float] = None
    atr_pct: Optional[float] = None
    trend_15m: Optional[str] = None
    nifty_direction: Optional[DirectionAssessment] = None
    market_regime: Optional[str] = None
    above_ema_21: Optional[bool] = None
    quality_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    reference_price: Optional[float] = None
    stop_loss: Optional[float] = None
    target_price: Optional[float] = None
    risk_reward_ratio: Optional[float] = None
    record_source: RecordSource = Field(default="LIVE_PAPER")
    content_hash: str = Field(default="")

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("observation_timestamp", "data_cutoff_timestamp")
    @classmethod
    def _check_tz(cls, v: datetime, info) -> datetime:
        return _require_tz_aware(v, info.field_name)

    @model_validator(mode="after")
    def _validate_and_hash(self) -> "CandleObservationRecord":
        if self.data_cutoff_timestamp > self.observation_timestamp:
            raise ValueError("Look-ahead violation: data_cutoff_timestamp > observation_timestamp")
        if not self.observation_id:
            ts_utc = self.observation_timestamp.astimezone(timezone.utc).isoformat()
            raw = f"{self.prediction_id}|{self.symbol}|{ts_utc}|{self.primary_timeframe}"
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
            object.__setattr__(self, "observation_id", f"cobs_{self.symbol}_{digest}")
        if not self.content_hash:
            dump = self.model_dump(mode="json", exclude={"content_hash"})
            object.__setattr__(self, "content_hash", canonical_sha256(dump))
        return self

    def verify_content_hash(self) -> bool:
        dump = self.model_dump(mode="json", exclude={"content_hash"})
        return self.content_hash == canonical_sha256(dump)
