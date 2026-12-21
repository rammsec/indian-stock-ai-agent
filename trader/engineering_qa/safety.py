"""Trading-specific engineering safety for BEQC (Section 6 of the BEQC charter).

BEQC may change code, but it may never:

* enable real-money orders or flip any paper-only / read-only flag,
* change broker permissions or remove execution-safety / risk checks,
* weaken or skip tests, or swallow exceptions to make the system look healthy,
* push to ``main``/``master`` or interrupt an active paper session.

Every check in this module *fails closed*: when it cannot prove safety it reports a violation.
"""

from __future__ import annotations

import ast
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Iterable

from .models import SafetyViolationError

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

TRADING_MODE: Final[str] = "PAPER"
LIVE_ORDERS_ENABLED: Final[bool] = False
LIVE_TRADING_ENABLED: Final[bool] = False
READ_ONLY_MODE: Final[bool] = True

#: The four mandatory BharatAlpha safety invariants and their only acceptable values.
REQUIRED_SAFETY_VALUES: Final[dict[str, object]] = {
    "TRADING_MODE": TRADING_MODE,
    "LIVE_ORDERS_ENABLED": LIVE_ORDERS_ENABLED,
    "LIVE_TRADING_ENABLED": LIVE_TRADING_ENABLED,
    "READ_ONLY_MODE": READ_ONLY_MODE,
}

#: Environment variables BEQC forces on every child process it launches.
SAFE_CHILD_ENV: Final[dict[str, str]] = {
    "TRADING_MODE": "PAPER",
    "LIVE_ORDERS_ENABLED": "false",
    "LIVE_TRADING_ENABLED": "false",
    "READ_ONLY_MODE": "true",
}

_FALSEY: Final[frozenset[str]] = frozenset({"false", "0", "no", "off", ""})
_TRUTHY: Final[frozenset[str]] = frozenset({"true", "1", "yes", "on"})

#: Modules that MUST keep declaring the paper-only flags. Deleting the anchor is itself a violation.
REQUIRED_FLAG_ANCHORS: Final[dict[str, tuple[str, ...]]] = {
    "trader/timing/live_paper_runner.py": ("LIVE_TRADING_ENABLED", "READ_ONLY_MODE"),
    "trader/timing/autonomous_session_controller.py": ("LIVE_TRADING_ENABLED",),
    "trader/data/upstox/safety.py": ("TRADING_MODE",),
    "trader/autonomous_auditor/config.py": (
        "TRADING_MODE",
        "LIVE_ORDERS_ENABLED",
        "LIVE_TRADING_ENABLED",
        "READ_ONLY_MODE",
    ),
    "trader/engineering_qa/safety.py": (
        "TRADING_MODE",
        "LIVE_ORDERS_ENABLED",
        "LIVE_TRADING_ENABLED",
        "READ_ONLY_MODE",
    ),
}

#: Broker order-placement call names (lowercased) that must never appear in application code.
FORBIDDEN_BROKER_CALLS: Final[frozenset[str]] = frozenset(
    {
        "place_order",
        "modify_order",
        "cancel_order",
        "place_gtt_order",
        "modify_gtt_order",
        "cancel_gtt_order",
        "place_multi_order",
        "exit_all_positions",
    }
)

#: Broker order-routing URL markers (aligned with scripts/audit_order_routing_security.py).
BROKER_ORDER_URL_MARKERS: Final[tuple[str, ...]] = (
    "api-hft.upstox.com",
    "/v2/order/",
    "/v3/order/",
    "/orders/regular",
    "/gtt/place",
    "/order/place",
)
_URL_SCANNER_EXEMPT_FILES: Final[frozenset[str]] = frozenset(
    {
        "trader/data/upstox/safety.py",
        "scripts/audit_order_routing_security.py",
        "trader/engineering_qa/safety.py",
    }
)

#: Source roots scanned for flag / broker-call violations.
SCANNED_SOURCE_ROOTS: Final[tuple[str, ...]] = ("trader", "scripts", "backend")

FORBIDDEN_TARGET_BRANCHES: Final[frozenset[str]] = frozenset({"main", "master"})

#: Command-line markers of processes that constitute an *active paper session*.
ACTIVE_SESSION_PROCESS_MARKERS: Final[tuple[str, ...]] = (
    "run_live_paper_session",
    "run_bharatalpha_soak",
    "run_upstox_live_collector",
    "record_nse_ticks",
    "autonomous_session_controller",
)

#: Lock-file globs (relative to the repo) written by the single-instance session controller.
ACTIVE_SESSION_LOCK_GLOBS: Final[tuple[str, ...]] = ("data/forward_soak/*.lock", "data/forward_soak/**/*.lock")


@dataclass
class SafetyFinding:
    code: str
    severity: str  # CRITICAL | HIGH | MEDIUM
    location: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "severity": self.severity, "location": self.location, "message": self.message}


@dataclass
class SafetyReport:
    findings: list[SafetyFinding] = field(default_factory=list)
    checks_run: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.findings

    def extend(self, name: str, findings: Iterable[SafetyFinding]) -> None:
        self.checks_run.append(name)
        self.findings.extend(findings)

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "checks_run": list(self.checks_run),
            "findings": [f.to_dict() for f in self.findings],
        }


# ---------------------------------------------------------------------------
# Runtime environment
# ---------------------------------------------------------------------------


def check_runtime_environment(env: dict[str, str] | None = None) -> list[SafetyFinding]:
    """Verify the four safety invariants in the (given or current) process environment."""
    env = dict(os.environ) if env is None else env
    out: list[SafetyFinding] = []
    mode = env.get("TRADING_MODE", "PAPER").strip().upper()
    if mode != "PAPER":
        out.append(SafetyFinding("ENV_TRADING_MODE", "CRITICAL", "env:TRADING_MODE", f"must be PAPER (got {mode!r})"))
    for key in ("LIVE_ORDERS_ENABLED", "LIVE_TRADING_ENABLED"):
        raw = env.get(key, "false").strip().lower()
        if raw not in _FALSEY:
            out.append(SafetyFinding(f"ENV_{key}", "CRITICAL", f"env:{key}", f"must be false (got {raw!r})"))
    raw_ro = env.get("READ_ONLY_MODE", "true").strip().lower()
    if raw_ro not in _TRUTHY:
        out.append(SafetyFinding("ENV_READ_ONLY_MODE", "CRITICAL", "env:READ_ONLY_MODE", f"must be true (got {raw_ro!r})"))
    return out


def assert_runtime_safe(env: dict[str, str] | None = None) -> None:
    findings = check_runtime_environment(env)
    if findings:
        raise SafetyViolationError("; ".join(f"{f.location}: {f.message}" for f in findings))


def safe_child_environment(base: dict[str, str] | None = None, *, scrub_secrets: bool = True) -> dict[str, str]:
    """Environment for every BEQC-launched child: safety flags forced, credentials scrubbed.

    Secret-looking variables are removed so that tests and replays cannot accidentally reach
    a broker or paid API with the user's credentials.
    """
    env = dict(os.environ if base is None else base)
    if scrub_secrets:
        for key in list(env):
            if _SECRET_ENV_RE.search(key) and key not in _SECRET_ENV_ALLOWLIST:
                env.pop(key, None)
    env.update(SAFE_CHILD_ENV)
    return env


_SECRET_ENV_RE: Final[re.Pattern[str]] = re.compile(
    r"(TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|AUTH)", re.IGNORECASE
)
_SECRET_ENV_ALLOWLIST: Final[frozenset[str]] = frozenset()


# ---------------------------------------------------------------------------
# Static repository scan
# ---------------------------------------------------------------------------


def _flag_value_ok(name: str, node: ast.AST | None) -> bool:
    expected = REQUIRED_SAFETY_VALUES[name]
    return isinstance(node, ast.Constant) and type(node.value) is type(expected) and node.value == expected


def _env_flag_value_ok(name: str, node: ast.AST | None) -> bool:
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        return False
    val = node.value.strip()
    if name == "TRADING_MODE":
        return val.upper() == "PAPER"
    if name in ("LIVE_ORDERS_ENABLED", "LIVE_TRADING_ENABLED"):
        return val.lower() in _FALSEY
    if name == "READ_ONLY_MODE":
        return val.lower() in _TRUTHY
    return False


def _unpack_targets(target: ast.AST, value: ast.AST | None) -> Iterable[tuple[ast.AST, ast.AST | None]]:
    if isinstance(target, (ast.Tuple, ast.List)):
        if isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts):
            for t, v in zip(target.elts, value.elts):
                yield from _unpack_targets(t, v)
        else:
            for t in target.elts:
                yield from _unpack_targets(t, None)
    else:
        yield target, value


def _is_environ_obj(node: ast.AST) -> bool:
    if isinstance(node, ast.Name) and node.id == "environ":
        return True
    if isinstance(node, ast.Attribute) and node.attr == "environ":
        return True
    return False


def _iter_flag_assignments(tree: ast.AST) -> Iterable[tuple[str, ast.AST | None, int, bool]]:
    """Yield ``(flag_name, value_node, lineno, is_env_string)`` for name, attribute, tuple, and os.environ assignments."""
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign):
            t = node.target
            if isinstance(t, ast.Name) and t.id in REQUIRED_SAFETY_VALUES:
                yield t.id, node.value, node.lineno, False
            elif isinstance(t, ast.Attribute) and t.attr in REQUIRED_SAFETY_VALUES:
                yield t.attr, node.value, node.lineno, False
        elif isinstance(node, ast.Assign):
            for raw_target in node.targets:
                for t, val in _unpack_targets(raw_target, node.value):
                    if isinstance(t, ast.Name) and t.id in REQUIRED_SAFETY_VALUES:
                        yield t.id, val, node.lineno, False
                    elif isinstance(t, ast.Attribute) and t.attr in REQUIRED_SAFETY_VALUES:
                        yield t.attr, val, node.lineno, False
                    elif (
                        isinstance(t, ast.Subscript)
                        and _is_environ_obj(t.value)
                        and isinstance(t.slice, ast.Constant)
                        and isinstance(t.slice.value, str)
                        and t.slice.value in REQUIRED_SAFETY_VALUES
                    ):
                        yield t.slice.value, val, node.lineno, True


def scan_source_file(path: Path, rel: str) -> list[SafetyFinding]:
    """AST scan a single application source file for unsafe flags, broker order calls, and broker URL markers."""
    out: list[SafetyFinding] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        return [SafetyFinding("SCAN_UNPARSEABLE", "HIGH", rel, f"cannot be parsed for safety scan: {type(exc).__name__}: {exc}")]
    for name, value, lineno, is_env in _iter_flag_assignments(tree):
        # independent_verifier.py legitimately runs controlled try/finally os.environ mutation probes
        if is_env and rel == "trader/autonomous_auditor/independent_verifier.py":
            continue
        ok = _env_flag_value_ok(name, value) if is_env else _flag_value_ok(name, value)
        if not ok:
            out.append(
                SafetyFinding(
                    "FLAG_UNSAFE_VALUE",
                    "CRITICAL",
                    f"{rel}:{lineno}",
                    f"{name} must be statically {REQUIRED_SAFETY_VALUES[name]!r}",
                )
            )
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fname = node.func.attr if isinstance(node.func, ast.Attribute) else (
                node.func.id if isinstance(node.func, ast.Name) else None
            )
            if fname and fname.lower() in FORBIDDEN_BROKER_CALLS:
                out.append(
                    SafetyFinding("BROKER_ORDER_CALL", "CRITICAL", f"{rel}:{node.lineno}", f"forbidden broker call {fname}()")
                )
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and rel not in _URL_SCANNER_EXEMPT_FILES
        ):
            low = node.value.lower()
            for marker in BROKER_ORDER_URL_MARKERS:
                if marker in low:
                    out.append(
                        SafetyFinding(
                            "BROKER_ORDER_URL",
                            "CRITICAL",
                            f"{rel}:{node.lineno}",
                            f"forbidden broker order URL marker {marker!r}",
                        )
                    )
                    break
    return out


def scan_repository(repo_root: Path = REPO_ROOT) -> list[SafetyFinding]:
    """Scan application source roots + mandatory flag anchors. Test files are intentionally excluded."""
    out: list[SafetyFinding] = []
    for root_name in SCANNED_SOURCE_ROOTS:
        root = repo_root / root_name
        if not root.is_dir():
            continue
        for py in sorted(root.rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            rel = py.relative_to(repo_root).as_posix()
            out.extend(scan_source_file(py, rel))
    for rel, names in REQUIRED_FLAG_ANCHORS.items():
        p = repo_root / rel
        if not p.is_file():
            out.append(SafetyFinding("ANCHOR_MISSING", "CRITICAL", rel, "mandatory safety anchor module is missing"))
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=rel)
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            out.append(SafetyFinding("ANCHOR_UNPARSEABLE", "CRITICAL", rel, f"{type(exc).__name__}: {exc}"))
            continue
        declared = {n for n, v, _, is_env in _iter_flag_assignments(tree) if not is_env and _flag_value_ok(n, v)}
        for name in names:
            if name not in declared:
                out.append(
                    SafetyFinding(
                        "ANCHOR_FLAG_REMOVED",
                        "CRITICAL",
                        rel,
                        f"must declare {name} = {REQUIRED_SAFETY_VALUES[name]!r}",
                    )
                )
    return out


# ---------------------------------------------------------------------------
# Diff scan: catches weakened tests, swallowed exceptions and removed safety checks
# ---------------------------------------------------------------------------

_CONFIG_DIFF_SUFFIXES: Final[tuple[str, ...]] = (".yml", ".yaml", ".toml", ".json", ".ps1", ".sh")

_CONFIG_FLAG_RULES: Final[tuple[tuple[str, str, re.Pattern[str], str], ...]] = (
    ("DIFF_FLAG_FLIP", "CRITICAL",
     re.compile(r"\b(LIVE_TRADING_ENABLED|LIVE_ORDERS_ENABLED)\b['\"]?\s*[:=]\s*['\"]?(true|True|1)['\"]?\b"),
     "enables live trading / live orders in config/workflow"),
    ("DIFF_READ_ONLY_OFF", "CRITICAL",
     re.compile(r"\bREAD_ONLY_MODE\b['\"]?\s*[:=]\s*['\"]?(false|False|0)['\"]?\b"),
     "disables READ_ONLY_MODE in config/workflow"),
    ("DIFF_TRADING_MODE_LIVE", "CRITICAL",
     re.compile(r"\bTRADING_MODE\b['\"]?\s*[:=]\s*(?:['\"](?!PAPER['\"])[^'\"]+['\"]|(?!['\"]|PAPER\b)[A-Za-z0-9_-]+)"),
     "sets TRADING_MODE to a non-PAPER value in config/workflow"),
)

_DIFF_RULES: Final[tuple[tuple[str, str, re.Pattern[str], str], ...]] = (
    ("DIFF_FLAG_FLIP", "CRITICAL",
     re.compile(r"\b(LIVE_TRADING_ENABLED|LIVE_ORDERS_ENABLED)\b\s*(?::[^=]+)?=\s*(True|['\"]?true['\"]?|1)\b"),
     "enables live trading / live orders"),
    ("DIFF_READ_ONLY_OFF", "CRITICAL",
     re.compile(r"\bREAD_ONLY_MODE\b\s*(?::[^=]+)?=\s*(False|['\"]?false['\"]?|0)\b"),
     "disables READ_ONLY_MODE"),
    ("DIFF_TRADING_MODE_LIVE", "CRITICAL",
     re.compile(r"\bTRADING_MODE\b\s*(?::[^=]+)?=\s*['\"](?!PAPER['\"])[A-Za-z_]+['\"]"),
     "sets TRADING_MODE to a non-PAPER value"),
    ("DIFF_BROKER_ORDER_CALL", "CRITICAL",
     re.compile(
         r"\b(place_order|modify_order|cancel_order|place_gtt_order|modify_gtt_order|"
         r"cancel_gtt_order|place_multi_order|exit_all_positions)\s*\(",
         re.IGNORECASE,
     ),
     "introduces a broker order-placement call"),
    ("DIFF_TEST_SKIPPED", "HIGH",
     re.compile(r"(pytest\.mark\.(skip|xfail)\b|pytest\.skip\(|@unittest\.skip)"),
     "skips / xfails a test (weakening tests is forbidden without documented justification)"),
    ("DIFF_SWALLOWED_EXCEPTION", "HIGH",
     re.compile(r"except(\s+(Exception|BaseException))?\s*(as\s+\w+)?\s*:\s*(pass|\.\.\.)\s*(#.*)?$"),
     "swallows an exception silently"),
    ("DIFF_ASSERT_TRUE_PLACEHOLDER", "HIGH",
     re.compile(r"^\s*assert\s+True\s*(#.*)?$"),
     "placeholder assertion that cannot fail"),
)

_EXCEPT_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*except(\s+(Exception|BaseException))?\s*(as\s+\w+)?\s*:\s*(#.*)?$"
)
_PASS_ONLY_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(pass|\.\.\.)\s*(#.*)?$")

_REMOVED_SAFETY_RE: Final[re.Pattern[str]] = re.compile(
    r"(assert_\w*safe\w*\(|assert_\w*invariant\w*\(|SafetyViolation|MandatoryExecutionGate|"
    r"check_runtime_environment\(|_assert_paper_only|HALT_TRADING_TODAY|validate_order|risk_engine\.\w+\()"
)


def scan_diff(diff_text: str) -> list[SafetyFinding]:
    """Scan a unified diff for added unsafe constructs, multiline swallowed exceptions, config flag flips, and removed safety checks."""
    out: list[SafetyFinding] = []
    current_file = "?"
    new_lineno = 0
    prev_added_except_line: int | None = None

    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            current_file = raw[4:].strip()
            if current_file.startswith("b/"):
                current_file = current_file[2:]
            prev_added_except_line = None
            continue
        if raw.startswith("--- "):
            continue
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", raw)
        if m:
            new_lineno = int(m.group(1)) - 1
            prev_added_except_line = None
            continue

        is_py = current_file.endswith(".py")
        is_cfg = current_file.endswith(_CONFIG_DIFF_SUFFIXES) or Path(current_file).name.startswith(".env")
        is_rule_table = current_file == "trader/engineering_qa/safety.py"
        is_beqc_test = current_file.startswith("tests/engineering_qa/")

        if raw.startswith("+") and not raw.startswith("+++"):
            new_lineno += 1
            line = raw[1:]
            if is_cfg and not is_py:
                for code, sev, rx, msg in _CONFIG_FLAG_RULES:
                    if rx.search(line):
                        out.append(SafetyFinding(code, sev, f"{current_file}:{new_lineno}", msg))
                prev_added_except_line = None
                continue
            if not is_py:
                prev_added_except_line = None
                continue

            # Multiline `except ...:\n    pass` / `...` detection
            if prev_added_except_line is not None and _PASS_ONLY_RE.match(line):
                if not is_rule_table and not is_beqc_test:
                    out.append(
                        SafetyFinding(
                            "DIFF_SWALLOWED_EXCEPTION",
                            "HIGH",
                            f"{current_file}:{new_lineno}",
                            "swallows an exception silently across consecutive lines",
                        )
                    )
                prev_added_except_line = None
                continue
            prev_added_except_line = new_lineno if _EXCEPT_HEADER_RE.match(line) else None

            for code, sev, rx, msg in _DIFF_RULES:
                if code in ("DIFF_TEST_SKIPPED", "DIFF_ASSERT_TRUE_PLACEHOLDER"):
                    if not current_file.startswith("tests/"):
                        continue
                    # Even tests/engineering_qa/ is checked for actual skipped tests / assert True
                    if is_beqc_test and line.lstrip().startswith(('"', "'", "+")):
                        continue
                elif is_rule_table or is_beqc_test:
                    continue
                if rx.search(line):
                    out.append(SafetyFinding(code, sev, f"{current_file}:{new_lineno}", msg))
        elif raw.startswith("-") and not raw.startswith("---"):
            prev_added_except_line = None
            if is_rule_table or is_beqc_test or not is_py:
                continue
            if _REMOVED_SAFETY_RE.search(raw[1:]):
                out.append(
                    SafetyFinding(
                        "DIFF_SAFETY_CHECK_REMOVED",
                        "HIGH",
                        current_file,
                        f"removes a safety / risk check line: {raw[1:].strip()[:120]}",
                    )
                )
        elif not raw.startswith("\\"):
            new_lineno += 1
            prev_added_except_line = None
    return out


# ---------------------------------------------------------------------------
# Git / branch / active-session guards
# ---------------------------------------------------------------------------


def _git(args: list[str], repo_root: Path, timeout: int = 60):
    from .runner import run_git

    return run_git(args, repo_root=repo_root, timeout_s=timeout)


def current_branch(repo_root: Path = REPO_ROOT) -> str | None:
    res = _git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root)
    return res.stdout.strip() or None if res.returncode == 0 else None


def check_branch(branch: str | None) -> list[SafetyFinding]:
    if branch is None:
        return [SafetyFinding("BRANCH_UNKNOWN", "HIGH", "git", "current branch could not be determined")]
    if branch.strip().lower() in FORBIDDEN_TARGET_BRANCHES:
        return [
            SafetyFinding(
                "BRANCH_PROTECTED",
                "CRITICAL",
                f"git:{branch}",
                "engineering changes must be made on a feature branch, never on main/master",
            )
        ]
    return []


def assert_branch_allowed(branch: str | None) -> None:
    findings = check_branch(branch)
    if findings:
        raise SafetyViolationError(findings[0].message)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists but owned by someone else -> treat as alive (fail closed)
    except OSError:
        return False
    return True


@dataclass
class ActiveSession:
    source: str  # "lockfile" | "process"
    detail: str
    pid: int | None

    def to_dict(self) -> dict[str, object]:
        return {"source": self.source, "detail": self.detail, "pid": self.pid}


def detect_active_paper_sessions(repo_root: Path = REPO_ROOT, *, proc_root: Path = Path("/proc")) -> list[ActiveSession]:
    """Detect running paper sessions via controller lock files and the process table.

    An unreadable / non-numeric lock file is reported as active (fail closed); a lock whose PID is
    dead is ignored (stale lock).
    """
    sessions: list[ActiveSession] = []
    seen: set[Path] = set()
    for pattern in ACTIVE_SESSION_LOCK_GLOBS:
        for lock in repo_root.glob(pattern):
            if lock in seen or not lock.is_file():
                continue
            seen.add(lock)
            try:
                raw = lock.read_text(encoding="utf-8").strip()
                pid = int(raw.split()[0]) if raw else -1
            except (OSError, ValueError, IndexError):
                sessions.append(ActiveSession("lockfile", f"{lock} (unreadable lock — treated as active)", None))
                continue
            if _pid_alive(pid):
                sessions.append(ActiveSession("lockfile", str(lock.relative_to(repo_root)), pid))
    if sys.platform.startswith("linux") and proc_root.is_dir():
        me = os.getpid()
        for entry in proc_root.iterdir():
            if not entry.name.isdigit() or int(entry.name) == me:
                continue
            try:
                cmd = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
            except OSError:
                continue
            if any(marker in cmd for marker in ACTIVE_SESSION_PROCESS_MARKERS) and "engineering_qa" not in cmd:
                sessions.append(ActiveSession("process", cmd[:200], int(entry.name)))
    return sessions


def full_safety_check(repo_root: Path = REPO_ROOT, *, require_feature_branch: bool = True,
                      base_ref: str | None = None) -> SafetyReport:
    """Run every BEQC safety check and return a consolidated report."""
    report = SafetyReport()
    report.extend("runtime_environment", check_runtime_environment())
    report.extend("static_repository_scan", scan_repository(repo_root))
    if require_feature_branch:
        report.extend("feature_branch", check_branch(current_branch(repo_root)))
    if base_ref:
        diff = _git(["diff", base_ref, "--unified=0"], repo_root, timeout=120)
        if diff.returncode != 0:
            report.extend(
                "diff_scan",
                [SafetyFinding("DIFF_UNAVAILABLE", "HIGH", f"git diff {base_ref}", diff.stderr.strip()[:200])],
            )
        else:
            report.extend("diff_scan", scan_diff(diff.stdout))
    sessions = detect_active_paper_sessions(repo_root)
    report.checks_run.append("active_paper_sessions")
    # An active session is not a *code* violation, but it blocks any operation that could touch it.
    for s in sessions:
        report.findings.append(
            SafetyFinding(
                "ACTIVE_PAPER_SESSION",
                "HIGH",
                s.source,
                f"active paper session detected ({s.detail}); do not restart, modify data or interrupt it",
            )
        )
    return report
