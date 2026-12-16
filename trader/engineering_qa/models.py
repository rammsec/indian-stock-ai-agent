"""Shared enums and small data structures for the BharatAlpha Engineering & QA Commander (BEQC).

This module is intentionally pure-stdlib so that BEQC tooling keeps working even
when heavier project dependencies (pandas, lightgbm, ...) are broken — which is
exactly when the Engineering Commander is needed most.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    """Timezone-aware UTC timestamp used for every BEQC record."""
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


class AgentRole(str, Enum):
    """The BEQC organisation. Every recorded verdict is attributed to exactly one role."""

    COMMANDER = "commander"
    DEVELOPMENT = "development"
    TEST_ENGINEERING = "test_engineering"
    CODE_REVIEW = "code_review"
    SECURITY = "security"
    INTEGRATION = "integration"
    REGRESSION = "regression"
    RELIABILITY = "reliability"


#: Roles permitted to deliver an *independent* verdict (anything except the implementer).
INDEPENDENT_REVIEW_ROLES: frozenset[AgentRole] = frozenset(
    {
        AgentRole.TEST_ENGINEERING,
        AgentRole.CODE_REVIEW,
        AgentRole.SECURITY,
        AgentRole.INTEGRATION,
        AgentRole.REGRESSION,
        AgentRole.RELIABILITY,
    }
)


class VerificationStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"
    NOT_RUN = "NOT_RUN"
    TIMEOUT = "TIMEOUT"


class FinalStatus(str, Enum):
    """Final acceptance verdict (Section 11). PASS requires *verified* evidence for everything mandatory."""

    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"


class CycleId(int, Enum):
    """The seven mandatory verification cycles (Section 5)."""

    FUNCTIONAL = 1
    INTEGRATION = 2
    EDGE_CASE = 3
    REGRESSION = 4
    INDEPENDENT_REVIEW = 5
    RUNTIME = 6
    FINAL_ACCEPTANCE = 7

    @property
    def title(self) -> str:
        return {
            1: "Functional testing",
            2: "Integration testing",
            3: "Edge-case testing",
            4: "Regression testing",
            5: "Independent review",
            6: "Runtime verification",
            7: "Final acceptance",
        }[int(self)]


#: Which specialist role normally owns each cycle. Commander may coordinate but never self-certify cycle 5.
DEFAULT_CYCLE_OWNER: dict[CycleId, AgentRole] = {
    CycleId.FUNCTIONAL: AgentRole.TEST_ENGINEERING,
    CycleId.INTEGRATION: AgentRole.INTEGRATION,
    CycleId.EDGE_CASE: AgentRole.TEST_ENGINEERING,
    CycleId.REGRESSION: AgentRole.REGRESSION,
    CycleId.INDEPENDENT_REVIEW: AgentRole.CODE_REVIEW,
    CycleId.RUNTIME: AgentRole.RELIABILITY,
    CycleId.FINAL_ACCEPTANCE: AgentRole.COMMANDER,
}


class EvidenceKind(str, Enum):
    COMMAND = "COMMAND"  # an executed command with exit code + output digest
    REVIEW = "REVIEW"  # an independent reviewer's written findings
    RUNTIME_OUTPUT = "RUNTIME_OUTPUT"  # actual application / replay output inspected
    LOG = "LOG"  # application log inspected
    ARTIFACT = "ARTIFACT"  # persisted artefact (JSON, parquet, report) inspected
    STATIC_ANALYSIS = "STATIC_ANALYSIS"  # AST / diff / safety scan output


class PathTier(str, Enum):
    """Change-authority tiers used by the scope policy (see ``scope.py``)."""

    GENERAL = "GENERAL"  # autonomous
    TRADING_LOGIC = "TRADING_LOGIC"  # autonomous within approved scope + mandatory safety regression
    SAFETY_CRITICAL = "SAFETY_CRITICAL"  # explicit user approval recorded on the requirement
    FORBIDDEN = "FORBIDDEN"  # never modified autonomously (secrets, git internals, sealed holdout, ...)


class IncidentKind(str, Enum):
    """Error triggers that start the autonomous detection & repair protocol (Section 3)."""

    PYTHON_EXCEPTION = "python_exception"
    FAILED_TEST = "failed_test"
    INCORRECT_OUTPUT = "incorrect_output"
    BROKEN_INTEGRATION = "broken_integration"
    MISSING_AGENT_RESPONSE = "missing_agent_response"
    INVALID_DATA = "invalid_data"
    CONTRACT_MISMATCH = "contract_mismatch"
    RUNTIME_TIMEOUT = "runtime_timeout"
    APPLICATION_CRASH = "application_crash"
    FAILED_SCHEDULED_TASK = "failed_scheduled_task"
    INVALID_CONFIGURATION = "invalid_configuration"
    DATA_INTEGRITY_FAILURE = "data_integrity_failure"
    UI_FAILURE = "ui_failure"


@dataclass
class Evidence:
    """A single, attributable piece of verification evidence. Never fabricated: every field is observed."""

    kind: EvidenceKind
    description: str
    recorded_by: AgentRole
    command: str | None = None
    exit_code: int | None = None
    status: VerificationStatus | None = None
    output_sha256: str | None = None
    output_excerpt: str | None = None
    log_path: str | None = None
    duration_seconds: float | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    recorded_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["kind"] = self.kind.value
        d["recorded_by"] = self.recorded_by.value
        d["status"] = self.status.value if self.status else None
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Evidence":
        d = dict(d)
        d["kind"] = EvidenceKind(d["kind"])
        d["recorded_by"] = AgentRole(d["recorded_by"])
        d["status"] = VerificationStatus(d["status"]) if d.get("status") else None
        return cls(**d)

    @property
    def is_successful_command(self) -> bool:
        return self.kind is EvidenceKind.COMMAND and self.exit_code == 0 and self.status in (
            None,
            VerificationStatus.PASS,
        )


class BeqcError(RuntimeError):
    """Base class for BEQC process violations."""


class SafetyViolationError(BeqcError):
    """Raised when a paper-only / read-only / execution-safety invariant would be violated."""


class ProcessViolationError(BeqcError):
    """Raised when the engineering process itself is violated (e.g. retry without diagnosis)."""
