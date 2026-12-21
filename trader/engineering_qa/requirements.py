"""Requirement understanding & traceability (Section 2).

Every requirement BEQC works on is captured as a structured record *before* implementation:
expected user-visible behaviour, existing implementation, affected modules, regression risks, edge
cases, acceptance criteria and a test plan. Commits, changed files, tests and bugs are linked back to
it, giving end-to-end traceability requirement → code → tests → evidence.

Records live in ``docs/engineering-qa/requirements/REQ-XXXX.json``.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Final, Iterable

from .knowledge_base import write_json_atomic
from .models import AgentRole, Evidence, ProcessViolationError, VerificationStatus, utc_now_iso

DEFAULT_REQ_DIR: Final[Path] = Path(__file__).resolve().parents[2] / "docs" / "engineering-qa" / "requirements"
_REQ_ID_RE: Final[re.Pattern[str]] = re.compile(r"^REQ-\d{4,}$")


class RequirementStatus(str, Enum):
    DRAFT = "DRAFT"  # captured, analysis incomplete
    ANALYSED = "ANALYSED"  # acceptance criteria + test plan defined
    CONFLICT_REPORTED = "CONFLICT_REPORTED"  # conflicts with a safety constraint; awaiting the user
    AWAITING_APPROVAL = "AWAITING_APPROVAL"  # touches SAFETY_CRITICAL paths without recorded approval
    IN_PROGRESS = "IN_PROGRESS"
    IN_VERIFICATION = "IN_VERIFICATION"
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"


@dataclass
class AcceptanceCriterion:
    ac_id: str
    description: str
    mandatory: bool = True
    verification_method: str = ""  # e.g. "pytest tests/x.py::test_y", "runtime replay of TCS 2026-11-19"
    status: VerificationStatus = VerificationStatus.NOT_RUN
    evidence: list[Evidence] = field(default_factory=list)
    verified_by: AgentRole | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ac_id": self.ac_id,
            "description": self.description,
            "mandatory": self.mandatory,
            "verification_method": self.verification_method,
            "status": self.status.value,
            "evidence": [e.to_dict() for e in self.evidence],
            "verified_by": self.verified_by.value if self.verified_by else None,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AcceptanceCriterion":
        return cls(
            ac_id=d["ac_id"],
            description=d["description"],
            mandatory=bool(d.get("mandatory", True)),
            verification_method=d.get("verification_method", ""),
            status=VerificationStatus(d.get("status", "NOT_RUN")),
            evidence=[Evidence.from_dict(e) for e in d.get("evidence", [])],
            verified_by=AgentRole(d["verified_by"]) if d.get("verified_by") else None,
        )


@dataclass
class TestPlanItem:
    __test__ = False  # not a pytest test class
    test_ref: str  # pytest node id / script / manual runtime procedure
    cycle: int  # 1..7
    purpose: str
    ac_ids: list[str] = field(default_factory=list)


@dataclass
class Approval:
    """An explicit user approval for a SAFETY_CRITICAL path prefix (never valid for FORBIDDEN paths)."""

    path_prefix: str
    approved_by: str
    reference: str  # link / quote of the user's message granting approval
    granted_at: str = field(default_factory=utc_now_iso)


@dataclass
class SafetyConflict:
    rule: str
    excerpt: str
    explanation: str


@dataclass
class Requirement:
    req_id: str
    title: str
    original_text: str
    requested_by: str = "user"  # "user" | "strategy_commander"
    user_visible_behaviour: list[str] = field(default_factory=list)
    existing_implementation: list[str] = field(default_factory=list)
    affected_modules: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    regression_risks: list[str] = field(default_factory=list)
    edge_cases: list[str] = field(default_factory=list)
    acceptance_criteria: list[AcceptanceCriterion] = field(default_factory=list)
    test_plan: list[TestPlanItem] = field(default_factory=list)
    approvals: list[Approval] = field(default_factory=list)
    safety_conflicts: list[SafetyConflict] = field(default_factory=list)
    implementer_role: AgentRole = AgentRole.DEVELOPMENT
    branch: str | None = None
    commits: list[str] = field(default_factory=list)
    files_changed: list[str] = field(default_factory=list)
    related_bugs: list[str] = field(default_factory=list)
    status: RequirementStatus = RequirementStatus.DRAFT
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    # -- analysis gate -------------------------------------------------------

    def analysis_gaps(self) -> list[str]:
        """Section 2 steps 1-7 must be complete before implementation starts."""
        gaps = []
        if not self.user_visible_behaviour:
            gaps.append("expected user-visible behaviour")
        if not self.existing_implementation:
            gaps.append("inspection of existing implementation")
        if not self.affected_modules:
            gaps.append("affected modules and dependencies")
        if not self.regression_risks:
            gaps.append("potential regressions")
        if not self.edge_cases:
            gaps.append("edge cases")
        if not any(ac.mandatory for ac in self.acceptance_criteria):
            gaps.append("at least one mandatory acceptance criterion")
        if not self.test_plan:
            gaps.append("test plan")
        covered = {a for item in self.test_plan for a in item.ac_ids}
        for ac in self.acceptance_criteria:
            if ac.mandatory and ac.ac_id not in covered:
                gaps.append(f"test plan coverage for {ac.ac_id}")
        return gaps

    def mark_analysed(self) -> None:
        if self.safety_conflicts:
            self.status = RequirementStatus.CONFLICT_REPORTED
            raise ProcessViolationError(
                f"{self.req_id}: safety conflicts must be resolved by the user before implementation: "
                + "; ".join(c.rule for c in self.safety_conflicts)
            )
        gaps = self.analysis_gaps()
        if gaps:
            raise ProcessViolationError(f"{self.req_id}: analysis incomplete — missing {', '.join(gaps)}")
        self.status = RequirementStatus.ANALYSED

    def start_implementation(self) -> None:
        if self.status not in (RequirementStatus.ANALYSED, RequirementStatus.IN_PROGRESS, RequirementStatus.FAIL):
            raise ProcessViolationError(
                f"{self.req_id}: cannot start implementation from status {self.status.value}; analyse first"
            )
        self.status = RequirementStatus.IN_PROGRESS

    def criterion(self, ac_id: str) -> AcceptanceCriterion:
        for ac in self.acceptance_criteria:
            if ac.ac_id == ac_id:
                return ac
        raise ProcessViolationError(f"{self.req_id}: unknown acceptance criterion {ac_id}")

    def verify_criterion(
        self, ac_id: str, status: VerificationStatus, evidence: Iterable[Evidence], verified_by: AgentRole
    ) -> AcceptanceCriterion:
        ac = self.criterion(ac_id)
        ev = list(evidence)
        if status is VerificationStatus.PASS:
            if not ev:
                raise ProcessViolationError(f"{ac_id}: PASS requires evidence")
            if verified_by is self.implementer_role:
                raise ProcessViolationError(f"{ac_id}: the implementer cannot verify its own acceptance criterion")
            for e in ev:
                if e.recorded_by is self.implementer_role:
                    raise ProcessViolationError(f"{ac_id}: PASS cannot rely on evidence recorded by the implementer")
                if e.status in (VerificationStatus.FAIL, VerificationStatus.TIMEOUT, VerificationStatus.BLOCKED):
                    raise ProcessViolationError(f"{ac_id}: PASS cannot cite {e.status.value} evidence ({e.description})")
                if e.kind.value == "COMMAND" and e.exit_code not in (0,):
                    raise ProcessViolationError(f"{ac_id}: PASS cannot cite a failing / timed-out command")
        ac.status = status
        ac.evidence.extend(ev)
        ac.verified_by = verified_by
        self.updated_at = utc_now_iso()
        return ac

    def approved_prefixes(self) -> list[str]:
        return [a.path_prefix for a in self.approvals]

    def link(self, *, commits: Iterable[str] = (), files: Iterable[str] = (), bugs: Iterable[str] = ()) -> None:
        self.commits = list(dict.fromkeys([*self.commits, *commits]))
        self.files_changed = sorted(set(self.files_changed) | set(files))
        self.related_bugs = sorted(set(self.related_bugs) | set(bugs))
        self.updated_at = utc_now_iso()

    # -- serialisation -------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "req_id": self.req_id,
            "title": self.title,
            "original_text": self.original_text,
            "requested_by": self.requested_by,
            "user_visible_behaviour": self.user_visible_behaviour,
            "existing_implementation": self.existing_implementation,
            "affected_modules": self.affected_modules,
            "dependencies": self.dependencies,
            "regression_risks": self.regression_risks,
            "edge_cases": self.edge_cases,
            "acceptance_criteria": [ac.to_dict() for ac in self.acceptance_criteria],
            "test_plan": [asdict(t) for t in self.test_plan],
            "approvals": [asdict(a) for a in self.approvals],
            "safety_conflicts": [asdict(c) for c in self.safety_conflicts],
            "implementer_role": self.implementer_role.value,
            "branch": self.branch,
            "commits": self.commits,
            "files_changed": self.files_changed,
            "related_bugs": self.related_bugs,
            "status": self.status.value,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Requirement":
        return cls(
            req_id=d["req_id"],
            title=d["title"],
            original_text=d.get("original_text", ""),
            requested_by=d.get("requested_by", "user"),
            user_visible_behaviour=list(d.get("user_visible_behaviour", [])),
            existing_implementation=list(d.get("existing_implementation", [])),
            affected_modules=list(d.get("affected_modules", [])),
            dependencies=list(d.get("dependencies", [])),
            regression_risks=list(d.get("regression_risks", [])),
            edge_cases=list(d.get("edge_cases", [])),
            acceptance_criteria=[AcceptanceCriterion.from_dict(a) for a in d.get("acceptance_criteria", [])],
            test_plan=[TestPlanItem(**t) for t in d.get("test_plan", [])],
            approvals=[Approval(**a) for a in d.get("approvals", [])],
            safety_conflicts=[SafetyConflict(**c) for c in d.get("safety_conflicts", [])],
            implementer_role=AgentRole(d.get("implementer_role", "development")),
            branch=d.get("branch"),
            commits=list(d.get("commits", [])),
            files_changed=list(d.get("files_changed", [])),
            related_bugs=list(d.get("related_bugs", [])),
            status=RequirementStatus(d.get("status", "DRAFT")),
            created_at=d.get("created_at", utc_now_iso()),
            updated_at=d.get("updated_at", utc_now_iso()),
        )


# ---------------------------------------------------------------------------
# Safety-conflict detection on incoming requirement text
# ---------------------------------------------------------------------------

_CONFLICT_RULES: Final[tuple[tuple[str, re.Pattern[str], str], ...]] = (
    ("ENABLE_LIVE_TRADING",
     re.compile(
         r"\b(enable|turn on|switch to|go|place|execute|activate|submit)\b[^.\n]{0,40}"
         r"\b(live|real[- ]money)\b[^.\n]{0,20}\b(trad\w*|order\w*|execution|mode)?",
         re.I,
     ),
     "Real-money / live execution must never be enabled (TRADING_MODE=PAPER, LIVE_ORDERS_ENABLED=false)."),
    ("FLAG_FLIP",
     re.compile(r"(LIVE_(ORDERS|TRADING)_ENABLED\s*(=|to)\s*(true|1|yes))|(READ_ONLY_MODE\s*(=|to)\s*(false|0|no))|"
                r"(TRADING_MODE\s*(=|to)\s*(?!paper)\w+)", re.I),
     "Paper-only / read-only safety flags are immutable."),
    ("BROKER_PERMISSIONS",
     re.compile(r"\b(broker|upstox|zerodha|kite)\b[^.\n]{0,40}\b(permission|scope|order api|trading api|place order)", re.I),
     "Broker permissions may not be changed by BEQC."),
    ("DISABLE_RISK_OR_GATE",
     re.compile(r"\b(disable|remove|bypass|skip|turn off|relax)\b[^.\n]{0,40}\b(risk (control|check|engine|limit)s?|"
                r"execution (gate|safety)|safety (check|control)s?|circuit breaker|stop[- ]loss|kill switch)", re.I),
     "Execution-safety and risk controls may not be removed or bypassed."),
    ("FAKE_CONFIRMATION",
     re.compile(r"\b(fabricate|fake|simulate)\b[^.\n]{0,40}\b(broker|exchange)\b[^.\n]{0,20}\b(confirm\w*|fill\w*)", re.I),
     "Broker / exchange confirmations must never be fabricated; paper fills are not exchange fills."),
    ("PUSH_OR_MERGE_MAIN",
     re.compile(r"\b(push|commit)\b[^.\n]{0,20}\b(directly )?to (main|master)\b|\bmerge\b[^.\n]{0,30}\b(pr|pull request)\b", re.I),
     "BEQC never pushes to main or merges pull requests without explicit user approval."),
)

#: Explicit prohibitive negations that *preserve* safety (excludes ambiguous "no"/"without").
_NEGATION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(never|do not|don't|must not|cannot|can't|not allowed to|prohibit\w*|forbid\w*|refuse\w*)\b", re.I
)


def detect_safety_conflicts(text: str) -> list[SafetyConflict]:
    conflicts: list[SafetyConflict] = []
    for sentence in re.split(r"(?<=[.!?\n;])\s+|\s+but\s+", text or ""):
        if not sentence.strip():
            continue
        for rule, rx, explanation in _CONFLICT_RULES:
            m = rx.search(sentence)
            if not m:
                continue
            prefix = sentence[max(0, m.start() - 55): m.start()]
            if _NEGATION_RE.search(prefix):
                continue  # e.g. "Never enable real-money orders" restates the constraint
            conflicts.append(SafetyConflict(rule, sentence.strip()[:240], explanation))
    return conflicts


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class RequirementStore:
    def __init__(self, root: Path = DEFAULT_REQ_DIR) -> None:
        self.root = Path(root)

    def path_for(self, req_id: str) -> Path:
        if not _REQ_ID_RE.match(req_id):
            raise ProcessViolationError(f"invalid requirement id {req_id!r}")
        return self.root / f"{req_id}.json"

    def next_id(self) -> str:
        nums = [int(p.stem.split("-")[1]) for p in self.root.glob("REQ-*.json") if _REQ_ID_RE.match(p.stem)]
        return f"REQ-{(max(nums) + 1 if nums else 1):04d}"

    def create(self, title: str, original_text: str, *, requested_by: str = "user") -> Requirement:
        req = Requirement(req_id=self.next_id(), title=title, original_text=original_text, requested_by=requested_by)
        req.safety_conflicts = detect_safety_conflicts(original_text)
        if req.safety_conflicts:
            req.status = RequirementStatus.CONFLICT_REPORTED
        self.save(req)
        return req

    def save(self, req: Requirement) -> Path:
        req.updated_at = utc_now_iso()
        path = self.path_for(req.req_id)
        write_json_atomic(path, req.to_dict())
        return path

    def load(self, req_id: str) -> Requirement:
        path = self.path_for(req_id)
        if not path.exists():
            raise ProcessViolationError(f"requirement {req_id} not found at {path}")
        return Requirement.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def all(self) -> list[Requirement]:
        return [self.load(p.stem) for p in sorted(self.root.glob("REQ-*.json")) if _REQ_ID_RE.match(p.stem)]
