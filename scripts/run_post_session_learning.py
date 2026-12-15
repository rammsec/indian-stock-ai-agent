#!/usr/bin/env python3
"""BharatAlpha Post-Session AI/ML Learning & Outcome Feedback Engine.

Runs automatically at the end of every live paper-trading session (`TRADING_MODE=PAPER`,
`LIVE_ORDERS_ENABLED=false`) to turn every live Upstox paper trade into structured
learning evidence:

1. Ingests completed paper trades from `<soak_dir>/<YYYY-MM-DD>/live_paper_state.json`
   into BharatAlpha's immutable `UnifiedPerformanceLedger` (`<soak_dir>/council_learning_ledger/`).
2. Evaluates `models/setup_scorer_1m.json` live ML win-probability calibration (Brier score,
   win rate by probability bucket, and sample-size readiness for walk-forward recalibration).
3. Tracks per-symbol, per-side (LONG vs SHORT), and exit-reason performance.
4. Cross-checks each trade's side against the daily ML/News directional prediction in
   `data/predictions/latest_predictions.json` (when available) to measure whether
   Daily-AI/News-aligned trades outperform counter-bias trades.
5. Writes `<soak_dir>/learning_digest.json` and `<soak_dir>/LEARNING_REPORT.md`
   (automatically published to `telemetry/yoga7i-status` by `publish_soak_status.py`).

HARD SAFETY INVARIANTS:
- Strictly PAPER / READ-ONLY (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`).
- Never auto-mutates live model weights or risk limits on small noisy samples;
  accumulates verified live outcomes until the walk-forward recalibration gate is met.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trader.config import IST_TZ
from trader.data.upstox.safety import LIVE_ORDERS_ENABLED, TRADING_MODE, assert_upstox_paper_only

MIN_SAMPLES_FOR_RECALIBRATION = 25


def _safe_load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists() or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _parse_ist_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
        return dt.replace(tzinfo=IST_TZ) if dt.tzinfo is None else dt.astimezone(IST_TZ)
    except ValueError:
        return None


def _load_daily_ai_bias_map(predictions_path: Path | None) -> dict[str, str]:
    """Load symbol -> BULLISH/BEARISH/NEUTRAL from data/predictions/latest_predictions.json."""
    if predictions_path is None:
        return {}
    payload = _safe_load_json(predictions_path)
    if not payload:
        return {}
    bias_map: dict[str, str] = {}
    items = payload.get("predictions") or payload.get("stocks") or []
    if isinstance(items, dict):
        items = [{"symbol": k, **(v if isinstance(v, dict) else {})} for k, v in items.items()]
    for row in items:
        if not isinstance(row, dict):
            continue
        sym = str(row.get("symbol") or row.get("ticker") or "").strip().upper().removesuffix(".NS")
        if not sym:
            continue
        raw_dir = str(
            row.get("direction")
            or row.get("signal")
            or row.get("bias")
            or row.get("predicted_direction")
            or ""
        ).strip().upper()
        if raw_dir in ("BULLISH", "BUY", "UP", "LONG", "POSITIVE"):
            bias_map[sym] = "BULLISH"
        elif raw_dir in ("BEARISH", "SELL", "DOWN", "SHORT", "NEGATIVE"):
            bias_map[sym] = "BEARISH"
        else:
            prob_up = row.get("prob_up") or row.get("up_probability")
            if isinstance(prob_up, (int, float)):
                if prob_up >= 0.55:
                    bias_map[sym] = "BULLISH"
                elif prob_up <= 0.45:
                    bias_map[sym] = "BEARISH"
                else:
                    bias_map[sym] = "NEUTRAL"
    return bias_map


def _summarize_trade_group(trades: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "trades": 0,
            "wins": 0,
            "win_rate_pct": 0.0,
            "net_pnl_inr": 0.0,
            "avg_pnl_inr": 0.0,
            "profit_factor": 0.0,
        }
    wins = sum(1 for t in trades if float(t.get("net_pnl_inr") or 0.0) > 0.0)
    gross_profit = sum(max(0.0, float(t.get("net_pnl_inr") or 0.0)) for t in trades)
    gross_loss = sum(abs(min(0.0, float(t.get("net_pnl_inr") or 0.0))) for t in trades)
    net_pnl = sum(float(t.get("net_pnl_inr") or 0.0) for t in trades)
    pf = round(gross_profit / gross_loss, 3) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
    return {
        "trades": n,
        "wins": wins,
        "win_rate_pct": round((wins / n) * 100.0, 2),
        "net_pnl_inr": round(net_pnl, 2),
        "avg_pnl_inr": round(net_pnl / n, 2),
        "profit_factor": pf,
    }


def _is_inserted_result(res: Any) -> bool:
    """Explicitly check insertion flag for `(record, was_inserted)` tuples or bools."""
    if isinstance(res, tuple) and len(res) >= 2:
        return bool(res[1])
    return bool(res)


def _record_to_council_ledger(
    ledger_dir: Path,
    trade_entries: list[dict[str, Any]],
) -> tuple[int, int, int, int]:
    """Record predictions & settled outcomes into UnifiedPerformanceLedger when duckdb is installed.

    Returns `(new_preds, new_outs, duplicate_preds_skipped, duplicate_outs_skipped)`.
    """
    try:
        from backend.council.ledger import UnifiedPerformanceLedger
        from backend.council.schemas import (
            AgentOutcomeRecord,
            AgentPredictionRecord,
            make_outcome_id,
            make_prediction_id,
        )
    except ImportError:
        return 0, 0, 0, 0

    ledger = UnifiedPerformanceLedger(ledger_dir)
    get_prediction = getattr(ledger, "get_prediction", None)
    get_outcome = getattr(ledger, "get_outcome", None)
    new_preds = 0
    new_outs = 0
    dup_preds = 0
    dup_outs = 0
    for item in trade_entries:
        sym = item["symbol"]
        entry_ts = item["entry_ts"]
        exit_ts = item["exit_ts"]
        entry_px = item["entry_px"]
        exit_px = item["exit_px"]
        net_pnl = item["net_pnl"]
        ml_prob_f = item["ml_prob_f"]
        side = item["side"]
        profile = item["profile"]
        provider = item["provider"]
        session_date = item["session_date"]
        exit_reason = item["exit_reason"]

        direction = "BULLISH" if side in ("LONG", "BUY") else "BEARISH"
        ret_pct = ((exit_px - entry_px) / entry_px) * (100.0 if direction == "BULLISH" else -100.0)
        agent_id = f"live_intraday_{profile.lower()}"
        agent_ver = "ml_scored_v1" if ml_prob_f is not None else "rules_v1"
        pred_id = make_prediction_id(agent_id, agent_ver, sym, entry_ts, "INTRADAY_SESSION")

        if callable(get_prediction) and get_prediction(pred_id) is not None:
            dup_preds += 1
        else:
            pred_rec = AgentPredictionRecord(
                prediction_id=pred_id,
                agent_id=agent_id,
                agent_version=agent_ver,
                pillar="PRICE_ACTION",
                symbol=sym,
                prediction_timestamp=entry_ts,
                data_cutoff_timestamp=entry_ts,
                observation_date=session_date if len(session_date) == 10 else entry_ts.strftime("%Y-%m-%d"),
                horizon="INTRADAY_SESSION",
                direction=direction,
                probability=ml_prob_f,
                confidence=ml_prob_f,
                action_recommendation="BUY" if direction == "BULLISH" else "EXIT",
                features_and_indicators={
                    "provider": provider,
                    "strategy_profile": profile,
                    "side": side,
                    "entry_price": entry_px,
                    "ml_win_prob": ml_prob_f,
                },
                model_or_strategy_version=f"{profile}:{agent_ver}",
            )
            if _is_inserted_result(ledger.record_prediction(pred_rec)):
                new_preds += 1
            else:
                dup_preds += 1

        out_id = make_outcome_id(pred_id, "INTRADAY_SESSION")
        if callable(get_outcome) and get_outcome(out_id) is not None:
            dup_outs += 1
        else:
            raw_price_ret_pct = ((exit_px - entry_px) / entry_px) * 100.0
            actual_dir = (
                "BULLISH" if exit_px > entry_px else ("BEARISH" if exit_px < entry_px else "NEUTRAL")
            )
            out_rec = AgentOutcomeRecord(
                outcome_id=out_id,
                prediction_id=pred_id,
                agent_id=agent_id,
                agent_version=agent_ver,
                pillar="PRICE_ACTION",
                symbol=sym,
                prediction_timestamp=entry_ts,
                horizon="INTRADAY_SESSION",
                maturity_timestamp=exit_ts,
                evaluated_at=exit_ts,
                predicted_direction=direction,
                predicted_probability=ml_prob_f,
                actual_direction=actual_dir,
                actual_return_pct=round(raw_price_ret_pct, 4),
                is_correct=(net_pnl > 0.0),
                is_actionable=True,
                subsequent_trade_pnl_pct=round(ret_pct, 4),
                subsequent_trade_pnl_inr=round(net_pnl, 2),
                data_references=(f"exit_reason:{exit_reason}",),
                outcome_status="MATURED",
            )
            if _is_inserted_result(ledger.record_outcome(out_rec)):
                new_outs += 1
            else:
                dup_outs += 1
    return new_preds, new_outs, dup_preds, dup_outs


def run_post_session_learning(
    *,
    soak_dir: Path,
    predictions_path: Path | None = None,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Ingest live paper trades into UnifiedPerformanceLedger and build learning digest."""
    assert_upstox_paper_only()
    soak_dir = Path(soak_dir)
    out_dir = Path(output_dir or soak_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    ledger_dir = soak_dir / "council_learning_ledger"
    daily_bias_map = _load_daily_ai_bias_map(predictions_path)

    state_files = sorted(soak_dir.glob("*/live_paper_state.json"))
    all_trades: list[dict[str, Any]] = []
    ledger_inputs: list[dict[str, Any]] = []
    sessions_scanned = 0

    for sf in state_files:
        payload = _safe_load_json(sf)
        if not payload:
            continue
        sessions_scanned += 1
        session_date = str(payload.get("session_date") or sf.parent.name)[:10]
        provider = str(payload.get("provider") or "unknown")
        profile = str(payload.get("strategy_profile") or "ORB_BREAKOUT")

        for tr in payload.get("trades") or []:
            if not isinstance(tr, dict):
                continue
            sym = str(tr.get("symbol") or "").strip().upper()
            side = str(tr.get("side") or "LONG").strip().upper()
            entry_ts = _parse_ist_dt(tr.get("entry_time_ist"))
            exit_ts = _parse_ist_dt(tr.get("exit_time_ist"))
            entry_px = float(tr.get("entry_price") or 0.0)
            exit_px = float(tr.get("exit_price") or 0.0)
            net_pnl = float(tr.get("net_pnl_inr") or 0.0)
            ml_prob = tr.get("ml_win_prob")
            ml_prob_f = float(ml_prob) if isinstance(ml_prob, (int, float)) else None

            enriched = dict(tr)
            enriched["session_date"] = session_date
            enriched["provider"] = provider
            all_trades.append(enriched)

            if not sym or entry_ts is None or exit_ts is None or entry_px <= 0.0:
                continue
            if exit_ts <= entry_ts:
                exit_ts = entry_ts + timedelta(seconds=1)
            ledger_inputs.append(
                {
                    "symbol": sym,
                    "side": side,
                    "entry_ts": entry_ts,
                    "exit_ts": exit_ts,
                    "entry_px": entry_px,
                    "exit_px": exit_px,
                    "net_pnl": net_pnl,
                    "ml_prob_f": ml_prob_f,
                    "profile": profile,
                    "provider": provider,
                    "session_date": session_date,
                    "exit_reason": tr.get("exit_reason"),
                }
            )

    (
        newly_recorded_predictions,
        newly_recorded_outcomes,
        duplicate_predictions_skipped,
        duplicate_outcomes_skipped,
    ) = _record_to_council_ledger(ledger_dir, ledger_inputs)

    # Aggregate learning analytics
    by_symbol: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_side: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_exit_reason: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_daily_ai_alignment: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ml_scored_trades: list[dict[str, Any]] = []

    for tr in all_trades:
        sym = str(tr.get("symbol") or "UNKNOWN").upper()
        side = str(tr.get("side") or "LONG").upper()
        norm_side = "LONG" if side in ("LONG", "BUY") else "SHORT"
        exit_reason = str(tr.get("exit_reason") or "UNKNOWN")

        by_symbol[sym].append(tr)
        by_side[norm_side].append(tr)
        by_exit_reason[exit_reason].append(tr)

        if isinstance(tr.get("ml_win_prob"), (int, float)):
            ml_scored_trades.append(tr)

        daily_bias = daily_bias_map.get(sym)
        if daily_bias in ("BULLISH", "BEARISH"):
            aligned = (norm_side == "LONG" and daily_bias == "BULLISH") or (
                norm_side == "SHORT" and daily_bias == "BEARISH"
            )
            by_daily_ai_alignment["ALIGNED_WITH_DAILY_AI" if aligned else "COUNTER_DAILY_AI"].append(tr)
        else:
            by_daily_ai_alignment["NO_DAILY_AI_BIAS"].append(tr)

    # ML calibration (Brier score on live paper outcomes)
    brier_score: float | None = None
    avg_ml_prob: float | None = None
    ml_win_rate: float | None = None
    if ml_scored_trades:
        probs = [float(t["ml_win_prob"]) for t in ml_scored_trades]
        ys = [1.0 if float(t.get("net_pnl_inr") or 0.0) > 0.0 else 0.0 for t in ml_scored_trades]
        brier_score = round(sum((p - y) ** 2 for p, y in zip(probs, ys)) / len(probs), 5)
        avg_ml_prob = round(sum(probs) / len(probs), 4)
        ml_win_rate = round(sum(ys) / len(ys), 4)

    recal_ready = len(ml_scored_trades) >= MIN_SAMPLES_FOR_RECALIBRATION
    recommendations: list[str] = []
    if len(all_trades) == 0:
        recommendations.append("No completed live paper trades yet. Accumulate live Upstox sessions before adjusting weights.")
    elif not recal_ready:
        recommendations.append(
            f"Accumulated {len(ml_scored_trades)}/{MIN_SAMPLES_FOR_RECALIBRATION} ML-scored live trades. "
            "Hold existing model weights fixed until 25+ live settled trades are collected to avoid overfitting."
        )
    else:
        recommendations.append(
            f"Recalibration gate met ({len(ml_scored_trades)} ML-scored live trades, Brier={brier_score}). "
            "Ready for walk-forward recalibration via `scripts/train_1m_setup_scorer.py`."
        )

    digest: dict[str, Any] = {
        "schema_version": "bharatalpha_post_session_learning_v1",
        "generated_at_ist": datetime.now(IST_TZ).isoformat(),
        "trading_mode": TRADING_MODE,
        "live_orders_enabled": LIVE_ORDERS_ENABLED,
        "sessions_scanned": sessions_scanned,
        "total_live_paper_trades": len(all_trades),
        "ledger_newly_recorded_predictions": newly_recorded_predictions,
        "ledger_newly_recorded_outcomes": newly_recorded_outcomes,
        "ledger_duplicate_predictions_skipped": duplicate_predictions_skipped,
        "ledger_duplicate_outcomes_skipped": duplicate_outcomes_skipped,
        "overall": _summarize_trade_group(all_trades),
        "by_side": {k: _summarize_trade_group(v) for k, v in sorted(by_side.items())},
        "by_symbol": {k: _summarize_trade_group(v) for k, v in sorted(by_symbol.items())},
        "by_exit_reason": {k: _summarize_trade_group(v) for k, v in sorted(by_exit_reason.items())},
        "by_daily_ai_alignment": {
            k: _summarize_trade_group(v) for k, v in sorted(by_daily_ai_alignment.items())
        },
        "ml_scorer_live_calibration": {
            "scored_trades": len(ml_scored_trades),
            "recalibration_threshold_trades": MIN_SAMPLES_FOR_RECALIBRATION,
            "ready_for_walkforward_recalibration": recal_ready,
            "avg_predicted_win_prob": avg_ml_prob,
            "actual_win_rate": ml_win_rate,
            "brier_score": brier_score,
        },
        "recommendations": recommendations,
    }

    digest_path = out_dir / "learning_digest.json"
    digest_path.write_text(json.dumps(digest, indent=2) + "\n", encoding="utf-8")

    md_path = out_dir / "LEARNING_REPORT.md"
    md_path.write_text(render_learning_markdown(digest), encoding="utf-8")
    return digest


def render_learning_markdown(digest: dict[str, Any]) -> str:
    overall = digest["overall"]
    ml = digest["ml_scorer_live_calibration"]
    lines = [
        "# BharatAlpha AI & ML Live Paper Learning Report",
        "",
        f"> **Mode**: `TRADING_MODE={digest['trading_mode']}` | `LIVE_ORDERS_ENABLED={str(digest['live_orders_enabled']).lower()}` | **Updated (IST)**: `{digest['generated_at_ist']}`",
        "",
        "## Cumulative Summary",
        "",
        "| Metric | Value |",
        "| :--- | :--- |",
        f"| **Sessions Scanned** | `{digest['sessions_scanned']}` |",
        f"| **Total Live Paper Trades** | `{overall['trades']}` |",
        f"| **Win Rate** | `{overall['win_rate_pct']}%` (`{overall['wins']}/{overall['trades']}`) |",
        f"| **Cumulative Net PnL (Paper INR)** | `₹{overall['net_pnl_inr']:+,.2f}` |",
        f"| **Profit Factor** | `{overall['profit_factor']}` |",
        f"| **ML-Scored Trades** | `{ml['scored_trades']} / {ml['recalibration_threshold_trades']}` (Ready for recalibration: `{ml['ready_for_walkforward_recalibration']}`) |",
        f"| **Live ML Brier Score** | `{ml['brier_score']}` (Pred avg: `{ml['avg_predicted_win_prob']}`, Actual WR: `{ml['actual_win_rate']}`) |",
        "",
    ]

    if digest["by_side"]:
        lines.extend(["## Performance by Side (LONG vs SHORT)", "", "| Side | Trades | Win Rate | Net PnL (INR) | Profit Factor |", "| :--- | :---: | :---: | :---: | :---: |"])
        for side, stats in digest["by_side"].items():
            lines.append(f"| `{side}` | {stats['trades']} | {stats['win_rate_pct']}% | ₹{stats['net_pnl_inr']:+,.2f} | {stats['profit_factor']} |")
        lines.append("")

    if digest["by_symbol"]:
        lines.extend(["## Performance by Symbol", "", "| Symbol | Trades | Win Rate | Net PnL (INR) | Profit Factor |", "| :--- | :---: | :---: | :---: | :---: |"])
        for sym, stats in digest["by_symbol"].items():
            lines.append(f"| `{sym}` | {stats['trades']} | {stats['win_rate_pct']}% | ₹{stats['net_pnl_inr']:+,.2f} | {stats['profit_factor']} |")
        lines.append("")

    if digest["by_daily_ai_alignment"]:
        lines.extend(["## Daily AI / News Alignment Check", "", "| Bucket | Trades | Win Rate | Net PnL (INR) |", "| :--- | :---: | :---: | :---: |"])
        for bkt, stats in digest["by_daily_ai_alignment"].items():
            lines.append(f"| `{bkt}` | {stats['trades']} | {stats['win_rate_pct']}% | ₹{stats['net_pnl_inr']:+,.2f} |")
        lines.append("")

    lines.append("## Learning Recommendations")
    lines.append("")
    for rec in digest.get("recommendations") or []:
        lines.append(f"- {rec}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BharatAlpha Post-Session AI/ML Learning & Feedback Loop")
    parser.add_argument("--soak-dir", type=Path, default=Path("data/forward_soak"))
    parser.add_argument("--predictions-file", type=Path, default=Path("data/predictions/latest_predictions.json"))
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    digest = run_post_session_learning(
        soak_dir=args.soak_dir,
        predictions_path=args.predictions_file if args.predictions_file.exists() else None,
        output_dir=args.output_dir or args.soak_dir,
    )
    print(json.dumps(digest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
