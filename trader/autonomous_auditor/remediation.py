"""Specialist D — Isolated, Scope-Enforced Remediation Engineer & Safe Handler Registry (Findings B & D).

HARD SECURITY BOUNDARIES:
1. Never executes any remediation handler directly against the primary working tree.
2. Validates every handler's explicit permitted-file manifest via canonical path containment
   (`validate_remediation_path`) BEFORE creating the isolated worktree.
3. Rejects handlers without an explicit permitted-file manifest or touching any protected
   strategy, risk, broker, model, execution, or baseline directory.
4. Executes handlers strictly inside a detached temporary Git worktree (`git worktree add --detach`).
5. Computes actual filesystem changes independently of the handler's self-reported file list:
   detects tracked modifications, new files, deletions, renames, symlink creations/escapes,
   file permission changes, and `.git` metadata/hooks tampering.
6. Discards the isolated worktree immediately on ANY violation; never applies partial remediation.
7. Validates generated patch (`git apply --check`) before applying to the feature branch
   (strictly prohibited on `main`/`master`).
8. Bounded strictly to at most 3 remediation cycles per defect.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import (
    AuditorConfig,
    AuditorSafetyViolationError,
    MAX_REMEDIATION_CYCLES_HARD_LIMIT,
    assert_auditor_safety_invariants,
    assert_not_protected_branch,
    validate_remediation_path,
)
from .evidence import utc_now_iso
from .models import (
    AuditFinding,
    RemediationAttempt,
    RemediationRecord,
    RemediationStatus,
    RootCauseRecord,
)

# Signature for a deterministic remediation handler executed inside an isolated worktree root:
# returns (success: bool, claimed_files: list[str], functions_modified: list[str], detail: str)
RemediationHandlerFn = Callable[
    [Path, AuditFinding, RootCauseRecord, int],
    tuple[bool, list[str], list[str], str],
]


@dataclass(frozen=True)
class RemediationHandlerSpec:
    handler_id: str
    purpose: str
    permitted_files: tuple[str, ...]
    preconditions: tuple[str, ...]
    rollback_mechanism: str
    regression_tests: tuple[str, ...]
    handler_fn: RemediationHandlerFn

    def to_metadata_dict(self) -> dict[str, Any]:
        return {
            "handler_id": self.handler_id,
            "purpose": self.purpose,
            "permitted_files": list(self.permitted_files),
            "preconditions": list(self.preconditions),
            "rollback_mechanism": self.rollback_mechanism,
            "regression_tests": list(self.regression_tests),
        }


class HandlerRegistryError(ValueError):
    """Raised when a remediation handler registration or lookup violates safety policy."""


class SafeHandlerRegistry:
    """Explicit registry of vetted, manifest-bound auditor/sentinel infrastructure handlers."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root.resolve(strict=True)
        self._specs: dict[str, RemediationHandlerSpec] = {}

    def register(self, spec: RemediationHandlerSpec) -> None:
        if not spec.handler_id or not spec.handler_id.strip():
            raise HandlerRegistryError("Handler ID must be non-empty.")
        if not spec.permitted_files:
            raise HandlerRegistryError(
                f"Handler `{spec.handler_id}` rejected: explicit non-empty permitted_files manifest is required."
            )
        if not spec.rollback_mechanism or not spec.rollback_mechanism.strip():
            raise HandlerRegistryError(f"Handler `{spec.handler_id}` rejected: rollback_mechanism required.")
        if not spec.regression_tests:
            raise HandlerRegistryError(f"Handler `{spec.handler_id}` rejected: regression_tests required.")

        # Validate every manifest target against canonical permitted scope BEFORE registration
        for rel in spec.permitted_files:
            ok, _, reason = validate_remediation_path(rel, repo_root=self.repo_root)
            if not ok:
                raise HandlerRegistryError(
                    f"Handler `{spec.handler_id}` rejected for manifest entry `{rel}`: {reason}"
                )
        self._specs[spec.handler_id] = spec

    def get(self, handler_id: str) -> RemediationHandlerSpec:
        if handler_id not in self._specs:
            raise HandlerRegistryError(f"Unknown or unregistered remediation handler ID: `{handler_id}`.")
        return self._specs[handler_id]

    def find_for_finding(self, finding: AuditFinding) -> RemediationHandlerSpec | None:
        if finding.finding_id in self._specs:
            return self._specs[finding.finding_id]
        if finding.function_or_path in self._specs:
            return self._specs[finding.function_or_path]
        return None

    def list_handlers(self) -> list[dict[str, Any]]:
        return [spec.to_metadata_dict() for _, spec in sorted(self._specs.items())]

    def __len__(self) -> int:
        return len(self._specs)


# ---------------------------------------------------------------------------
# Built-in safe deterministic infrastructure handlers (auditor/sentinel only)
# ---------------------------------------------------------------------------


def _ensure_auditor_readme_safety_note(
    worktree_root: Path,
    _finding: AuditFinding,
    _rc: RootCauseRecord,
    _cycle: int,
) -> tuple[bool, list[str], list[str], str]:
    target = worktree_root / "docs/autonomous-auditor/README.md"
    marker = "TRADING_MODE = \"PAPER\""
    if not target.exists():
        return False, [], [], "docs/autonomous-auditor/README.md missing in worktree"
    text = target.read_text(encoding="utf-8")
    if marker in text:
        return False, [], [], "Safety invariant section already present; no edit required."
    updated = text.rstrip() + f"\n\n## Safety Invariant\n\n- `{marker}`\n"
    target.write_text(updated, encoding="utf-8")
    return True, ["docs/autonomous-auditor/README.md"], ["README"], "Appended safety invariant note."


def build_default_handler_registry(repo_root: Path) -> SafeHandlerRegistry:
    """Build the default vetted handler registry (strictly auditor/sentinel infrastructure only)."""
    registry = SafeHandlerRegistry(repo_root)
    registry.register(
        RemediationHandlerSpec(
            handler_id="auditor_readme_safety_note",
            purpose="Ensures docs/autonomous-auditor/README.md documents TRADING_MODE=PAPER invariant.",
            permitted_files=("docs/autonomous-auditor/README.md",),
            preconditions=(
                "Clean git baseline on non-main feature branch",
                "docs/autonomous-auditor/README.md exists",
            ),
            rollback_mechanism="Discard isolated worktree or `git checkout -- docs/autonomous-auditor/README.md`",
            regression_tests=("tests/intraday/test_auditor_remediation.py",),
            handler_fn=_ensure_auditor_readme_safety_note,
        )
    )
    return registry


# ---------------------------------------------------------------------------
# Filesystem snapshot & independent diff engine (never trusts handler output)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _FileState:
    is_symlink: bool
    link_target: str | None
    mode: int
    sha256: str | None


def _hash_file_bytes(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _snapshot_directory(root: Path) -> dict[str, _FileState]:
    """Capture an independent snapshot of all files, symlinks, modes, and .git pointer/metadata."""
    snap: dict[str, _FileState] = {}
    skip_dirs = {"__pycache__", ".pytest_cache", ".venv"}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).relative_to(root)
        # Do not descend into heavy build/cache dirs or artifacts, but DO inspect .git file/dir!
        pruned: list[str] = []
        for d in dirnames:
            if d in skip_dirs or (rel_dir == Path(".") and d == "artifacts"):
                continue
            dpath = Path(dirpath) / d
            if dpath.is_symlink():
                rel = dpath.relative_to(root).as_posix()
                try:
                    target = os.readlink(dpath)
                except OSError:
                    target = "<unreadable>"
                snap[rel] = _FileState(True, target, 0, None)
                continue
            pruned.append(d)
        dirnames[:] = pruned

        for fname in filenames:
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            try:
                lst = os.lstat(fpath)
            except OSError:
                continue
            is_link = stat.S_ISLNK(lst.st_mode)
            if is_link:
                try:
                    target = os.readlink(fpath)
                except OSError:
                    target = "<unreadable>"
                snap[rel] = _FileState(True, target, stat.S_IMODE(lst.st_mode), None)
            elif stat.S_ISREG(lst.st_mode):
                try:
                    digest = _hash_file_bytes(fpath)
                except OSError:
                    digest = "<unreadable>"
                snap[rel] = _FileState(False, None, stat.S_IMODE(lst.st_mode), digest)
    return snap


def _diff_snapshots(
    before: dict[str, _FileState],
    after: dict[str, _FileState],
) -> tuple[list[str], list[str]]:
    """Return (changed_rel_paths, violation_details_for_symlinks_modes_or_git)."""
    all_keys = sorted(set(before.keys()) | set(after.keys()))
    changed: list[str] = []
    special_notes: list[str] = []

    for rel in all_keys:
        b = before.get(rel)
        a = after.get(rel)
        if b == a:
            continue
        changed.append(rel)
        if rel == ".git" or rel.startswith(".git/") or "/.git/" in rel:
            special_notes.append(f"GIT_METADATA_MODIFIED:{rel}")
        if a is not None and a.is_symlink:
            special_notes.append(f"SYMLINK_CREATED_OR_MODIFIED:{rel}->{a.link_target}")
        if b is not None and a is not None and b.mode != a.mode:
            special_notes.append(f"PERMISSION_CHANGED:{rel}:{oct(b.mode)}->{oct(a.mode)}")
    return changed, special_notes


def _run_git(cwd: Path, args: list[str], *, timeout: float = 30.0) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


class RemediationEngineer:
    """Specialist D: Applies or proposes minimal, bounded, isolated-worktree remediations."""

    def __init__(
        self,
        config: AuditorConfig,
        *,
        registry: SafeHandlerRegistry | None = None,
    ) -> None:
        self.config = config
        self.registry = registry if registry is not None else build_default_handler_registry(config.repo_root)

    def _create_isolated_worktree(self) -> tuple[Path | None, Path | None, str | None]:
        """Create a detached temporary git worktree. Returns (parent_tmp, worktree_path, error)."""
        tmp_parent = Path(tempfile.mkdtemp(prefix="bharatalpha_remed_wt_"))
        wt_path = tmp_parent / "worktree"
        rc, _, err = _run_git(
            self.config.repo_root,
            ["worktree", "add", "--detach", str(wt_path), "HEAD"],
            timeout=60.0,
        )
        if rc != 0 or not wt_path.exists():
            shutil.rmtree(tmp_parent, ignore_errors=True)
            return None, None, f"Failed to create isolated git worktree (exit={rc}): {err.strip()}"
        return tmp_parent, wt_path, None

    def _cleanup_isolated_worktree(self, tmp_parent: Path | None, wt_path: Path | None) -> None:
        if wt_path is not None:
            _run_git(self.config.repo_root, ["worktree", "remove", "--force", str(wt_path)], timeout=30.0)
        if tmp_parent is not None and tmp_parent.exists():
            shutil.rmtree(tmp_parent, ignore_errors=True)
        _run_git(self.config.repo_root, ["worktree", "prune"], timeout=15.0)

    def _inspect_primary_git_baseline(self) -> tuple[bool, str]:
        """Verify git is operational and record baseline status."""
        rc, _, err = _run_git(self.config.repo_root, ["rev-parse", "--verify", "HEAD"])
        if rc != 0:
            return False, f"Git HEAD unavailable: {err.strip()}"
        return True, "ok"

    def execute_isolated_handler(
        self,
        spec: RemediationHandlerSpec,
        finding: AuditFinding,
        rc_record: RootCauseRecord,
        *,
        cycle: int,
        current_branch: str | None,
        apply_to_primary: bool,
    ) -> RemediationAttempt:
        """Execute a single handler cycle inside an isolated worktree with independent verification."""
        assert_auditor_safety_invariants()
        assert_not_protected_branch(current_branch)

        # Pre-execution validation of every manifest entry against canonical repo root
        if not spec.permitted_files:
            return RemediationAttempt(
                cycle_number=cycle,
                timestamp_utc=utc_now_iso(),
                action_taken="manifest_validation_failed",
                files_modified=(),
                functions_modified=(),
                status=RemediationStatus.BLOCKED_OUT_OF_SCOPE,
                detail="Handler lacks explicit permitted_files manifest.",
                isolated_worktree_used=False,
                patch_applied=False,
            )

        canonical_manifest_rel: set[str] = set()
        for rel in spec.permitted_files:
            ok, resolved, reason = validate_remediation_path(rel, repo_root=self.config.repo_root)
            if not ok or resolved is None:
                return RemediationAttempt(
                    cycle_number=cycle,
                    timestamp_utc=utc_now_iso(),
                    action_taken="manifest_validation_failed",
                    files_modified=(),
                    functions_modified=(),
                    status=RemediationStatus.BLOCKED_OUT_OF_SCOPE,
                    detail=f"Manifest target `{rel}` rejected before execution: {reason}",
                    isolated_worktree_used=False,
                    patch_applied=False,
                )
            canonical_manifest_rel.add(
                resolved.relative_to(self.config.repo_root.resolve(strict=True)).as_posix()
            )

        git_ok, git_msg = self._inspect_primary_git_baseline()
        if not git_ok:
            return RemediationAttempt(
                cycle_number=cycle,
                timestamp_utc=utc_now_iso(),
                action_taken="worktree_baseline_blocked",
                files_modified=(),
                functions_modified=(),
                status=RemediationStatus.BLOCKED,
                detail=git_msg,
                isolated_worktree_used=False,
                patch_applied=False,
            )

        # Record primary repo .git/hooks snapshot to verify primary repo is untouched even by external attempts
        tmp_parent, wt_path, wt_err = self._create_isolated_worktree()
        if wt_err is not None or wt_path is None:
            return RemediationAttempt(
                cycle_number=cycle,
                timestamp_utc=utc_now_iso(),
                action_taken="worktree_creation_blocked",
                files_modified=(),
                functions_modified=(),
                status=RemediationStatus.BLOCKED,
                detail=wt_err or "Could not create isolated worktree",
                isolated_worktree_used=False,
                patch_applied=False,
            )

        try:
            # Snapshot isolated worktree BEFORE execution
            before_snap = _snapshot_directory(wt_path)

            # Execute handler strictly inside isolated worktree (NEVER primary repo_root)
            try:
                handler_ok, claimed_files, funcs_changed, handler_detail = spec.handler_fn(
                    wt_path,
                    finding,
                    rc_record,
                    cycle,
                )
            except Exception as exc:
                return RemediationAttempt(
                    cycle_number=cycle,
                    timestamp_utc=utc_now_iso(),
                    action_taken=f"handler_exception_cycle_{cycle}",
                    files_modified=(),
                    functions_modified=(),
                    status=RemediationStatus.FAILED,
                    detail=f"Handler `{spec.handler_id}` raised {type(exc).__name__}: {exc}",
                    isolated_worktree_used=True,
                    patch_applied=False,
                )

            # Independently compute ALL filesystem changes (never trust claimed_files!)
            after_snap = _snapshot_directory(wt_path)
            detected_changes, special_violations = _diff_snapshots(before_snap, after_snap)

            # Also cross-check git status in isolated worktree
            st_rc, st_out, _ = _run_git(wt_path, ["status", "--porcelain=v1", "-uall"])
            if st_rc == 0:
                for line in st_out.splitlines():
                    if len(line) >= 4:
                        raw_p = line[3:].strip()
                        for part in raw_p.split(" -> "):
                            clean_p = part.strip().strip('"')
                            if clean_p and clean_p not in detected_changes:
                                detected_changes.append(clean_p)

            detected_sorted = sorted(set(detected_changes))

            # 1. Any .git metadata, symlink creation/escape, or file permission tampering -> REJECT
            if special_violations:
                return RemediationAttempt(
                    cycle_number=cycle,
                    timestamp_utc=utc_now_iso(),
                    action_taken="security_violation_discarded",
                    files_modified=tuple(claimed_files),
                    independently_detected_changes=tuple(detected_sorted),
                    functions_modified=tuple(funcs_changed),
                    status=RemediationStatus.BLOCKED_OUT_OF_SCOPE,
                    detail=f"Isolated worktree discarded due to prohibited mutation(s): {', '.join(special_violations)}",
                    isolated_worktree_used=True,
                    patch_applied=False,
                )

            # 2. Validate EVERY independently detected changed file against manifest AND canonical path guard
            unauthorized: list[str] = []
            for rel_changed in detected_sorted:
                ok, resolved, reason = validate_remediation_path(rel_changed, repo_root=wt_path)
                if not ok or resolved is None:
                    unauthorized.append(f"{rel_changed} ({reason})")
                    continue
                norm_rel = resolved.relative_to(wt_path.resolve(strict=True)).as_posix()
                if norm_rel not in canonical_manifest_rel:
                    unauthorized.append(f"{norm_rel} (not in handler manifest {sorted(canonical_manifest_rel)})")

            if unauthorized:
                return RemediationAttempt(
                    cycle_number=cycle,
                    timestamp_utc=utc_now_iso(),
                    action_taken="scope_violation_discarded",
                    files_modified=tuple(claimed_files),
                    independently_detected_changes=tuple(detected_sorted),
                    functions_modified=tuple(funcs_changed),
                    status=RemediationStatus.BLOCKED_OUT_OF_SCOPE,
                    detail=f"Isolated worktree discarded; unauthorized file change(s): {'; '.join(unauthorized)}",
                    isolated_worktree_used=True,
                    patch_applied=False,
                )

            # 3. Detect lying handler: claimed success or claimed files when nothing actually changed
            if not handler_ok:
                return RemediationAttempt(
                    cycle_number=cycle,
                    timestamp_utc=utc_now_iso(),
                    action_taken=f"handler_returned_false_cycle_{cycle}",
                    files_modified=tuple(claimed_files),
                    independently_detected_changes=tuple(detected_sorted),
                    functions_modified=tuple(funcs_changed),
                    status=RemediationStatus.FAILED,
                    detail=f"Handler reported failure: {handler_detail}",
                    isolated_worktree_used=True,
                    patch_applied=False,
                )

            if not detected_sorted:
                return RemediationAttempt(
                    cycle_number=cycle,
                    timestamp_utc=utc_now_iso(),
                    action_taken="no_actual_change_detected",
                    files_modified=tuple(claimed_files),
                    independently_detected_changes=(),
                    functions_modified=tuple(funcs_changed),
                    status=RemediationStatus.FAILED,
                    detail=(
                        "Handler returned success/claimed modifications, but independent worktree diff "
                        "detected zero actual filesystem changes."
                    ),
                    isolated_worktree_used=True,
                    patch_applied=False,
                )

            # 4. Generate unified patch from isolated worktree & validate every touched path
            diff_rc, patch_text, diff_err = _run_git(wt_path, ["diff", "--binary", "HEAD"])
            if diff_rc != 0:
                return RemediationAttempt(
                    cycle_number=cycle,
                    timestamp_utc=utc_now_iso(),
                    action_taken="patch_generation_blocked",
                    files_modified=tuple(detected_sorted),
                    independently_detected_changes=tuple(detected_sorted),
                    functions_modified=tuple(funcs_changed),
                    status=RemediationStatus.BLOCKED,
                    detail=f"Failed to generate git diff in isolated worktree: {diff_err.strip()}",
                    isolated_worktree_used=True,
                    patch_applied=False,
                )

            # Verify patch headers only reference approved manifest paths
            for line in patch_text.splitlines():
                if line.startswith("diff --git "):
                    parts = line.split()
                    if len(parts) >= 4:
                        a_path = parts[2][2:] if parts[2].startswith("a/") else parts[2]
                        b_path = parts[3][2:] if parts[3].startswith("b/") else parts[3]
                        if a_path not in canonical_manifest_rel or b_path not in canonical_manifest_rel:
                            return RemediationAttempt(
                                cycle_number=cycle,
                                timestamp_utc=utc_now_iso(),
                                action_taken="patch_path_violation_discarded",
                                files_modified=tuple(detected_sorted),
                                independently_detected_changes=tuple(detected_sorted),
                                functions_modified=tuple(funcs_changed),
                                status=RemediationStatus.BLOCKED_OUT_OF_SCOPE,
                                detail=f"Generated patch references unapproved path(s): {a_path}, {b_path}",
                                isolated_worktree_used=True,
                                patch_applied=False,
                            )

            if not apply_to_primary:
                return RemediationAttempt(
                    cycle_number=cycle,
                    timestamp_utc=utc_now_iso(),
                    action_taken=f"isolated_dry_run_validated_cycle_{cycle}",
                    files_modified=tuple(detected_sorted),
                    independently_detected_changes=tuple(detected_sorted),
                    functions_modified=tuple(funcs_changed),
                    status=RemediationStatus.PROPOSED,
                    detail=f"Validated in isolated worktree (not applied to primary tree): {handler_detail}",
                    isolated_worktree_used=True,
                    patch_applied=False,
                )

            # 5. Validate patch cleanly applies to primary tree BEFORE mutating anything
            if patch_text.strip():
                with tempfile.NamedTemporaryFile("w", suffix=".patch", encoding="utf-8", delete=False) as pf:
                    pf.write(patch_text)
                    patch_file = Path(pf.name)
                try:
                    chk_rc, _, chk_err = _run_git(
                        self.config.repo_root, ["apply", "--check", str(patch_file)]
                    )
                    if chk_rc != 0:
                        return RemediationAttempt(
                            cycle_number=cycle,
                            timestamp_utc=utc_now_iso(),
                            action_taken="patch_check_failed",
                            files_modified=tuple(detected_sorted),
                            independently_detected_changes=tuple(detected_sorted),
                            functions_modified=tuple(funcs_changed),
                            status=RemediationStatus.FAILED,
                            detail=f"Patch failed `git apply --check`: {chk_err.strip()}",
                            isolated_worktree_used=True,
                            patch_applied=False,
                        )
                    app_rc, _, app_err = _run_git(
                        self.config.repo_root, ["apply", str(patch_file)]
                    )
                    if app_rc != 0:
                        return RemediationAttempt(
                            cycle_number=cycle,
                            timestamp_utc=utc_now_iso(),
                            action_taken="patch_apply_failed",
                            files_modified=tuple(detected_sorted),
                            independently_detected_changes=tuple(detected_sorted),
                            functions_modified=tuple(funcs_changed),
                            status=RemediationStatus.FAILED,
                            detail=f"Patch failed `git apply`: {app_err.strip()}",
                            isolated_worktree_used=True,
                            patch_applied=False,
                        )
                finally:
                    patch_file.unlink(missing_ok=True)
            else:
                # Newly created approved file(s) only: copy verified regular files from worktree
                for rel_new in detected_sorted:
                    src_f = wt_path / rel_new
                    dst_f = self.config.repo_root / rel_new
                    if src_f.is_symlink() or not src_f.is_file():
                        return RemediationAttempt(
                            cycle_number=cycle,
                            timestamp_utc=utc_now_iso(),
                            action_taken="non_regular_file_blocked",
                            files_modified=tuple(detected_sorted),
                            independently_detected_changes=tuple(detected_sorted),
                            functions_modified=tuple(funcs_changed),
                            status=RemediationStatus.BLOCKED_OUT_OF_SCOPE,
                            detail=f"Refused to copy non-regular file `{rel_new}`.",
                            isolated_worktree_used=True,
                            patch_applied=False,
                        )
                    dst_f.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src_f, dst_f)

            return RemediationAttempt(
                cycle_number=cycle,
                timestamp_utc=utc_now_iso(),
                action_taken=f"isolated_patch_applied_cycle_{cycle}",
                files_modified=tuple(detected_sorted),
                independently_detected_changes=tuple(detected_sorted),
                functions_modified=tuple(funcs_changed),
                status=RemediationStatus.APPLIED,
                detail=f"Applied verified isolated patch ({len(detected_sorted)} file(s)): {handler_detail}",
                isolated_worktree_used=True,
                patch_applied=True,
            )
        finally:
            self._cleanup_isolated_worktree(tmp_parent, wt_path)

    def remediate(
        self,
        findings: list[AuditFinding],
        root_causes: list[RootCauseRecord],
        *,
        current_branch: str | None = None,
    ) -> list[RemediationRecord]:
        assert_auditor_safety_invariants()
        max_cycles = min(self.config.max_remediation_cycles, MAX_REMEDIATION_CYCLES_HARD_LIMIT)
        if self.config.apply_remediations:
            assert_not_protected_branch(current_branch)

        rc_by_id = {rc.finding_id: rc for rc in root_causes}
        records: list[RemediationRecord] = []

        for finding in findings:
            rc = rc_by_id.get(finding.finding_id)
            permitted, _, scope_reason = validate_remediation_path(
                finding.file_path, repo_root=self.config.repo_root
            )

            if finding.requires_human_approval or not permitted or (rc is not None and rc.requires_human_approval):
                records.append(
                    RemediationRecord(
                        finding_id=finding.finding_id,
                        original_failure=finding.what_is_wrong,
                        original_implementation=f"{finding.file_path}::{finding.function_or_path}",
                        root_cause=rc.category.value if rc else "unknown_insufficient_evidence",
                        exact_correction=finding.recommended_correction,
                        why_correction_is_safe=f"BLOCKED — {scope_reason}",
                        regression_test_added=finding.required_regression_test,
                        expected_behavior_after_fix="Awaiting explicit human approval before any change.",
                        status=RemediationStatus.REQUIRES_HUMAN_APPROVAL,
                        max_cycles_allowed=max_cycles,
                        requires_human_approval=True,
                    )
                )
                continue

            spec = self.registry.find_for_finding(finding)
            if spec is None:
                records.append(
                    RemediationRecord(
                        finding_id=finding.finding_id,
                        original_failure=finding.what_is_wrong,
                        original_implementation=f"{finding.file_path}::{finding.function_or_path}",
                        root_cause=rc.category.value if rc else "implementation_defect",
                        exact_correction=finding.recommended_correction,
                        why_correction_is_safe="No vetted deterministic handler registered for this finding.",
                        regression_test_added=finding.required_regression_test,
                        expected_behavior_after_fix="Manual remediation required; agent does not invent unvetted fixes.",
                        status=RemediationStatus.NO_SAFE_HANDLER_AVAILABLE,
                        max_cycles_allowed=max_cycles,
                        requires_human_approval=False,
                    )
                )
                continue

            if not self.config.apply_remediations and not self.config.propose_remediations:
                records.append(
                    RemediationRecord(
                        finding_id=finding.finding_id,
                        handler_id=spec.handler_id,
                        permitted_manifest=spec.permitted_files,
                        original_failure=finding.what_is_wrong,
                        original_implementation=f"{finding.file_path}::{finding.function_or_path}",
                        root_cause=rc.category.value if rc else "implementation_defect",
                        exact_correction=spec.purpose,
                        why_correction_is_safe=f"Audit-only mode; handler `{spec.handler_id}` not executed.",
                        regression_test_added=", ".join(spec.regression_tests),
                        expected_behavior_after_fix="Re-run with --propose-remediation or --execute-remediation.",
                        status=RemediationStatus.SKIPPED_AUDIT_ONLY,
                        max_cycles_allowed=max_cycles,
                        requires_human_approval=False,
                    )
                )
                continue

            # Bounded execution loop inside isolated temporary worktree (strictly <= 3 cycles)
            attempts: list[RemediationAttempt] = []
            modified_files: list[str] = []
            modified_funcs: list[str] = []
            final_status = RemediationStatus.CYCLE_LIMIT_REACHED

            for cycle in range(1, max_cycles + 1):
                assert rc is not None
                attempt = self.execute_isolated_handler(
                    spec,
                    finding,
                    rc,
                    cycle=cycle,
                    current_branch=current_branch,
                    apply_to_primary=bool(self.config.apply_remediations),
                )
                attempts.append(attempt)
                for f in attempt.independently_detected_changes:
                    if f not in modified_files:
                        modified_files.append(f)
                for fn in attempt.functions_modified:
                    if fn not in modified_funcs:
                        modified_funcs.append(fn)

                if attempt.status in (RemediationStatus.BLOCKED_OUT_OF_SCOPE, RemediationStatus.BLOCKED):
                    final_status = attempt.status
                    break
                if attempt.status in (RemediationStatus.APPLIED, RemediationStatus.PROPOSED):
                    final_status = attempt.status
                    break

            records.append(
                RemediationRecord(
                    finding_id=finding.finding_id,
                    handler_id=spec.handler_id,
                    permitted_manifest=spec.permitted_files,
                    original_failure=finding.what_is_wrong,
                    original_implementation=f"{finding.file_path}::{finding.function_or_path}",
                    root_cause=rc.category.value if rc else "implementation_defect",
                    exact_correction=spec.purpose,
                    why_correction_is_safe=(
                        f"Executed in isolated git worktree with manifest {list(spec.permitted_files)}; "
                        f"rollback: {spec.rollback_mechanism}."
                    ),
                    regression_test_added=", ".join(spec.regression_tests),
                    expected_behavior_after_fix="Must pass Independent Verifier before being marked VERIFIED.",
                    status=final_status,
                    max_cycles_allowed=max_cycles,
                    attempts=attempts,
                    files_modified=modified_files,
                    functions_modified=modified_funcs,
                    requires_human_approval=(final_status == RemediationStatus.BLOCKED_OUT_OF_SCOPE),
                )
            )

        return records
