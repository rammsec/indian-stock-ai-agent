#!/usr/bin/env python3
"""Train offline candidate 5m Gross-Win CausalSetupScorerModel (Aug 20 – Dec 23, 2026).

Safety invariants:
- Strictly offline, PAPER/READ_ONLY research script.
- Writes ONLY to `models/setup_scorer_5m_candidate.json` (never overwrites production
  `models/setup_scorer_1m.json` or live execution configuration).
- Strictly chronological train/OOS split:
    * Train: 2026-08-20 .. 2026-11-25 (real Upstox/Yahoo 5m NSE bars)
    * OOS Test: 2026-11-26 .. 2026-12-23 (strictly future holdout, zero overlap)
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

WORKSPACE = Path(__file__).resolve().parents[1]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from trader.config import IST_TZ
from trader.intelligence.chart_overlays import compute_chart_overlays
from trader.intelligence.ml_setup_scorer import (
    CausalSetupScorerModel,
    _fit_l2_logistic,
    _fit_platt_calibration,
    compute_brier_score,
    compute_log_loss,
    compute_roc_auc,
)
from trader.portfolio.cost_calculator import calculate_intraday_costs

SYMBOLS = ("RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE")
CAPITAL_INR = 50000.0
MAX_SINGLE_STOCK_INR = CAPITAL_INR * 0.15

CACHE_DIRS = (
    WORKSPACE / "data" / "forward_soak" / "offline_september_learning_test" / "hf_5m_aug_sep",
    WORKSPACE / "data" / "forward_soak" / "offline_november_learning_test" / "yf_5m_oct26_nov25",
    WORKSPACE / "data" / "forward_soak" / "offline_nov26_dec23_gross_learning" / "yf_5m_cache",
)
OUT_MODEL_PATH = WORKSPACE / "models" / "setup_scorer_5m_candidate.json"


def _extract_setups(
    df: pd.DataFrame,
    sym: str,
    day_str: str,
    feature_names: tuple[str, ...],
) -> list[dict[str, Any]]:
    setups: list[dict[str, Any]] = []
    if len(df) < 15:
        return setups
    df = df.sort_values("timestamp").reset_index(drop=True)
    last_entry_idx = -999
    for i in range(12, len(df) - 2):
        bar = df.iloc[i]
        ts = bar["timestamp"].to_pydatetime()
        ts = ts.astimezone(IST_TZ) if ts.tzinfo else ts.replace(tzinfo=IST_TZ)
        if not (time(9, 30) <= ts.time() < time(14, 45)):
            continue
        if i - last_entry_idx < 3:
            continue

        causal_df = df.iloc[: i + 1]
        ov = compute_chart_overlays(causal_df, session_date=ts.date())
        adx = float(ov.adx_14 or 0.0)
        tr = (causal_df["high"].astype(float) - causal_df["low"].astype(float)).tail(14)
        atr = float(tr.mean()) if len(tr) else 0.0
        entry_px = float(bar["close"])
        if atr <= 0 or entry_px <= 0 or adx < 14.0:
            continue

        side: str | None = None
        if ov.orb_state == "ORB_BREAKOUT_UP" and ov.supertrend_direction == "BULLISH":
            side = "BUY"
        elif ov.orb_state == "ORB_BREAKOUT_DOWN" and ov.supertrend_direction == "BEARISH" and ts.time() < time(14, 0):
            side = "SELL"
        elif ov.liquidity_sweep == "BULLISH_SWEEP" and ov.supertrend_direction == "BULLISH":
            side = "BUY"
        elif ov.liquidity_sweep == "BEARISH_SWEEP" and ov.supertrend_direction == "BEARISH" and ts.time() < time(14, 0):
            side = "SELL"
        if side is None:
            continue

        qty = max(1, int(MAX_SINGLE_STOCK_INR // entry_px))
        stop_dist = max(1.5 * atr, entry_px * 0.0035)
        target_dist = 2.0 * stop_dist
        sl = entry_px - stop_dist if side == "BUY" else entry_px + stop_dist
        tp = entry_px + target_dist if side == "BUY" else entry_px - target_dist

        side_sign = 1.0 if side == "BUY" else -1.0
        want_dir = "BULLISH" if side == "BUY" else "BEARISH"
        close_s = causal_df["close"].astype(float)
        ema9 = float(close_s.ewm(span=9, adjust=False).mean().iloc[-1])
        ema21 = float(close_s.ewm(span=21, adjust=False).mean().iloc[-1])
        ema_spread_bps = ((ema9 - ema21) / entry_px) * 10_000.0
        deltas = close_s.diff().dropna()
        gains = deltas.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
        losses = (-deltas.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False).mean()
        rsi = (
            100.0 - 100.0 / (1.0 + float(gains.iloc[-1]) / float(losses.iloc[-1]))
            if len(losses) and float(losses.iloc[-1]) > 1e-12
            else 50.0
        )
        vwap_sd = (
            (ov.vwap_upper_1sd - ov.vwap)
            if (ov.vwap is not None and ov.vwap_upper_1sd is not None)
            else 0.0
        )
        vwap_z = (
            max(-4.0, min(4.0, (entry_px - ov.vwap) / vwap_sd))
            if (ov.vwap is not None and vwap_sd > 1e-6)
            else 0.0
        )

        exit_side = "SELL" if side == "BUY" else "BUY"
        rt_cost = (
            calculate_intraday_costs(price=entry_px, quantity=qty, side=side).total_friction_inr
            + calculate_intraday_costs(price=tp, quantity=qty, side=exit_side).total_friction_inr
        )
        feat = {
            "side_sign": side_sign,
            "adx_14": adx,
            "di_diff_aligned": side_sign * ((ov.plus_di_14 or 0.0) - (ov.minus_di_14 or 0.0)),
            "rsi_14_centered": side_sign * (rsi - 50.0),
            "ema_spread_aligned_bps": side_sign * ema_spread_bps,
            "vwap_z_aligned": side_sign * vwap_z,
            "atr_pct_bps": (atr / entry_px) * 10_000.0,
            "body_ratio": abs(float(bar["close"]) - float(bar["open"])) / max(float(bar["high"]) - float(bar["low"]), 1e-6),
            "mtf_5m_aligned": 1.0,
            "orb_breakout_aligned": 1.0
            if ((side == "BUY" and ov.orb_state == "ORB_BREAKOUT_UP") or (side == "SELL" and ov.orb_state == "ORB_BREAKOUT_DOWN"))
            else 0.0,
            "sweep_aligned": 1.0
            if ((side == "BUY" and ov.liquidity_sweep == "BULLISH_SWEEP") or (side == "SELL" and ov.liquidity_sweep == "BEARISH_SWEEP"))
            else 0.0,
            "fvg_aligned": 1.0 if (ov.recent_fvg is not None and ov.recent_fvg.direction == want_dir) else 0.0,
            "minutes_from_open": float((ts.hour - 9) * 60 + (ts.minute - 15)),
            "reward_to_friction": float((target_dist * qty) / max(rt_cost, 1e-6)),
            "near_pdhl": 1.0 if ov.near_key_level else 0.0,
        }

        exit_px = float(df.iloc[-1]["close"])
        for j in range(i + 1, len(df)):
            fb = df.iloc[j]
            fts = fb["timestamp"].to_pydatetime()
            fts = fts.astimezone(IST_TZ) if fts.tzinfo else fts.replace(tzinfo=IST_TZ)
            if fts.time() >= time(15, 15):
                exit_px = float(fb["close"])
                break
            hi, lo = float(fb["high"]), float(fb["low"])
            sl_hit = (lo <= sl) if side == "BUY" else (hi >= sl)
            tp_hit = (hi >= tp) if side == "BUY" else (lo <= tp)
            if sl_hit:
                exit_px = sl
                break
            if tp_hit:
                exit_px = tp
                break

        gross = (exit_px - entry_px) * qty if side == "BUY" else (entry_px - exit_px) * qty
        last_entry_idx = i
        setups.append({
            "day": day_str,
            "symbol": sym,
            "side": side,
            "gross_pnl": round(gross, 2),
            "gross_win": 1 if gross > 0 else 0,
            "features": {k: float(feat.get(k, 0.0)) for k in feature_names},
        })
    return setups


def main() -> None:
    frozen = CausalSetupScorerModel.load_json(WORKSPACE / "models" / "setup_scorer_1m.json")
    fnames = frozen.feature_names

    all_setups: list[dict[str, Any]] = []
    seen_day_sym: set[tuple[str, str]] = set()
    for cdir in CACHE_DIRS:
        if not cdir.exists():
            continue
        for sym in SYMBOLS:
            p = cdir / f"{sym}_5m.parquet"
            if not p.exists():
                continue
            df = pd.read_parquet(p)
            for d, grp in df.groupby("session_date"):
                key = (str(d), sym)
                if key in seen_day_sym:
                    continue
                seen_day_sym.add(key)
                all_setups.extend(_extract_setups(grp, sym, str(d), fnames))

    train_setups = [s for s in all_setups if s["day"] <= "2026-11-25"]
    oos_setups = [s for s in all_setups if s["day"] >= "2026-11-26"]
    if not train_setups or not oos_setups:
        raise RuntimeError(f"Insufficient setups: train={len(train_setups)}, oos={len(oos_setups)}")

    y_tr = np.array([s["gross_win"] for s in train_setups], dtype=np.float64)
    X_tr = np.array([[s["features"][k] for k in fnames] for s in train_setups], dtype=np.float64)
    means = X_tr.mean(axis=0)
    stds = X_tr.std(axis=0)
    stds_safe = np.where(stds > 1e-9, stds, 1.0)
    X_tr_norm = (X_tr - means) / stds_safe
    w, b = _fit_l2_logistic(X_tr_norm, y_tr, l2_reg=2.0, lr=0.08, max_iter=500)
    pa, pb = _fit_platt_calibration(X_tr_norm @ w + b, y_tr)

    # Strictly chronological OOS evaluation on Nov 26 – Dec 23
    candidate = CausalSetupScorerModel(
        feature_names=fnames,
        means=tuple(float(v) for v in means),
        stds=tuple(float(v) for v in stds_safe),
        weights=tuple(float(v) for v in w),
        bias=float(b),
        platt_a=float(pa),
        platt_b=float(pb),
        recommended_threshold=0.50,
        calibration_status="CANDIDATE_5M_GROSS_VALIDATED_OFFLINE",
        strategy_profile="ORB_SWEEP_5M_GROSS_CANDIDATE",
        train_date_range=(min(s["day"] for s in train_setups), max(s["day"] for s in train_setups)),
        oos_test_date_range=(min(s["day"] for s in oos_setups), max(s["day"] for s in oos_setups)),
        train_samples=len(train_setups),
        oos_samples=len(oos_setups),
        oos_brier_score=0.25,
        oos_baseline_brier=0.25,
        oos_log_loss=0.693,
        oos_roc_auc=0.5,
        trained_at_ist=datetime.now(IST_TZ).isoformat(),
    )

    y_oos = np.array([s["gross_win"] for s in oos_setups], dtype=np.float64)
    p_oos = np.array([candidate.predict_proba(s["features"]) for s in oos_setups], dtype=np.float64)
    base_rate = float(y_tr.mean())
    base_probs = np.full_like(y_oos, base_rate)

    oos_brier = round(float(compute_brier_score(y_oos, p_oos)), 4)
    oos_base_brier = round(float(compute_brier_score(y_oos, base_probs)), 4)
    oos_ll = round(float(compute_log_loss(y_oos, p_oos)), 4)
    oos_auc = round(float(compute_roc_auc(y_oos, p_oos)), 4)

    final_model = CausalSetupScorerModel(
        feature_names=candidate.feature_names,
        means=candidate.means,
        stds=candidate.stds,
        weights=candidate.weights,
        bias=candidate.bias,
        platt_a=candidate.platt_a,
        platt_b=candidate.platt_b,
        recommended_threshold=0.50,
        calibration_status="CANDIDATE_5M_GROSS_VALIDATED_OFFLINE",
        strategy_profile="ORB_SWEEP_5M_GROSS_CANDIDATE",
        train_date_range=candidate.train_date_range,
        oos_test_date_range=candidate.oos_test_date_range,
        train_samples=candidate.train_samples,
        oos_samples=candidate.oos_samples,
        oos_brier_score=oos_brier,
        oos_baseline_brier=oos_base_brier,
        oos_log_loss=oos_ll,
        oos_roc_auc=oos_auc,
        trained_at_ist=candidate.trained_at_ist,
    )
    final_model.save_json(OUT_MODEL_PATH)

    taken_50 = [s for s, p in zip(oos_setups, p_oos) if p >= 0.50]
    taken_55 = [s for s, p in zip(oos_setups, p_oos) if p >= 0.55]
    summary = {
        "model_path": str(OUT_MODEL_PATH.relative_to(WORKSPACE)),
        "train_date_range": list(final_model.train_date_range),
        "oos_test_date_range": list(final_model.oos_test_date_range),
        "train_samples": final_model.train_samples,
        "oos_samples": final_model.oos_samples,
        "oos_roc_auc": oos_auc,
        "oos_brier_score": oos_brier,
        "oos_baseline_brier": oos_base_brier,
        "oos_log_loss": oos_ll,
        "oos_unfiltered_gross_pnl": round(sum(s["gross_pnl"] for s in oos_setups), 2),
        "oos_thr50_trades": len(taken_50),
        "oos_thr50_win_rate_pct": round(100.0 * sum(s["gross_win"] for s in taken_50) / max(len(taken_50), 1), 1),
        "oos_thr50_gross_pnl": round(sum(s["gross_pnl"] for s in taken_50), 2),
        "oos_thr55_trades": len(taken_55),
        "oos_thr55_win_rate_pct": round(100.0 * sum(s["gross_win"] for s in taken_55) / max(len(taken_55), 1), 1),
        "oos_thr55_gross_pnl": round(sum(s["gross_pnl"] for s in taken_55), 2),
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
