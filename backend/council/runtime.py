"""Production runtime wiring, fault-tolerant bridge wrapper, and learning health checks.

Guarantees:
1. Real paper-feed, monitoring, and forward-soak sessions instantiate and wire
   ``CandleLedgerBridge`` cleanly without manual boilerplate.
2. Any failure in the learning subsystem is logged with actionable diagnostics and
   isolated inside ``SafeCandleBridgeWrapper`` — it can NEVER crash a session or
   bypass ``MandatoryExecutionGate``, ``DeterministicRiskEngine``, or Human Authority.
3. ``run_learning_health_check`` verifies ledger init, SHA-256 hash chains,
   prediction & observation recording, duplicate/immutability protection, and
   settlement availability.
"""
from __future__ import annotations

import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from backend.council.candle_bridge import BridgedEvaluationRecords, CandleLedgerBridge
from backend.council.council import BharatAlphaIntelligenceCouncil
from backend.council.ledger import ImmutableRecordConflictError, UnifiedPerformanceLedger
from backend.council.schemas import (
    AgentPredictionRecord,
    CandleObservationRecord,
    DirectionAssessment,
    HorizonName,
)

IST = ZoneInfo("Asia/Kolkata")
logger = logging.getLogger("bharatalpha.council.runtime")


class SafeCandleBridgeWrapper:
    """Fault-isolated wrapper around ``CandleLedgerBridge`` for production paper sessions."""

    def __init__(self, bridge: CandleLedgerBridge, *, council_dir: Path) -> None:
        self._bridge = bridge
        self.council_dir = council_dir
        self.enabled: bool = True
        self.error_count: int = 0
        self.last_error: Optional[str] = None
        self.recorded_predictions_count: int = 0
        self.recorded_evaluations_count: int = 0

    @property
    def ledger(self) -> UnifiedPerformanceLedger:
        return self._bridge.ledger

    def make_pre_central_hook(
        self,
        *,
        horizon: Optional[HorizonName] = None,
        market_regime: Optional[str] = None,
        nifty_direction: Optional[DirectionAssessment] = None,
        record_source: Optional[str] = None,
        session_type: Optional[str] = None,
    ):
        inner = self._bridge.make_pre_central_hook(
            horizon=horizon,
            market_regime=market_regime,
            nifty_direction=nifty_direction,
            record_source=record_source,
            session_type=session_type,
            record_observation=False,
        )

        def _safe_hook(report: Any) -> None:
            try:
                inner(report)
                self.recorded_predictions_count += 1
            except Exception as exc:
                self.error_count += 1
                self.last_error = f"pre_central_hook failed: {type(exc).__name__}: {exc}"
                logger.error("Candle learning pre-central hook error (isolated): %s", self.last_error)

        return _safe_hook

    def record_session_evaluation(self, **kwargs: Any) -> Optional[BridgedEvaluationRecords]:
        try:
            res = self._bridge.record_session_evaluation(**kwargs)
            self.recorded_evaluations_count += 1
            return res
        except Exception as exc:
            self.error_count += 1
            self.last_error = f"record_session_evaluation failed: {type(exc).__name__}: {exc}"
            logger.error("Candle learning session recording error (isolated): %s", self.last_error)
            return None

    def diagnostics(self) -> dict[str, Any]:
        return {
            "learning_enabled": self.enabled,
            "council_dir": str(self.council_dir),
            "default_record_source": self._bridge.default_record_source,
            "default_session_type": self._bridge.default_session_type,
            "recorded_predictions_count": self.recorded_predictions_count,
            "recorded_evaluations_count": self.recorded_evaluations_count,
            "error_count": self.error_count,
            "last_error": self.last_error,
        }


def build_runtime_candle_bridge(
    council_dir: str | Path,
    *,
    default_horizon: HorizonName = "INTRADAY_BAR",
    record_source: str = "LIVE_PAPER",
    session_type: Optional[str] = None,
    recover_truncated_tail: bool = True,
) -> tuple[Optional[SafeCandleBridgeWrapper], dict[str, Any]]:
    """Build a fault-isolated ``SafeCandleBridgeWrapper`` and startup diagnostics dict.

    Never raises: if ledger initialization fails (e.g. corrupt disk or permission error),
    returns ``(None, diagnostics)`` with ``learning_enabled=False`` and actionable error.
    """
    cdir = Path(council_dir)
    try:
        ledger = UnifiedPerformanceLedger(
            cdir / "ledger",
            recover_truncated_tail=recover_truncated_tail,
        )
        chain = ledger.verify_all_chains()
        council = BharatAlphaIntelligenceCouncil(ledger, shadow_mode=True)
        bridge = CandleLedgerBridge(
            ledger,
            council=council,
            default_horizon=default_horizon,
            default_record_source=record_source,
            default_session_type=session_type,
        )
        wrapper = SafeCandleBridgeWrapper(bridge, council_dir=cdir)
        diag = {
            **wrapper.diagnostics(),
            "ledger_integrity_valid": chain["all_valid"],
            "recovered_truncated_tails": chain.get("recovered_truncated_tails", 0),
            "startup_status": "ENABLED",
        }
        return wrapper, diag
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
        logger.error("Failed to initialize Candle learning bridge at %s (trading continues safely): %s", cdir, err)
        return None, {
            "learning_enabled": False,
            "council_dir": str(cdir),
            "startup_status": "DEGRADED_DISABLED",
            "error": err,
        }


def resolve_default_council_dir(explicit_dir: str | Path | None = None) -> Optional[Path]:
    """Resolve council directory from explicit argument or ``BHARATALPHA_COUNCIL_DIR`` env var."""
    if explicit_dir is not None:
        return Path(explicit_dir)
    env_dir = os.environ.get("BHARATALPHA_COUNCIL_DIR", "").strip()
    return Path(env_dir) if env_dir else None


def run_learning_health_check(
    council_dir: str | Path,
    *,
    equities_parquet: str | Path = "data/processed/equities_daily.parquet",
    intraday_dir: str | Path = "data/intraday",
) -> dict[str, Any]:
    """Run 6-point operational health check without polluting production ledger streams."""
    cdir = Path(council_dir)
    checks: dict[str, dict[str, Any]] = {}

    # 1 & 2. Production ledger init & hash-chain integrity
    try:
        ledger = UnifiedPerformanceLedger(cdir / "ledger", recover_truncated_tail=False)
        chain = ledger.verify_all_chains()
        lifecycle = ledger.get_lifecycle_summary()
        checks["ledger_initialisation"] = {"passed": True, "lifecycle": lifecycle}
        checks["hash_chain_integrity"] = {"passed": bool(chain["all_valid"]), "streams": chain["streams"]}
    except Exception as exc:
        checks["ledger_initialisation"] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}
        checks["hash_chain_integrity"] = {"passed": False, "error": "Skipped due to ledger init failure"}

    # 3, 4, 5. Isolated probe for prediction recording, observation recording, duplicate/immutability protection
    try:
        with tempfile.TemporaryDirectory(prefix="bharatalpha_health_") as tmp:
            probe_ledger = UnifiedPerformanceLedger(Path(tmp) / "ledger")
            now_ist = datetime.now(IST)
            probe_pred = AgentPredictionRecord(
                agent_id="candle_timing_agent",
                agent_version="1.0.0",
                pillar="PRICE_ACTION",
                symbol="HEALTHPROBE",
                prediction_timestamp=now_ist,
                data_cutoff_timestamp=now_ist,
                observation_date=now_ist.date().isoformat(),
                horizon="INTRADAY_BAR",
                direction="BULLISH",
                record_source="SYNTHETIC_BASELINE",
                model_or_strategy_version="health_probe:1.0.0",
            )
            _, ins1 = probe_ledger.record_prediction(probe_pred)
            checks["prediction_recording"] = {"passed": bool(ins1)}

            probe_obs = CandleObservationRecord(
                prediction_id=probe_pred.prediction_id,
                symbol="HEALTHPROBE",
                observation_timestamp=now_ist,
                data_cutoff_timestamp=now_ist,
                candle_bias="BULLISH",
                candle_decision="ENTER_NOW",
                record_source="SYNTHETIC_BASELINE",
            )
            _, obs_ins = probe_ledger.record_candle_observation(probe_obs)
            checks["observation_recording"] = {"passed": bool(obs_ins)}

            _, ins2 = probe_ledger.record_prediction(probe_pred)
            mutated = AgentPredictionRecord(
                prediction_id=probe_pred.prediction_id,
                agent_id="candle_timing_agent",
                agent_version="1.0.0",
                pillar="PRICE_ACTION",
                symbol="HEALTHPROBE",
                prediction_timestamp=now_ist,
                data_cutoff_timestamp=now_ist,
                observation_date=now_ist.date().isoformat(),
                horizon="INTRADAY_BAR",
                direction="BEARISH",
                record_source="SYNTHETIC_BASELINE",
                model_or_strategy_version="health_probe:1.0.0",
            )
            conflict_blocked = False
            try:
                probe_ledger.record_prediction(mutated)
            except ImmutableRecordConflictError:
                conflict_blocked = True
            checks["duplicate_protection"] = {
                "passed": (ins2 is False) and conflict_blocked,
                "idempotent_resubmit": (ins2 is False),
                "immutable_conflict_blocked": conflict_blocked,
            }
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
        checks.setdefault("prediction_recording", {"passed": False, "error": err})
        checks.setdefault("observation_recording", {"passed": False, "error": err})
        checks.setdefault("duplicate_protection", {"passed": False, "error": err})

    # 6. Settlement availability
    eq_exists = Path(equities_parquet).is_file()
    intraday_parquets = sorted(Path(intraday_dir).glob("*_1h.parquet")) if Path(intraday_dir).is_dir() else []
    checks["settlement_availability"] = {
        "passed": eq_exists or len(intraday_parquets) > 0,
        "equities_daily_available": eq_exists,
        "intraday_1h_archives_count": len(intraday_parquets),
    }

    overall = all(c.get("passed", False) for c in checks.values())
    return {
        "checked_at": datetime.now(IST).isoformat(),
        "council_dir": str(cdir),
        "healthy": overall,
        "checks": checks,
    }
