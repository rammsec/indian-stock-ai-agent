"""Autonomous error detection & repair protocol (Section 3).

An :class:`Incident` is opened for any trigger in :class:`~.models.IncidentKind`. It carries the full
captured error, the normalised signature, *similar historical bugs from the knowledge base* (searched
before any fix is attempted) and the mandatory 10-step repair checklist. An incident cannot be closed
as RESOLVED until every step has evidence, the root cause is recorded and a regression test exists.

Incidents are stored under ``artifacts/engineering_qa/incidents/`` (git-ignored: raw logs may contain
environment details). The durable lesson is written to the knowledge base on resolution.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final, Iterable

from .knowledge_base import BugRecord, BugStatus, KnowledgeBase, normalize_error_signature, write_json_atomic
from .models import IncidentKind, ProcessViolationError, utc_now_iso
from .runner import ARTIFACT_ROOT

REPAIR_STEPS: Final[tuple[str, ...]] = (
    "capture_full_error_and_context",
    "reproduce",
    "identify_root_cause",
    "determine_affected_components",
    "implement_minimal_fix",
    "add_regression_test",
    "run_relevant_suite",
    "run_wider_regression_suite",
    "independent_verification",
    "document_resolution",
)

_LOG_ERROR_RE: Final[re.Pattern[str]] = re.compile(
    r"(Traceback \(most recent call last\):|^\s*(CRITICAL|ERROR)\b|SAFETY VIOLATION|\bFAILED\b\s+\S+::)", re.M
)


@dataclass
class RepairStep:
    name: str
    done: bool = False
    note: str = ""
    evidence_ref: str = ""  # log path / test id / commit
    at: str = ""


@dataclass
class Incident:
    incident_id: str
    kind: IncidentKind
    title: str
    error_text: str
    context: dict[str, Any] = field(default_factory=dict)
    signature: str = ""
    similar_bugs: list[dict[str, Any]] = field(default_factory=list)
    steps: list[RepairStep] = field(default_factory=lambda: [RepairStep(s) for s in REPAIR_STEPS])
    bug_id: str | None = None
    status: str = "OPEN"  # OPEN | RESOLVED | BLOCKED
    blocked_reason: str = ""
    opened_at: str = field(default_factory=utc_now_iso)
    closed_at: str = ""

    def step(self, name: str) -> RepairStep:
        for s in self.steps:
            if s.name == name:
                return s
        raise ProcessViolationError(f"unknown repair step {name}")

    def complete_step(self, name: str, note: str, evidence_ref: str) -> None:
        s = self.step(name)
        idx = REPAIR_STEPS.index(name)
        missing = [st.name for st in self.steps[:idx] if not st.done]
        if missing:
            raise ProcessViolationError(f"{self.incident_id}: cannot complete {name} before {missing}")
        if not evidence_ref.strip():
            raise ProcessViolationError(f"{self.incident_id}: step {name} requires an evidence reference")
        s.done, s.note, s.evidence_ref, s.at = True, note, evidence_ref, utc_now_iso()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["kind"] = self.kind.value
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Incident":
        d = dict(d)
        d["kind"] = IncidentKind(d["kind"])
        d["steps"] = [RepairStep(**s) for s in d.get("steps", [])]
        return cls(**d)


class IncidentStore:
    def __init__(self, root: Path = ARTIFACT_ROOT / "incidents", kb: KnowledgeBase | None = None) -> None:
        self.root = Path(root)
        self.kb = kb or KnowledgeBase()

    def _path(self, incident_id: str) -> Path:
        if not re.fullmatch(r"INC-[0-9TZ]+-\d{3}", incident_id):
            raise ProcessViolationError(f"invalid incident id {incident_id!r}")
        return self.root / f"{incident_id}.json"

    def _next_id(self) -> str:
        stamp = utc_now_iso()[:19].replace("-", "").replace(":", "")
        n = len(list(self.root.glob(f"INC-{stamp}*.json"))) + 1 if self.root.exists() else 1
        return f"INC-{stamp}Z-{n:03d}"

    def capture(
        self,
        kind: IncidentKind,
        title: str,
        error_text: str,
        *,
        context: dict[str, Any] | None = None,
        modules: Iterable[str] = (),
    ) -> Incident:
        if not error_text.strip():
            raise ProcessViolationError("an incident must capture the full error text; empty errors are not accepted")
        inc = Incident(
            incident_id=self._next_id(),
            kind=kind,
            title=title,
            error_text=error_text,
            context=dict(context or {}),
            signature=normalize_error_signature(error_text),
        )
        # Section 8: search engineering memory BEFORE attempting a fix.
        inc.similar_bugs = [h.to_dict() for h in self.kb.similar_to_error(error_text, modules=modules)]
        inc.complete_step(
            "capture_full_error_and_context",
            f"captured {len(error_text)} chars; {len(inc.similar_bugs)} similar historical bug(s) found",
            "incident-record",
        )
        self.save(inc)
        return inc

    def save(self, inc: Incident) -> Path:
        path = self._path(inc.incident_id)
        write_json_atomic(path, inc.to_dict())
        return path

    def load(self, incident_id: str) -> Incident:
        return Incident.from_dict(json.loads(self._path(incident_id).read_text(encoding="utf-8")))

    def resolve(self, inc: Incident, bug: BugRecord) -> Incident:
        """Close an incident: all 10 steps must be evidenced and the bug recorded as FIXED with a test."""
        missing = [s.name for s in inc.steps if not s.done]
        if missing:
            raise ProcessViolationError(f"{inc.incident_id}: cannot resolve; incomplete steps {missing}")
        if bug.status is not BugStatus.FIXED:
            raise ProcessViolationError(f"{inc.incident_id}: linked bug must be FIXED to resolve the incident")
        bug.related_bugs = sorted(set(bug.related_bugs) | {h["bug_id"] for h in inc.similar_bugs})
        if not bug.error_signature:
            bug.error_signature = inc.signature
        self.kb.record_bug(bug)  # validates root cause / resolution / regression test
        inc.bug_id = bug.bug_id
        inc.status = "RESOLVED"
        inc.closed_at = utc_now_iso()
        self.save(inc)
        return inc

    def block(self, inc: Incident, reason: str, bug: BugRecord | None = None) -> Incident:
        """Classify an incident BLOCKED with an explicit explanation (Section 5: cannot be fixed safely)."""
        if not reason.strip():
            raise ProcessViolationError("BLOCKED requires an explanation")
        if bug is not None:
            bug.status = BugStatus.BLOCKED
            bug.resolution = bug.resolution or reason
            self.kb.record_bug(bug)
            inc.bug_id = bug.bug_id
        inc.status = "BLOCKED"
        inc.blocked_reason = reason
        inc.closed_at = utc_now_iso()
        self.save(inc)
        return inc


def extract_error_blocks(log_text: str, *, context_lines: int = 30) -> list[str]:
    """Split a log into error blocks (tracebacks, ERROR/CRITICAL lines, SAFETY VIOLATIONs, pytest FAILED)."""
    lines = log_text.splitlines()
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        if _LOG_ERROR_RE.search(lines[i]):
            j = i + 1
            if lines[i].startswith("Traceback"):
                while j < len(lines) and (lines[j].startswith((" ", "\t")) or not lines[j].strip()):
                    j += 1
                j = min(j + 1, len(lines))  # include the exception line
            else:
                j = min(i + 1, len(lines))
            blocks.append("\n".join(lines[max(0, i - 2): min(j, i + context_lines)]))
            i = j
        else:
            i += 1
    return blocks


def scan_logs(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """Scan application log files for error blocks; returns one finding per block with its signature."""
    findings = []
    for p in paths:
        try:
            text = Path(p).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            findings.append({"path": str(p), "signature": f"UNREADABLE_LOG: {type(exc).__name__}", "block": ""})
            continue
        for block in extract_error_blocks(text):
            findings.append({"path": str(p), "signature": normalize_error_signature(block), "block": block[:4000]})
    return findings
