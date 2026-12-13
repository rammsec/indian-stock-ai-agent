"""Strictly Read-Only Git & GitHub CLI Integration for BharatAlpha Autonomous Auditor.

HARD INVARIANTS:
- NEVER merges pull requests (`gh pr merge` is prohibited).
- NEVER pushes to `main` or mutates remote repositories.
- NEVER queries or prints GitHub repository secret values.
- Redacts all log text before returning to callers.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from .evidence import redact_sensitive_text


class ReadOnlyGitHubClient:
    """Strictly read-only wrapper around `git` and `gh` CLIs for audit evidence collection."""

    def __init__(self, repo_root: Path, *, timeout_seconds: float = 20.0) -> None:
        self.repo_root = repo_root
        self.timeout_seconds = timeout_seconds

    def _run_readonly(self, cmd: list[str]) -> tuple[int | None, str, str, str | None]:
        """Run an allowlisted read-only command. Rejects mutating subcommands fail-closed."""
        if not cmd:
            return None, "", "", "Empty command"
        binary = cmd[0]
        if binary == "git":
            allowed_git = {"rev-parse", "branch", "status", "diff", "log", "show"}
            if len(cmd) < 2 or cmd[1] not in allowed_git:
                raise RuntimeError(f"SAFETY VIOLATION: Disallowed git subcommand in read-only client: {cmd!r}")
        elif binary == "gh":
            allowed_gh = {("pr", "view"), ("pr", "list"), ("run", "list"), ("run", "view"), ("auth", "status")}
            if len(cmd) < 3 or (cmd[1], cmd[2]) not in allowed_gh:
                raise RuntimeError(f"SAFETY VIOLATION: Disallowed gh subcommand in read-only client: {cmd!r}")
        else:
            raise RuntimeError(f"SAFETY VIOLATION: Disallowed binary in read-only client: {binary!r}")

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
            return proc.returncode, proc.stdout or "", proc.stderr or "", None
        except subprocess.TimeoutExpired:
            return None, "", "", f"Command timed out after {self.timeout_seconds}s"
        except FileNotFoundError:
            return None, "", "", f"Executable `{binary}` not found"
        except OSError as exc:
            return None, "", "", f"OS error executing `{binary}`: {type(exc).__name__}"

    def current_branch(self) -> str | None:
        rc, out, _, err = self._run_readonly(["git", "rev-parse", "--abbrev-ref", "HEAD"])
        if err is None and rc == 0 and out.strip():
            return out.strip()
        return None

    def rev_parse(self, ref: str) -> str | None:
        if not ref or ref.startswith("-"):
            return None
        rc, out, _, err = self._run_readonly(["git", "rev-parse", "--verify", "--quiet", ref])
        if err is None and rc == 0 and out.strip():
            return out.strip()
        return None

    def working_tree_status(self) -> list[str]:
        rc, out, _, err = self._run_readonly(["git", "status", "--short"])
        if err is None and rc == 0:
            return [line for line in out.splitlines() if line.strip()]
        return []

    def is_gh_available(self) -> bool:
        rc, _, _, err = self._run_readonly(["gh", "auth", "status"])
        return err is None and rc == 0

    def get_pr_metadata(self, pr_number: int) -> dict[str, Any] | None:
        fields = "number,title,state,headRefName,headRefOid,baseRefName,mergeable,statusCheckRollup,url"
        rc, out, _, err = self._run_readonly(["gh", "pr", "view", str(pr_number), "--json", fields])
        if err is not None or rc != 0:
            return None
        try:
            data = json.loads(out)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    def list_workflow_runs(self, *, branch: str | None = None, limit: int = 10) -> tuple[list[dict[str, Any]] | None, str | None]:
        cmd = [
            "gh",
            "run",
            "list",
            "--limit",
            str(limit),
            "--json",
            "databaseId,workflowName,status,conclusion,headSha,createdAt,event,url,headBranch",
        ]
        if branch:
            cmd.extend(["--branch", branch])
        rc, out, stderr, err = self._run_readonly(cmd)
        if err is not None:
            return None, err
        if rc != 0:
            return None, redact_sensitive_text(stderr.strip() or f"gh run list failed (exit={rc})")
        try:
            parsed = json.loads(out)
            if isinstance(parsed, list):
                return parsed, None
            return None, "Unexpected non-list JSON from gh run list"
        except json.JSONDecodeError as exc:
            return None, f"Invalid JSON from gh run list: {exc.msg}"

    def get_run_jobs(self, run_id: str | int) -> tuple[dict[str, Any] | None, str | None]:
        cmd = [
            "gh",
            "run",
            "view",
            str(run_id),
            "--json",
            "databaseId,workflowName,status,conclusion,headSha,jobs,url",
        ]
        rc, out, stderr, err = self._run_readonly(cmd)
        if err is not None:
            return None, err
        if rc != 0:
            return None, redact_sensitive_text(stderr.strip() or f"gh run view failed (exit={rc})")
        try:
            parsed = json.loads(out)
            return (parsed, None) if isinstance(parsed, dict) else (None, "Unexpected non-dict JSON from gh run view")
        except json.JSONDecodeError as exc:
            return None, f"Invalid JSON from gh run view: {exc.msg}"

    def get_run_failure_logs(self, run_id: str | int, *, max_lines: int = 1500) -> tuple[list[str], str, str | None]:
        """Fetch failed-step logs for a run. Returns (lines, log_completeness, error)."""
        rc, out, stderr, err = self._run_readonly(["gh", "run", "view", str(run_id), "--log-failed"])
        if err is not None:
            return [], "UNAVAILABLE", err
        if rc != 0:
            return [], "UNAVAILABLE", redact_sensitive_text(stderr.strip() or f"gh run view --log-failed exited {rc}")
        safe_lines = [redact_sensitive_text(line) for line in out.splitlines()]
        if not safe_lines:
            return [], "UNAVAILABLE", "No failed-step log lines returned"
        if len(safe_lines) > max_lines:
            return safe_lines[-max_lines:], "EXCERPT", None
        return safe_lines, "FAILED_STEPS_ONLY", None

    def read_git_object(self, spec: str) -> tuple[str | None, str | None]:
        """Read a git object via `git show <spec>` (e.g., remote telemetry branch JSON)."""
        rc, out, stderr, err = self._run_readonly(["git", "show", spec])
        if err is not None:
            return None, err
        if rc != 0:
            return None, redact_sensitive_text(stderr.strip() or f"git show {spec} exited {rc}")
        return redact_sensitive_text(out), None

    def get_git_diff_patch(self, base_ref: str | None) -> str:
        """Capture read-only unified diff against base_ref for evidence packaging."""
        if not base_ref or base_ref.startswith("-"):
            return ""
        rc, out, _, err = self._run_readonly(["git", "diff", f"{base_ref}...HEAD"])
        if err is not None or rc != 0:
            return ""
        return redact_sensitive_text(out)
