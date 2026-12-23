#!/usr/bin/env python3
"""BharatAlpha Unattended Job Status Publisher (Git Telemetry Worktree).

Publishes redacted, AI-readable status snapshots of local Windows forward paper-trading
jobs to a dedicated Git branch (default: ``telemetry/yoga7i-status``) via an isolated
``git worktree`` outside the main repository checkout:

- ``status/latest_status.json`` — structured JSON snapshot for AI tools & automation
- ``status/LATEST_STATUS.md``   — concise Markdown dashboard for quick LLM/human reading
- ``status/history/YYYY-MM-DD.jsonl`` — append-only per-day timeline (start, 30m heartbeats, end)

HARD SAFETY INVARIANTS:
- Strictly PAPER / READ-ONLY metadata (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`).
- Never modifies the main repository's branch, index, or working tree.
- Recursively redacts Bearer tokens, JWTs, query auth codes, and secret env vars before
  writing any file.
- Fail-safe (`--best-effort`): Git/network failures log a warning and never abort trading.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trader.config import IST_TZ
from trader.data.upstox.safety import redact_sensitive_text

SCHEMA_VERSION = "bharatalpha_soak_status_v1"
DEFAULT_TELEMETRY_BRANCH = "telemetry/yoga7i-status"

_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_SENSITIVE_ENV_FRAGMENTS = ("SECRET", "TOKEN", "API_KEY", "PASSWORD", "PASSWD", "TOTP", "AUTH")

_TELEMETRY_README = """# BharatAlpha Local Runner Telemetry (`telemetry/yoga7i-status`)

This orphan branch receives automated, strictly redacted status heartbeats from the local
Lenovo Yoga 7i unattended paper-trading job (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`).

## Files for AI Tools & Operators
- **`status/latest_status.json`** — Machine-readable latest job snapshot (phase, IST & local timestamps, preflight checks, live session metrics, post-session evaluation summary, and redacted log tail).
- **`status/LATEST_STATUS.md`** — Human- and LLM-friendly dashboard of the latest run.
- **`status/history/YYYY-MM-DD.jsonl`** — Append-only daily timeline of start, 30-minute heartbeats, and completion events.
"""


def _collect_env_secrets() -> tuple[str, ...]:
    """Collect non-empty sensitive env var values solely for redaction (never logged)."""
    values: list[str] = []
    for k, v in os.environ.items():
        upper_k = k.upper()
        if any(frag in upper_k for frag in _SENSITIVE_ENV_FRAGMENTS):
            cleaned = v.strip()
            if len(cleaned) >= 4:
                values.append(cleaned)
    return tuple(values)


def redact_text(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Redact Bearer tokens, query codes, JWTs, and known secret values."""
    secrets = _collect_env_secrets() + extra_secrets
    out = redact_sensitive_text(text, secrets=secrets)
    out = _JWT_RE.sub("[REDACTED_JWT]", out)
    return out


def redact_recursive(obj: Any, extra_secrets: tuple[str, ...] = ()) -> Any:
    """Recursively redact strings inside JSON-serializable payloads."""
    if isinstance(obj, str):
        return redact_text(obj, extra_secrets=extra_secrets)
    if isinstance(obj, dict):
        return {str(k): redact_recursive(v, extra_secrets=extra_secrets) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_recursive(item, extra_secrets=extra_secrets) for item in obj]
    if isinstance(obj, tuple):
        return [redact_recursive(item, extra_secrets=extra_secrets) for item in obj]
    return obj


def _safe_load_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.exists() or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"value": data}
    except Exception:
        return None


def _read_log_tail(log_file: Path | None, max_lines: int = 25) -> list[str]:
    if log_file is None or not log_file.exists() or not log_file.is_file():
        return []
    try:
        lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = lines[-max_lines:] if max_lines > 0 else []
        return [redact_text(line) for line in tail]
    except Exception:
        return []


def _summarize_session_dir(session_dir: Path | None) -> dict[str, Any]:
    if session_dir is None or not session_dir.exists():
        return {"exists": False, "file_count": 0, "parquet_files": 0, "latest_mtime_ist": None}
    file_count = 0
    parquet_files = 0
    latest_mtime: float | None = None
    try:
        for p in session_dir.rglob("*"):
            if p.is_file():
                file_count += 1
                if p.suffix.lower() == ".parquet":
                    parquet_files += 1
                mtime = p.stat().st_mtime
                if latest_mtime is None or mtime > latest_mtime:
                    latest_mtime = mtime
    except Exception:
        pass
    latest_iso = (
        datetime.fromtimestamp(latest_mtime, tz=IST_TZ).isoformat()
        if latest_mtime is not None
        else None
    )
    return {
        "exists": True,
        "file_count": file_count,
        "parquet_files": parquet_files,
        "latest_mtime_ist": latest_iso,
    }


def _extract_live_state_summary(raw_state: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw_state:
        return None
    keys = (
        "session_date",
        "session_status",
        "interrupted",
        "provider",
        "symbols",
        "strategy_profile",
        "live_trading_enabled",
        "read_only_mode",
        "ticks_accepted",
        "bars_1m_evaluated",
        "trade_count",
        "initial_capital_inr",
        "total_gross_pnl_inr",
        "total_friction_inr",
        "total_net_pnl_inr",
        "final_cash_inr",
        "final_equity_inr",
        "open_positions_count",
        "final_risk_state",
        "gate_rejections_count",
        "authority_audit_verified",
        "risk_audit_verified",
        "ledger_integrity_verified",
        "max_intraday_drawdown_pct",
    )
    summary = {k: raw_state[k] for k in keys if k in raw_state}
    return summary if summary else raw_state


def _extract_post_eval_summary(raw_eval: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw_eval:
        return None
    keys = (
        "overall_verdict",
        "verdict",
        "passed_gates",
        "total_gates",
        "sessions_evaluated",
        "total_trades",
        "cumulative_net_pnl_inr",
        "generated_at_ist",
    )
    summary = {k: raw_eval[k] for k in keys if k in raw_eval}
    return summary if summary else {"keys": sorted(raw_eval.keys())[:20]}


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def build_status_payload(
    *,
    job_name: str,
    session_date: str,
    phase: str,
    provider: str,
    profile: str,
    symbols: list[str],
    capital_inr: float,
    soak_root: Path | None,
    session_dir: Path | None,
    log_file: Path | None,
    preflight_json_path: Path | None = None,
    pid: int | None = None,
    wrapper_pid: int | None = None,
    runner_pid: int | None = None,
    publisher_pid: int | None = None,
    exit_code: int | None = None,
    observation_only: bool = False,
    dry_run: bool = False,
    heartbeat_seq: int = 0,
    note: str = "",
    started_at_ist: str | None = None,
    ml_model_path: Path | None = None,
) -> dict[str, Any]:
    """Construct a redacted, AI-readable status dictionary with distinct health states."""
    now_ist = datetime.now(IST_TZ)
    now_local = datetime.now().astimezone()

    live_state_raw = _safe_load_json(session_dir / "live_paper_state.json") if session_dir else None
    checkpoint_raw = _safe_load_json(session_dir / "session_checkpoint.json") if session_dir else None
    post_eval_raw = (
        _safe_load_json(soak_root / "forward_evaluation_report.json") if soak_root else None
    )
    learning_digest_raw = (
        _safe_load_json(soak_root / "learning_digest.json") if soak_root else None
    )
    preflight_raw = _safe_load_json(preflight_json_path)
    live_summary = _extract_live_state_summary(live_state_raw)
    session_artifacts = _summarize_session_dir(session_dir)

    if live_summary is not None:
        ticks_accepted = int(live_summary.get("ticks_accepted") or 0)
        bars_1m = int(live_summary.get("bars_1m_evaluated") or 0)
    elif isinstance(checkpoint_raw, dict):
        ticks_accepted = int(checkpoint_raw.get("ticks_observed") or 0)
        bars_1m = int(checkpoint_raw.get("completed_1m_bars") or 0)
    else:
        ticks_accepted = 0
        bars_1m = 0

    ai_shadow_summary: dict[str, Any] = {"agents": {}, "latest_council": {}, "disagreements": 0}
    if session_dir is not None:
        inv_path = session_dir / "ai_invocations.jsonl"
        if inv_path.exists():
            try:
                for raw_line in inv_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not raw_line.strip():
                        continue
                    ev = json.loads(raw_line)
                    ag = str(ev.get("agent_name") or "unknown")
                    st = ai_shadow_summary["agents"].setdefault(
                        ag, {"invocations": 0, "successes": 0, "errors": 0, "instruments": set(), "last_ist": None}
                    )
                    st["invocations"] += 1
                    if ev.get("status") == "SUCCESS":
                        st["successes"] += 1
                    else:
                        st["errors"] += 1
                    inst = ev.get("instrument")
                    if inst and inst != "*":
                        st["instruments"].add(inst)
                    st["last_ist"] = ev.get("timestamp_ist")
                for st in ai_shadow_summary["agents"].values():
                    st["instruments"] = sorted(st["instruments"])
                    st["status"] = "ACTIVE" if st["successes"] > 0 else "DEGRADED"
            except Exception:
                pass
        co_path = session_dir / "council_decisions.jsonl"
        if co_path.exists():
            try:
                for raw_line in co_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not raw_line.strip():
                        continue
                    rec = json.loads(raw_line)
                    inst = str(rec.get("instrument") or "")
                    if inst:
                        ai_shadow_summary["latest_council"][inst] = {
                            "central": rec.get("central_recommendation"),
                            "posture": rec.get("council_posture"),
                            "bull": rec.get("bull_score"),
                            "bear": rec.get("bear_score"),
                            "disagrees": rec.get("disagrees_with_baseline"),
                            "ts_ist": rec.get("timestamp_ist"),
                        }
                    if rec.get("disagrees_with_baseline"):
                        ai_shadow_summary["disagreements"] += 1
            except Exception:
                pass

    active_agent_count = sum(1 for v in ai_shadow_summary["agents"].values() if v.get("status") == "ACTIVE")

    ops_summary: dict[str, Any] = {
        "operating_mode": "NORMAL",
        "recovery_attempts": 0,
        "inactivity_reviews": 0,
        "latest_inactivity_classification": None,
        "counterfactual_count": 0,
    }
    if session_dir is not None:
        inc_path = session_dir / "ops_incidents.jsonl"
        if inc_path.exists():
            try:
                inc_lines = [json.loads(l) for l in inc_path.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
                ops_summary["recovery_attempts"] = len(inc_lines)
                if inc_lines:
                    ops_summary["operating_mode"] = inc_lines[-1].get("operating_mode", "NORMAL")
            except Exception:
                pass
        inact_path = session_dir / "inactivity_reviews.jsonl"
        if inact_path.exists():
            try:
                inact_lines = [json.loads(l) for l in inact_path.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
                ops_summary["inactivity_reviews"] = len(inact_lines)
                if inact_lines:
                    ops_summary["latest_inactivity_classification"] = inact_lines[-1].get("classification")
            except Exception:
                pass
        cf_path = session_dir / "counterfactual_recommendations.jsonl"
        if cf_path.exists():
            try:
                ops_summary["counterfactual_count"] = sum(
                    1 for l in cf_path.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()
                )
            except Exception:
                pass

    telemetry_fresh = False
    if isinstance(checkpoint_raw, dict) and checkpoint_raw.get("saved_at_ist"):
        try:
            saved_dt = datetime.fromisoformat(str(checkpoint_raw["saved_at_ist"]))
            telemetry_fresh = (now_ist - saved_dt.astimezone(IST_TZ)).total_seconds() <= 600.0
        except Exception:
            telemetry_fresh = False
    elif live_summary is not None:
        telemetry_fresh = True

    eff_wrapper_pid = wrapper_pid if wrapper_pid is not None else pid
    eff_runner_pid = runner_pid
    if eff_runner_pid is None and soak_root is not None:
        lock_file = soak_root / "bharatalpha_soak.lock"
        if lock_file.exists():
            try:
                raw_lock = lock_file.read_text(encoding="utf-8").strip()
                if raw_lock.isdigit():
                    eff_runner_pid = int(raw_lock)
            except Exception:
                pass
    eff_publisher_pid = publisher_pid if publisher_pid is not None else os.getpid()

    wrapper_alive = _is_pid_alive(eff_wrapper_pid) if eff_wrapper_pid else False
    # Never infer runner_process_alive solely from wrapper_pid!
    runner_alive = _is_pid_alive(eff_runner_pid) if eff_runner_pid else False
    publisher_alive = _is_pid_alive(eff_publisher_pid) if eff_publisher_pid else True
    runner_identity_verified = bool(runner_alive and eff_runner_pid is not None and eff_runner_pid != eff_wrapper_pid)

    supervisor_health = "ACTIVE" if ops_summary["operating_mode"] == "NORMAL" else "DEGRADED"
    if session_dir is not None and (session_dir / "ops_incidents.jsonl").exists():
        try:
            raw_incs = [
                json.loads(l)
                for l in (session_dir / "ops_incidents.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
                if l.strip()
            ]
            if any(r.get("code") == "SUPERVISOR_UNAVAILABLE" for r in raw_incs):
                supervisor_health = "UNAVAILABLE"
            elif raw_incs and raw_incs[-1].get("supervisor_health"):
                supervisor_health = str(raw_incs[-1]["supervisor_health"])
        except Exception:
            pass

    ml_status = (
        "LOADED_FILE_VERIFIED"
        if (ml_model_path is not None and ml_model_path.exists() and ml_model_path.is_file())
        else ("MISSING_FILE" if ml_model_path is not None else "NOT_CONFIGURED")
    )
    exploration_summary = (
        _safe_load_json(session_dir / "paper_exploration_summary.json") if session_dir else None
    )
    exploration_status = (
        f"ACTIVE (executed={exploration_summary.get('proposals_executed', 0)}/{exploration_summary.get('proposals_made', 0)})"
        if isinstance(exploration_summary, dict) and exploration_summary.get("enabled")
        else "DISABLED"
    )

    runtime_health: dict[str, Any] = {
        "wrapper_process_alive": wrapper_alive,
        "runner_process_alive": runner_alive,
        "publisher_process_alive": publisher_alive,
        "runner_process_identity_verified": runner_identity_verified,
        "wrapper_pid": eff_wrapper_pid,
        "runner_pid": eff_runner_pid,
        "publisher_pid": eff_publisher_pid,
        "supervisor_health": supervisor_health,
        "live_state_present": (live_summary is not None) or (checkpoint_raw is not None),
        "telemetry_fresh": telemetry_fresh,
        "fresh_ticks_received": ticks_accepted > 0,
        "ticks_accepted": ticks_accepted,
        "bars_1m_evaluated": bars_1m,
        "actual_paper_entries": int((live_summary or checkpoint_raw or {}).get("trade_count") or 0),
        "checkpoint_stage": (checkpoint_raw or {}).get("stage") if isinstance(checkpoint_raw, dict) else None,
        "ml_model_status": ml_status,
        "ml_model_path": str(ml_model_path) if ml_model_path else None,
        "shadow_council_status": f"ACTIVE_SHADOW ({active_agent_count} agents)" if active_agent_count > 0 else "IDLE_SHADOW",
        "shadow_ai_summary": ai_shadow_summary,
        "ops_supervisor_summary": ops_summary,
        "exploration_agent_status": exploration_status,
        "exploration_agent_summary": exploration_summary,
        "post_session_learning_status": "COMPLETED" if learning_digest_raw else "PENDING_POST_SESSION",
    }

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "updated_at_ist": now_ist.isoformat(),
        "updated_at_local": now_local.isoformat(),
        "started_at_ist": started_at_ist or now_ist.isoformat(),
        "host": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "job_name": job_name,
        "session_date": session_date,
        "phase": phase,
        "heartbeat_seq": heartbeat_seq,
        "trading_mode": "PAPER",
        "live_orders_enabled": False,
        "live_trading_enabled": False,
        "read_only_mode": True,
        "provider": provider,
        "profile": profile,
        "symbols": symbols,
        "capital_inr": round(float(capital_inr), 2),
        "observation_only": bool(observation_only),
        "dry_run": bool(dry_run),
        "wrapper_pid": pid,
        "exit_code": exit_code,
        "note": note,
        "runtime_health": runtime_health,
        "preflight": preflight_raw,
        "session_artifacts": session_artifacts,
        "live_paper_state": live_summary,
        "post_eval_summary": _extract_post_eval_summary(post_eval_raw),
        "learning_digest_summary": (
            {
                "total_live_paper_trades": learning_digest_raw.get("total_live_paper_trades"),
                "brier_score": (learning_digest_raw.get("ml_scorer_live_calibration") or {}).get("brier_score"),
                "ready_for_recalibration": (learning_digest_raw.get("ml_scorer_live_calibration") or {}).get(
                    "ready_for_walkforward_recalibration"
                ),
            }
            if isinstance(learning_digest_raw, dict)
            else None
        ),
        "recent_log_tail": _read_log_tail(log_file, max_lines=25),
    }
    return redact_recursive(payload)


def render_status_markdown(payload: dict[str, Any]) -> str:
    """Render a concise Markdown dashboard optimized for AI assistants and humans."""
    lines: list[str] = [
        f"# BharatAlpha Job Status — `{payload['phase']}`",
        "",
        f"> **Mode**: `TRADING_MODE={payload['trading_mode']}` | `LIVE_ORDERS_ENABLED={str(payload['live_orders_enabled']).lower()}` | `READ_ONLY_MODE={payload['read_only_mode']}`",
        "",
        "## Overview",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| **Job** | `{payload['job_name']}` |",
        f"| **Host** | `{payload['host']}` ({payload['os']}) |",
        f"| **Session Date (IST)** | `{payload['session_date']}` |",
        f"| **Phase** | **`{payload['phase']}`** (heartbeat `#{payload['heartbeat_seq']}`) |",
        f"| **Updated (IST)** | `{payload['updated_at_ist']}` |",
        f"| **Updated (Local)** | `{payload['updated_at_local']}` |",
        f"| **Started (IST)** | `{payload['started_at_ist']}` |",
        f"| **Provider / Profile** | `{payload['provider']}` / `{payload['profile']}` |",
        f"| **Symbols** | `{', '.join(payload['symbols'])}` |",
        f"| **Capital (Paper INR)** | `{payload['capital_inr']}` |",
        f"| **Flags** | `observation_only={payload['observation_only']}`, `dry_run={payload['dry_run']}` |",
        f"| **Wrapper PID / Exit Code** | `{payload['wrapper_pid']}` / `{payload['exit_code']}` |",
    ]
    if payload.get("note"):
        lines.append(f"| **Note** | {payload['note']} |")

    rt_health = payload.get("runtime_health")
    if isinstance(rt_health, dict):
        lines.extend(["", "## Runtime Health Breakdown", ""])
        lines.append("| Dimension | State |")
        lines.append("| :--- | :--- |")
        for key in (
            "runner_process_alive",
            "live_state_present",
            "fresh_ticks_received",
            "ticks_accepted",
            "bars_1m_evaluated",
            "ml_model_status",
            "shadow_council_status",
            "post_session_learning_status",
        ):
            if key in rt_health:
                lines.append(f"| `{key}` | `{rt_health[key]}` |")

    preflight = payload.get("preflight")
    if isinstance(preflight, dict):
        lines.extend(["", "## Stage A Preflight", ""])
        lines.append(f"- **Passed**: `{preflight.get('passed')}`")
        reasons = preflight.get("failure_reasons") or []
        if reasons:
            lines.append(f"- **Failure Reasons**: `{', '.join(str(r) for r in reasons)}`")
        checks = preflight.get("checks")
        if isinstance(checks, dict):
            failed = [k for k, v in checks.items() if not v]
            lines.append(
                f"- **Checks**: `{len(checks) - len(failed)}/{len(checks)}` passed"
                + (f" (failed: `{', '.join(failed)}`)" if failed else "")
            )

    live_state = payload.get("live_paper_state")
    if isinstance(live_state, dict):
        lines.extend(["", "## Live Paper Session State (`live_paper_state.json`)", ""])
        lines.append("| Metric | Value |")
        lines.append("| :--- | :--- |")
        for key in (
            "session_status",
            "ticks_accepted",
            "bars_1m_evaluated",
            "trade_count",
            "open_positions_count",
            "total_gross_pnl_inr",
            "total_net_pnl_inr",
            "final_equity_inr",
            "final_risk_state",
            "gate_rejections_count",
            "max_intraday_drawdown_pct",
            "authority_audit_verified",
            "risk_audit_verified",
            "ledger_integrity_verified",
        ):
            if key in live_state:
                lines.append(f"| `{key}` | `{live_state[key]}` |")

    artifacts = payload.get("session_artifacts") or {}
    lines.extend(
        [
            "",
            "## Session Artifacts",
            "",
            f"- Directory exists: `{artifacts.get('exists')}` | Files: `{artifacts.get('file_count')}` | Parquet files: `{artifacts.get('parquet_files')}` | Latest write (IST): `{artifacts.get('latest_mtime_ist')}`",
        ]
    )

    post_eval = payload.get("post_eval_summary")
    if isinstance(post_eval, dict):
        lines.extend(["", "## Post-Session Forward Soak Evaluator", "", "```json", json.dumps(post_eval, indent=2), "```"])

    log_tail = payload.get("recent_log_tail") or []
    if log_tail:
        lines.extend(["", "## Recent Log Tail (Redacted)", "", "```text"])
        lines.extend(log_tail)
        lines.append("```")

    lines.append("")
    return "\n".join(lines)


def _run_git(cwd: Path, args: list[str], *, check: bool = True, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", str(cwd), *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and proc.returncode != 0:
        err = redact_text((proc.stderr or proc.stdout or "").strip())
        raise RuntimeError(f"git {' '.join(args)} failed (exit {proc.returncode}): {err}")
    return proc


class _SimpleFileLock:
    """Cross-platform lock file preventing overlapping telemetry worktree writes."""

    def __init__(self, lock_path: Path, timeout_seconds: float = 30.0) -> None:
        self.lock_path = lock_path
        self.timeout_seconds = timeout_seconds
        self._acquired = False

    def __enter__(self) -> "_SimpleFileLock":
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(f"{os.getpid()}\n")
                self._acquired = True
                return self
            except FileExistsError:
                # Reclaim stale lock if owning process is gone or lock is older than 5 min
                try:
                    age = time.time() - self.lock_path.stat().st_mtime
                    raw_pid = self.lock_path.read_text(encoding="utf-8").strip()
                    owner_alive = raw_pid.isdigit() and _is_pid_alive(int(raw_pid))
                    if age > 300 or not owner_alive:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for telemetry lock: {self.lock_path}")
                time.sleep(0.25)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._acquired:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._acquired = False


def ensure_telemetry_worktree(
    *,
    repo_root: Path,
    worktree_dir: Path,
    branch: str,
    remote: str = "origin",
) -> bool:
    """Ensure an isolated git worktree exists on ``branch`` without touching ``repo_root``.

    Returns True if ``remote/branch`` already existed remotely, False if initialized as a new orphan branch.
    """
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)

    # Prune any stale worktree admin entries first
    _run_git(repo_root, ["worktree", "prune"], check=False)

    ls_remote = _run_git(repo_root, ["ls-remote", "--heads", remote, branch], check=False)
    remote_exists = ls_remote.returncode == 0 and bool(ls_remote.stdout.strip())

    if remote_exists:
        _run_git(repo_root, ["fetch", remote, f"{branch}:refs/remotes/{remote}/{branch}"], check=True)

    git_marker = worktree_dir / ".git"
    if not git_marker.exists():
        if worktree_dir.exists():
            shutil.rmtree(worktree_dir, ignore_errors=True)
        if remote_exists:
            _run_git(
                repo_root,
                ["worktree", "add", "-B", branch, str(worktree_dir), f"refs/remotes/{remote}/{branch}"],
                check=True,
            )
        else:
            # Create detached worktree first, then switch it to a clean orphan branch
            _run_git(repo_root, ["worktree", "add", "--detach", str(worktree_dir), "HEAD"], check=True)
            _run_git(worktree_dir, ["checkout", "--orphan", branch], check=True)
            _run_git(worktree_dir, ["rm", "-rf", "--ignore-unmatch", "."], check=False)
            # Clean any leftover untracked files from detach checkout
            for child in list(worktree_dir.iterdir()):
                if child.name == ".git":
                    continue
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
    else:
        if remote_exists:
            _run_git(worktree_dir, ["checkout", "-B", branch, f"refs/remotes/{remote}/{branch}"], check=True)
        else:
            cur = _run_git(worktree_dir, ["symbolic-ref", "--short", "HEAD"], check=False).stdout.strip()
            if cur != branch:
                _run_git(worktree_dir, ["checkout", "--orphan", branch], check=True)

    return remote_exists


def write_and_sync_status(
    *,
    payload: dict[str, Any],
    repo_root: Path,
    worktree_dir: Path,
    branch: str = DEFAULT_TELEMETRY_BRANCH,
    remote: str = "origin",
    push: bool = True,
    soak_root: Path | None = None,
) -> dict[str, Any]:
    """Write status files into the isolated telemetry worktree and optionally commit & push."""
    lock_path = worktree_dir.parent / f"{worktree_dir.name}.lock"
    with _SimpleFileLock(lock_path):
        ensure_telemetry_worktree(
            repo_root=repo_root,
            worktree_dir=worktree_dir,
            branch=branch,
            remote=remote,
        )

        status_dir = worktree_dir / "status"
        history_dir = status_dir / "history"
        history_dir.mkdir(parents=True, exist_ok=True)

        readme_path = worktree_dir / "README.md"
        readme_path.write_text(_TELEMETRY_README, encoding="utf-8")

        latest_json_path = status_dir / "latest_status.json"
        latest_json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

        latest_md_path = status_dir / "LATEST_STATUS.md"
        latest_md_path.write_text(render_status_markdown(payload), encoding="utf-8")

        if soak_root is not None:
            src_learning_md = Path(soak_root) / "LEARNING_REPORT.md"
            if src_learning_md.exists() and src_learning_md.is_file():
                (status_dir / "LEARNING_REPORT.md").write_text(
                    redact_text(src_learning_md.read_text(encoding="utf-8")),
                    encoding="utf-8",
                )
            src_learning_json = Path(soak_root) / "learning_digest.json"
            if src_learning_json.exists() and src_learning_json.is_file():
                parsed_learning = _safe_load_json(src_learning_json)
                if parsed_learning is not None:
                    (status_dir / "learning_digest.json").write_text(
                        json.dumps(redact_recursive(parsed_learning), indent=2) + "\n",
                        encoding="utf-8",
                    )

        history_entry = {
            "updated_at_ist": payload["updated_at_ist"],
            "phase": payload["phase"],
            "heartbeat_seq": payload["heartbeat_seq"],
            "exit_code": payload["exit_code"],
            "note": payload["note"],
            "ticks_accepted": (payload.get("live_paper_state") or {}).get("ticks_accepted"),
            "bars_1m_evaluated": (payload.get("live_paper_state") or {}).get("bars_1m_evaluated"),
            "trade_count": (payload.get("live_paper_state") or {}).get("trade_count"),
            "total_net_pnl_inr": (payload.get("live_paper_state") or {}).get("total_net_pnl_inr"),
            "file_count": (payload.get("session_artifacts") or {}).get("file_count"),
            "parquet_files": (payload.get("session_artifacts") or {}).get("parquet_files"),
        }
        history_path = history_dir / f"{payload['session_date']}.jsonl"
        with history_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(history_entry) + "\n")

        _run_git(worktree_dir, ["add", "README.md", "status"], check=True)
        diff_check = _run_git(worktree_dir, ["diff", "--cached", "--quiet"], check=False)
        committed = False
        pushed = False
        commit_sha = None
        if diff_check.returncode != 0:
            ist_hhmm = datetime.now(IST_TZ).strftime("%H:%M IST")
            commit_msg = f"status(yoga7i): {payload['session_date']} {payload['phase']} {ist_hhmm} [skip ci]"
            _run_git(worktree_dir, ["commit", "-m", commit_msg], check=True)
            committed = True
            commit_sha = _run_git(worktree_dir, ["rev-parse", "--short", "HEAD"], check=True).stdout.strip()

        if push:
            _run_git(worktree_dir, ["push", remote, f"HEAD:refs/heads/{branch}"], check=True)
            pushed = True

        return {
            "status": "OK",
            "branch": branch,
            "worktree_dir": str(worktree_dir),
            "committed": committed,
            "commit_sha": commit_sha,
            "pushed": pushed,
            "phase": payload["phase"],
            "updated_at_ist": payload["updated_at_ist"],
        }


def write_local_status_reports(payload: dict[str, Any], local_status_dir: Path) -> dict[str, str]:
    """Atomically write redacted local 30-minute status reports independent of Git/GitHub."""
    local_status_dir.mkdir(parents=True, exist_ok=True)
    safe_payload = redact_recursive(payload)
    json_text = json.dumps(safe_payload, indent=2) + "\n"
    md_text = redact_text(render_status_markdown(safe_payload))

    ts_slug = datetime.now(IST_TZ).strftime("%Y%m%d_%H%M%S_IST")
    latest_json = local_status_dir / "LATEST_STATUS.json"
    latest_md = local_status_dir / "LATEST_STATUS.md"
    ts_json = local_status_dir / f"status_{ts_slug}.json"
    ts_md = local_status_dir / f"status_{ts_slug}.md"
    monitor_log = local_status_dir / "monitor.log"

    def _atomic_write(target: Path, text: str) -> None:
        tmp = target.parent / f".{target.name}.{os.getpid()}.tmp"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)

    _atomic_write(latest_json, json_text)
    _atomic_write(latest_md, md_text)
    _atomic_write(ts_json, json_text)
    _atomic_write(ts_md, md_text)

    rt = safe_payload.get("runtime_health") or {}
    log_line = (
        f"[{safe_payload.get('updated_at_ist')}] phase={safe_payload.get('phase')} "
        f"seq={safe_payload.get('heartbeat_seq')} pid_alive={rt.get('runner_process_alive')} "
        f"ticks={rt.get('ticks_accepted')} bars_1m={rt.get('bars_1m_evaluated')} "
        f"ml={rt.get('ml_model_status')} note={safe_payload.get('note')}\n"
    )
    with monitor_log.open("a", encoding="utf-8") as fh:
        fh.write(redact_text(log_line))

    return {
        "local_status_dir": str(local_status_dir),
        "latest_json": str(latest_json),
        "latest_md": str(latest_md),
        "timestamped_json": str(ts_json),
        "timestamped_md": str(ts_md),
        "monitor_log": str(monitor_log),
    }


def _default_worktree_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "BharatAlpha" / "telemetry-worktree"
    return Path.home() / ".bharatalpha" / "telemetry-worktree"


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Publish redacted BharatAlpha job status heartbeats locally and optionally to a Git telemetry branch."
    )
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--worktree-dir", type=Path, default=None)
    parser.add_argument("--branch", type=str, default=DEFAULT_TELEMETRY_BRANCH)
    parser.add_argument("--remote", type=str, default="origin")
    parser.add_argument("--job-name", type=str, default="BharatAlpha-ForwardPaperSoak-LongOnly")
    parser.add_argument("--session-date", type=str, required=True)
    parser.add_argument("--phase", type=str, required=True)
    parser.add_argument("--provider", type=str, default="upstox")
    parser.add_argument("--profile", type=str, default="ORB_BREAKOUT")
    parser.add_argument("--symbols", type=str, default="RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE")
    parser.add_argument("--capital", type=float, default=50000.0)
    parser.add_argument("--soak-root", type=Path, default=None)
    parser.add_argument("--session-dir", type=Path, default=None)
    parser.add_argument("--local-status-dir", type=Path, default=None)
    parser.add_argument("--ml-model", type=Path, default=None)
    parser.add_argument("--log-file", type=Path, default=None)
    parser.add_argument("--preflight-json", type=Path, default=None)
    parser.add_argument("--pid", type=int, default=None)
    parser.add_argument("--wrapper-pid", type=int, default=None)
    parser.add_argument("--runner-pid", type=int, default=None)
    parser.add_argument("--publisher-pid", type=int, default=None)
    parser.add_argument("--exit-code", type=int, default=None)
    parser.add_argument("--started-at-ist", type=str, default=None)
    parser.add_argument("--note", type=str, default="")
    parser.add_argument("--observation-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--local-only", action="store_true", help="Write local status reports only (skip Git worktree sync)")
    parser.add_argument("--push", action="store_true", help="Push commit to remote telemetry branch")
    parser.add_argument(
        "--loop-seconds",
        type=int,
        default=0,
        help="If > 0, run as a periodic heartbeat loop (e.g. 1800 = 30 min) until --watch-pid exits",
    )
    parser.add_argument(
        "--watch-pid",
        type=int,
        default=None,
        help="Parent PID to monitor when --loop-seconds > 0; exits cleanly once PID terminates",
    )
    parser.add_argument(
        "--best-effort",
        action="store_true",
        help="Log git/network errors as warnings and exit 0 so trading is never interrupted",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_cli_parser()
    args = parser.parse_args(argv)

    worktree_dir = args.worktree_dir or _default_worktree_dir()
    symbols = [s.strip().upper() for s in re.split(r"[,\s]+", args.symbols) if s.strip()]
    started_at_ist = args.started_at_ist or datetime.now(IST_TZ).isoformat()
    local_status_dir = args.local_status_dir or (args.session_dir / "status" if args.session_dir else None)

    stop_requested = False

    def _handle_stop(signum: int, frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    def _publish_once(seq: int) -> int:
        payload = build_status_payload(
            job_name=args.job_name,
            session_date=args.session_date,
            phase=args.phase,
            provider=args.provider,
            profile=args.profile,
            symbols=symbols,
            capital_inr=args.capital,
            soak_root=args.soak_root,
            session_dir=args.session_dir,
            log_file=args.log_file,
            preflight_json_path=args.preflight_json,
            pid=args.pid,
            wrapper_pid=args.wrapper_pid,
            runner_pid=args.runner_pid,
            publisher_pid=args.publisher_pid,
            exit_code=args.exit_code,
            observation_only=args.observation_only,
            dry_run=args.dry_run,
            heartbeat_seq=seq,
            note=args.note,
            started_at_ist=started_at_ist,
            ml_model_path=args.ml_model,
        )
        local_written: dict[str, str] | None = None
        if local_status_dir is not None:
            try:
                local_written = write_local_status_reports(payload, local_status_dir)
            except Exception as exc:
                safe_err = redact_text(f"{type(exc).__name__}: {exc}")
                print(json.dumps({"status": "LOCAL_WRITE_WARNING", "error": safe_err}), file=sys.stderr)

        if args.local_only:
            print(json.dumps({"status": "OK_LOCAL_ONLY", "phase": payload["phase"], "local": local_written}))
            return 0

        try:
            result = write_and_sync_status(
                payload=payload,
                repo_root=args.repo_root,
                worktree_dir=worktree_dir,
                branch=args.branch,
                remote=args.remote,
                push=args.push,
                soak_root=args.soak_root,
            )
            if local_written is not None:
                result["local"] = local_written
            print(json.dumps(result))
            return 0
        except Exception as exc:
            safe_err = redact_text(f"{type(exc).__name__}: {exc}")
            print(
                json.dumps({"status": "WARNING", "error": safe_err, "local": local_written}),
                file=sys.stderr,
            )
            return 0 if args.best_effort else 1

    if args.loop_seconds <= 0:
        return _publish_once(seq=0)

    seq = 0
    while not stop_requested:
        # Sleep first so STARTING already sent by wrapper isn't duplicated at t=0
        remaining = args.loop_seconds
        while remaining > 0 and not stop_requested:
            if args.watch_pid is not None and not _is_pid_alive(args.watch_pid):
                return 0
            step = min(5, remaining)
            time.sleep(step)
            remaining -= step
        if stop_requested:
            break
        if args.watch_pid is not None and not _is_pid_alive(args.watch_pid):
            break
        seq += 1
        _publish_once(seq=seq)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
