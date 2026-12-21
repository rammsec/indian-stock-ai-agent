"""Authenticated, bound human approval verification for BEQC.

Fail-closed guarantees:
* Every approval is bound to ``req_id``, ``human_identity``, ``approved_paths``, ``operation``,
  ``scope``, ``branch``, ``baseline_commit``, ``expires_at``, and ``revoked`` state.
* Agent-generated / self-asserted identities are rejected.
* Tampered signatures, expired approvals, revoked approvals, and scope expansions are rejected.
* If no external human-held signing key is provided, verification returns ``(False, reason)``.
  Note: A truly unforgeable approval requires the signing key to live outside the agent's write
  access (e.g., human hardware key or protected CI secret).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Final, Iterable

_DISALLOWED_IDENTITIES: Final[frozenset[str]] = frozenset(
    {
        "",
        "agent",
        "auto",
        "beqc",
        "bot",
        "cli",
        "commander",
        "self",
        "system",
        "antigravity",
    }
)


@dataclass(frozen=True)
class ApprovalRecord:
    approval_id: str
    req_id: str
    human_identity: str
    approved_paths: tuple[str, ...]
    operation: str
    scope: str
    branch: str
    baseline_commit: str
    issued_at: str
    expires_at: str
    revoked: bool = False
    signature: str = ""

    def canonical_payload(self) -> bytes:
        data = {
            "approval_id": self.approval_id,
            "approved_paths": sorted(p.replace("\\", "/").strip() for p in self.approved_paths),
            "baseline_commit": self.baseline_commit.strip().lower(),
            "branch": self.branch.strip(),
            "expires_at": self.expires_at.strip(),
            "human_identity": self.human_identity.strip(),
            "issued_at": self.issued_at.strip(),
            "operation": self.operation.strip(),
            "req_id": self.req_id.strip(),
            "revoked": bool(self.revoked),
            "scope": self.scope.strip(),
        }
        return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_approval(record: ApprovalRecord, signing_key: bytes) -> ApprovalRecord:
    """Compute an HMAC-SHA256 signature for ``record`` using a human-held ``signing_key``."""
    if not signing_key:
        raise ValueError("signing_key must be non-empty")
    sig = hmac.new(signing_key, record.canonical_payload(), hashlib.sha256).hexdigest()
    return ApprovalRecord(
        approval_id=record.approval_id,
        req_id=record.req_id,
        human_identity=record.human_identity,
        approved_paths=record.approved_paths,
        operation=record.operation,
        scope=record.scope,
        branch=record.branch,
        baseline_commit=record.baseline_commit,
        issued_at=record.issued_at,
        expires_at=record.expires_at,
        revoked=record.revoked,
        signature=sig,
    )


def _parse_iso_utc(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def verify_approval(
    record: ApprovalRecord,
    *,
    signing_key: bytes | None,
    req_id: str,
    requested_paths: Iterable[str],
    operation: str,
    scope: str,
    branch: str,
    baseline_commit: str,
    now_utc: datetime | None = None,
    used_approval_ids: Iterable[str] = (),
) -> tuple[bool, str]:
    """Verify an :class:`ApprovalRecord` fail-closed. Returns ``(ok, reason)``."""
    if not signing_key:
        return False, "no external human signing key provisioned (fail-closed)"
    if record.approval_id in set(used_approval_ids):
        return False, f"replayed approval_id rejected: {record.approval_id!r}"
    ident = record.human_identity.strip().lower()
    if ident in _DISALLOWED_IDENTITIES or any(tok in ident for tok in ("beqc-", "agent-", "bot-")):
        return False, f"disallowed non-human or self-asserted identity: {record.human_identity!r}"
    if record.revoked:
        return False, "approval has been revoked"
    if not record.signature:
        return False, "approval signature missing"
    expected_sig = hmac.new(signing_key, record.canonical_payload(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(record.signature, expected_sig):
        return False, "approval signature invalid or payload tampered"
    now = now_utc or datetime.now(timezone.utc)
    exp = _parse_iso_utc(record.expires_at)
    if exp is None or now >= exp:
        return False, "approval expired or invalid expiry timestamp"
    if record.req_id.strip() != req_id.strip():
        return False, f"req_id mismatch: {record.req_id!r} != {req_id!r}"
    if record.branch.strip() != branch.strip():
        return False, f"branch mismatch: {record.branch!r} != {branch!r}"
    if record.baseline_commit.strip().lower() != baseline_commit.strip().lower():
        return False, f"baseline_commit mismatch: {record.baseline_commit!r} != {baseline_commit!r}"
    if record.operation.strip() != operation.strip():
        return False, f"operation mismatch: {record.operation!r} != {operation!r}"
    if record.scope.strip() != scope.strip():
        return False, f"scope mismatch: {record.scope!r} != {scope!r}"
    approved_set = {p.replace("\\", "/").strip() for p in record.approved_paths if p.strip()}
    requested_set = {p.replace("\\", "/").strip() for p in requested_paths if p.strip()}
    unapproved = sorted(requested_set - approved_set)
    if unapproved:
        return False, f"scope expansion rejected; unapproved path(s): {unapproved}"
    return True, "approval verified"
