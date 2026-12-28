#!/usr/bin/env python3
"""Train offline candidate 5m Net-Profit / Cost-Cleared CausalSetupScorerModel.

Safety invariants:
- Strictly offline, PAPER/READ_ONLY research script (`LIVE_TRADING_ENABLED = False`).
- Writes ONLY to `--model-out` (default `models/setup_scorer_5m_net_candidate.json`).
  Never overwrites `models/setup_scorer_1m.json` or `models/setup_scorer_5m_candidate.json`.
- Models realistic execution drag:
    * Adverse slippage (`--slippage-bps`, default 3.0 bps per leg on entry & exit).
    * Gap-through stop fills (exits at bar `open` when the bar opens past the stop).
    * Conservative intrabar ordering (SL checked before TP).
- Strictly chronological 3-way split: fit (80% of train days) / cal (20% of train days,
  used for out-of-sample Platt calibration) / OOS test (`day >= --oos-start`).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, time
from pathlib import Path
from typing import Any, Final

LIVE_TRADING_ENABLED: Final[bool] = False
WORKSPACE: Final[Path] = Path(__file__).resolve().parents[1]
DEFAULT_SYMBOLS: Final[tuple[str, ...]] = ("RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE")
CAPITAL_INR: Final[float] = 50000.0
MAX_SINGLE_STOCK_INR: Final[float] = CAPITAL_INR * 0.15

CACHE_DIRS: Final[tuple[Path, ...]] = (
    WORKSPACE / "data" / "forward_soak" / "offline_september_learning_test" / "hf_5m_aug_sep",
    WORKSPACE / "data" / "forward_soak" / "offline_november_learning_test" / "yf_5m_oct26_nov25",
    WORKSPACE / "data" / "forward_soak" / "offline_nov26_dec23_gross_learning" / "yf_5m_cache",
)
DEFAULT_MODEL_OUT: Final[Path] = WORKSPACE / "models" / "setup_scorer_5m_net_candidate.json"
DEFAULT_REPORT_OUT: Final[Path] = (
    WORKSPACE / "docs" / "validation" / "2026-12-23_multi_month_learning" / "net_scorer_comparison.json"
)


# ---------------------------------------------------------------------------
# Pure-stdlib helpers (importable & unit-testable without numpy/pandas)
# ---------------------------------------------------------------------------


def apply_adverse_slippage(price: float, side: str, slippage_bps: float) -> float:
    """Apply adverse fill slippage in basis points: BUY fills higher, SELL fills lower."""
    if price <= 0.0:
        raise ValueError(f"price must be positive, got {price}")
    bps = max(0.0, float(slippage_bps))
    frac = bps / 10_000.0
    s = side.strip().upper()
    if s == "BUY":
        return float(price * (1.0 + frac))
    if s == "SELL":
        return float(price * (1.0 - frac))
    raise ValueError(f"side must be BUY or SELL, got {side!r}")


def resolve_bar_exit_with_gap(
    *,
    side: str,
    bar_open: float,
    bar_high: float,
    bar_low: float,
    sl: float,
    tp: float,
) -> tuple[float | None, str | None]:
    """Resolve intrabar exit checking gap-through stop first, then SL before TP."""
    s = side.strip().upper()
    if s == "BUY":
        if bar_open <= sl:
            return float(bar_open), "GAP_SL"
        if bar_low <= sl:
            return float(sl), "SL"
        if bar_high >= tp:
            return float(tp), "TP"
        return None, None
    if s == "SELL":
        if bar_open >= sl:
            return float(bar_open), "GAP_SL"
        if bar_high >= sl:
            return float(sl), "SL"
        if bar_low <= tp:
            return float(tp), "TP"
        return None, None
    raise ValueError(f"side must be BUY or SELL, got {side!r}")


def compute_target_label(
    *,
    gross_pnl: float,
    friction_inr: float,
    target_mode: str = "net_win",
    min_gross_to_friction: float = 2.0,
) -> int:
    """Binary training label: `net_win` (gross > friction) or `cost_cleared` (gross >= k * friction)."""
    if target_mode == "net_win":
        return 1 if (gross_pnl - friction_inr) > 0.0 else 0
    if target_mode == "cost_cleared":
        return 1 if gross_pnl >= (float(min_gross_to_friction) * max(0.0, friction_inr)) else 0
    raise ValueError(f"unsupported target_mode: {target_mode!r}")


def drop_constant_feature_names(
    feature_names: tuple[str, ...],
    rows: list[dict[str, float]],
    min_std: float = 1e-6,
) -> tuple[tuple[str, ...], list[str]]:
    """Drop zero/near-zero variance features computed strictly on the fit slice."""
    if not rows:
        return feature_names, []
    kept: list[str] = []
    dropped: list[str] = []
    n = len(rows)
    for name in feature_names:
        vals = [float(r.get(name, 0.0)) for r in rows]
        mean = sum(vals) / n
        var = sum((v - mean) ** 2 for v in vals) / n
        std = math.sqrt(max(0.0, var))
        if std <= min_std:
            dropped.append(name)
        else:
            kept.append(name)
    return tuple(kept), dropped


def summarize_bucket(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate gross, friction, net P&L, and win rates for a slice of setup records."""
    n = len(rows)
    if n == 0:
        return {
            "trades": 0,
            "gross_win_rate_pct": 0.0,
            "net_win_rate_pct": 0.0,
            "gross_pnl_inr": 0.0,
            "friction_inr": 0.0,
            "net_pnl_inr": 0.0,
            "avg_gross_per_trade_inr": 0.0,
            "avg_net_per_trade_inr": 0.0,
            "gap_sl_count": 0,
        }
    g = round(sum(float(r["gross_pnl"]) for r in rows), 2)
    f = round(sum(float(r["friction_inr"]) for r in rows), 2)
    net = round(sum(float(r["net_pnl"]) for r in rows), 2)
    return {
        "trades": n,
        "gross_win_rate_pct": round(100.0 * sum(int(r["gross_win"]) for r in rows) / n, 1),
        "net_win_rate_pct": round(100.0 * sum(int(r["net_win"]) for r in rows) / n, 1),
        "gross_pnl_inr": g,
        "friction_inr": f,
        "net_pnl_inr": net,
        "avg_gross_per_trade_inr": round(g / n, 2),
        "avg_net_per_trade_inr": round(net / n, 2),
        "gap_sl_count": sum(1 for r in rows if r.get("exit_reason") == "GAP_SL"),
    }


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Train offline candidate 5m net-profit setup scorer (PAPER/READ_ONLY)")
    p.add_argument("--slippage-bps", type=float, default=3.0, help="Adverse slippage per leg in bps")
    p.add_argument("--target-mode", choices=("net_win", "cost_cleared"), default="net_win")
    p.add_argument("--min-gross-to-friction", type=float, default=2.0)
    p.add_argument("--min-reward-to-friction", type=float, default=2.5)
    p.add_argument("--stop-atr-mult", type=float, default=1.5)
    p.add_argument("--rr-ratio", type=float, default=2.0)
    p.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS), help="Comma-separated NSE symbol universe")
    p.add_argument("--train-end", default="2026-11-25")
    p.add_argument("--oos-start", default="2026-11-26")
    p.add_argument("--model-out", type=Path, default=DEFAULT_MODEL_OUT)
    p.add_argument("--report-out", type=Path, default=DEFAULT_REPORT_OUT)
    p.add_argument("--dry-run", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.train_end >= args.oos_start:
        raise ValueError(f"train_end ({args.train_end}) must be strictly before oos_start ({args.oos_start})")
    protected_models = {
        (WORKSPACE / "models" / "setup_scorer_1m.json").resolve(),
        (WORKSPACE / "models" / "setup_scorer_5m_candidate.json").resolve(),
    }
    if args.model_out.resolve() in protected_models:
        raise ValueError(f"refusing to overwrite protected model artifact: {args.model_out}")
    symbols = tuple(s.strip().upper() for s in args.symbols.split(",") if s.strip())
    if not symbols:
        raise ValueError("at least one symbol is required")

    available_caches = [str(d) for d in CACHE_DIRS if d.exists()]
    if not available_caches:
        print(
            json.dumps(
                {
                    "status": "NO_5M_PARQUET_CACHES_FOUND",
                    "checked_dirs": [str(d) for d in CACHE_DIRS],
                    "note": "Run on the Yoga 7i host where data/forward_soak/ 5m parquet caches exist.",
                },
                indent=2,
            )
        )
        return 2

    if str(WORKSPACE) not in sys.path:
        sys.path.insert(0, str(WORKSPACE))

    import numpy as np
    import pandas as pd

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

    frozen_path = WORKSPACE / "models" / "setup_scorer_1m.json"
    frozen = CausalSetupScorerModel.load_json(frozen_path)
    gross_cand_path = WORKSPACE / "models" / "setup_scorer_5m_candidate.json"
    gross_cand = CausalSetupScorerModel.load_json(gross_cand_path) if gross_cand_path.exists() else None
    all_fnames = tuple(k for k in frozen.feature_names if k != "mtf_5m_aligned")

    def _extract_setups(df: pd.DataFrame, sym: str, day_str: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if len(df) < 15:
            return out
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
            raw_entry_px = float(bar["close"])
            if atr <= 0 or raw_entry_px <= 0 or adx < 14.0:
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

            entry_px = apply_adverse_slippage(raw_entry_px, side, args.slippage_bps)
            exit_side = "SELL" if side == "BUY" else "BUY"
            qty = max(1, int(MAX_SINGLE_STOCK_INR // entry_px))
            stop_dist = max(args.stop_atr_mult * atr, entry_px * 0.0035)
            target_dist = args.rr_ratio * stop_dist
            sl = entry_px - stop_dist if side == "BUY" else entry_px + stop_dist
            tp = entry_px + target_dist if side == "BUY" else entry_px - target_dist

            est_rt_cost = (
                calculate_intraday_costs(price=entry_px, quantity=qty, side=side).total_friction_inr
                + calculate_intraday_costs(price=tp, quantity=qty, side=exit_side).total_friction_inr
            )
            reward_to_friction = float((target_dist * qty) / max(est_rt_cost, 1e-6))
            if reward_to_friction < args.min_reward_to_friction:
                continue

            side_sign = 1.0 if side == "BUY" else -1.0
            want_dir = "BULLISH" if side == "BUY" else "BEARISH"
            close_s = causal_df["close"].astype(float)
            ema9 = float(close_s.ewm(span=9, adjust=False).mean().iloc[-1])
            ema21 = float(close_s.ewm(span=21, adjust=False).mean().iloc[-1])
            ema_spread_bps = ((ema9 - ema21) / raw_entry_px) * 10_000.0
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
                max(-4.0, min(4.0, (raw_entry_px - ov.vwap) / vwap_sd))
                if (ov.vwap is not None and vwap_sd > 1e-6)
                else 0.0
            )

            feat = {
                "side_sign": side_sign,
                "adx_14": adx,
                "di_diff_aligned": side_sign * ((ov.plus_di_14 or 0.0) - (ov.minus_di_14 or 0.0)),
                "rsi_14_centered": side_sign * (rsi - 50.0),
                "ema_spread_aligned_bps": side_sign * ema_spread_bps,
                "vwap_z_aligned": side_sign * vwap_z,
                "atr_pct_bps": (atr / raw_entry_px) * 10_000.0,
                "body_ratio": abs(float(bar["close"]) - float(bar["open"])) / max(float(bar["high"]) - float(bar["low"]), 1e-6),
                "orb_breakout_aligned": 1.0
                if ((side == "BUY" and ov.orb_state == "ORB_BREAKOUT_UP") or (side == "SELL" and ov.orb_state == "ORB_BREAKOUT_DOWN"))
                else 0.0,
                "sweep_aligned": 1.0
                if ((side == "BUY" and ov.liquidity_sweep == "BULLISH_SWEEP") or (side == "SELL" and ov.liquidity_sweep == "BEARISH_SWEEP"))
                else 0.0,
                "fvg_aligned": 1.0 if (ov.recent_fvg is not None and ov.recent_fvg.direction == want_dir) else 0.0,
                "minutes_from_open": float((ts.hour - 9) * 60 + (ts.minute - 15)),
                "reward_to_friction": reward_to_friction,
                "near_pdhl": 1.0 if ov.near_key_level else 0.0,
            }

            raw_exit_px = float(df.iloc[-1]["close"])
            exit_reason = "EOD"
            for j in range(i + 1, len(df)):
                fb = df.iloc[j]
                fts = fb["timestamp"].to_pydatetime()
                fts = fts.astimezone(IST_TZ) if fts.tzinfo else fts.replace(tzinfo=IST_TZ)
                if fts.time() >= time(15, 15):
                    raw_exit_px = float(fb["close"])
                    exit_reason = "EOD_1515"
                    break
                px_hit, hit_reason = resolve_bar_exit_with_gap(
                    side=side,
                    bar_open=float(fb["open"]),
                    bar_high=float(fb["high"]),
                    bar_low=float(fb["low"]),
                    sl=sl,
                    tp=tp,
                )
                if px_hit is not None and hit_reason is not None:
                    raw_exit_px = px_hit
                    exit_reason = hit_reason
                    break

            exit_px = apply_adverse_slippage(raw_exit_px, exit_side, args.slippage_bps)
            gross = (exit_px - entry_px) * qty if side == "BUY" else (entry_px - exit_px) * qty
            realized_friction = (
                calculate_intraday_costs(price=entry_px, quantity=qty, side=side).total_friction_inr
                + calculate_intraday_costs(price=exit_px, quantity=qty, side=exit_side).total_friction_inr
            )
            net = gross - realized_friction
            target_y = compute_target_label(
                gross_pnl=gross,
                friction_inr=realized_friction,
                target_mode=args.target_mode,
                min_gross_to_friction=args.min_gross_to_friction,
            )
            last_entry_idx = i
            out.append({
                "day": day_str,
                "symbol": sym,
                "side": side,
                "exit_reason": exit_reason,
                "gross_pnl": round(gross, 2),
                "friction_inr": round(realized_friction, 2),
                "net_pnl": round(net, 2),
                "gross_win": 1 if gross > 0 else 0,
                "net_win": 1 if net > 0 else 0,
                "target_y": target_y,
                "features": {k: float(feat.get(k, 0.0)) for k in all_fnames},
                "features_full_15": {**{k: float(feat.get(k, 0.0)) for k in all_fnames}, "mtf_5m_aligned": 1.0},
            })
        return out

    all_setups: list[dict[str, Any]] = []
    seen_day_sym: set[tuple[str, str]] = set()
    for cdir in CACHE_DIRS:
        if not cdir.exists():
            continue
        for sym in symbols:
            p = cdir / f"{sym}_5m.parquet"
            if not p.exists():
                continue
            df = pd.read_parquet(p)
            for d, grp in df.groupby("session_date"):
                key = (str(d), sym)
                if key in seen_day_sym:
                    continue
                seen_day_sym.add(key)
                all_setups.extend(_extract_setups(grp, sym, str(d)))

    train_all = [s for s in all_setups if s["day"] <= args.train_end]
    oos_setups = [s for s in all_setups if s["day"] >= args.oos_start]
    if not train_all or not oos_setups:
        print(json.dumps({"status": "INSUFFICIENT_SETUPS", "train": len(train_all), "oos": len(oos_setups)}))
        return 2

    train_days = sorted({s["day"] for s in train_all})
    split_idx = max(1, int(len(train_days) * 0.80))
    fit_days = set(train_days[:split_idx])
    cal_days = set(train_days[split_idx:])
    fit_setups = [s for s in train_all if s["day"] in fit_days]
    cal_setups = [s for s in train_all if s["day"] in cal_days]
    if not fit_setups or not cal_setups:
        print(json.dumps({"status": "INSUFFICIENT_FIT_CAL_SPLIT", "fit": len(fit_setups), "cal": len(cal_setups)}))
        return 2

    fnames, dropped_consts = drop_constant_feature_names(all_fnames, [s["features"] for s in fit_setups])
    if not fnames:
        print(json.dumps({"status": "ALL_FEATURES_CONSTANT", "dropped": dropped_consts}))
        return 2
    y_fit = np.array([s["target_y"] for s in fit_setups], dtype=np.float64)
    X_fit = np.array([[s["features"][k] for k in fnames] for s in fit_setups], dtype=np.float64)
    means = X_fit.mean(axis=0)
    stds = X_fit.std(axis=0)
    stds_safe = np.where(stds > 1e-9, stds, 1.0)
    X_fit_norm = (X_fit - means) / stds_safe
    w, b = _fit_l2_logistic(X_fit_norm, y_fit, l2_reg=2.0, lr=0.08, max_iter=500)

    y_cal = np.array([s["target_y"] for s in cal_setups], dtype=np.float64)
    X_cal = np.array([[s["features"][k] for k in fnames] for s in cal_setups], dtype=np.float64)
    pa, pb = _fit_platt_calibration(((X_cal - means) / stds_safe) @ w + b, y_cal)

    model = CausalSetupScorerModel(
        feature_names=fnames,
        means=tuple(float(v) for v in means),
        stds=tuple(float(v) for v in stds_safe),
        weights=tuple(float(v) for v in w),
        bias=float(b),
        platt_a=float(pa),
        platt_b=float(pb),
        recommended_threshold=0.50,
        calibration_status=f"CANDIDATE_5M_{args.target_mode.upper()}_OOS_PLATT_CALIBRATED",
        strategy_profile=f"ORB_SWEEP_5M_{args.target_mode.upper()}_CANDIDATE",
        train_date_range=(min(s["day"] for s in train_all), max(s["day"] for s in train_all)),
        oos_test_date_range=(min(s["day"] for s in oos_setups), max(s["day"] for s in oos_setups)),
        train_samples=len(train_all),
        oos_samples=len(oos_setups),
        oos_brier_score=0.25,
        oos_baseline_brier=0.25,
        oos_log_loss=0.693,
        oos_roc_auc=0.5,
        trained_at_ist=datetime.now(IST_TZ).isoformat(),
    )

    y_oos_net = np.array([s["net_win"] for s in oos_setups], dtype=np.float64)
    y_oos_gross = np.array([s["gross_win"] for s in oos_setups], dtype=np.float64)
    p_net = np.array([model.predict_proba(s["features"]) for s in oos_setups], dtype=np.float64)
    p_frozen = np.array([frozen.predict_proba(s["features_full_15"]) for s in oos_setups], dtype=np.float64)
    base_net_rate = float(np.array([s["net_win"] for s in train_all], dtype=np.float64).mean())
    base_brier_net = round(float(compute_brier_score(y_oos_net, np.full_like(y_oos_net, base_net_rate))), 4)
    oos_brier_net = round(float(compute_brier_score(y_oos_net, p_net)), 4)
    oos_ll_net = round(float(compute_log_loss(y_oos_net, p_net)), 4)
    oos_auc_net = round(float(compute_roc_auc(y_oos_net, p_net)), 4)
    oos_auc_gross = round(float(compute_roc_auc(y_oos_gross, p_net)), 4)

    comparison: dict[str, Any] = {
        "model_path": str(args.model_out),
        "live_trading_enabled": False,
        "slippage_bps_per_leg": args.slippage_bps,
        "target_mode": args.target_mode,
        "min_gross_to_friction": args.min_gross_to_friction,
        "min_reward_to_friction": args.min_reward_to_friction,
        "stop_atr_mult": args.stop_atr_mult,
        "rr_ratio": args.rr_ratio,
        "symbols": list(symbols),
        "dropped_constant_features": dropped_consts,
        "fit_samples": len(fit_setups),
        "cal_samples": len(cal_setups),
        "oos_samples": len(oos_setups),
        "oos_test_date_range": list(model.oos_test_date_range),
        "net_5m_candidate": {
            "oos_roc_auc_net": oos_auc_net,
            "oos_roc_auc_gross": oos_auc_gross,
            "oos_brier_net": oos_brier_net,
            "oos_baseline_brier_net": base_brier_net,
            "oos_log_loss_net": oos_ll_net,
            "thr_0.50": summarize_bucket([s for s, p in zip(oos_setups, p_net) if p >= 0.50]),
            "thr_0.55": summarize_bucket([s for s, p in zip(oos_setups, p_net) if p >= 0.55]),
        },
        "frozen_1m_baseline": {
            "oos_roc_auc_net": round(float(compute_roc_auc(y_oos_net, p_frozen)), 4),
            "oos_roc_auc_gross": round(float(compute_roc_auc(y_oos_gross, p_frozen)), 4),
            "oos_brier_net": round(float(compute_brier_score(y_oos_net, p_frozen)), 4),
            "thr_0.50": summarize_bucket([s for s, p in zip(oos_setups, p_frozen) if p >= 0.50]),
            "thr_0.55": summarize_bucket([s for s, p in zip(oos_setups, p_frozen) if p >= 0.55]),
        },
        "unfiltered_oos": summarize_bucket(oos_setups),
    }

    if gross_cand is not None:
        p_gross = np.array([gross_cand.predict_proba(s["features_full_15"]) for s in oos_setups], dtype=np.float64)
        comparison["gross_5m_candidate"] = {
            "oos_roc_auc_net": round(float(compute_roc_auc(y_oos_net, p_gross)), 4),
            "oos_roc_auc_gross": round(float(compute_roc_auc(y_oos_gross, p_gross)), 4),
            "oos_brier_net": round(float(compute_brier_score(y_oos_net, p_gross)), 4),
            "thr_0.50": summarize_bucket([s for s, p in zip(oos_setups, p_gross) if p >= 0.50]),
            "thr_0.55": summarize_bucket([s for s, p in zip(oos_setups, p_gross) if p >= 0.55]),
        }

    if not args.dry_run:
        final_model = CausalSetupScorerModel(
            feature_names=model.feature_names,
            means=model.means,
            stds=model.stds,
            weights=model.weights,
            bias=model.bias,
            platt_a=model.platt_a,
            platt_b=model.platt_b,
            recommended_threshold=0.50,
            calibration_status=model.calibration_status,
            strategy_profile=model.strategy_profile,
            train_date_range=model.train_date_range,
            oos_test_date_range=model.oos_test_date_range,
            train_samples=model.train_samples,
            oos_samples=model.oos_samples,
            oos_brier_score=oos_brier_net,
            oos_baseline_brier=base_brier_net,
            oos_log_loss=oos_ll_net,
            oos_roc_auc=oos_auc_net,
            trained_at_ist=model.trained_at_ist,
            metadata={
                "slippage_bps_per_leg": args.slippage_bps,
                "target_mode": args.target_mode,
                "min_gross_to_friction": args.min_gross_to_friction,
                "min_reward_to_friction": args.min_reward_to_friction,
                "dropped_constant_features": dropped_consts,
            },
        )
        final_model.save_json(args.model_out)
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(comparison, indent=2), encoding="utf-8")

    print(json.dumps(comparison, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
