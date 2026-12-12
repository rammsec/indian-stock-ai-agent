"""BharatAlpha Multi-Agent Intelligence Council & Unified Performance Ledger.

Additive package unifying existing BharatAlpha agents across ``backend/`` and
``trader/`` via read-only adapters, an immutable append-only performance ledger,
shared outcome evaluation, shadow-mode Intelligence Council, 3-layer memory,
dashboard reporting, and walk-forward validated adaptive weighting.
"""
from backend.council.adapters import (
    adapt_candle_timing_assessment,
    adapt_central_directional_hypothesis,
    adapt_deterministic_risk_from_evidence,
    adapt_execution_from_evidence,
    adapt_intraday_market_message,
    adapt_market_intelligence_from_evidence,
    adapt_microstructure_message,
    adapt_phase6_risk_assessment,
    adapt_quant_prediction_payload,
    collect_and_record_from_evidence,
)
from backend.council.candle_learning import (
    CandleIntelligenceLearningLoop,
    bucket_ema_position,
    bucket_rvol,
    classify_central_alignment,
)
from backend.council.council import (
    ALL_PILLARS,
    BharatAlphaIntelligenceCouncil,
    CouncilDeliberationResult,
    DebateCase,
    run_shadow_council_replay,
)
from backend.council.learning_engine import (
    AgentMetricsSummary,
    SharedLearningEngine,
    classify_agent_profiles,
    compute_brier_score,
    compute_calibration_ece,
    compute_metrics_for_outcomes,
    compute_roc_auc,
    evaluate_agreement_vs_disagreement,
    wilson_confidence_interval,
)
from backend.council.ledger import (
    ImmutableRecordConflictError,
    LedgerIntegrityError,
    OutcomeReferenceError,
    UnifiedPerformanceLedger,
)
from backend.council.memory import (
    CollectiveMemoryStore,
    InteractionMemoryEntry,
    StrategyMemoryEntry,
)
from backend.council.outcome_settlement import (
    DAILY_HORIZON_SESSIONS,
    settle_daily_predictions,
    settle_intraday_prediction,
)
from backend.council.reporting import IntelligenceReportBuilder
from backend.council.schemas import (
    COUNCIL_SCHEMA_VERSION,
    AgentOutcomeRecord,
    AgentPredictionRecord,
    CandleObservationRecord,
    CouncilDecisionAction,
    CouncilDecisionRecord,
    DirectionAssessment,
    HorizonName,
    OutcomeStatus,
    PillarName,
    canonical_sha256,
    make_outcome_id,
    make_prediction_id,
)
from backend.council.weighting import (
    AdaptiveWeightOptimizer,
    WeightConfig,
    WeightConfigRegistry,
)

__all__ = [
    "ALL_PILLARS",
    "COUNCIL_SCHEMA_VERSION",
    "DAILY_HORIZON_SESSIONS",
    "AdaptiveWeightOptimizer",
    "AgentMetricsSummary",
    "AgentOutcomeRecord",
    "AgentPredictionRecord",
    "BharatAlphaIntelligenceCouncil",
    "CandleIntelligenceLearningLoop",
    "CandleObservationRecord",
    "CollectiveMemoryStore",
    "CouncilDecisionAction",
    "CouncilDecisionRecord",
    "CouncilDeliberationResult",
    "DebateCase",
    "DirectionAssessment",
    "HorizonName",
    "ImmutableRecordConflictError",
    "IntelligenceReportBuilder",
    "InteractionMemoryEntry",
    "LedgerIntegrityError",
    "OutcomeReferenceError",
    "OutcomeStatus",
    "PillarName",
    "SharedLearningEngine",
    "StrategyMemoryEntry",
    "UnifiedPerformanceLedger",
    "WeightConfig",
    "WeightConfigRegistry",
    "adapt_candle_timing_assessment",
    "adapt_central_directional_hypothesis",
    "adapt_deterministic_risk_from_evidence",
    "adapt_execution_from_evidence",
    "adapt_intraday_market_message",
    "adapt_market_intelligence_from_evidence",
    "adapt_microstructure_message",
    "adapt_phase6_risk_assessment",
    "adapt_quant_prediction_payload",
    "bucket_ema_position",
    "bucket_rvol",
    "canonical_sha256",
    "classify_agent_profiles",
    "classify_central_alignment",
    "collect_and_record_from_evidence",
    "compute_brier_score",
    "compute_calibration_ece",
    "compute_metrics_for_outcomes",
    "compute_roc_auc",
    "evaluate_agreement_vs_disagreement",
    "make_outcome_id",
    "make_prediction_id",
    "run_shadow_council_replay",
    "settle_daily_predictions",
    "settle_intraday_prediction",
    "wilson_confidence_interval",
]
