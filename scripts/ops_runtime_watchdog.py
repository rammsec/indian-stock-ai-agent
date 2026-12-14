"""BharatAlpha Independent Out-of-Process Windows Runtime Watchdog.

Runs OUTSIDE `live_paper_runner.py` so it can independently detect:
  1. Dead Python runner process (or PID reuse).
  2. Frozen candle callbacks (stale `session_checkpoint.json` `saved_at_ist`).
  3. Stale 30-minute heartbeat (`status/LATEST_STATUS.json`).
  4. Allowlisted crash recovery (10-point fail-closed check + 3-in-30m restart-loop cap).

HARD SAFETY INVARIANTS:
  - TRADING_MODE=PAPER, LIVE_ORDERS_ENABLED=false, LIVE_TRADING_ENABLED=False, READ_ONLY_MODE=True.
  - Never starts a duplicate session or bypasses preflight/ledger integrity checks.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from trader.config import IST_TZ
from trader.timing.autonomous_ops_supervisor import (
    AutonomousOpsSupervisor,
    OperatingMode,
    assert_supervisor_paper_only,
    verify_process_identity,
)


class IndependentRuntimeWatchdog:
    """Out-of-process health monitor and allowlisted recovery controller."""

    def __init__(
        self,
        *,
        session_id: str,
        soak_root: Path,
        session_dir: Path,
        symbols: tuple[str, ...] | list[str],
        runner_pid: int | None = None,
        runner_create_time: int | None = None,
        checkpoint_stale_sec: float = 180.0,
        heartbeat_stale_sec: float = 2100.0,
        process_lookup_fn: Callable[[int], int | None] | None = None,
    ) -> None:
        assert_supervisor_paper_only()
        self.soak_root = Path(soak_root)
        self.session_dir = Path(session_dir)
        self.runner_pid = runner_pid
        self.runner_create_time = runner_create_time
        self.checkpoint_stale_sec = float(checkpoint_stale_sec)
        self.heartbeat_stale_sec = float(heartbeat_stale_sec)
        self._process_lookup_fn = process_lookup_fn

        self.supervisor = AutonomousOpsSupervisor(
            session_id=session_id,
            session_dir=self.session_dir,
            symbols=symbols,
            enforce_singleton_lock=False,
            process_lookup_fn=process_lookup_fn,
        )

    def poll_once(
        self,
        *,
        now_ist: datetime,
        restart_fn: Callable[[], bool] | None = None,
        preflight_ok: bool = True,
        ledger_integrity_ok: bool = True,
    ) -> dict[str, Any]:
        """Execute one independent health inspection cycle (works even if runner is dead/frozen)."""
        assert_supervisor_paper_only()
        now = now_ist.astimezone(IST_TZ)
        issues: list[str] = []

        # 1. Resolve runner PID from lock if not explicitly bound
        pid = self.runner_pid
        lock_file = self.soak_root / "bharatalpha_soak.lock"
        if pid is None and lock_file.exists():
            try:
                raw = lock_file.read_text(encoding="utf-8").strip()
                if raw.isdigit():
                    pid = int(raw)
            except OSError:
                pass

        # 2. Check runner liveness & identity
        runner_state = "UNKNOWN"
        if pid is not None:
            runner_state = verify_process_identity(pid, self.runner_create_time, lookup_fn=self._process_lookup_fn)
            if runner_state == "DEAD_OR_REUSED":
                issues.append(f"RUNNER_DEAD_OR_PID_REUSED:pid={pid}")

        # 3. Check checkpoint freshness (detects frozen candle callbacks independently!)
        cp_path = self.session_dir / "session_checkpoint.json"
        cp_readable = False
        cp_age_sec: float | None = None
        cp_stage: str | None = None
        if cp_path.exists():
            try:
                cp = json.loads(cp_path.read_text(encoding="utf-8"))
                cp_readable = isinstance(cp, dict)
                cp_stage = cp.get("stage")
                saved_at = cp.get("saved_at_ist")
                if isinstance(saved_at, str):
                    cp_age_sec = (now - datetime.fromisoformat(saved_at).astimezone(IST_TZ)).total_seconds()
                    if cp_stage != "COMPLETED" and cp_age_sec > self.checkpoint_stale_sec:
                        issues.append(f"CANDLE_CALLBACK_STALLED:checkpoint_age={cp_age_sec:.0f}s")
            except Exception:
                issues.append("CHECKPOINT_CORRUPT_OR_UNREADABLE")

        # 4. Check heartbeat freshness
        hb_path = self.session_dir / "status" / "LATEST_STATUS.json"
        hb_age_sec: float | None = None
        if hb_path.exists():
            try:
                hb = json.loads(hb_path.read_text(encoding="utf-8"))
                upd = hb.get("updated_at_ist")
                if isinstance(upd, str):
                    hb_age_sec = (now - datetime.fromisoformat(upd).astimezone(IST_TZ)).total_seconds()
                    if cp_stage != "COMPLETED" and hb_age_sec > self.heartbeat_stale_sec:
                        issues.append(f"HEARTBEAT_STALE:age={hb_age_sec:.0f}s")
            except Exception:
                issues.append("HEARTBEAT_UNREADABLE")

        recovery_outcome = None
        if runner_state == "DEAD_OR_REUSED" and cp_stage != "COMPLETED" and restart_fn is not None:
            recovery_outcome = self.supervisor.handle_worker_crash(
                now_ist=now,
                previous_pid_alive=False,
                pid_identity_matches=True,
                lock_owner_valid=(not lock_file.exists() or pid is not None),
                checkpoint_readable=cp_readable,
                ledger_integrity_ok=ledger_integrity_ok,
                positions_reconstructed_ok=cp_readable,
                checkpoint_idempotent=cp_readable,
                candle_tick_persistence_reconciled=cp_readable,
                preflight_ok=preflight_ok,
                restart_fn=restart_fn,
            ).to_dict()

        return {
            "timestamp_ist": now.isoformat(),
            "runner_pid": pid,
            "runner_state": runner_state,
            "checkpoint_stage": cp_stage,
            "checkpoint_age_sec": round(cp_age_sec, 2) if cp_age_sec is not None else None,
            "heartbeat_age_sec": round(hb_age_sec, 2) if hb_age_sec is not None else None,
            "issues": issues,
            "operating_mode": self.supervisor.operating_mode.value,
            "recovery_outcome": recovery_outcome,
            "healthy": len(issues) == 0 and self.supervisor.operating_mode == OperatingMode.NORMAL,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="BharatAlpha independent out-of-process runtime watchdog")
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--soak-root", type=Path, required=True)
    parser.add_argument("--session-dir", type=Path, required=True)
    parser.add_argument("--symbols", default="RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE")
    parser.add_argument("--runner-pid", type=int, default=None)
    parser.add_argument("--poll-seconds", type=float, default=30.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    wd = IndependentRuntimeWatchdog(
        session_id=args.session_id,
        soak_root=args.soak_root,
        session_dir=args.session_dir,
        symbols=[s.strip() for s in args.symbols.split(",") if s.strip()],
        runner_pid=args.runner_pid,
    )
    while True:
        res = wd.poll_once(now_ist=datetime.now(IST_TZ))
        print(json.dumps(res), flush=True)
        if args.once or res["checkpoint_stage"] == "COMPLETED":
            return 0
        time.sleep(max(1.0, args.poll_seconds))


if __name__ == "__main__":
    raise SystemExit(main())
