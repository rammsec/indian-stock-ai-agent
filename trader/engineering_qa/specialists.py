"""Executable specialist QA agents for BEQC (Section 4 & Section 5).

Each specialist executes concrete, deterministic checks against the live repository and produces
observed :class:`~.models.Evidence` records attributed to its own :class:`~.models.AgentRole`.
None of these specialists accept self-certification from the Development Agent.
"""

from __future__ import annotations

import ast
import fnmatch
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .knowledge_base import KnowledgeBase
from .models import AgentRole, CycleId, Evidence, EvidenceKind, VerificationStatus
from .runner import git_dirty_paths, run_git, run_with_evidence
from .safety import REPO_ROOT, full_safety_check
from .scope import FORBIDDEN_EXACT, FORBIDDEN_PATTERNS, evaluate_change_set


@dataclass
class SpecialistVerdict:
    role: AgentRole
    cycle: CycleId
    status: VerificationStatus
    summary: str
    findings: list[str] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role.value,
            "cycle": int(self.cycle),
            "status": self.status.value,
            "summary": self.summary,
            "findings": list(self.findings),
            "evidence": [e.to_dict() for e in self.evidence],
        }


def _changed_files(repo_root: Path, base_ref: str | None) -> tuple[list[str] | None, str | None]:
    """Return ``(files, error)`` covering both committed changes since ``base_ref`` and working-tree/untracked files."""
    files: set[str] = set()
    if base_ref:
        res = run_git(["diff", "--name-only", f"{base_ref}...HEAD"], repo_root=repo_root)
        if res.returncode != 0:
            return None, f"git diff {base_ref}...HEAD failed: {res.stderr.strip()[:200]}"
        files.update(ln.strip() for ln in res.stdout.splitlines() if ln.strip())
    try:
        files.update(git_dirty_paths(repo_root))
    except Exception as exc:
        if not base_ref:
            return None, f"git status failed: {exc}"
    return sorted(files), None


def _python_exe(repo_root: Path) -> str:
    venv_py = repo_root / ".venv" / "bin" / "python"
    return str(venv_py) if venv_py.is_file() else sys.executable


def _default_kb(repo_root: Path) -> KnowledgeBase:
    return KnowledgeBase(repo_root / "docs" / "engineering-qa" / "knowledge_base")


def _immutable_files_in_repo(repo_root: Path) -> list[str]:
    found: set[str] = set()
    for rel in FORBIDDEN_EXACT:
        if (repo_root / rel).exists():
            found.add(rel)
    lab_dir = repo_root / "data" / "lab"
    if lab_dir.is_dir():
        for p in lab_dir.rglob("*"):
            if p.is_file():
                rel = p.relative_to(repo_root).as_posix()
                if any(fnmatch.fnmatchcase(rel.casefold(), pat) for pat in FORBIDDEN_PATTERNS):
                    found.add(rel)
    return sorted(found)


class SecurityAgent:
    """Reviews access controls, secrets handling, trading safety boundaries, and AST order-routing security."""

    role = AgentRole.SECURITY

    def run(
        self,
        *,
        repo_root: Path = REPO_ROOT,
        base_ref: str | None = None,
        approved_prefixes: Sequence[str] = (),
        require_feature_branch: bool = True,
        run_order_routing_scanner: bool = True,
    ) -> SpecialistVerdict:
        code_findings: list[str] = []
        session_findings: list[str] = []
        evidence: list[Evidence] = []

        safety_report = full_safety_check(
            repo_root,
            require_feature_branch=require_feature_branch,
            base_ref=base_ref,
        )
        for sf in safety_report.findings:
            entry = f"[{sf.severity}] {sf.code} @ {sf.location}: {sf.message}"
            if sf.code == "ACTIVE_PAPER_SESSION":
                session_findings.append(entry)
            else:
                code_findings.append(entry)
        evidence.append(
            Evidence(
                kind=EvidenceKind.STATIC_ANALYSIS,
                description="BEQC full_safety_check (env, AST flags/broker calls, diff scan, branch, active sessions)",
                recorded_by=self.role,
                status=VerificationStatus.PASS if not code_findings else VerificationStatus.FAIL,
                output_excerpt=json.dumps(safety_report.to_dict(), indent=2)[:2000],
                metrics={"finding_count": len(safety_report.findings), "checks_run": safety_report.checks_run},
            )
        )

        if base_ref is not None:
            changed, err = _changed_files(repo_root, base_ref)
            if err is not None:
                code_findings.append(f"[HIGH] DIFF_ERROR: {err}")
            elif changed:
                scope = evaluate_change_set(changed, repo_root, approved_prefixes=approved_prefixes)
                for b in scope.blocked:
                    code_findings.append(f"[CRITICAL] FORBIDDEN_PATH {b.path}: {b.reason}")
                for na in scope.needs_approval:
                    code_findings.append(f"[HIGH] APPROVAL_REQUIRED {na.path}: {na.reason}")
                evidence.append(
                    Evidence(
                        kind=EvidenceKind.STATIC_ANALYSIS,
                        description=f"Scope classification over {len(changed)} changed file(s)",
                        recorded_by=self.role,
                        status=VerificationStatus.PASS if scope.allowed else VerificationStatus.FAIL,
                        output_excerpt=json.dumps(scope.to_dict(), indent=2)[:2000],
                    )
                )

        scanner = repo_root / "scripts" / "audit_order_routing_security.py"
        if run_order_routing_scanner and scanner.is_file():
            ev = run_with_evidence(
                [_python_exe(repo_root), str(scanner)],
                description="Repo-wide AST order-routing security scanner",
                role=self.role,
                cwd=repo_root,
                timeout_s=120,
            )
            evidence.append(ev)
            if ev.exit_code != 0:
                code_findings.append(f"[CRITICAL] audit_order_routing_security.py exited {ev.exit_code}")

        all_findings = code_findings + session_findings
        if code_findings:
            status = VerificationStatus.FAIL
        elif session_findings:
            status = VerificationStatus.BLOCKED
        else:
            status = VerificationStatus.PASS

        evidence.append(
            Evidence(
                kind=EvidenceKind.REVIEW,
                description="Independent SecurityAgent Cycle 5 audit summary",
                recorded_by=self.role,
                status=status,
                output_excerpt=(
                    "Security & trading-safety audit clean (0 findings)."
                    if status is VerificationStatus.PASS
                    else "\n".join(all_findings[:20])
                ),
                metrics={"code_findings": len(code_findings), "session_blocks": len(session_findings)},
            )
        )
        return SpecialistVerdict(
            role=self.role,
            cycle=CycleId.INDEPENDENT_REVIEW,
            status=status,
            summary=(
                "All security, trading-safety, scope, and AST order-routing checks passed."
                if status is VerificationStatus.PASS
                else (
                    f"Blocked by {len(session_findings)} active paper session(s)."
                    if status is VerificationStatus.BLOCKED
                    else f"SecurityAgent detected {len(code_findings)} finding(s)."
                )
            ),
            findings=all_findings,
            evidence=evidence,
        )


def _check_pytest_evidence(ev: Evidence, label: str, timeout_s: int) -> tuple[list[str], bool]:
    findings: list[str] = []
    timed_out = ev.status is VerificationStatus.TIMEOUT
    py = ev.metrics.get("pytest", {}) if isinstance(ev.metrics, dict) else {}
    if timed_out:
        findings.append(f"{label} timed out after {timeout_s}s")
    elif ev.exit_code != 0:
        failing = ev.metrics.get("failing_tests", []) if isinstance(ev.metrics, dict) else []
        findings.append(f"{label} exited {ev.exit_code}; failing={failing[:10]}")
    elif not py.get("parsed") or int(py.get("passed", 0)) == 0:
        findings.append(f"{label} reported 0 passed tests — cannot accept empty suite")
    return findings, timed_out


class TestEngineeringAgent:
    """Executes targeted functional and edge-case test suites and validates observed pytest counts."""

    role = AgentRole.TEST_ENGINEERING

    def run(
        self,
        test_targets: Sequence[str],
        *,
        cycle: CycleId = CycleId.FUNCTIONAL,
        repo_root: Path = REPO_ROOT,
        timeout_s: int = 300,
    ) -> SpecialistVerdict:
        if not test_targets:
            return SpecialistVerdict(
                role=self.role,
                cycle=cycle,
                status=VerificationStatus.BLOCKED,
                summary="No test targets supplied.",
                findings=["TestEngineeringAgent requires at least one pytest target."],
            )
        ev = run_with_evidence(
            [_python_exe(repo_root), "-m", "pytest", "-q", "-p", "no:cacheprovider", *test_targets],
            description=f"Cycle {int(cycle)} pytest ({', '.join(test_targets[:3])})",
            role=self.role,
            cwd=repo_root,
            timeout_s=timeout_s,
        )
        findings, timed_out = _check_pytest_evidence(ev, "pytest", timeout_s)
        py = ev.metrics.get("pytest", {}) if isinstance(ev.metrics, dict) else {}
        status = (
            VerificationStatus.PASS
            if not findings
            else (VerificationStatus.TIMEOUT if timed_out else VerificationStatus.FAIL)
        )
        return SpecialistVerdict(
            role=self.role,
            cycle=cycle,
            status=status,
            summary=(
                f"Executed {', '.join(test_targets)}: {py.get('passed', 0)} passed, "
                f"{py.get('failed', 0)} failed, {py.get('errors', 0)} errors, {py.get('skipped', 0)} skipped."
            ),
            findings=findings,
            evidence=[ev],
        )


class IntegrationAgent:
    """Verifies cross-module imports, contracts, and integration pytest targets."""

    role = AgentRole.INTEGRATION

    def run(
        self,
        *,
        test_targets: Sequence[str] = (),
        import_modules: Sequence[str] = (
            "trader.engineering_qa",
            "trader.authority.gate",
            "trader.risk.engine",
            "trader.audit_sentinel.runner",
            "trader.autonomous_auditor.config",
        ),
        repo_root: Path = REPO_ROOT,
        timeout_s: int = 300,
    ) -> SpecialistVerdict:
        findings: list[str] = []
        evidence: list[Evidence] = []
        timed_out = False

        probe_code = (
            "import importlib, json, sys; "
            f"mods = {list(import_modules)!r}; "
            "loaded = [importlib.import_module(m).__name__ for m in mods]; "
            "print(json.dumps({'loaded': loaded}))"
        )
        ev_imp = run_with_evidence(
            [_python_exe(repo_root), "-c", probe_code],
            description="Cross-module import contract probe",
            role=self.role,
            cwd=repo_root,
            timeout_s=60,
        )
        evidence.append(ev_imp)
        if ev_imp.status is VerificationStatus.TIMEOUT:
            timed_out = True
            findings.append("Module import probe timed out")
        elif ev_imp.exit_code != 0:
            findings.append(f"Module import probe failed (exit {ev_imp.exit_code})")

        if test_targets:
            ev_t = run_with_evidence(
                [_python_exe(repo_root), "-m", "pytest", "-q", "-p", "no:cacheprovider", *test_targets],
                description="Integration pytest suite",
                role=self.role,
                cwd=repo_root,
                timeout_s=timeout_s,
            )
            evidence.append(ev_t)
            t_findings, t_timeout = _check_pytest_evidence(ev_t, "Integration pytest", timeout_s)
            findings.extend(t_findings)
            timed_out = timed_out or t_timeout

        status = (
            VerificationStatus.PASS
            if not findings
            else (VerificationStatus.TIMEOUT if timed_out else VerificationStatus.FAIL)
        )
        return SpecialistVerdict(
            role=self.role,
            cycle=CycleId.INTEGRATION,
            status=status,
            summary=(
                f"Verified {len(import_modules)} module contracts and {len(test_targets)} integration target(s)."
                if status is VerificationStatus.PASS
                else f"IntegrationAgent detected {len(findings)} failure(s)."
            ),
            findings=findings,
            evidence=evidence,
        )


class RegressionAgent:
    """Verifies no previously working functionality, immutable lab artefact, or fixed-bug test was broken."""

    role = AgentRole.REGRESSION

    def run(
        self,
        test_targets: Sequence[str],
        *,
        kb: KnowledgeBase | None = None,
        repo_root: Path = REPO_ROOT,
        base_ref: str | None = None,
        timeout_s: int = 900,
    ) -> SpecialistVerdict:
        findings: list[str] = []
        evidence: list[Evidence] = []
        timed_out = False

        # 1. Verify immutable holdout & historical research reports are untouched in BOTH working tree AND branch commits.
        existing_immutable = _immutable_files_in_repo(repo_root)
        if existing_immutable:
            touched: set[str] = set()
            diff_cmds = [["diff", "--name-only", "HEAD", "--", *existing_immutable]]
            if base_ref:
                diff_cmds.append(["diff", "--name-only", f"{base_ref}...HEAD", "--", *existing_immutable])
            git_err: str | None = None
            for cmd in diff_cmds:
                res = run_git(cmd, repo_root=repo_root)
                if res.returncode != 0:
                    git_err = f"git {' '.join(cmd[:3])} failed: {res.stderr.strip()[:200]}"
                    break
                touched.update(ln.strip() for ln in res.stdout.splitlines() if ln.strip())
            if git_err:
                findings.append(f"Immutability check failed closed: {git_err}")
            elif touched:
                findings.append(f"Immutable holdout/historical file(s) modified: {sorted(touched)}")
            evidence.append(
                Evidence(
                    kind=EvidenceKind.STATIC_ANALYSIS,
                    description=f"Immutability check across {len(existing_immutable)} protected lab/holdout files",
                    recorded_by=self.role,
                    status=VerificationStatus.PASS if (not git_err and not touched) else VerificationStatus.FAIL,
                    output_excerpt="CLEAN (0 bytes diff)" if (not git_err and not touched) else (git_err or "\n".join(sorted(touched))),
                )
            )

        # 2. Verify no previously fixed bug's regression test vanished.
        kb_inst = kb if kb is not None else _default_kb(repo_root)
        gaps = kb_inst.coverage_gaps(repo_root=repo_root)
        if gaps:
            findings.append(
                f"Knowledge base regression-test coverage gap(s) for bug(s): {[b.bug_id for b in gaps]}"
            )
        evidence.append(
            Evidence(
                kind=EvidenceKind.STATIC_ANALYSIS,
                description="Knowledge-base regression test existence check",
                recorded_by=self.role,
                status=VerificationStatus.PASS if not gaps else VerificationStatus.FAIL,
                output_excerpt="0 missing regression tests" if not gaps else str([b.bug_id for b in gaps]),
            )
        )

        # 3. Execute regression pytest suite.
        if test_targets:
            ev = run_with_evidence(
                [_python_exe(repo_root), "-m", "pytest", "-q", "-p", "no:cacheprovider", *test_targets],
                description="Regression pytest suite",
                role=self.role,
                cwd=repo_root,
                timeout_s=timeout_s,
            )
            evidence.append(ev)
            r_findings, r_timeout = _check_pytest_evidence(ev, "Regression pytest", timeout_s)
            findings.extend(r_findings)
            timed_out = timed_out or r_timeout

        status = (
            VerificationStatus.PASS
            if not findings
            else (VerificationStatus.TIMEOUT if timed_out else VerificationStatus.FAIL)
        )
        return SpecialistVerdict(
            role=self.role,
            cycle=CycleId.REGRESSION,
            status=status,
            summary=(
                "Immutability, KB regression coverage, and regression suite all passed."
                if status is VerificationStatus.PASS
                else f"RegressionAgent detected {len(findings)} issue(s)."
            ),
            findings=findings,
            evidence=evidence,
        )


class ReliabilityAgent:
    """Checks persistence integrity, idempotency, crash-safety, and actual runtime outputs/logs."""

    role = AgentRole.RELIABILITY

    def run(
        self,
        *,
        runtime_commands: Sequence[tuple[str, Sequence[str]]] = (),
        kb: KnowledgeBase | None = None,
        repo_root: Path = REPO_ROOT,
        timeout_s: int = 300,
    ) -> SpecialistVerdict:
        findings: list[str] = []
        evidence: list[Evidence] = []
        timed_out = False

        # 1. Verify BEQC's own persisted KB parses cleanly (corrupt JSONL fails closed).
        kb_inst = kb if kb is not None else _default_kb(repo_root)
        try:
            bugs = kb_inst.bugs()
            notes = kb_inst.notes()
            evidence.append(
                Evidence(
                    kind=EvidenceKind.ARTIFACT,
                    description="Knowledge-base JSONL integrity & idempotent reload check",
                    recorded_by=self.role,
                    status=VerificationStatus.PASS,
                    output_excerpt=f"Parsed {len(bugs)} bug(s) and {len(notes)} note(s) with 0 parse errors.",
                    metrics={"bugs": len(bugs), "notes": len(notes)},
                )
            )
        except Exception as exc:
            findings.append(f"Knowledge base integrity failure: {type(exc).__name__}: {exc}")

        # 2. Execute supplied runtime verification commands and inspect real output.
        for label, argv in runtime_commands:
            ev = run_with_evidence(
                argv,
                description=label,
                role=self.role,
                cwd=repo_root,
                timeout_s=timeout_s,
                kind=EvidenceKind.RUNTIME_OUTPUT,
            )
            evidence.append(ev)
            if ev.status is VerificationStatus.TIMEOUT:
                timed_out = True
                findings.append(f"Runtime verification `{label}` timed out after {timeout_s}s")
            elif ev.exit_code != 0:
                findings.append(f"Runtime verification `{label}` exited {ev.exit_code}")

        status = (
            VerificationStatus.PASS
            if not findings
            else (VerificationStatus.TIMEOUT if timed_out else VerificationStatus.FAIL)
        )
        return SpecialistVerdict(
            role=self.role,
            cycle=CycleId.RUNTIME,
            status=status,
            summary=(
                f"Persistence integrity and {len(runtime_commands)} runtime probe(s) verified."
                if status is VerificationStatus.PASS
                else f"ReliabilityAgent found {len(findings)} defect(s)."
            ),
            findings=findings,
            evidence=evidence,
        )


_DEBUG_CALL_RE = re.compile(r"\b(breakpoint|pdb\.set_trace|ipdb\.set_trace)\s*\(")


def _is_silent_except_body(body: list[ast.stmt]) -> bool:
    if len(body) != 1:
        return False
    stmt = body[0]
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return True
    return False


class CodeReviewAgent:
    """Independent static & diff code reviewer checking correctness, maintainability, and defect smells."""

    role = AgentRole.CODE_REVIEW

    def run(
        self,
        *,
        repo_root: Path = REPO_ROOT,
        base_ref: str | None = None,
        target_files: Sequence[str] | None = None,
    ) -> SpecialistVerdict:
        findings: list[str] = []
        if target_files is not None:
            files = list(target_files)
        else:
            changed, err = _changed_files(repo_root, base_ref)
            if err is not None:
                return SpecialistVerdict(
                    role=self.role,
                    cycle=CycleId.INDEPENDENT_REVIEW,
                    status=VerificationStatus.FAIL,
                    summary=f"Code review failed closed: {err}",
                    findings=[f"[HIGH] {err}"],
                    evidence=[
                        Evidence(
                            kind=EvidenceKind.REVIEW,
                            description="Independent AST & defect-smell review failed closed on git diff error",
                            recorded_by=self.role,
                            status=VerificationStatus.FAIL,
                            output_excerpt=err,
                        )
                    ],
                )
            files = changed or []

        py_files = [f for f in files if f.endswith(".py") and (repo_root / f).is_file()]
        if not py_files and target_files is None:
            return SpecialistVerdict(
                role=self.role,
                cycle=CycleId.INDEPENDENT_REVIEW,
                status=VerificationStatus.UNKNOWN,
                summary="No changed Python files discovered to review; refusing fail-open PASS.",
                findings=["0 Python files found in diff/working tree."],
                evidence=[
                    Evidence(
                        kind=EvidenceKind.REVIEW,
                        description="Independent AST & defect-smell review found 0 Python files",
                        recorded_by=self.role,
                        status=VerificationStatus.UNKNOWN,
                        output_excerpt="0 Python files discovered.",
                    )
                ],
            )

        for rel in py_files:
            path = repo_root / rel
            source = path.read_text(encoding="utf-8", errors="replace")
            try:
                tree = ast.parse(source, filename=rel)
            except SyntaxError as exc:
                findings.append(f"[CRITICAL] SyntaxError in {rel}:{exc.lineno}: {exc.msg}")
                continue
            for lineno, line in enumerate(source.splitlines(), start=1):
                if _DEBUG_CALL_RE.search(line) and rel != "trader/engineering_qa/specialists.py":
                    findings.append(f"[HIGH] Debugger call left in {rel}:{lineno}")
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is None:
                    findings.append(f"[HIGH] Bare `except:` clause in {rel}:{node.lineno}")
                if isinstance(node, ast.ExceptHandler) and _is_silent_except_body(node.body):
                    findings.append(f"[MEDIUM] Silent `except: pass/...` in {rel}:{node.lineno}")

        status = VerificationStatus.PASS if not findings else VerificationStatus.FAIL
        ev = Evidence(
            kind=EvidenceKind.REVIEW,
            description=f"Independent AST & defect-smell review across {len(py_files)} Python file(s)",
            recorded_by=self.role,
            status=status,
            output_excerpt=(
                f"Reviewed {len(py_files)} Python file(s): 0 defects found."
                if not findings
                else "\n".join(findings[:20])
            ),
            metrics={"files_reviewed": len(py_files), "findings": len(findings)},
        )
        return SpecialistVerdict(
            role=self.role,
            cycle=CycleId.INDEPENDENT_REVIEW,
            status=status,
            summary=(
                f"Independent code review of {len(py_files)} Python file(s) clean."
                if status is VerificationStatus.PASS
                else f"Independent code review reported {len(findings)} finding(s)."
            ),
            findings=findings,
            evidence=[ev],
        )
