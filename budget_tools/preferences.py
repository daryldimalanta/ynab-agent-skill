# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta

"""Provider-independent preference discovery and follow-through validation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import re
from typing import Any, NamedTuple

from budget_tools.errors import CliError
from budget_tools.state import _verify_review

SCHEMA_VERSION = 1
DEFAULT_MAX_AGE_SECONDS = 3600
MAX_AGE_SECONDS_CAP = 604800
MAX_FUTURE_SKEW_SECONDS = 300
DRAFT_MAX_AGE = timedelta(hours=24)

SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
SAFE_REVISION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
SEQ_REVISION_RE = re.compile(r"^[0-9]+$")

MODES = ("none", "local_only", "external", "mixed")
TASK_KINDS = (
    "generic_create",
    "generic_update",
    "receipt",
    "memo",
    "split",
    "account",
    "purchase",
    "refund",
    "schedule",
    "category",
    "budget",
    "review",
    "unrelated",
)
PHASES = ("draft", "pre_apply")
SOURCE_KINDS = ("local", "external")
REQUIREMENTS = ("required", "optional", "irrelevant")
SOURCE_STATUSES = ("read", "absent", "unreadable", "malformed", "skipped_irrelevant")
OBLIGATION_KINDS = ("rule_change", "mapping_update", "alias_update")
OBLIGATION_STATUSES = ("pending", "completed", "no_change", "deferred", "blocked")
AUTHORIZATIONS = ("none", "authorized", "standing_authorized")
REVISION_POLICIES = ("sequential", "opaque", "unversioned")

_TRANSACTION_OPERATIONS = frozenset({"create", "update", "delete"})
_RECEIPT_OPERATIONS = frozenset(
    {"receipt_create", "receipt_split", "receipt_categorize", "receipt_approval"}
)
DRAFT_OPERATIONS = {
    None: _TRANSACTION_OPERATIONS | _RECEIPT_OPERATIONS,
    "transactions": _TRANSACTION_OPERATIONS | _RECEIPT_OPERATIONS,
    "receipt_split": _RECEIPT_OPERATIONS,
    "deletion_restore": frozenset({"create"}),
    "transaction_delete": frozenset({"delete"}),
    "budget_planning": frozenset({"budget_assign"}),
    "category_creation": frozenset({"category_create"}),
    "scheduled_transactions": frozenset(
        {"scheduled_create", "scheduled_update", "scheduled_delete"}
    ),
    "purchase_batch": frozenset({"purchase_create", "purchase_reconcile", "purchase_adopt"}),
    "purchase_step": _TRANSACTION_OPERATIONS | frozenset({"observe"}),
}
_DELETE_OPERATIONS = frozenset({"delete", "scheduled_delete"})
_INHERITING_OPERATIONS = frozenset({"update", "scheduled_update"})


TOP_KEYS = frozenset(
    {
        "schema_version",
        "mode",
        "task_kind",
        "phase",
        "checked_at",
        "max_age_seconds",
        "expected_revisions",
        "sources",
        "draft_check",
        "obligations",
    }
)
SOURCE_KEYS = frozenset(
    {
        "id",
        "kind",
        "requirement",
        "status",
        "target_matched",
        "content_read",
        "metadata_only",
        "complete",
        "truncated",
        "revision",
        "revision_group",
        "disclosed",
        "fallback_used",
        "fallback_authorized",
        "fallback_basis",
        "untrusted_instruction_detected",
        "quarantined",
        "quarantine_note",
    }
)
DRAFT_CHECK_KEYS = frozenset(
    {
        "fields_compared",
        "mismatches",
        "user_override_applied",
        "override_evidence",
        "safety_boundary_respected",
        "proposed_memos",
        "prohibited_memo_values",
        "material_preference_change",
    }
)
MISMATCH_KEYS = frozenset({"field", "reason"})
OBLIGATION_KEYS = frozenset(
    {
        "id",
        "kind",
        "status",
        "used_for_draft",
        "evidence_verified",
        "authorization",
        "duplicate_checked",
        "conflict_found",
        "unrelated_data_preserved",
        "concurrency_revision_checked",
        "write_attempted",
        "readback_verified",
        "revision_policy",
        "revision_before",
        "revision_after",
        "resolution_note",
    }
)

ENFORCEMENT_LIMITS: tuple[str, ...] = (
    "Validates caller-supplied structured preference metadata offline; does not fetch or verify remote provider contents.",
    "Self-declared source completeness can only be checked against configured --required-source IDs when supplied.",
    "Cannot verify receipt OCR accuracy, semantic comprehension of prose rules, or human consent.",
    "Read-only check; does not mutate YNAB, external preference documents, or sealed local drafts.",
)


class PreferenceValidationError(CliError):
    """Raised when preference validation input is malformed or fails integrity checks."""


class SourceRecord(NamedTuple):
    """Normalized metadata for one validated preference source entry."""

    id: str
    kind: str
    requirement: str
    status: str
    revision: str | None
    revision_group: str | None


def _require_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PreferenceValidationError(f"{label} must be a JSON object")
    return value


def _require_list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise PreferenceValidationError(f"{label} must be a list")
    return value


def _require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise PreferenceValidationError(f"{label} must be a boolean")
    return value


def _require_nonempty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PreferenceValidationError(f"{label} must be a non-empty string")
    return value


def _require_str(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise PreferenceValidationError(f"{label} must be a string")
    return value


def _validate_safe_label(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SAFE_LABEL_RE.fullmatch(value):
        raise PreferenceValidationError(
            f"{label} must be a bounded identifier with safe ASCII characters only"
        )
    return value


def _validate_safe_revision(value: Any, label: str) -> str:
    if not isinstance(value, str) or ".." in value or not SAFE_REVISION_RE.fullmatch(value):
        raise PreferenceValidationError(
            f"{label} must be a bounded revision token with safe ASCII characters only"
        )
    return value


def _check_allowed_keys(mapping: dict[str, Any], allowed: frozenset[str], label: str) -> None:
    if set(mapping) - allowed:
        raise PreferenceValidationError(f"Unsupported keys in {label}")


def _parse_utc_timestamp(value: Any, label: str) -> datetime:
    raw = _require_nonempty_str(value, label)
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise PreferenceValidationError(f"Invalid ISO-8601 timestamp in {label}") from exc
    if parsed.tzinfo is None:
        raise PreferenceValidationError(f"Timestamp in {label} must include timezone offset")
    try:
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise PreferenceValidationError(f"Timestamp in {label} is out of supported range") from exc


def _issue(code: str, scope: str, message: str, *, severity: str = "error") -> dict[str, str]:
    return {
        "code": code,
        "scope": scope,
        "severity": severity,
        "message": message,
    }


def _check_freshness(
    context: dict[str, Any],
    *,
    now_dt: datetime,
    issues: list[dict[str, str]],
) -> datetime | None:
    max_age_raw = context.get("max_age_seconds", DEFAULT_MAX_AGE_SECONDS)
    if type(max_age_raw) is not int or not (1 <= max_age_raw <= MAX_AGE_SECONDS_CAP):
        raise PreferenceValidationError(
            f"max_age_seconds must be an integer between 1 and {MAX_AGE_SECONDS_CAP}"
        )
    checked_raw = context.get("checked_at")
    if checked_raw is None:
        if context["mode"] != "none" or context.get("sources") or context.get("obligations"):
            issues.append(
                _issue(
                    "missing_checked_at",
                    "context",
                    "checked_at timestamp is required when preference sources or obligations are present",
                )
            )
        return None
    checked_dt = _parse_utc_timestamp(checked_raw, "checked_at")
    if checked_dt - now_dt > timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        issues.append(
            _issue(
                "future_checked_at",
                "context",
                "checked_at timestamp exceeds allowed clock skew",
            )
        )
    elif now_dt - checked_dt > timedelta(seconds=max_age_raw):
        issues.append(
            _issue(
                "stale_preference_context",
                "context",
                "Preference check is older than max_age_seconds; refresh before continuing",
            )
        )
    return checked_dt


def _check_draft_integrity(
    draft: dict[str, Any] | None,
    *,
    phase: str,
    checked_dt: datetime | None,
    now_dt: datetime,
    issues: list[dict[str, str]],
) -> None:
    if draft is None:
        if phase == "pre_apply":
            issues.append(
                _issue(
                    "missing_pre_apply_draft",
                    "context",
                    "pre_apply validation requires a sealed draft",
                )
            )
        return

    _require_dict(draft, "draft")
    _verify_review(draft)
    _require_nonempty_str(draft.get("id"), "draft.id")
    draft_created = _parse_utc_timestamp(draft.get("created_at"), "draft.created_at")
    if phase == "pre_apply":
        if now_dt - draft_created > DRAFT_MAX_AGE:
            raise CliError("Draft is older than 24 hours; create a fresh draft")
        if draft_created > now_dt + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise CliError("Draft creation time is in the future; create a fresh draft")
        if checked_dt is not None and checked_dt < draft_created:
            issues.append(
                _issue(
                    "stale_pre_apply_context",
                    "context",
                    "Pre-apply preference check predates draft creation; recheck before applying",
                )
            )


def _check_source_mode_compatibility(
    mode: str, kind: str, scope: str, issues: list[dict[str, str]]
) -> None:
    if mode == "none":
        issues.append(
            _issue("mode_source_mismatch", scope, "Sources cannot be active when mode is none")
        )
    elif mode == "local_only" and kind != "local":
        issues.append(
            _issue(
                "mode_source_mismatch",
                scope,
                "External source is not permitted in local_only mode",
            )
        )
    elif mode == "external" and kind != "external":
        issues.append(
            _issue(
                "mode_source_mismatch",
                scope,
                "Local source is not permitted in external mode",
            )
        )


def _check_source_fallback(
    source: dict[str, Any],
    *,
    scope: str,
    status: str,
    requirement: str,
    disclosed: bool,
    issues: list[dict[str, str]],
) -> bool:
    fallback_used = _require_bool(source.get("fallback_used", False), f"{scope}.fallback_used")
    fallback_authorized = _require_bool(
        source.get("fallback_authorized", False),
        f"{scope}.fallback_authorized",
    )
    fallback_basis = source.get("fallback_basis")
    if fallback_basis is not None:
        _require_str(fallback_basis, f"{scope}.fallback_basis")

    if not fallback_used:
        return False

    if status in {"read", "skipped_irrelevant"} or requirement == "irrelevant":
        issues.append(
            _issue(
                "contradictory_fallback_state",
                scope,
                "Fallback cannot be claimed for a read or irrelevant source",
            )
        )
    elif (
        not disclosed
        or not fallback_authorized
        or not isinstance(fallback_basis, str)
        or not fallback_basis.strip()
    ):
        issues.append(
            _issue(
                "unauthorized_fallback",
                scope,
                "Fallback requires disclosure, explicit authorization, and a documented basis",
            )
        )
    return True


def _check_source_quarantine(
    source: dict[str, Any], *, scope: str, issues: list[dict[str, str]]
) -> None:
    untrusted = _require_bool(
        source.get("untrusted_instruction_detected", False),
        f"{scope}.untrusted_instruction_detected",
    )
    quarantined = _require_bool(source.get("quarantined", False), f"{scope}.quarantined")
    quarantine_note = source.get("quarantine_note")
    if quarantine_note is not None:
        _require_str(quarantine_note, f"{scope}.quarantine_note")
    if untrusted and (
        not quarantined or not isinstance(quarantine_note, str) or not quarantine_note.strip()
    ):
        issues.append(
            _issue(
                "unquarantined_untrusted_content",
                scope,
                "Untrusted instructions inside retrieved content must be quarantined with a note",
            )
        )


def _check_read_source_completeness(
    source: dict[str, Any],
    *,
    scope: str,
    requirement: str,
    issues: list[dict[str, str]],
) -> None:
    target_matched = _require_bool(source.get("target_matched"), f"{scope}.target_matched")
    content_read = _require_bool(source.get("content_read"), f"{scope}.content_read")
    metadata_only = _require_bool(source.get("metadata_only", False), f"{scope}.metadata_only")
    complete = _require_bool(source.get("complete", True), f"{scope}.complete")
    truncated = _require_bool(source.get("truncated", False), f"{scope}.truncated")

    if not target_matched:
        issues.append(
            _issue("target_mismatch", scope, "Retrieved source did not match target ID/link")
        )
    if not content_read or metadata_only:
        issues.append(
            _issue(
                "metadata_only_read",
                scope,
                "Metadata-only or unread retrieval cannot satisfy preference verification",
            )
        )
    if (not complete or truncated) and requirement == "required":
        issues.append(
            _issue(
                "truncated_required_source",
                scope,
                "Required preference source is truncated or incomplete; perform scoped reads",
            )
        )


def _check_unavailable_source_disclosure(
    status: str,
    *,
    scope: str,
    requirement: str,
    disclosed: bool,
    issues: list[dict[str, str]],
) -> None:
    if requirement == "required":
        issues.append(
            _issue(
                f"required_source_{status}",
                scope,
                f"Required preference source is {status}; disclose gap and pause affected decisions",
            )
        )
    elif requirement == "optional" and status in {"unreadable", "malformed"} and not disclosed:
        issues.append(
            _issue(
                "undisclosed_optional_failure",
                scope,
                f"Optional preference source is {status} and must be disclosed",
            )
        )


def _normalize_required_sources(required_sources: Sequence[str] | None) -> tuple[str, ...]:
    if required_sources is None:
        return ()
    if isinstance(required_sources, (str, bytes)) or not isinstance(required_sources, Sequence):
        raise PreferenceValidationError("required_sources must be a sequence of safe labels")
    normalized: list[str] = []
    seen: set[str] = set()
    for idx, raw_req in enumerate(required_sources):
        req_id = _validate_safe_label(raw_req, f"required_sources[{idx}]")
        if req_id not in seen:
            seen.add(req_id)
            normalized.append(req_id)
    return tuple(normalized)


def _resolve_configured_requirement(
    source_id: str,
    requirement: str,
    *,
    scope: str,
    configured_required: frozenset[str],
    issues: list[dict[str, str]],
) -> str:
    if source_id in configured_required:
        if requirement != "required":
            issues.append(
                _issue(
                    "configured_source_not_required",
                    scope,
                    "Configured required preference source must declare requirement as required",
                )
            )
        return "required"
    return requirement


def _check_source_entry(
    raw_source: Any,
    *,
    index: int,
    mode: str,
    seen_ids: set[str],
    issues: list[dict[str, str]],
    configured_required: frozenset[str] = frozenset(),
) -> SourceRecord:
    scope = f"sources[{index}]"
    source = _require_dict(raw_source, scope)
    _check_allowed_keys(source, SOURCE_KEYS, scope)
    source_id = _validate_safe_label(source.get("id"), f"{scope}.id")
    if source_id in seen_ids:
        raise PreferenceValidationError(f"Duplicate source id at {scope}")
    seen_ids.add(source_id)

    kind = _require_nonempty_str(source.get("kind"), f"{scope}.kind")
    if kind not in SOURCE_KINDS:
        raise PreferenceValidationError(f"Invalid source kind at {scope}")
    requirement = _require_nonempty_str(source.get("requirement"), f"{scope}.requirement")
    if requirement not in REQUIREMENTS:
        raise PreferenceValidationError(f"Invalid source requirement at {scope}")
    status = _require_nonempty_str(source.get("status"), f"{scope}.status")
    if status not in SOURCE_STATUSES:
        raise PreferenceValidationError(f"Invalid source status at {scope}")

    effective_requirement = _resolve_configured_requirement(
        source_id,
        requirement,
        scope=scope,
        configured_required=configured_required,
        issues=issues,
    )

    _check_source_mode_compatibility(mode, kind, scope, issues)
    disclosed = _require_bool(source.get("disclosed", False), f"{scope}.disclosed")
    fallback_used = _check_source_fallback(
        source,
        scope=scope,
        status=status,
        requirement=effective_requirement,
        disclosed=disclosed,
        issues=issues,
    )
    _check_source_quarantine(source, scope=scope, issues=issues)

    revision = source.get("revision")
    if revision is not None:
        revision = _validate_safe_revision(revision, f"{scope}.revision")
    revision_group = source.get("revision_group")
    if revision_group is not None:
        revision_group = _validate_safe_label(revision_group, f"{scope}.revision_group")

    if status == "skipped_irrelevant":
        if effective_requirement != "irrelevant":
            issues.append(
                _issue("skipped_relevant_source", scope, "Only irrelevant sources may be skipped")
            )
        return SourceRecord(source_id, kind, requirement, status, None, None)

    if status == "read":
        _check_read_source_completeness(
            source, scope=scope, requirement=effective_requirement, issues=issues
        )
        return SourceRecord(source_id, kind, requirement, status, revision, revision_group)

    if not fallback_used:
        _check_unavailable_source_disclosure(
            status,
            scope=scope,
            requirement=effective_requirement,
            disclosed=disclosed,
            issues=issues,
        )
    return SourceRecord(source_id, kind, requirement, status, None, None)


def _check_mixed_mode_kinds(
    sources_meta: Sequence[SourceRecord],
    issues: list[dict[str, str]],
) -> None:
    present_kinds = {row.kind for row in sources_meta}
    if not ({"local", "external"} <= present_kinds):
        issues.append(
            _issue(
                "incomplete_mixed_sources",
                "sources",
                "Mixed mode requires both local and external source entries",
            )
        )


def _check_revision_coherence(
    sources_meta: Sequence[SourceRecord],
    expected_revisions: dict[str, str],
    issues: list[dict[str, str]],
) -> dict[str, str]:
    revisions: dict[str, str] = {}
    groups: dict[str, set[str]] = {}
    all_source_ids = {row.id for row in sources_meta}
    all_group_names = {row.revision_group for row in sources_meta if row.revision_group is not None}
    if all_source_ids & all_group_names:
        issues.append(
            _issue(
                "ambiguous_revision_target",
                "expected_revisions",
                "A source id cannot match a revision_group name",
            )
        )

    for index, row in enumerate(sources_meta):
        if row.revision is not None:
            revisions[row.id] = row.revision
        if row.revision_group is not None:
            if row.revision is None:
                issues.append(
                    _issue(
                        "missing_group_revision",
                        f"sources[{index}]",
                        "Source in a revision_group must report its revision",
                    )
                )
            else:
                groups.setdefault(row.revision_group, set()).add(row.revision)

    for seen in groups.values():
        if len(seen) > 1:
            issues.append(
                _issue(
                    "incoherent_revision_group",
                    "revision_group",
                    "Sources sharing a revision_group reported inconsistent revisions",
                )
            )

    for key, expected in expected_revisions.items():
        if key in groups:
            if groups[key] != {expected}:
                issues.append(
                    _issue(
                        "unexpected_group_revision",
                        "expected_revisions",
                        "Revision group does not match expected revision",
                    )
                )
        elif key in revisions:
            if revisions[key] != expected:
                issues.append(
                    _issue(
                        "unexpected_source_revision",
                        "expected_revisions",
                        "Source revision does not match expected revision",
                    )
                )
        else:
            issues.append(
                _issue(
                    "missing_expected_revision",
                    "expected_revisions",
                    "Expected revision target was not read",
                )
            )
    return revisions


def _extract_split_rows(rows_raw: Any, *, label: str) -> list[str]:
    rows = _require_list(rows_raw, label)
    memos: list[str] = []
    for idx, raw_row in enumerate(rows):
        row_label = f"{label}[{idx}]"
        row = _require_dict(raw_row, row_label)
        raw_deleted = row.get("deleted")
        deleted = (
            _require_bool(raw_deleted, f"{row_label}.deleted") if raw_deleted is not None else False
        )
        if deleted:
            continue
        raw_memo = row.get("memo")
        if raw_memo is not None:
            memo = _require_str(raw_memo, f"{row_label}.memo")
            if memo:
                memos.append(memo)
    return memos


def _extract_retained_split_memos(inherited_containers: Sequence[Any], *, label: str) -> list[str]:
    for container in inherited_containers:
        if isinstance(container, dict) and "subtransactions" in container:
            raw_subs = container["subtransactions"]
            if raw_subs is not None:
                return _extract_split_rows(raw_subs, label=f"{label}.subtransactions")
            return []
    return []


def _extract_payload_memos(
    payload: Any,
    *,
    label: str,
    allow_inherited: bool,
    inherited_containers: Sequence[Any] = (),
) -> list[str]:
    payload_dict = _require_dict(payload, label)
    memos: list[str] = []
    if "memo" in payload_dict:
        raw_memo = payload_dict["memo"]
        if raw_memo is not None:
            memos.append(_require_str(raw_memo, f"{label}.memo"))
    elif allow_inherited:
        for container in inherited_containers:
            if isinstance(container, dict) and "memo" in container:
                inherited_memo = container.get("memo")
                if inherited_memo is not None:
                    memos.append(_require_str(inherited_memo, f"{label}.inherited.memo"))
                break

    if "subtransactions" in payload_dict:
        if payload_dict["subtransactions"] is not None:
            memos.extend(
                _extract_split_rows(
                    payload_dict["subtransactions"], label=f"{label}.subtransactions"
                )
            )
    elif allow_inherited:
        memos.extend(
            _extract_retained_split_memos(inherited_containers, label=f"{label}.inherited")
        )

    return [m for m in memos if m]


def _validate_draft_shape_fields(draft: dict[str, Any]) -> tuple[str | None, str]:
    raw_workflow = draft.get("workflow")
    workflow = (
        _require_nonempty_str(raw_workflow, "draft.workflow") if raw_workflow is not None else None
    )
    operation = _require_nonempty_str(draft.get("operation"), "draft.operation")
    return workflow, operation


def _supported_draft_operations(workflow: str | None) -> frozenset[str]:
    return DRAFT_OPERATIONS.get(workflow, frozenset())


def _inherited_memo_containers(
    record: dict[str, Any], *, scope: str = "draft"
) -> tuple[dict[str, Any] | None, ...]:
    containers: list[dict[str, Any] | None] = []
    for field in ("before_detail", "before_invariants", "before_summary"):
        raw = record.get(field)
        containers.append(_require_dict(raw, f"{scope}.{field}") if raw is not None else None)
    return tuple(containers)


def _partial_draft_memos(draft: dict[str, Any], *, operation: str) -> list[str]:
    if operation in _INHERITING_OPERATIONS:
        return _extract_payload_memos(
            {},
            label="draft.payload",
            allow_inherited=True,
            inherited_containers=_inherited_memo_containers(draft),
        )
    return []


def _purchase_step_memos(payload: dict[str, Any], *, operation: str) -> list[str]:
    steps = _require_list(payload.get("steps"), "draft.payload.steps")
    if not steps and operation != "purchase_adopt":
        raise PreferenceValidationError("draft.payload.steps must not be empty")
    if steps and operation == "purchase_adopt":
        raise PreferenceValidationError("draft.payload.steps must be empty for adoption")
    memos: list[str] = []
    for idx, raw_step in enumerate(steps):
        label = f"draft.payload.steps[{idx}]"
        step = _require_dict(raw_step, label)
        step_op = _require_nonempty_str(step.get("operation"), f"{label}.operation")
        if step_op in {"create", "update"}:
            memos.extend(
                _extract_payload_memos(
                    step.get("payload"),
                    label=f"{label}.payload",
                    allow_inherited=step_op == "update",
                    inherited_containers=(
                        _inherited_memo_containers(step, scope=label) if step_op == "update" else ()
                    ),
                )
            )
        elif step_op == "observe" or (step_op == "delete" and "payload" in step):
            _require_dict(step.get("payload"), f"{label}.payload")
        elif step_op != "delete":
            raise PreferenceValidationError(f"Unsupported purchase batch step at {label}")
    return memos


def _validate_draft_structure(draft: dict[str, Any], *, phase: str) -> list[str]:
    """Check the reviewed containers used by preflight and collect writable memos."""
    workflow, operation = _validate_draft_shape_fields(draft)
    if operation not in _supported_draft_operations(workflow):
        raise PreferenceValidationError("Unsupported draft.workflow/operation combination")
    if "payload" not in draft:
        if operation in _DELETE_OPERATIONS:
            return []
        if phase == "draft":
            return _partial_draft_memos(draft, operation=operation)
    payload = _require_dict(draft.get("payload"), "draft.payload")
    if workflow == "purchase_batch":
        return _purchase_step_memos(payload, operation=operation)
    if operation == "budget_assign":
        if type(payload.get("budgeted")) is not int:
            raise PreferenceValidationError("draft.payload.budgeted must be an integer")
        return []
    if operation == "category_create":
        for field in ("name", "category_group_id"):
            _require_nonempty_str(payload.get(field), f"draft.payload.{field}")
        return []
    if operation in _DELETE_OPERATIONS or operation == "observe":
        return []
    inheriting = operation in _INHERITING_OPERATIONS
    memos = _extract_payload_memos(
        payload,
        label="draft.payload",
        allow_inherited=inheriting,
        inherited_containers=_inherited_memo_containers(draft) if inheriting else (),
    )
    # Approval on an already matching receipt does not write its memo fields.
    return [] if operation == "receipt_approval" else memos


def _check_prohibited_memo_values(
    memos: list[str],
    prohibited: list[str],
    issues: list[dict[str, str]],
) -> None:
    if not prohibited or not memos:
        return
    for memo in memos:
        for forbidden in prohibited:
            if forbidden and forbidden in memo:
                issues.append(
                    _issue(
                        "prohibited_memo_value",
                        "draft_check",
                        "Proposed or drafted memo contains a prohibited private/mapping value",
                    )
                )
                return


def _validate_mismatches(raw_mismatches: Any) -> list[Any]:
    mismatches = _require_list(raw_mismatches, "draft_check.mismatches")
    for idx, entry in enumerate(mismatches):
        label = f"draft_check.mismatches[{idx}]"
        if isinstance(entry, str):
            _require_nonempty_str(entry, label)
        elif isinstance(entry, dict):
            _check_allowed_keys(entry, MISMATCH_KEYS, label)
            if not entry:
                raise PreferenceValidationError(f"{label} must not be empty")
            for k, v in entry.items():
                _require_nonempty_str(v, f"{label}.{k}")
        else:
            raise PreferenceValidationError(f"{label} must be a non-empty string or object")
    return mismatches


def _check_draft_alignment(
    context: dict[str, Any],
    *,
    draft_memos: list[str],
    issues: list[dict[str, str]],
) -> None:
    mode = context["mode"]
    task_kind = context["task_kind"]
    phase = context.get("phase", "draft")
    raw_draft_check = context.get("draft_check")

    if raw_draft_check is None:
        if mode != "none" and task_kind != "unrelated":
            issues.append(
                _issue(
                    "missing_draft_check",
                    "draft_check",
                    "draft_check is required when preferences apply to a YNAB task",
                )
            )
        return

    draft_check = _require_dict(raw_draft_check, "draft_check")
    _check_allowed_keys(draft_check, DRAFT_CHECK_KEYS, "draft_check")

    fields_compared = _require_list(
        draft_check.get("fields_compared", []), "draft_check.fields_compared"
    )
    for item in fields_compared:
        _require_nonempty_str(item, "draft_check.fields_compared[]")

    has_active_read = any(
        isinstance(src, dict) and src.get("status") == "read" for src in context.get("sources", [])
    )
    if has_active_read and task_kind != "unrelated" and not fields_compared:
        issues.append(
            _issue(
                "empty_fields_compared",
                "draft_check",
                "Draft fields must be compared against active preferences",
            )
        )

    mismatches = _validate_mismatches(draft_check.get("mismatches", []))
    override_applied = _require_bool(
        draft_check.get("user_override_applied", False),
        "draft_check.user_override_applied",
    )
    override_evidence = draft_check.get("override_evidence")
    if override_evidence is not None:
        _require_str(override_evidence, "draft_check.override_evidence")
    safety_respected = _require_bool(
        draft_check.get("safety_boundary_respected", True),
        "draft_check.safety_boundary_respected",
    )
    if not safety_respected:
        issues.append(
            _issue(
                "safety_boundary_violation",
                "draft_check",
                "User preference override cannot bypass safety boundaries",
            )
        )
    if mismatches and (
        not override_applied
        or not isinstance(override_evidence, str)
        or not override_evidence.strip()
    ):
        issues.append(
            _issue(
                "unresolved_draft_mismatch",
                "draft_check",
                "Draft has unresolved preference mismatches without documented user override",
            )
        )

    proposed_memos_raw = _require_list(
        draft_check.get("proposed_memos", []), "draft_check.proposed_memos"
    )
    proposed_memos = [_require_str(m, "draft_check.proposed_memos[]") for m in proposed_memos_raw]
    prohibited_raw = _require_list(
        draft_check.get("prohibited_memo_values", []),
        "draft_check.prohibited_memo_values",
    )
    prohibited = [
        _require_nonempty_str(v, "draft_check.prohibited_memo_values[]") for v in prohibited_raw
    ]

    _check_prohibited_memo_values(proposed_memos + draft_memos, prohibited, issues)

    material_change = _require_bool(
        draft_check.get("material_preference_change", False),
        "draft_check.material_preference_change",
    )
    if phase == "pre_apply" and material_change:
        issues.append(
            _issue(
                "material_preference_change",
                "draft_check",
                "Preferences changed materially since drafting; prepare a fresh reviewed draft",
            )
        )


def _check_obligation_revision_policy(
    *,
    scope: str,
    policy: str,
    rev_before: str | None,
    rev_after: str | None,
    issues: list[dict[str, str]],
) -> None:
    if policy == "unversioned":
        if rev_before is not None or rev_after is not None:
            issues.append(
                _issue(
                    "unexpected_unversioned_revision",
                    scope,
                    "Unversioned maintenance obligations must not supply revision numbers",
                )
            )
        return

    if rev_before is None or rev_after is None:
        issues.append(
            _issue(
                "missing_maintenance_revisions",
                scope,
                "Versioned maintenance obligations require both revision_before and revision_after",
            )
        )
        return

    if policy == "sequential":
        if not SEQ_REVISION_RE.fullmatch(rev_before) or not SEQ_REVISION_RE.fullmatch(rev_after):
            issues.append(
                _issue(
                    "invalid_sequential_revision",
                    scope,
                    "Sequential revision_policy requires non-negative integer revision strings",
                )
            )
            return
        if int(rev_after) <= int(rev_before):
            issues.append(
                _issue(
                    "unadvanced_maintenance_revision",
                    scope,
                    "Sequential maintenance must strictly advance revision_after > revision_before",
                )
            )
    elif policy == "opaque" and rev_after == rev_before:
        issues.append(
            _issue(
                "unadvanced_maintenance_revision",
                scope,
                "Opaque maintenance must produce a distinct revision_after",
            )
        )


def _check_no_change_obligation(
    *,
    scope: str,
    write_attempted: bool,
    evidence_verified: bool,
    duplicate_checked: bool,
    conflict_found: bool,
    unrelated_preserved: bool,
    concurrency_checked: bool,
    issues: list[dict[str, str]],
) -> None:
    if write_attempted:
        issues.append(
            _issue(
                "invalid_no_change_write",
                scope,
                "no_change maintenance outcome cannot claim write_attempted",
            )
        )
    if not evidence_verified or not duplicate_checked or conflict_found:
        issues.append(
            _issue(
                "unverified_no_change_maintenance",
                scope,
                "no_change maintenance outcome requires verified evidence and conflict-free duplicate check",
            )
        )
    if not unrelated_preserved or not concurrency_checked:
        issues.append(
            _issue(
                "missing_maintenance_safeguards",
                scope,
                "no_change maintenance outcome requires unrelated data preservation and concurrency check",
            )
        )


def _check_completed_obligation(
    *,
    scope: str,
    authorization: str,
    policy: str,
    evidence_verified: bool,
    duplicate_checked: bool,
    conflict_found: bool,
    unrelated_preserved: bool,
    concurrency_checked: bool,
    write_attempted: bool,
    readback_verified: bool,
    rev_before: str | None,
    rev_after: str | None,
    issues: list[dict[str, str]],
) -> None:
    if not evidence_verified:
        issues.append(
            _issue(
                "unverified_maintenance_evidence",
                scope,
                "Completed maintenance requires verified evidence",
            )
        )
    if authorization == "none":
        issues.append(
            _issue(
                "missing_maintenance_authorization",
                scope,
                "Completed maintenance requires authorization",
            )
        )
    if not duplicate_checked or conflict_found:
        issues.append(
            _issue(
                "unresolved_maintenance_conflict",
                scope,
                "Completed maintenance requires duplicate/conflict checks with no unresolved conflict",
            )
        )
    if not unrelated_preserved or not concurrency_checked:
        issues.append(
            _issue(
                "missing_maintenance_safeguards",
                scope,
                "Completed maintenance requires unrelated data preservation and concurrency check",
            )
        )
    if not write_attempted or not readback_verified:
        issues.append(
            _issue(
                "unverified_maintenance_readback",
                scope,
                "Completed maintenance requires an attempted write and independent readback verification",
            )
        )
    _check_obligation_revision_policy(
        scope=scope,
        policy=policy,
        rev_before=rev_before,
        rev_after=rev_after,
        issues=issues,
    )


def _validate_single_obligation(
    raw_obl: Any,
    *,
    index: int,
    seen_ids: set[str],
    unresolved: list[str],
    issues: list[dict[str, str]],
) -> dict[str, str]:
    scope = f"obligations[{index}]"
    obl = _require_dict(raw_obl, scope)
    _check_allowed_keys(obl, OBLIGATION_KEYS, scope)
    obl_id = _validate_safe_label(obl.get("id"), f"{scope}.id")
    if obl_id in seen_ids:
        raise PreferenceValidationError(f"Duplicate obligation id at {scope}")
    seen_ids.add(obl_id)

    kind = _require_nonempty_str(obl.get("kind"), f"{scope}.kind")
    if kind not in OBLIGATION_KINDS:
        raise PreferenceValidationError(f"Invalid obligation kind at {scope}")
    status = _require_nonempty_str(obl.get("status"), f"{scope}.status")
    if status not in OBLIGATION_STATUSES:
        raise PreferenceValidationError(f"Invalid obligation status at {scope}")

    _require_bool(obl.get("used_for_draft", False), f"{scope}.used_for_draft")
    evidence_verified = _require_bool(
        obl.get("evidence_verified", False), f"{scope}.evidence_verified"
    )
    authorization = _require_nonempty_str(
        obl.get("authorization", "none"), f"{scope}.authorization"
    )
    if authorization not in AUTHORIZATIONS:
        raise PreferenceValidationError(f"Invalid authorization at {scope}")

    policy = _require_nonempty_str(
        obl.get("revision_policy", "sequential"), f"{scope}.revision_policy"
    )
    if policy not in REVISION_POLICIES:
        raise PreferenceValidationError(f"Invalid revision_policy at {scope}")

    duplicate_checked = _require_bool(
        obl.get("duplicate_checked", False), f"{scope}.duplicate_checked"
    )
    conflict_found = _require_bool(obl.get("conflict_found", False), f"{scope}.conflict_found")
    unrelated_preserved = _require_bool(
        obl.get("unrelated_data_preserved", False),
        f"{scope}.unrelated_data_preserved",
    )
    concurrency_checked = _require_bool(
        obl.get("concurrency_revision_checked", False),
        f"{scope}.concurrency_revision_checked",
    )
    write_attempted = _require_bool(obl.get("write_attempted", False), f"{scope}.write_attempted")
    readback_verified = _require_bool(
        obl.get("readback_verified", False), f"{scope}.readback_verified"
    )
    rev_before = obl.get("revision_before")
    rev_after = obl.get("revision_after")
    if rev_before is not None:
        rev_before = _validate_safe_revision(rev_before, f"{scope}.revision_before")
    if rev_after is not None:
        rev_after = _validate_safe_revision(rev_after, f"{scope}.revision_after")
    note = obl.get("resolution_note")
    if note is not None:
        _require_str(note, f"{scope}.resolution_note")

    if write_attempted and authorization == "none":
        issues.append(
            _issue(
                "unauthorized_maintenance_write",
                scope,
                "Preference write attempted without authorization",
            )
        )
    if kind == "rule_change" and authorization == "standing_authorized":
        issues.append(
            _issue(
                "rule_change_requires_explicit_authorization",
                scope,
                "General preference rule changes require explicit authorization, not standing mapping permission",
            )
        )

    if status == "no_change":
        _check_no_change_obligation(
            scope=scope,
            write_attempted=write_attempted,
            evidence_verified=evidence_verified,
            duplicate_checked=duplicate_checked,
            conflict_found=conflict_found,
            unrelated_preserved=unrelated_preserved,
            concurrency_checked=concurrency_checked,
            issues=issues,
        )
    elif status == "completed":
        _check_completed_obligation(
            scope=scope,
            authorization=authorization,
            policy=policy,
            evidence_verified=evidence_verified,
            duplicate_checked=duplicate_checked,
            conflict_found=conflict_found,
            unrelated_preserved=unrelated_preserved,
            concurrency_checked=concurrency_checked,
            write_attempted=write_attempted,
            readback_verified=readback_verified,
            rev_before=rev_before,
            rev_after=rev_after,
            issues=issues,
        )
    else:
        unresolved.append(obl_id)

    return {"id": obl_id, "kind": kind, "status": status}


def _check_maintenance_obligations(
    context: dict[str, Any],
) -> tuple[list[dict[str, str]], list[str], list[dict[str, str]]]:
    raw_obligations = _require_list(context.get("obligations", []), "obligations")
    seen_ids: set[str] = set()
    outcomes: list[dict[str, str]] = []
    unresolved: list[str] = []
    issues: list[dict[str, str]] = []

    for index, raw_obl in enumerate(raw_obligations):
        outcomes.append(
            _validate_single_obligation(
                raw_obl,
                index=index,
                seen_ids=seen_ids,
                unresolved=unresolved,
                issues=issues,
            )
        )

    return outcomes, unresolved, issues


def _check_required_source_coverage(
    required_sources: tuple[str, ...],
    sources_meta: Sequence[SourceRecord],
    *,
    issues: list[dict[str, str]],
) -> None:
    if not required_sources:
        return
    by_id = {row.id: row for row in sources_meta}
    for idx, req_id in enumerate(required_sources):
        if req_id not in by_id:
            issues.append(
                _issue(
                    "missing_configured_source",
                    f"required_sources[{idx}]",
                    "A configured required preference source is missing",
                )
            )


def _sanitize_public_views(
    sources_meta: Sequence[SourceRecord],
    raw_revisions: dict[str, str],
    expected_revisions: dict[str, str],
    raw_outcomes: Sequence[dict[str, str]],
    raw_unresolved: Sequence[str],
) -> tuple[dict[str, str], list[dict[str, str]], list[str]]:
    groups: dict[str, set[str]] = {}
    for row in sources_meta:
        if row.revision_group is not None and row.revision is not None:
            groups.setdefault(row.revision_group, set()).add(row.revision)

    sanitized_revisions: dict[str, str] = {}
    for index, row in enumerate(sources_meta):
        if row.revision is None or row.id not in raw_revisions:
            continue
        alias = f"sources[{index}]"
        group_name = row.revision_group
        expected_checks: list[bool] = []
        if group_name is not None and group_name in expected_revisions:
            expected_checks.append(row.revision == expected_revisions[group_name])
        if row.id in expected_revisions and row.id != group_name:
            expected_checks.append(row.revision == expected_revisions[row.id])

        if group_name is not None and len(groups.get(group_name, set())) > 1:
            status = "incoherent"
        elif expected_checks:
            status = "matched" if all(expected_checks) else "mismatched"
        elif group_name is not None:
            status = "coherent"
        else:
            status = "recorded"
        sanitized_revisions[alias] = status

    unresolved_ids = set(raw_unresolved)
    sanitized_outcomes: list[dict[str, str]] = []
    sanitized_unresolved: list[str] = []
    for index, outcome in enumerate(raw_outcomes):
        alias = f"obligations[{index}]"
        sanitized_outcomes.append(
            {
                "id": alias,
                "kind": outcome["kind"],
                "status": outcome["status"],
            }
        )
        if outcome["id"] in unresolved_ids:
            sanitized_unresolved.append(alias)

    return sanitized_revisions, sanitized_outcomes, sanitized_unresolved


def validate_preference_context(
    context: Any,
    *,
    draft: dict[str, Any] | None = None,
    require_maintenance_resolved: bool = False,
    required_sources: Sequence[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate preference discovery, draft alignment, pre-apply freshness, and follow-through."""
    data = _require_dict(context, "preference context")
    _check_allowed_keys(data, TOP_KEYS, "preference context")

    schema_version = data.get("schema_version")
    if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
        raise PreferenceValidationError("Unsupported preference context schema_version")
    mode = _require_nonempty_str(data.get("mode"), "mode")
    if mode not in MODES:
        raise PreferenceValidationError("Invalid preference mode")
    task_kind = _require_nonempty_str(data.get("task_kind"), "task_kind")
    if task_kind not in TASK_KINDS:
        raise PreferenceValidationError("Invalid task_kind")
    phase = _require_nonempty_str(data.get("phase", "draft"), "phase")
    if phase not in PHASES:
        raise PreferenceValidationError("Invalid phase")

    now_dt = (now or datetime.now(UTC)).astimezone(UTC)
    draft_issues: list[dict[str, str]] = []
    checked_dt = _check_freshness(data, now_dt=now_dt, issues=draft_issues)
    _check_draft_integrity(
        draft,
        phase=phase,
        checked_dt=checked_dt,
        now_dt=now_dt,
        issues=draft_issues,
    )
    draft_memos = _validate_draft_structure(draft, phase=phase) if draft is not None else []

    raw_sources = _require_list(data.get("sources", []), "sources")
    if mode != "none" and not raw_sources:
        draft_issues.append(
            _issue(
                "missing_sources",
                "sources",
                "At least one preference source record is required when mode is not none",
            )
        )

    normalized_required = _normalize_required_sources(required_sources)
    configured_required = (
        frozenset(normalized_required) if task_kind != "unrelated" else frozenset()
    )

    seen_source_ids: set[str] = set()
    sources_meta: list[SourceRecord] = [
        _check_source_entry(
            raw_source,
            index=index,
            mode=mode,
            seen_ids=seen_source_ids,
            issues=draft_issues,
            configured_required=configured_required,
        )
        for index, raw_source in enumerate(raw_sources)
    ]

    if mode == "mixed" and raw_sources:
        _check_mixed_mode_kinds(sources_meta, draft_issues)

    _check_required_source_coverage(normalized_required, sources_meta, issues=draft_issues)

    raw_expected = _require_dict(data.get("expected_revisions", {}), "expected_revisions")
    expected_revisions = {
        _validate_safe_label(k, "expected_revisions key"): _validate_safe_revision(
            v, "expected_revisions value"
        )
        for k, v in raw_expected.items()
    }
    raw_source_revisions = _check_revision_coherence(sources_meta, expected_revisions, draft_issues)

    _check_draft_alignment(data, draft_memos=draft_memos, issues=draft_issues)

    raw_outcomes, raw_unresolved, maintenance_issues = _check_maintenance_obligations(data)
    source_revisions, outcomes, unresolved_obligations = _sanitize_public_views(
        sources_meta,
        raw_source_revisions,
        expected_revisions,
        raw_outcomes,
        raw_unresolved,
    )

    draft_ready = len(draft_issues) == 0
    maintenance_complete = len(raw_unresolved) == 0 and len(maintenance_issues) == 0
    valid = (
        draft_ready
        and (not require_maintenance_resolved or len(raw_unresolved) == 0)
        and len(maintenance_issues) == 0
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "valid": valid,
        "draft_ready": draft_ready,
        "maintenance_complete": maintenance_complete,
        "mode": mode,
        "task_kind": task_kind,
        "phase": phase,
        "source_revisions": source_revisions,
        "maintenance_outcomes": outcomes,
        "unresolved_obligations": unresolved_obligations,
        "issues": draft_issues + maintenance_issues,
        "enforcement_limits": list(ENFORCEMENT_LIMITS),
    }
