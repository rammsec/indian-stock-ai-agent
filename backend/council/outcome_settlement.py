"""Multi-horizon outcome settlement engine for the Unified Agent Performance Ledger.

Settles independent ``AgentPredictionRecord`` entries against realized market prices
for daily horizons (``1D``, ``3D``, ``5D``, ``10D``) and intraday candle horizons
(``INTRADAY_BAR``, ``INTRADAY_SESSION``).

Safeguards:
- Strict look-ahead prevention: entry is taken at the FIRST bar strictly AFTER
  ``prediction_timestamp`` (``open[t+1]`` for daily sessions, next bar open for intraday).
- Maturity enforcement: a prediction is NOT settled if fewer than ``H`` future trading
  sessions exist or if ``evaluated_at < maturity_timestamp``.
- Duplicate prevention: already-settled ``(prediction_id, horizon)`` records in
  ``UnifiedPerformanceLedger`` are skipped without re-evaluation or mutation.
- Cost realism: reuses ``backend.prediction.cost_model.estimate_indian_roundtrip_cost``
  so directional returns are evaluated net of Indian statutory & slippage friction.
"""
from __future__ import annotations

from datetime import datetime, time
from typing import Any, Optional
from zoneinfo import ZoneInfo

import pandas as pd

from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.schemas import (
    AgentOutcomeRecord,
    AgentPredictionRecord,
    CouncilDecisionRecord,
    DirectionAssessment,
    HorizonName,
    make_outcome_id,
)
from backend.prediction.cost_model import estimate_indian_roundtrip_cost

IST = ZoneInfo("Asia/Kolkata")

DAILY_HORIZON_SESSIONS: dict[str, int] = {
    "1D": 1,
    "3D": 3,
    "5D": 5,
    "10D": 10,
}

ABSTENTION_ACTIONS = frozenset({"WAIT", "NO_TRADE", "NO TRADE", "REJECT", "CONTRADICT_CENTRAL", "CANCEL_SETUP", "HOLD"})


def _classify_actual_direction(return_pct: float, neutral_band_pct: float = 0.15) -> DirectionAssessment:
    if return_pct > neutral_band_pct:
        return "BULLISH"
    if return_pct < -neutral_band_pct:
        return "BEARISH"
    return "NEUTRAL"


def _compute_directional_excursions(
    direction: DirectionAssessment,
    entry_price: float,
    highs: pd.Series,
    lows: pd.Series,
) -> tuple[float, float]:
    """Compute MFE% (favourable, >=0 or signed) and MAE% (adverse, <=0) over the window."""
    max_high = float(highs.max())
    min_low = float(lows.min())
    up_pct = ((max_high / entry_price) - 1.0) * 100.0
    down_pct = ((min_low / entry_price) - 1.0) * 100.0

    if direction == "BEARISH":
        # For a bearish call, price drop is favourable (+MFE) and price rise is adverse (-MAE)
        mfe_pct = -down_pct
        mae_pct = -up_pct
    else:
        # BULLISH or NEUTRAL reference (long-only perspective for neutral/abstention)
        mfe_pct = up_pct
        mae_pct = down_pct
    return round(mfe_pct, 4), round(mae_pct, 4)


def _evaluate_abstention_value(
    pred: AgentPredictionRecord,
    raw_return_pct: float,
    net_long_return_pct: float,
    *,
    avoided_loss_threshold_pct: float = 0.50,
    missed_opp_threshold_pct: float = 1.00,
) -> tuple[bool, Optional[float], bool, Optional[float]]:
    """Evaluate whether a WAIT / NO_TRADE / REJECT / NEUTRAL call avoided a loss or missed a gain."""
    action_upper = str(pred.action_recommendation or "").strip().upper()
    is_abstention = pred.direction == "NEUTRAL" or action_upper in ABSTENTION_ACTIONS
    if not is_abstention:
        return False, None, False, None

    avoided_loss = raw_return_pct <= -abs(avoided_loss_threshold_pct)
    avoided_loss_pct = round(abs(raw_return_pct), 4) if avoided_loss else None

    missed_opp = net_long_return_pct >= abs(missed_opp_threshold_pct)
    missed_opp_pct = round(net_long_return_pct, 4) if missed_opp else None
    return avoided_loss, avoided_loss_pct, missed_opp, missed_opp_pct


def _grade_prediction(
    pred: AgentPredictionRecord,
    raw_return_pct: float,
    roundtrip_cost_pct: float,
    *,
    neutral_band_pct: float = 0.15,
    avoided_loss_threshold_pct: float = 0.50,
    missed_opp_threshold_pct: float = 1.00,
) -> dict[str, Any]:
    actual_dir = _classify_actual_direction(raw_return_pct, neutral_band_pct=neutral_band_pct)
    action_upper = str(pred.action_recommendation or "").strip().upper()
    is_abstention = pred.direction == "NEUTRAL" or action_upper in ABSTENTION_ACTIONS

    if pred.direction == "BULLISH":
        signed_return_pct = raw_return_pct
        net_return_pct = raw_return_pct - roundtrip_cost_pct
        is_correct: Optional[bool] = raw_return_pct > 0.0
        is_actionable = not is_abstention
    elif pred.direction == "BEARISH":
        signed_return_pct = -raw_return_pct
        net_return_pct = (-raw_return_pct) - roundtrip_cost_pct
        is_correct = raw_return_pct < 0.0
        is_actionable = not is_abstention
    else:
        signed_return_pct = raw_return_pct
        net_return_pct = None
        is_correct = None
        is_actionable = False

    net_long_return_pct = raw_return_pct - roundtrip_cost_pct
    avoided_loss, avoided_loss_pct, missed_opp, missed_opp_pct = _evaluate_abstention_value(
        pred,
        raw_return_pct,
        net_long_return_pct,
        avoided_loss_threshold_pct=avoided_loss_threshold_pct,
        missed_opp_threshold_pct=missed_opp_threshold_pct,
    )

    return {
        "actual_direction": actual_dir,
        "actual_return_pct": round(raw_return_pct, 4),
        "signed_return_pct": round(signed_return_pct, 4),
        "net_return_after_costs_pct": round(net_return_pct, 4) if net_return_pct is not None else None,
        "is_correct": is_correct,
        "is_actionable": is_actionable,
        "avoided_loss": avoided_loss,
        "avoided_loss_pct": avoided_loss_pct,
        "missed_opportunity": missed_opp,
        "missed_opportunity_pct": missed_opp_pct,
    }


_BREAKOUT_TOKENS = frozenset(
    {
        "BREAKOUT_HIGH",
        "BREAKDOWN_LOW",
        "BULLISH_BREAKOUT",
        "BEARISH_BREAKDOWN",
        "ORB_BULLISH_BREAKOUT",
        "ORB_BEARISH_BREAKDOWN",
        "BULL_FLAG_BREAKOUT",
        "BEAR_FLAG_BREAKDOWN",
        "TRIANGLE_BREAKOUT",
        "TRIANGLE_BREAKDOWN",
    }
)
_REVERSAL_TOKENS = frozenset(
    {
        "HAMMER",
        "SHOOTING_STAR",
        "BULLISH_ENGULFING",
        "BEARISH_ENGULFING",
        "BULLISH_PIN_BAR",
        "BEARISH_PIN_BAR",
        "BULLISH_REVERSAL",
        "BEARISH_REVERSAL",
        "VWAP_RECLAIM",
        "VWAP_REJECTION",
    }
)


def _evaluate_candle_trade_diagnostics(
    pred: AgentPredictionRecord,
    window: pd.DataFrame,
    is_correct: Optional[bool],
) -> dict[str, Optional[bool]]:
    """Compute stop-loss hit/effectiveness, target hit, false breakout, and failed reversal."""
    feats = pred.features_and_indicators or {}
    sl = feats.get("stop_loss")
    tp = feats.get("target_price")
    highs = window["high"].astype(float)
    lows = window["low"].astype(float)
    max_high = float(highs.max())
    min_low = float(lows.min())
    exit_close = float(window.iloc[-1]["close"])

    sl_hit: Optional[bool] = None
    tp_hit: Optional[bool] = None
    sl_effective: Optional[bool] = None

    if isinstance(sl, (int, float)) and not isinstance(sl, bool) and float(sl) > 0:
        sl_f = float(sl)
        if pred.direction == "BULLISH":
            sl_hit = min_low <= sl_f
            if sl_hit:
                # Stop-loss was effective if close or further low stayed below stop
                sl_effective = exit_close < sl_f
        elif pred.direction == "BEARISH":
            sl_hit = max_high >= sl_f
            if sl_hit:
                sl_effective = exit_close > sl_f

    if isinstance(tp, (int, float)) and not isinstance(tp, bool) and float(tp) > 0:
        tp_f = float(tp)
        if pred.direction == "BULLISH":
            tp_hit = max_high >= tp_f
        elif pred.direction == "BEARISH":
            tp_hit = min_low <= tp_f

    tags = set()
    for key in ("patterns", "structural_events"):
        vals = feats.get(key)
        if isinstance(vals, (list, tuple)):
            tags.update(str(v).upper() for v in vals)

    false_breakout: Optional[bool] = None
    if tags & _BREAKOUT_TOKENS and is_correct is not None:
        false_breakout = (is_correct is False) or (sl_hit is True)

    failed_reversal: Optional[bool] = None
    if tags & _REVERSAL_TOKENS and is_correct is not None:
        failed_reversal = (is_correct is False) or (sl_hit is True)

    return {
        "stop_loss_hit": sl_hit,
        "target_hit": tp_hit,
        "stop_loss_effective": sl_effective,
        "false_breakout": false_breakout,
        "failed_reversal": failed_reversal,
    }


def settle_daily_predictions(
    ledger: UnifiedPerformanceLedger,
    equities_df: pd.DataFrame,
    *,
    evaluated_at: Optional[datetime] = None,
    horizons: tuple[HorizonName, ...] = ("1D", "3D", "5D", "10D"),
    cost_mode: str = "delivery",
    council_decisions_by_pred: Optional[dict[str, CouncilDecisionRecord]] = None,
    data_references: tuple[str, ...] = ("data/processed/equities_daily.parquet",),
) -> list[AgentOutcomeRecord]:
    """Settle matured daily-horizon predictions in ``ledger`` using ``equities_df``.

    Expected ``equities_df`` columns: ``symbol``, ``observation_date``, ``open``,
    ``high``, ``low``, ``close`` (optional: ``adj_close``).
    """
    eval_ts = evaluated_at or datetime.now(IST)
    if eval_ts.tzinfo is None:
        raise ValueError("evaluated_at must be timezone-aware")

    if equities_df is None or equities_df.empty:
        return []

    df = equities_df.copy()
    df["symbol"] = df["symbol"].astype(str).str.strip().str.upper()
    df["observation_date"] = df["observation_date"].astype(str).str.slice(0, 10)
    df = df.sort_values(["symbol", "observation_date"]).drop_duplicates(
        subset=["symbol", "observation_date"], keep="last"
    )
    by_symbol = {sym: grp.reset_index(drop=True) for sym, grp in df.groupby("symbol")}

    roundtrip_cost_pct = estimate_indian_roundtrip_cost(mode=cost_mode).total_roundtrip_pct
    allowed_horizons = {h for h in horizons if h in DAILY_HORIZON_SESSIONS}
    decision_map = council_decisions_by_pred or {}

    settled: list[AgentOutcomeRecord] = []
    for pred in ledger.list_predictions():
        if pred.horizon not in allowed_horizons:
            continue
        out_id = make_outcome_id(pred.prediction_id, pred.horizon)
        if ledger.get_outcome(out_id) is not None:
            continue  # Prevent duplicate evaluation

        sym_df = by_symbol.get(pred.symbol)
        if sym_df is None or sym_df.empty:
            continue

        # Strictly after prediction's observation_date (no look-ahead!)
        future = sym_df[sym_df["observation_date"] > pred.observation_date].reset_index(drop=True)
        n_sessions = DAILY_HORIZON_SESSIONS[pred.horizon]
        if len(future) < n_sessions:
            continue  # Not yet matured

        window = future.iloc[:n_sessions]
        maturity_date_str = str(window.iloc[-1]["observation_date"])
        maturity_ts = datetime.combine(
            datetime.fromisoformat(maturity_date_str).date(),
            time(15, 30),
            tzinfo=IST,
        )
        if maturity_ts <= pred.prediction_timestamp or eval_ts < maturity_ts:
            continue  # Cannot evaluate before maturity

        entry_open = float(window.iloc[0]["open"])
        exit_close = float(window.iloc[-1]["close"])
        if entry_open <= 0.0 or exit_close <= 0.0 or pd.isna(entry_open) or pd.isna(exit_close):
            continue

        # Corporate-action adjustment when adj_close is available
        adj_factor = 1.0
        if "adj_close" in window.columns:
            c0, a0 = window.iloc[0]["close"], window.iloc[0]["adj_close"]
            c1, a1 = window.iloc[-1]["close"], window.iloc[-1]["adj_close"]
            if all(pd.notna(v) and float(v) > 0 for v in (c0, a0, c1, a1)):
                adj_factor = (float(a1) / float(c1)) / (float(a0) / float(c0))

        raw_return_pct = ((exit_close * adj_factor / entry_open) - 1.0) * 100.0
        mfe_pct, mae_pct = _compute_directional_excursions(
            pred.direction, entry_open, window["high"].astype(float), window["low"].astype(float)
        )
        graded = _grade_prediction(pred, raw_return_pct, roundtrip_cost_pct)
        diag = _evaluate_candle_trade_diagnostics(pred, window, graded["is_correct"])

        cdec = decision_map.get(pred.prediction_id)
        outcome = AgentOutcomeRecord(
            prediction_id=pred.prediction_id,
            agent_id=pred.agent_id,
            agent_version=pred.agent_version,
            pillar=pred.pillar,
            symbol=pred.symbol,
            prediction_timestamp=pred.prediction_timestamp,
            horizon=pred.horizon,
            maturity_timestamp=maturity_ts,
            evaluated_at=eval_ts,
            predicted_direction=pred.direction,
            predicted_probability=pred.probability,
            actual_direction=graded["actual_direction"],
            actual_return_pct=graded["actual_return_pct"],
            net_return_after_costs_pct=graded["net_return_after_costs_pct"],
            mfe_pct=mfe_pct,
            mae_pct=mae_pct,
            is_correct=graded["is_correct"],
            is_actionable=graded["is_actionable"],
            avoided_loss=graded["avoided_loss"],
            avoided_loss_pct=graded["avoided_loss_pct"],
            missed_opportunity=graded["missed_opportunity"],
            missed_opportunity_pct=graded["missed_opportunity_pct"],
            market_regime=pred.market_regime,
            data_references=data_references,
            council_decision_id=cdec.decision_id if cdec else None,
            council_decision=cdec.action if cdec else None,
            stop_loss_hit=diag["stop_loss_hit"],
            target_hit=diag["target_hit"],
            stop_loss_effective=diag["stop_loss_effective"],
            false_breakout=diag["false_breakout"],
            failed_reversal=diag["failed_reversal"],
            record_source=pred.record_source,
            data_version=pred.data_version,
            outcome_status="MATURED",
        )
        stored, inserted = ledger.record_outcome(outcome, sync_parquet=False)
        if inserted:
            settled.append(stored)

    if settled:
        ledger._outcomes.sync_parquet()
    return settled


def settle_intraday_prediction(
    ledger: UnifiedPerformanceLedger,
    prediction: AgentPredictionRecord,
    forward_bars: pd.DataFrame,
    *,
    evaluated_at: Optional[datetime] = None,
    forward_bar_count: int = 3,
    council_decision: Optional[CouncilDecisionRecord] = None,
    data_references: tuple[str, ...] = ("intraday_bars",),
) -> Optional[AgentOutcomeRecord]:
    """Settle a single intraday prediction over ``forward_bar_count`` future candles.

    ``forward_bars`` must contain tz-aware ``timestamp`` (or DatetimeIndex) and
    ``open``, ``high``, ``low``, ``close`` columns. Only bars strictly AFTER
    ``prediction.prediction_timestamp`` are used.
    """
    eval_ts = evaluated_at or datetime.now(IST)
    if eval_ts.tzinfo is None:
        raise ValueError("evaluated_at must be timezone-aware")

    out_id = make_outcome_id(prediction.prediction_id, prediction.horizon)
    if ledger.get_outcome(out_id) is not None:
        return None

    if forward_bars is None or forward_bars.empty:
        return None

    bars = forward_bars.copy()
    if "timestamp" in bars.columns:
        ts_series = pd.to_datetime(bars["timestamp"])
    else:
        ts_series = pd.to_datetime(bars.index)
    if ts_series.dt.tz is None:
        raise ValueError("forward_bars timestamps must be timezone-aware")

    bars = bars.assign(_ts=ts_series)
    future = bars[bars["_ts"] > prediction.prediction_timestamp].sort_values("_ts").reset_index(drop=True)
    if len(future) < forward_bar_count:
        return None

    window = future.iloc[:forward_bar_count]
    maturity_ts = window.iloc[-1]["_ts"].to_pydatetime()
    if eval_ts < maturity_ts:
        return None

    entry_open = float(window.iloc[0]["open"])
    exit_close = float(window.iloc[-1]["close"])
    if entry_open <= 0.0 or exit_close <= 0.0:
        return None

    roundtrip_cost_pct = estimate_indian_roundtrip_cost(mode="intraday").total_roundtrip_pct
    raw_return_pct = ((exit_close / entry_open) - 1.0) * 100.0
    mfe_pct, mae_pct = _compute_directional_excursions(
        prediction.direction, entry_open, window["high"].astype(float), window["low"].astype(float)
    )
    graded = _grade_prediction(
        prediction,
        raw_return_pct,
        roundtrip_cost_pct,
        neutral_band_pct=0.08,
        avoided_loss_threshold_pct=0.25,
        missed_opp_threshold_pct=0.50,
    )
    diag = _evaluate_candle_trade_diagnostics(prediction, window, graded["is_correct"])

    outcome = AgentOutcomeRecord(
        prediction_id=prediction.prediction_id,
        agent_id=prediction.agent_id,
        agent_version=prediction.agent_version,
        pillar=prediction.pillar,
        symbol=prediction.symbol,
        prediction_timestamp=prediction.prediction_timestamp,
        horizon=prediction.horizon,
        maturity_timestamp=maturity_ts,
        evaluated_at=eval_ts,
        predicted_direction=prediction.direction,
        predicted_probability=prediction.probability,
        actual_direction=graded["actual_direction"],
        actual_return_pct=graded["actual_return_pct"],
        net_return_after_costs_pct=graded["net_return_after_costs_pct"],
        mfe_pct=mfe_pct,
        mae_pct=mae_pct,
        is_correct=graded["is_correct"],
        is_actionable=graded["is_actionable"],
        avoided_loss=graded["avoided_loss"],
        avoided_loss_pct=graded["avoided_loss_pct"],
        missed_opportunity=graded["missed_opportunity"],
        missed_opportunity_pct=graded["missed_opportunity_pct"],
        market_regime=prediction.market_regime,
        data_references=data_references,
        council_decision_id=council_decision.decision_id if council_decision else None,
        council_decision=council_decision.action if council_decision else None,
        stop_loss_hit=diag["stop_loss_hit"],
        target_hit=diag["target_hit"],
        stop_loss_effective=diag["stop_loss_effective"],
        false_breakout=diag["false_breakout"],
        failed_reversal=diag["failed_reversal"],
        record_source=prediction.record_source,
        data_version=prediction.data_version,
        outcome_status="MATURED",
    )
    stored, inserted = ledger.record_outcome(outcome, sync_parquet=True)
    return stored if inserted else None
