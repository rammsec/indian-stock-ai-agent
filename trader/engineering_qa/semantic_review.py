"""Commit-bound independent semantic code review verification (Objective D)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Final

REQUIRED_REVIEW_DIMENSIONS: Final[tuple[str, ...]] = (
    "correctness",
    "acceptance_criteria",
    "error_handling",
    "security",
    "tests",
)
_BLOCKING_SEVERITIES: Final[frozenset[str]] = frozenset({"CRITICAL", "HIGH"})


def compute_diff_hash(diff_text: str) -> str:
    """Return SHA-256 hex digest of a normalized unified diff."""
    normalized = diff_text.replace("\r\n", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SemanticFinding:
    severity: str
    dimension: str
    summary: str
    resolved: bool = False


@dataclass(frozen=True)
class SemanticReviewRecord:
    req_id: str
    commit_sha: str
    diff_hash: str
    reviewer_id: str
    implementer_id: str
    dimensions_checked: tuple[str, ...]
    findings: tuple[SemanticFinding, ...] = field(default_factory=tuple)
    verdict: str = "PASS"


def verify_semantic_review(
    review: SemanticReviewRecord,
    *,
    expected_req_id: str,
    current_commit_sha: str,
    current_diff_text: str,
) -> tuple[bool, str]:
    """Validate that a semantic review is independent, complete, current, and free of blocking findings."""
    if not review.reviewer_id.strip() or not review.implementer_id.strip():
        return False, "reviewer_id and implementer_id are required"
    if review.reviewer_id.strip().lower() == review.implementer_id.strip().lower():
        return False, "self-review rejected: reviewer must be independent from implementer"
    if review.req_id.strip() != expected_req_id.strip():
        return False, f"req_id mismatch: {review.req_id!r} != {expected_req_id!r}"
    if review.commit_sha.strip().lower() != current_commit_sha.strip().lower():
        return False, "stale review rejected: commit_sha does not match current commit"
    expected_diff_hash = compute_diff_hash(current_diff_text)
    if review.diff_hash.strip().lower() != expected_diff_hash:
        return False, "stale review rejected: diff_hash does not match current diff"
    checked = {d.strip().lower() for d in review.dimensions_checked}
    missing = [d for d in REQUIRED_REVIEW_DIMENSIONS if d not in checked]
    if missing:
        return False, f"incomplete semantic review; missing dimension(s): {missing}"
    unresolved_blocking = [
        f for f in review.findings if not f.resolved and f.severity.strip().upper() in _BLOCKING_SEVERITIES
    ]
    if unresolved_blocking:
        return False, f"{len(unresolved_blocking)} unresolved CRITICAL/HIGH finding(s) block acceptance"
    if review.verdict.strip().upper() != "PASS":
        return False, f"review verdict is {review.verdict!r}, not PASS"
    return True, "independent semantic review verified"
