"""Seven-cycle verification ledger (Section 5) and actual-behaviour rules (Section 7).

Rules enforced here — they are the difference between "tests are green" and "verified delivery":

1. A cycle verdict of PASS needs at least one piece of evidence; cited commands must have exit 0.
2. **No retry without diagnosis**: re-running a cycle whose latest attempt FAILED / TIMED OUT requires
   a linked knowledge-base bug id carrying a root cause. Blind retries are rejected.
3. Cycle 5 (independent review) must be performed by a role other than the implementer and other than
   the commander, and must carry REVIEW evidence.
4. Cycle 6 (runtime verification) must cite RUNTIME_OUTPUT, LOG or ARTIFACT evidence — unit-test
   output alone is not runtime evidence.
5. Cycle 7 (final acceptance) can only PASS when cycles 1-6 have PASSed.

Ledgers live in ``docs/engineering-qa/verification/REQ-XXXX.json``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Final, Iterable

from .knowledge_base import BugStatus, KnowledgeBase, write_json_atomic
from .models import (
    AgentRole,
    CycleId,
    Evidence,
    EvidenceKind,
    ProcessViolationError,
    VerificationStatus,
    utc_now_iso,
)

DEFAULT_LEDGER_DIR: Final[Path] = Path(__file__).resolve().parents[2] / "docs" / "engineering-qa" / "verification"

_FAILED_STATES: Final[frozenset[VerificationStatus]] = frozenset({VerificationStatus.FAIL, VerificationStatus.TIMEOUT})
_RUNTIME_KINDS: Final[frozenset[EvidenceKind]] = frozenset(
    {EvidenceKind.RUNTIME_OUTPUT, EvidenceKind.LOG, EvidenceKind.ARTIFACT}
)


@dataclass
class CycleAttempt:
    cycle: CycleId
    attempt: int
    role: AgentRole
    status: VerificationStatus
    summary: str
    evidence: list[Evidence] = field(default_factory=list)
    diagnosis_bug_id: str | None = None
    findings: list[str] = field(default_factory=list)
    recorded_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle": int(self.cycle),
            "cycle_title": self.cycle.title,
            "attempt": self.attempt,
            "role": self.role.value,
            "status": self.status.value,
            "summary": self.summary,
            "evidence": [e.to_dict() for e in self.evidence],
            "diagnosis_bug_id": self.diagnosis_bug_id,
            "findings": self.findings,
            "recorded_at": self.recorded_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CycleAttempt":
        return cls(
            cycle=CycleId(int(d["cycle"])),
            attempt=int(d["attempt"]),
            role=AgentRole(d["role"]),
            status=VerificationStatus(d["status"]),
            summary=d.get("summary", ""),
            evidence=[Evidence.from_dict(e) for e in d.get("evidence", [])],
            diagnosis_bug_id=d.get("diagnosis_bug_id"),
            findings=list(d.get("findings", [])),
            recorded_at=d.get("recorded_at", utc_now_iso()),
        )


@dataclass
class VerificationLedger:
    req_id: str
    implementer_role: AgentRole = AgentRole.DEVELOPMENT
    attempts: list[CycleAttempt] = field(default_factory=list)

    def latest(self, cycle: CycleId) -> CycleAttempt | None:
        matching = [a for a in self.attempts if a.cycle is cycle]
        return matching[-1] if matching else None

    def latest_status(self, cycle: CycleId) -> VerificationStatus:
        a = self.latest(cycle)
        return a.status if a else VerificationStatus.NOT_RUN

    def record(
        self,
        cycle: CycleId,
        role: AgentRole,
        status: VerificationStatus,
        summary: str,
        evidence: Iterable[Evidence] = (),
        *,
        diagnosis_bug_id: str | None = None,
        findings: Iterable[str] = (),
        kb: KnowledgeBase | None = None,
    ) -> CycleAttempt:
        ev = list(evidence)
        prev = self.latest(cycle)

        # Rule 2: no retry without diagnosis
        if prev is not None and prev.status in _FAILED_STATES:
            if not diagnosis_bug_id:
                raise ProcessViolationError(
                    f"{self.req_id} cycle {int(cycle)}: previous attempt {prev.status.value}; a re-run requires a "
                    "diagnosis_bug_id with a recorded root cause (no blind retries)"
                )
            if kb is None:
                raise ProcessViolationError(
                    f"{self.req_id} cycle {int(cycle)}: re-running a failed cycle requires a KnowledgeBase instance "
                    f"to verify root cause for {diagnosis_bug_id}"
                )
            bug = kb.get(diagnosis_bug_id)
            if bug is None or not bug.root_cause.strip() or bug.status is BugStatus.OPEN:
                raise ProcessViolationError(
                    f"{self.req_id} cycle {int(cycle)}: {diagnosis_bug_id} must exist in the knowledge base "
                    "with a root cause before the cycle is re-run"
                )

        if status is VerificationStatus.PASS:
            # Rule 1: PASS requires non-empty evidence with zero failing/blocked entries of any kind
            if not ev:
                raise ProcessViolationError(f"{self.req_id} cycle {int(cycle)}: PASS requires evidence")
            for e in ev:
                if e.status in (*_FAILED_STATES, VerificationStatus.BLOCKED):
                    raise ProcessViolationError(
                        f"{self.req_id} cycle {int(cycle)}: PASS cannot cite {e.status.value} evidence ({e.description})"
                    )
                if e.kind is EvidenceKind.COMMAND and e.exit_code != 0:
                    raise ProcessViolationError(
                        f"{self.req_id} cycle {int(cycle)}: PASS cannot cite failing command `{e.command}`"
                    )
            # Rule 3: independent review must be performed and authored by a non-implementing specialist
            if cycle is CycleId.INDEPENDENT_REVIEW:
                non_independent = {self.implementer_role, AgentRole.COMMANDER, AgentRole.DEVELOPMENT}
                if role in non_independent:
                    raise ProcessViolationError(
                        f"{self.req_id}: independent review cannot be certified by {role.value}"
                    )
                review_ev = [e for e in ev if e.kind is EvidenceKind.REVIEW and e.recorded_by not in non_independent]
                if not review_ev:
                    raise ProcessViolationError(
                        f"{self.req_id}: independent review PASS requires REVIEW evidence recorded by an independent specialist"
                    )
            # Rule 4
            if cycle is CycleId.RUNTIME and not any(e.kind in _RUNTIME_KINDS for e in ev):
                raise ProcessViolationError(
                    f"{self.req_id}: runtime verification PASS requires RUNTIME_OUTPUT/LOG/ARTIFACT evidence; "
                    "unit-test output is not runtime evidence"
                )
            # Rule 5
            if cycle is CycleId.FINAL_ACCEPTANCE:
                not_passed = [
                    int(c) for c in CycleId if c is not CycleId.FINAL_ACCEPTANCE and self.latest_status(c) is not VerificationStatus.PASS
                ]
                if not_passed:
                    raise ProcessViolationError(
                        f"{self.req_id}: final acceptance cannot PASS while cycles {not_passed} have not passed"
                    )

        attempt = CycleAttempt(
            cycle=cycle,
            attempt=(prev.attempt + 1) if prev else 1,
            role=role,
            status=status,
            summary=summary,
            evidence=ev,
            diagnosis_bug_id=diagnosis_bug_id,
            findings=list(findings),
        )
        self.attempts.append(attempt)
        return attempt

    def final_acceptance_is_current(self) -> bool:
        """True only if the latest cycle-7 PASS was recorded after every attempt of cycles 1-6.

        Any later re-run of an earlier cycle (e.g. after a new fix) makes a prior final acceptance stale.
        """
        last7 = max((i for i, a in enumerate(self.attempts) if a.cycle is CycleId.FINAL_ACCEPTANCE), default=-1)
        if last7 < 0 or self.attempts[last7].status is not VerificationStatus.PASS:
            return False
        return all(i < last7 for i, a in enumerate(self.attempts) if a.cycle is not CycleId.FINAL_ACCEPTANCE)

    def summary(self) -> dict[str, Any]:
        return {
            int(c): {
                "title": c.title,
                "status": self.latest_status(c).value,
                "attempts": len([a for a in self.attempts if a.cycle is c]),
            }
            for c in CycleId
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "req_id": self.req_id,
            "implementer_role": self.implementer_role.value,
            "summary": self.summary(),
            "attempts": [a.to_dict() for a in self.attempts],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "VerificationLedger":
        return cls(
            req_id=d["req_id"],
            implementer_role=AgentRole(d.get("implementer_role", "development")),
            attempts=[CycleAttempt.from_dict(a) for a in d.get("attempts", [])],
        )


class LedgerStore:
    def __init__(self, root: Path = DEFAULT_LEDGER_DIR) -> None:
        self.root = Path(root)

    def path_for(self, req_id: str) -> Path:
        import re

        if not re.fullmatch(r"REQ-\d{4,}", req_id):
            raise ProcessViolationError(f"invalid requirement id {req_id!r}")
        return self.root / f"{req_id}.json"

    def load(self, req_id: str, *, implementer_role: AgentRole = AgentRole.DEVELOPMENT) -> VerificationLedger:
        path = self.path_for(req_id)
        if not path.exists():
            return VerificationLedger(req_id=req_id, implementer_role=implementer_role)
        return VerificationLedger.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, ledger: VerificationLedger) -> Path:
        path = self.path_for(ledger.req_id)
        write_json_atomic(path, ledger.to_dict())
        return path

    def update(self, req_id: str, fn: Callable[[VerificationLedger], Any]) -> Any:
        ledger = self.load(req_id)
        result = fn(ledger)
        self.save(ledger)
        return result
