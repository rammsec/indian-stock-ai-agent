"""Bounded, evidence-producing command execution for BEQC.

* Every command has a hard timeout (Section H policy of the Quality Guardian is preserved).
* Child processes get the paper-only safety environment forced and credential-like variables removed.
* ``shell=True`` is never used.
* Full output is written to ``artifacts/engineering_qa/logs/`` (git-ignored) and summarised into an
  :class:`Evidence` record with exit code, SHA-256 digest and a short excerpt — the evidence is what
  was observed, never what was expected.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Sequence

from .models import AgentRole, Evidence, EvidenceKind, PathTier, ProcessViolationError, VerificationStatus, utc_now_iso
from .safety import REPO_ROOT, _SECRET_ENV_RE, safe_child_environment
from .scope import classify_path

ARTIFACT_ROOT: Final[Path] = REPO_ROOT / "artifacts" / "engineering_qa"
DEFAULT_TIMEOUT_S: Final[int] = 300
MAX_TIMEOUT_S: Final[int] = 1800
MAX_OUTPUT_CHARS: Final[int] = 512_000
EXCERPT_LINES: Final[int] = 25

_SAFETY_ENV_KEYS_UPPER: Final[frozenset[str]] = frozenset(
    {"TRADING_MODE", "LIVE_ORDERS_ENABLED", "LIVE_TRADING_ENABLED", "READ_ONLY_MODE"}
)
_PROTECTED_BRANCH_TOKENS: Final[frozenset[str]] = frozenset(
    {"main", "master", "refs/heads/main", "refs/heads/master", "origin/main", "origin/master"}
)


@dataclass
class PytestSummary:
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    xfailed: int = 0
    xpassed: int = 0
    deselected: int = 0
    parsed: bool = False

    def to_dict(self) -> dict[str, int | bool]:
        return dict(self.__dict__)


_PYTEST_COUNT_RE: Final[re.Pattern[str]] = re.compile(
    r"(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed|deselected)"
)


def parse_pytest_summary(output: str) -> PytestSummary:
    """Parse the final pytest summary line (e.g. ``3 failed, 120 passed, 2 skipped in 12.3s``)."""
    summary = PytestSummary()
    for line in reversed(output.splitlines()):
        if re.search(r"\b(passed|failed|error|errors|no tests ran)\b", line) and (" in " in line or "=" in line):
            for n, kind in _PYTEST_COUNT_RE.findall(line):
                key = "errors" if kind.startswith("error") else kind
                setattr(summary, key, int(n))
            summary.parsed = True
            break
    return summary


def failing_test_ids(output: str) -> list[str]:
    """Extract ``FAILED path::test`` / ``ERROR path::test`` node ids from pytest output."""
    ids = re.findall(r"^(?:FAILED|ERROR)\s+(\S+::\S+|\S+\.py)", output, flags=re.M)
    return list(dict.fromkeys(ids))


_PYTHON_EXE_RE: Final[re.Pattern[str]] = re.compile(r"^python(\d+(\.\d+)*)?(\.exe)?$")
_PYTEST_EXE_RE: Final[re.Pattern[str]] = re.compile(r"^pytest(\.exe)?$")
_ALLOWED_GH_READONLY: Final[frozenset[tuple[str, ...]]] = frozenset(
    {
        ("pr", "view"),
        ("pr", "list"),
        ("pr", "diff"),
        ("pr", "checks"),
        ("issue", "list"),
        ("issue", "view"),
        ("run", "list"),
        ("run", "view"),
        ("auth", "status"),
        ("status",),
    }
)
_DISALLOWED_GIT_GLOBAL_FLAGS: Final[frozenset[str]] = frozenset(
    {"-c", "--config", "--config-env", "--exec-path", "--git-dir", "--work-tree"}
)
_REDACT_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\b(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,})\b"),
    re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|secret|password)\s*[=:]\s*)[^\s\"']+"),
)


def redact_secrets(text: str) -> str:
    """Redact common token/credential patterns from captured command output."""
    out = text
    for pat in _REDACT_PATTERNS:
        if pat.groups == 2:
            out = pat.sub(r"\1[REDACTED]", out)
        elif pat.pattern.startswith(r"\b"):
            out = pat.sub("[REDACTED]", out)
        else:
            out = pat.sub(r"\1[REDACTED]", out)
    return out


def _assert_command_allowed(argv: Sequence[str]) -> None:
    exe_raw = argv[0]
    exe = Path(exe_raw).name.lower()
    lowered = [a.lower() for a in argv[1:]]
    is_python = bool(_PYTHON_EXE_RE.match(exe))
    is_pytest = bool(_PYTEST_EXE_RE.match(exe))
    is_git = exe in ("git", "git.exe")
    is_gh = exe in ("gh", "gh.exe")
    if not (is_python or is_pytest or is_git or is_gh):
        raise ProcessViolationError(f"command gateway refuses non-allowlisted executable: {exe_raw!r}")
    if is_python:
        if not lowered:
            raise ProcessViolationError("command gateway refuses bare interactive python invocation")
        if lowered[0] == "-c":
            raise ProcessViolationError("command gateway refuses arbitrary inline python -c execution")
        if lowered[0] == "-m":
            mod = lowered[1] if len(lowered) >= 2 else ""
            if mod not in ("pytest", "trader.engineering_qa.cli"):
                raise ProcessViolationError(f"command gateway refuses non-allowlisted python module: -m {mod!r}")
        else:
            script_norm = argv[1].replace("\\", "/")
            if not script_norm.endswith("scripts/audit_order_routing_security.py"):
                raise ProcessViolationError(f"command gateway refuses non-allowlisted python script: {argv[1]!r}")
    if is_git:
        if not lowered:
            raise ProcessViolationError("command gateway refuses empty git invocation")
        if any(a.split("=", 1)[0] in _DISALLOWED_GIT_GLOBAL_FLAGS for a in lowered):
            raise ProcessViolationError("command gateway refuses git config/alias/wrapper flags")
        subcmd = lowered[0]
        if subcmd not in _ALLOWED_GIT_SUBCOMMANDS:
            raise ProcessViolationError(f"command gateway refuses disallowed git subcommand: git {subcmd}")
        if subcmd in ("checkout", "switch") and any(_references_protected_branch(a) for a in lowered[1:]):
            raise ProcessViolationError("command gateway refuses switching onto protected branch main/master")
        if subcmd == "branch":
            has_mut_flag = any(a in _PROTECTED_BRANCH_MUTATION_FLAGS for a in argv[2:])
            if has_mut_flag and any(_references_protected_branch(a) for a in lowered[1:]):
                raise ProcessViolationError("command gateway refuses mutating/deleting protected branch main/master")
    if is_gh:
        pair = tuple(lowered[:2]) if len(lowered) >= 2 else tuple(lowered[:1])
        single = tuple(lowered[:1])
        if pair not in _ALLOWED_GH_READONLY and single not in _ALLOWED_GH_READONLY:
            raise ProcessViolationError(f"command gateway refuses non-read-only gh command: gh {' '.join(lowered[:2])}")


def _assert_cwd_allowed(cwd: Path) -> Path:
    resolved = cwd.resolve()
    repo_resolved = REPO_ROOT.resolve()
    tmp_resolved = Path(tempfile.gettempdir()).resolve()
    if resolved.is_relative_to(repo_resolved) or resolved.is_relative_to(tmp_resolved):
        return resolved
    raise ProcessViolationError(f"command gateway refuses cwd outside repository/tmp sandbox: {cwd}")


def _resolve_executable(exe_raw: str) -> str:
    resolved = shutil.which(exe_raw) or (exe_raw if Path(exe_raw).is_file() else "")
    if resolved:
        rp = Path(resolved).resolve()
        if rp.is_relative_to(REPO_ROOT.resolve()) and not str(rp).startswith(str((REPO_ROOT / ".venv").resolve())):
            raise ProcessViolationError(f"command gateway refuses executable inside writable repo root: {rp}")
        return str(rp)
    return exe_raw


def _append_command_audit(
    audit_path: Path,
    *,
    command_id: str,
    role: str,
    executable: str,
    args: list[str],
    cwd: str,
    decision: str,
    started_at: str,
    ended_at: str,
    exit_code: int | None,
    timed_out: bool,
    output_sha256: str | None,
    log_path: str | None,
) -> None:
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    prev_hash = "0" * 64
    if audit_path.exists():
        lines = [ln for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            try:
                prev_hash = str(json.loads(lines[-1]).get("entry_hash", prev_hash))
            except json.JSONDecodeError:
                prev_hash = "CORRUPT"
    entry: dict[str, object] = {
        "command_id": command_id,
        "role": role,
        "executable": executable,
        "args": [redact_secrets(a) for a in args],
        "cwd": cwd,
        "decision": decision,
        "started_at": started_at,
        "ended_at": ended_at,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "output_sha256": output_sha256,
        "log_path": log_path,
        "prev_hash": prev_hash,
    }
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":")).encode("utf-8")
    entry["entry_hash"] = hashlib.sha256(canonical).hexdigest()
    with audit_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def run_with_evidence(
    argv: Sequence[str],
    *,
    description: str,
    role: AgentRole,
    cwd: Path = REPO_ROOT,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    kind: EvidenceKind = EvidenceKind.COMMAND,
    log_dir: Path | None = None,
    extra_env: dict[str, str] | None = None,
) -> Evidence:
    if not argv or not all(isinstance(a, str) for a in argv):
        raise ProcessViolationError("argv must be a non-empty sequence of strings")
    if not (1 <= timeout_s <= MAX_TIMEOUT_S):
        raise ProcessViolationError(f"timeout must be between 1 and {MAX_TIMEOUT_S}s")
    command_id = uuid.uuid4().hex[:12]
    started_at = utc_now_iso()
    audit_path = (log_dir or (ARTIFACT_ROOT / "logs")).parent / "command_audit.jsonl"
    try:
        _assert_command_allowed(argv)
        safe_cwd = _assert_cwd_allowed(cwd)
        exe_resolved = _resolve_executable(argv[0])
    except ProcessViolationError:
        _append_command_audit(
            audit_path,
            command_id=command_id,
            role=role.value,
            executable=argv[0],
            args=list(argv[1:]),
            cwd=str(cwd),
            decision="BLOCKED",
            started_at=started_at,
            ended_at=utc_now_iso(),
            exit_code=None,
            timed_out=False,
            output_sha256=None,
            log_path=None,
        )
        raise
    cwd = safe_cwd
    exec_argv = [exe_resolved, *argv[1:]]
    env = safe_child_environment()
    if extra_env:
        unsafe = [k for k in extra_env if k.upper() in _SAFETY_ENV_KEYS_UPPER]
        if unsafe:
            raise ProcessViolationError(f"extra_env may not override safety variables: {sorted(unsafe)}")
        secrets = [k for k in extra_env if _SECRET_ENV_RE.search(k)]
        if secrets:
            raise ProcessViolationError(f"extra_env may not inject credential/secret variables: {sorted(secrets)}")
        env.update(extra_env)
    log_dir = log_dir or (ARTIFACT_ROOT / "logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = utc_now_iso().replace(":", "").replace("+", "Z")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", description)[:48].strip("_") or "cmd"
    log_path = log_dir / f"{stamp}_{uuid.uuid4().hex[:8]}_{slug}.log"
    cmd_str = shlex.join(exec_argv)
    started = time.monotonic()
    status: VerificationStatus
    try:
        proc = subprocess.run(
            exec_argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout_s, check=False
        )
        output = (proc.stdout or "") + ("\n--- stderr ---\n" + proc.stderr if proc.stderr else "")
        exit_code: int | None = proc.returncode
        status = VerificationStatus.PASS if proc.returncode == 0 else VerificationStatus.FAIL
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        output = out + "\n--- stderr ---\n" + err + f"\n--- TIMEOUT after {timeout_s}s ---"
        exit_code = None
        status = VerificationStatus.TIMEOUT
    except FileNotFoundError as exc:
        output = f"command not found: {exc}"
        exit_code = 127
        status = VerificationStatus.FAIL
    duration = round(time.monotonic() - started, 2)
    output = redact_secrets(output)
    if len(output) > MAX_OUTPUT_CHARS:
        output = output[:MAX_OUTPUT_CHARS] + "\n--- OUTPUT TRUNCATED BY BEQC GATEWAY ---\n"
    header = f"$ {cmd_str}\n# cwd={cwd}\n# started={stamp} duration={duration}s exit={exit_code} status={status.value}\n"
    log_path.write_text(header + output, encoding="utf-8")
    digest = hashlib.sha256(output.encode("utf-8", "replace")).hexdigest()
    excerpt = "\n".join(output.strip().splitlines()[-EXCERPT_LINES:])
    metrics: dict[str, object] = {}
    if "pytest" in cmd_str:
        summary = parse_pytest_summary(output)
        metrics["pytest"] = summary.to_dict()
        metrics["failing_tests"] = failing_test_ids(output)[:50]
    try:
        rel_log = log_path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        rel_log = str(log_path)
    _append_command_audit(
        audit_path,
        command_id=command_id,
        role=role.value,
        executable=exe_resolved,
        args=list(argv[1:]),
        cwd=str(cwd),
        decision="ALLOWED",
        started_at=started_at,
        ended_at=utc_now_iso(),
        exit_code=exit_code,
        timed_out=status is VerificationStatus.TIMEOUT,
        output_sha256=digest,
        log_path=rel_log,
    )
    return Evidence(
        kind=kind,
        description=description,
        recorded_by=role,
        command=cmd_str,
        exit_code=exit_code,
        status=status,
        output_sha256=digest,
        output_excerpt=excerpt,
        log_path=rel_log,
        duration_seconds=duration,
        metrics=metrics,
    )


def backup_paths(paths: Sequence[Path], *, label: str, dest_dir: Path | None = None, repo_root: Path = REPO_ROOT) -> Path:
    """Create a timestamped ``.tar.gz`` (plus SHA-256 manifest) before any operation that could affect local data.

    Only non-FORBIDDEN paths strictly inside the repository (no escaping symlinks, no secrets/.git) are accepted.
    """
    dest_dir = dest_dir or (ARTIFACT_ROOT / "backups")
    dest_dir.mkdir(parents=True, exist_ok=True)
    root = repo_root.resolve()
    resolved: list[Path] = []
    for p in paths:
        raw_p = (root / p) if not Path(p).is_absolute() else Path(p)
        rp = raw_p.resolve()
        if not rp.is_relative_to(root):
            raise ProcessViolationError(f"refusing to back up path outside repository: {p}")
        if not rp.exists():
            raise ProcessViolationError(f"backup source does not exist: {p}")
        cls = classify_path(rp, root)
        if cls.tier is PathTier.FORBIDDEN:
            raise ProcessViolationError(f"refusing to back up FORBIDDEN path `{cls.path}` ({cls.reason})")
        if rp.is_dir():
            for child in rp.rglob("*"):
                if child.is_symlink() and not child.resolve().is_relative_to(root):
                    raise ProcessViolationError(f"refusing to back up symlink escaping repository: {child}")
                child_cls = classify_path(child, root)
                if child_cls.tier is PathTier.FORBIDDEN:
                    raise ProcessViolationError(f"refusing to back up FORBIDDEN nested path `{child_cls.path}` ({child_cls.reason})")
        resolved.append(rp)
    stamp = utc_now_iso().replace(":", "").replace("+", "Z")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", label)[:40].strip("_") or "backup"
    archive = dest_dir / f"{stamp}_{uuid.uuid4().hex[:8]}_{slug}.tar.gz"
    manifest_lines = []
    with tarfile.open(archive, "w:gz") as tar:
        for rp in resolved:
            tar.add(rp, arcname=rp.relative_to(root).as_posix())
            files = [rp] if rp.is_file() else sorted(x for x in rp.rglob("*") if x.is_file())
            for f in files:
                manifest_lines.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(root).as_posix()}")
    archive.with_suffix(".sha256").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    return archive


# ---------------------------------------------------------------------------
# Centralised git helper & safe development workflow utilities (Section 10)
# ---------------------------------------------------------------------------

#: Git subcommands allowed through :func:`run_git`. Pushing to main or merging PRs is never permitted.
_ALLOWED_GIT_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {"rev-parse", "diff", "status", "log", "show", "branch", "checkout", "revert", "add", "commit"}
)
_MUTATING_GIT_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"add", "commit", "revert"})
_PROTECTED_BRANCH_MUTATION_FLAGS: Final[frozenset[str]] = frozenset(
    {"-f", "--force", "-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy"}
)


def _references_protected_branch(arg: str) -> bool:
    norm = arg.strip().lower()
    if norm in _PROTECTED_BRANCH_TOKENS:
        return True
    return norm.endswith(("/main", "/master"))


def run_git(
    args: Sequence[str],
    repo_root: Path = REPO_ROOT,
    *,
    timeout_s: int = 60,
) -> subprocess.CompletedProcess[str]:
    """Execute an allowlisted local ``git`` command safely (no shell, scrubbed env, no push/merge or protected-branch mutation)."""
    if not args or args[0] not in _ALLOWED_GIT_SUBCOMMANDS:
        raise ProcessViolationError(f"disallowed git subcommand: {args[0] if args else '<empty>'!r}")
    if any(a.split("=", 1)[0].lower() in _DISALLOWED_GIT_GLOBAL_FLAGS for a in args):
        raise ProcessViolationError("run_git refuses git config/alias/wrapper flags")
    subcmd = args[0]
    if subcmd == "checkout" and any(_references_protected_branch(a) for a in args[1:]):
        raise ProcessViolationError("BEQC workflow helper refuses to switch onto protected branch main/master")
    if subcmd == "branch":
        has_mut_flag = any(a in _PROTECTED_BRANCH_MUTATION_FLAGS for a in args[1:])
        if has_mut_flag and any(_references_protected_branch(a) for a in args[1:]):
            raise ProcessViolationError("BEQC workflow helper refuses to mutate or delete protected branch main/master")
    env = safe_child_environment()
    if subcmd in _MUTATING_GIT_SUBCOMMANDS:
        br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        cur = br.stdout.strip().lower() if br.returncode == 0 else ""
        if cur in ("", "main", "master"):
            raise ProcessViolationError(f"BEQC refuses git {subcmd} on protected/unknown branch {cur!r}")
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )


def git_dirty_paths(repo_root: Path = REPO_ROOT) -> list[str]:
    """Return repo-relative paths with staged, unstaged or untracked changes (expanded per file)."""
    res = run_git(["status", "--porcelain", "-uall"], repo_root)
    if res.returncode != 0:
        raise ProcessViolationError(f"git status failed: {res.stderr.strip()}")
    paths: list[str] = []
    for line in res.stdout.splitlines():
        if len(line) >= 4:
            path_part = line[3:].strip().strip('"')
            if " -> " in path_part:
                path_part = path_part.split(" -> ", 1)[1].strip().strip('"')
            paths.append(path_part)
    return paths


def check_no_unrelated_dirty_changes(
    owned_paths: Sequence[str],
    repo_root: Path = REPO_ROOT,
) -> list[str]:
    """Return any dirty/untracked paths not inside ``owned_paths`` so BEQC never clobbers user work."""
    owned = {p.replace("\\", "/").rstrip("/") for p in owned_paths}
    unrelated: list[str] = []
    for dirty in git_dirty_paths(repo_root):
        norm = dirty.replace("\\", "/")
        if not any(norm == o or norm.startswith(o + "/") for o in owned):
            unrelated.append(norm)
    return unrelated


def revert_failed_commit(
    commit_sha: str,
    *,
    repo_root: Path = REPO_ROOT,
    require_clean_tree: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Safely revert a single commit authored on a feature branch (never force-resets history)."""
    branch_res = run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root)
    branch = branch_res.stdout.strip().lower() if branch_res.returncode == 0 else ""
    if branch in ("", "main", "master"):
        raise ProcessViolationError(f"refusing to revert commit on branch {branch!r}")
    if require_clean_tree and git_dirty_paths(repo_root):
        raise ProcessViolationError("refusing to revert commit while working tree has uncommitted changes")
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit_sha):
        raise ProcessViolationError(f"invalid commit SHA: {commit_sha!r}")
    return run_git(["revert", "--no-edit", commit_sha], repo_root, timeout_s=120)

