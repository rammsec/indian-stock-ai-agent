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


def test_ledger_tuple_insertion_flag_handles_duplicates_idempotently(tmp_path: Path, monkeypatch) -> None:
    """Explicitly verify `(record, False)` tuple returns are counted as duplicate skips, never truthy inserts."""
    import sys
    import types
    from datetime import datetime
    from trader.config import IST_TZ
    from scripts.run_post_session_learning import _is_inserted_result, _record_to_council_ledger

    assert _is_inserted_result(("rec", True)) is True
    assert _is_inserted_result(("rec", False)) is False
    assert _is_inserted_result(True) is True
    assert _is_inserted_result(False) is False

    seen_preds: set[str] = set()
    seen_outs: set[str] = set()

    class _FakeLedger:
        def __init__(self, _dir: Path) -> None:
            pass

        def record_prediction(self, rec):
            pid = rec.prediction_id
            if pid in seen_preds:
                return (rec, False)
            seen_preds.add(pid)
            return (rec, True)

        def record_outcome(self, rec):
            oid = rec.outcome_id
            if oid in seen_outs:
                return (rec, False)
            seen_outs.add(oid)
            return (rec, True)

    fake_pkg = types.ModuleType("backend.council")
    fake_pkg.__path__ = []  # type: ignore[attr-defined]
    fake_ledger_mod = types.ModuleType("backend.council.ledger")
    fake_ledger_mod.UnifiedPerformanceLedger = _FakeLedger  # type: ignore[attr-defined]

    class _Rec:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    fake_schemas_mod = types.ModuleType("backend.council.schemas")
    fake_schemas_mod.AgentPredictionRecord = _Rec  # type: ignore[attr-defined]
    fake_schemas_mod.AgentOutcomeRecord = _Rec  # type: ignore[attr-defined]
    fake_schemas_mod.make_prediction_id = lambda a, v, s, ts, h: f"p:{a}:{s}:{ts.isoformat()}"  # type: ignore[attr-defined]
    fake_schemas_mod.make_outcome_id = lambda pid, h: f"o:{pid}:{h}"  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "backend.council", fake_pkg)
    monkeypatch.setitem(sys.modules, "backend.council.ledger", fake_ledger_mod)
    monkeypatch.setitem(sys.modules, "backend.council.schemas", fake_schemas_mod)

    entry = {
        "symbol": "RELIANCE",
        "entry_ts": datetime(2026, 12, 14, 9, 45, tzinfo=IST_TZ),
        "exit_ts": datetime(2026, 12, 14, 10, 30, tzinfo=IST_TZ),
        "entry_px": 1300.0,
        "exit_px": 1315.0,
        "net_pnl": 138.0,
        "ml_prob_f": 0.72,
        "side": "LONG",
        "profile": "ORB_BREAKOUT",
        "provider": "upstox_v3",
        "session_date": "2026-12-14",
        "exit_reason": "TARGET_HIT",
    }

    # First run inserts 1 prediction + 1 outcome, 0 duplicates
    p1, o1, dp1, do1 = _record_to_council_ledger(tmp_path / "ledger", [entry])
    assert (p1, o1, dp1, do1) == (1, 1, 0, 0)

    # Second run returns `(rec, False)` tuples -> MUST count 0 new inserts and 1 duplicate skip each!
    p2, o2, dp2, do2 = _record_to_council_ledger(tmp_path / "ledger", [entry])
    assert (p2, o2, dp2, do2) == (0, 0, 1, 1)
