"""Deterministic tests for Post-Session AI/ML Learning & Outcome Feedback Engine."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.run_post_session_learning import run_post_session_learning


def test_post_session_learning_ingests_trades_computes_ml_brier_and_alignment(tmp_path: Path) -> None:
    soak_dir = tmp_path / "forward_soak"
    day_dir = soak_dir / "2026-12-14"
    day_dir.mkdir(parents=True)

    state = {
        "session_date": "2026-12-14",
        "provider": "upstox_v3",
        "strategy_profile": "ORB_BREAKOUT",
        "live_trading_enabled": False,
        "read_only_mode": True,
        "trades": [
            {
                "symbol": "RELIANCE",
                "side": "LONG",
                "entry_time_ist": "2026-12-14T09:45:00+05:30",
                "exit_time_ist": "2026-12-14T10:30:00+05:30",
                "entry_price": 1300.0,
                "exit_price": 1315.0,
                "quantity": 10,
                "gross_pnl_inr": 150.0,
                "friction_inr": 12.0,
                "net_pnl_inr": 138.0,
                "exit_reason": "TARGET_HIT",
                "strategy_profile": "ORB_BREAKOUT",
                "ml_win_prob": 0.72,
            },
            {
                "symbol": "TCS",
                "side": "SHORT",
                "entry_time_ist": "2026-12-14T11:15:00+05:30",
                "exit_time_ist": "2026-12-14T12:00:00+05:30",
                "entry_price": 4100.0,
                "exit_price": 4120.0,
                "quantity": 2,
                "gross_pnl_inr": -40.0,
                "friction_inr": 10.0,
                "net_pnl_inr": -50.0,
                "exit_reason": "STOP_LOSS",
                "strategy_profile": "ORB_BREAKOUT",
                "ml_win_prob": 0.40,
            },
        ],
    }
    (day_dir / "live_paper_state.json").write_text(json.dumps(state), encoding="utf-8")

    preds_file = tmp_path / "latest_predictions.json"
    preds_file.write_text(
        json.dumps(
            {
                "predictions": [
                    {"symbol": "RELIANCE", "direction": "BULLISH"},
                    {"symbol": "TCS", "direction": "BULLISH"},
                ]
            }
        ),
        encoding="utf-8",
    )

    digest = run_post_session_learning(soak_dir=soak_dir, predictions_path=preds_file)
    assert digest["sessions_scanned"] == 1
    assert digest["total_live_paper_trades"] == 2
    assert digest["overall"]["wins"] == 1
    assert digest["overall"]["net_pnl_inr"] == 88.0
    assert digest["by_side"]["LONG"]["wins"] == 1
    assert digest["by_side"]["SHORT"]["wins"] == 0
    assert digest["by_daily_ai_alignment"]["ALIGNED_WITH_DAILY_AI"]["trades"] == 1
    assert digest["by_daily_ai_alignment"]["COUNTER_DAILY_AI"]["trades"] == 1
    assert digest["ml_scorer_live_calibration"]["scored_trades"] == 2
    assert digest["ml_scorer_live_calibration"]["brier_score"] is not None
    assert (soak_dir / "learning_digest.json").exists()
    assert (soak_dir / "LEARNING_REPORT.md").exists()

    # Idempotency: re-running does not double-record ledger predictions/outcomes
    digest2 = run_post_session_learning(soak_dir=soak_dir, predictions_path=preds_file)
    assert digest2["ledger_newly_recorded_predictions"] == 0
    assert digest2["ledger_newly_recorded_outcomes"] == 0
