"""Permanent Historical Regression Catalogue for BharatAlpha Audit Sentinel.

Every defect discovered during PR #43 audits is permanently catalogued here with:
- Stable rule ID (`SENT-001`..`SENT-021`)
- Severity
- Failure condition
- Expected result
- Deterministic regression test reference
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .models import Severity


@dataclass(frozen=True)
class HistoricalRegressionRule:
    rule_id: str
    title: str
    severity: Severity
    failure_condition: str
    expected_result: str
    test_file: str
    test_name: str
    deprecated_reason: str | None = None


HISTORICAL_REGRESSION_CATALOGUE: Final[tuple[HistoricalRegressionRule, ...]] = (
    HistoricalRegressionRule(
        rule_id="SENT-001",
        title="Reconciliation must reject fractional quantities",
        severity=Severity.CRITICAL,
        failure_condition="Reconciliation quantity is a float (e.g., 10.5 or 10.7) truncated via int()",
        expected_result="Raises UnresolvedEODPositionError",
        test_file="tests/intraday/test_reconciliation_validation.py",
        test_name="test_06_fractional_and_float_quantity_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-002",
        title="Reconciliation must reject Boolean quantities",
        severity=Severity.CRITICAL,
        failure_condition="Reconciliation quantity is True or False (Python bool is subclass of int)",
        expected_result="Raises UnresolvedEODPositionError",
        test_file="tests/intraday/test_reconciliation_validation.py",
        test_name="test_07_boolean_quantity_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-003",
        title="Reconciliation must reject unexpected additional symbols",
        severity=Severity.HIGH,
        failure_condition="Reconciliation record contains extra symbols not present in unresolved checkpoint",
        expected_result="Raises UnresolvedEODPositionError (RECONCILIATION_UNEXPECTED_SYMBOL)",
        test_file="tests/intraday/test_reconciliation_validation.py",
        test_name="test_03_unexpected_additional_symbol_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-004",
        title="Reconciliation must reject unsupported resolution decisions",
        severity=Severity.HIGH,
        failure_condition="Reconciliation uses arbitrary free-text decision outside ALLOWED_RECONCILIATION_DECISIONS",
        expected_result="Raises UnresolvedEODPositionError",
        test_file="tests/intraday/test_reconciliation_validation.py",
        test_name="test_17_unsupported_resolution_decision_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-005",
        title="Reconciliation must reject naive timestamps",
        severity=Severity.HIGH,
        failure_condition="Reconciliation reconciled_at_ist lacks explicit timezone offset",
        expected_result="Raises UnresolvedEODPositionError",
        test_file="tests/intraday/test_reconciliation_validation.py",
        test_name="test_11_naive_timestamp_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-006",
        title="Reconciliation must reject undocumented top-level and position fields",
        severity=Severity.CRITICAL,
        failure_condition="Reconciliation includes extra fields such as fabricated_exit_price or synthetic_fill_price",
        expected_result="Raises UnresolvedEODPositionError via strict field allowlists",
        test_file="tests/intraday/test_reconciliation_validation.py",
        test_name="test_13_unknown_top_level_field_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-007",
        title="Checkpoint schema version must not be accepted without structural validation",
        severity=Severity.CRITICAL,
        failure_condition="Checkpoint has valid schema_version but missing or mistyped internal fields",
        expected_result="Raises CorruptCheckpointError (CHECKPOINT_INVALID_STRUCTURE)",
        test_file="tests/intraday/test_checkpoint_validation.py",
        test_name="test_04_missing_required_field_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-008",
        title="Malformed positions must never reach recovery",
        severity=Severity.CRITICAL,
        failure_condition="Checkpoint contains malformed position dict, bool/float qty, NaN, or Infinity",
        expected_result="Raises CorruptCheckpointError before startup completes",
        test_file="tests/intraday/test_checkpoint_validation.py",
        test_name="test_07_malformed_position_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-009",
        title="Corrupt checkpoints must never silently become clean sessions",
        severity=Severity.CRITICAL,
        failure_condition="Existing corrupt/truncated/unreadable checkpoint returns None as first-run",
        expected_result="Raises CorruptCheckpointError and leaves file untouched",
        test_file="tests/intraday/test_checkpoint_validation.py",
        test_name="test_25_restart_after_checkpoint_validation_failure_preserves_file_and_blocks",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-010",
        title="Unresolved positions must not disappear or be bypassed with a Boolean flag",
        severity=Severity.CRITICAL,
        failure_condition="allow_unresolved_recovery=True bypasses unresolved exposure or checkpoint omits unresolved entries",
        expected_result="TypeError on Boolean bypass; UnresolvedEODPositionError on ordinary startup",
        test_file="tests/intraday/test_audit_security_and_hardening.py",
        test_name="test_remed_1_no_boolean_bypass_and_explicit_reconciliation_validation",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-011",
        title="EOD persistence failure must never report false completion",
        severity=Severity.CRITICAL,
        failure_condition="Checkpoint write fails during 15:15 enforcement yet status reports COMPLETED",
        expected_result="Status transitions to EOD_CHECKPOINT_PERSISTENCE_FAILED and surfaces in summary",
        test_file="tests/intraday/test_eod_watchdog_failure_injection.py",
        test_name="test_fi07_persistence_failure_blocks_false_completion",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-012",
        title="Watchdog persistence retry must never create duplicate exits",
        severity=Severity.CRITICAL,
        failure_condition="Retrying checkpoint persistence re-executes governed exit for already-closed position",
        expected_result="Exactly 1 trade booked across transient failure and recovery",
        test_file="tests/intraday/test_eod_watchdog_failure_injection.py",
        test_name="test_fi08_partial_persistence_failure_recovers_within_bounded_retry_zero_duplicates",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-013",
        title="Stale market observations must never become paper fills",
        severity=Severity.CRITICAL,
        failure_condition="Tick older than eod_max_observation_age_seconds is used to close EOD position",
        expected_result="Position remains UNRESOLVED_EOD_POSITION with zero fabricated trades",
        test_file="tests/intraday/test_eod_watchdog_failure_injection.py",
        test_name="test_fi02_stale_observation_marks_unresolved",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-014",
        title="Future-dated market observations must be rejected",
        severity=Severity.HIGH,
        failure_condition="Observation timestamp is ahead of watchdog reference timestamp",
        expected_result="Rejected with FUTURE_OBSERVATION_TIMESTAMP; position remains unresolved",
        test_file="tests/intraday/test_eod_watchdog_failure_injection.py",
        test_name="test_fi03_future_timestamp_observation_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-015",
        title="Wrong-symbol market observations must be rejected",
        severity=Severity.HIGH,
        failure_condition="Observation stored under symbol key carries mismatched internal symbol",
        expected_result="Rejected with SYMBOL_MISMATCH; position remains unresolved",
        test_file="tests/intraday/test_eod_watchdog_failure_injection.py",
        test_name="test_fi04_wrong_symbol_observation_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-016",
        title="Adapter shutdown attempt must not be confused with successful shutdown",
        severity=Severity.HIGH,
        failure_condition="adapter_stopped_at_ist is recorded before adapter.stop() succeeds or when it raises",
        expected_result="adapter_stopped_at_ist stays None and adapter_stop_status == STOP_FAILED",
        test_file="tests/intraday/test_eod_watchdog_failure_injection.py",
        test_name="test_fi11_adapter_shutdown_failure_does_not_claim_stopped",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-017",
        title="Security scanner failure or unclassified findings must not return exit code 0",
        severity=Severity.CRITICAL,
        failure_condition="audit_order_routing_security.py returns 0 when unclassified_review_required_count > 0",
        expected_result="Returns exit code 2 with audit_passed == False",
        test_file="tests/intraday/test_audit_security_and_hardening.py",
        test_name="test_p1_scanner_fail_closed_exit_codes_and_audit_status",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-018",
        title="Broker order-routing paths must remain prohibited across repository",
        severity=Severity.CRITICAL,
        failure_condition="Broker order/GTT/HFT endpoint or order placement call introduced",
        expected_result="Detected by AST security scanner and blocked",
        test_file="tests/intraday/test_audit_security_and_hardening.py",
        test_name="test_p1_repo_wide_order_routing_security_scan",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-019",
        title="Broad transport host/path allowlists must not be reintroduced",
        severity=Severity.CRITICAL,
        failure_condition="Wildcard .upstox.com or mismatched WSS host/path pairing accepted",
        expected_result="Rejected by ALLOWED_WSS_HOST_PATHS exact pairing guard",
        test_file="tests/intraday/test_audit_security_and_hardening.py",
        test_name="test_p2_wss_host_path_pairings_rejected",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-020",
        title="REST method restrictions must remain GET-only with method-override blocking",
        severity=Severity.CRITICAL,
        failure_condition="POST/PUT/PATCH/DELETE or X-HTTP-Method-Override accepted by Upstox transport",
        expected_result="Rejected with UpstoxSafetyViolationError",
        test_file="tests/intraday/test_audit_security_and_hardening.py",
        test_name="test_p1_http_method_enforcement_and_header_override_blocking",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-021",
        title="HTTP redirects must never bypass transport restrictions or forward Authorization headers",
        severity=Severity.CRITICAL,
        failure_condition="301/302/307/308 redirect is followed or forwards credentials to another host",
        expected_result="Rejected with UpstoxSafetyViolationError and zero redirects followed",
        test_file="tests/intraday/test_audit_security_and_hardening.py",
        test_name="test_p2_redirects_never_followed_and_auth_never_forwarded",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-022",
        title="Phase 8 data-quality analytics must be deterministically validated against committed 5m fixture",
        severity=Severity.HIGH,
        failure_condition="Historical lab data-quality test depends on live rolling yfinance download or miscounts fully_ready_sessions",
        expected_result="Exact match against committed fixture (2 FULLY_READY, 3 PARTIAL, 4 research-eligible)",
        test_file="tests/intraday/test_data_quality_regression.py",
        test_name="test_dq_01_committed_fixture_exact_counts_and_per_symbol_statuses",
    ),
    HistoricalRegressionRule(
        rule_id="SENT-023",
        title="Duplicate bars masking a missing closing bar must never classify a session as Ready",
        severity=Severity.HIGH,
        failure_condition="74 unique bars + 1 duplicate bar (raw len==75, missing 15:25) falsely classified as Ready",
        expected_result="Classified Incomplete with duplicate & missing closing bar details",
        test_file="tests/intraday/test_data_quality_regression.py",
        test_name="test_dq_05_duplicate_bar_masking_missing_closing_bar_never_marked_ready",
    ),
)
