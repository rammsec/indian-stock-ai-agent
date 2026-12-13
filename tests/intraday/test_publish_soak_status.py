"""Tests for BharatAlpha Git telemetry status publisher (scripts/publish_soak_status.py)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts.publish_soak_status import (
    build_status_payload,
    render_status_markdown,
    write_and_sync_status,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def test_build_status_payload_redacts_secrets_and_parses_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UPSTOX_API_KEY", "my_super_secret_api_key_999")
    monkeypatch.setenv("UPSTOX_ANALYTICS_ACCESS_TOKEN", "eyJhbGciOiJIUzI1NiJ9.secretpayload12345.sig987654321")

    soak_root = tmp_path / "forward_soak"
    session_dir = soak_root / "2026-12-14"
    session_dir.mkdir(parents=True)

    (session_dir / "live_paper_state.json").write_text(
        json.dumps(
            {
                "session_date": "2026-12-14",
                "session_status": "COMPLETED",
                "ticks_accepted": 1420,
                "bars_1m_evaluated": 310,
                "trade_count": 2,
                "total_net_pnl_inr": 425.5,
                "live_trading_enabled": False,
                "read_only_mode": True,
            }
        ),
        encoding="utf-8",
    )
    (session_dir / "bars_1m.parquet").write_bytes(b"PAR1")

    log_file = soak_root / "soak_2026-12-14.log"
    log_file.write_text(
        "\n".join(
            [
                "[INFO] Session started",
                "[DEBUG] Authorization: Bearer my_super_secret_api_key_999",
                "[DEBUG] token=eyJhbGciOiJIUzI1NiJ9.secretpayload12345.sig987654321",
                "[DEBUG] wss://wsfeeder-api.upstox.com/feeds?code=one_time_secret_code",
            ]
        ),
        encoding="utf-8",
    )

    preflight_path = tmp_path / "preflight.json"
    preflight_path.write_text(
        json.dumps({"passed": True, "checks": {"live_trading_disabled": True}, "failure_reasons": []}),
        encoding="utf-8",
    )

    payload = build_status_payload(
        job_name="BharatAlpha-ForwardPaperSoak-LongOnly",
        session_date="2026-12-14",
        phase="RUNNING",
        provider="upstox",
        profile="ORB_BREAKOUT",
        symbols=["RELIANCE", "TCS"],
        capital_inr=50000.0,
        soak_root=soak_root,
        session_dir=session_dir,
        log_file=log_file,
        preflight_json_path=preflight_path,
        pid=12345,
        heartbeat_seq=2,
        note="30-min heartbeat",
    )

    serialized = json.dumps(payload)
    md = render_status_markdown(payload)
    for secret in (
        "my_super_secret_api_key_999",
        "secretpayload12345",
        "one_time_secret_code",
    ):
        assert secret not in serialized
        assert secret not in md

    assert payload["trading_mode"] == "PAPER"
    assert payload["live_orders_enabled"] is False
    assert payload["live_paper_state"]["ticks_accepted"] == 1420
    assert payload["session_artifacts"]["parquet_files"] == 1
    assert payload["preflight"]["passed"] is True
    assert "# BharatAlpha Job Status — `RUNNING`" in md


def test_write_and_sync_status_pushes_to_orphan_telemetry_branch_without_dirtying_main(
    tmp_path: Path,
) -> None:
    remote_repo = tmp_path / "remote.git"
    local_repo = tmp_path / "local"
    worktree_dir = tmp_path / "telemetry-worktree"

    remote_repo.mkdir()
    _git(remote_repo, "init", "--bare")

    local_repo.mkdir()
    _git(local_repo, "init")
    _git(local_repo, "config", "user.name", "Test Runner")
    _git(local_repo, "config", "user.email", "test@example.com")
    (local_repo / "README.md").write_text("main repo\n", encoding="utf-8")
    _git(local_repo, "add", "README.md")
    _git(local_repo, "commit", "-m", "initial commit")
    _git(local_repo, "remote", "add", "origin", str(remote_repo))
    _git(local_repo, "push", "-u", "origin", "HEAD:main")

    # First publish creates orphan branch telemetry/yoga7i-status on remote
    p1 = build_status_payload(
        job_name="BharatAlpha-ForwardPaperSoak-LongOnly",
        session_date="2026-12-14",
        phase="STARTING",
        provider="upstox",
        profile="ORB_BREAKOUT",
        symbols=["RELIANCE"],
        capital_inr=50000.0,
        soak_root=None,
        session_dir=None,
        log_file=None,
    )
    res1 = write_and_sync_status(
        payload=p1,
        repo_root=local_repo,
        worktree_dir=worktree_dir,
        branch="telemetry/yoga7i-status",
        push=True,
    )
    assert res1["committed"] is True
    assert res1["pushed"] is True

    # Second publish appends to history and updates latest_status.json
    p2 = build_status_payload(
        job_name="BharatAlpha-ForwardPaperSoak-LongOnly",
        session_date="2026-12-14",
        phase="RUNNING",
        provider="upstox",
        profile="ORB_BREAKOUT",
        symbols=["RELIANCE"],
        capital_inr=50000.0,
        soak_root=None,
        session_dir=None,
        log_file=None,
        heartbeat_seq=1,
    )
    res2 = write_and_sync_status(
        payload=p2,
        repo_root=local_repo,
        worktree_dir=worktree_dir,
        branch="telemetry/yoga7i-status",
        push=True,
    )
    assert res2["committed"] is True
    assert res2["pushed"] is True

    # Main working tree remains completely untouched and clean
    assert _git(local_repo, "status", "--porcelain") == ""

    # Verify remote telemetry branch has latest status and 2 history lines
    latest_raw = _git(remote_repo, "show", "telemetry/yoga7i-status:status/latest_status.json")
    latest = json.loads(latest_raw)
    assert latest["phase"] == "RUNNING"
    assert latest["heartbeat_seq"] == 1

    hist_raw = _git(remote_repo, "show", "telemetry/yoga7i-status:status/history/2026-12-14.jsonl")
    hist_lines = [json.loads(line) for line in hist_raw.splitlines() if line.strip()]
    assert [h["phase"] for h in hist_lines] == ["STARTING", "RUNNING"]


def test_local_only_status_reports_and_ps1_four_safety_invariants(tmp_path: Path, monkeypatch) -> None:
    """Verify local status reports write atomically without GitHub, redact secrets, and PS1 sets all 4 flags."""
    from scripts.publish_soak_status import main as status_main

    secret_val = "upstox_secret_local_status_998877"
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", secret_val)

    soak_root = tmp_path / "forward_soak"
    session_dir = soak_root / "2026-12-14"
    session_dir.mkdir(parents=True)
    (session_dir / "live_paper_state.json").write_text(
        json.dumps(
            {
                "session_date": "2026-12-14",
                "session_status": "RUNNING",
                "ticks_accepted": 42,
                "bars_1m_evaluated": 5,
                "trade_count": 1,
                "final_risk_state": "ACTIVE",
            }
        ),
        encoding="utf-8",
    )
    ml_model = tmp_path / "setup_scorer_1m.json"
    ml_model.write_text('{"version": 1}\n', encoding="utf-8")

    rc = status_main(
        [
            "--session-date",
            "2026-12-14",
            "--phase",
            "RUNNING",
            "--soak-root",
            str(soak_root),
            "--session-dir",
            str(session_dir),
            "--ml-model",
            str(ml_model),
            "--note",
            f"Bearer {secret_val}",
            "--local-only",
        ]
    )
    assert rc == 0

    status_dir = session_dir / "status"
    latest_json = status_dir / "LATEST_STATUS.json"
    latest_md = status_dir / "LATEST_STATUS.md"
    monitor_log = status_dir / "monitor.log"
    assert latest_json.exists()
    assert latest_md.exists()
    assert monitor_log.exists()
    assert len(list(status_dir.glob("status_*_IST.json"))) == 1
    assert len(list(status_dir.glob("status_*_IST.md"))) == 1

    # Zero secret leakage in any local report
    for p in (latest_json, latest_md, monitor_log):
        text = p.read_text(encoding="utf-8")
        assert secret_val not in text

    data = json.loads(latest_json.read_text(encoding="utf-8"))
    rt = data["runtime_health"]
    assert rt["fresh_ticks_received"] is True
    assert rt["ticks_accepted"] == 42
    assert rt["bars_1m_evaluated"] == 5
    assert rt["ml_model_status"] == "LOADED_FILE_VERIFIED"

    # Verify Windows wrapper explicitly enforces all four safety env vars and local-only fallback
    ps1_text = (Path(__file__).resolve().parents[2] / "scripts/windows/run_bharatalpha_soak.ps1").read_text(
        encoding="utf-8"
    )
    for required_env in (
        'SetEnvironmentVariable("TRADING_MODE", "PAPER"',
        'SetEnvironmentVariable("LIVE_ORDERS_ENABLED", "false"',
        'SetEnvironmentVariable("LIVE_TRADING_ENABLED", "false"',
        'SetEnvironmentVariable("READ_ONLY_MODE", "true"',
        "--local-only",
    ):
        assert required_env in ps1_text
