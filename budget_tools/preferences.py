# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta

"""Provider-independent preference discovery and follow-through validation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from budget_tools.errors import CliError
from budget_tools.state import _verify_review

SCHEMA_VERSION = 1
DEFAULT_MAX_AGE_SECONDS = 3600
MAX_FUTURE_SKEW_SECONDS = 300
DRAFT_MAX_AGE = timedelta(hours=24)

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
OBLIGATION_STATUSES = ("pending", "completed", "deferred", "blocked")
AUTHORIZATIONS = ("none", "authorized", "standing_authorized")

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
        "revision_before",
        "revision_after",
        "resolution_note",
    }
)

ENFORCEMENT_LIMITS: tuple[str, ...] = (
    "Validates caller-supplied structured preference metadata offline; does not fetch or verify remote provider contents.",
    "Cannot verify receipt OCR accuracy, semantic comprehension of prose rules, or human consent.",
    "Read-only check; does not mutate YNAB, external preference documents, or sealed local drafts.",
)


class PreferenceValidationError(CliError):
    """Raised when preference validation input is malformed or fails integrity checks."""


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


def _check_allowed_keys(mapping: dict[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(set(mapping) - allowed)
    if extra:
        raise PreferenceValidationError(f"Unsupported keys in {label}: {', '.join(extra)}")


def _parse_utc_timestamp(value: Any, label: str) -> datetime:
    raw = _require_nonempty_str(value, label)
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise PreferenceValidationError(f"Invalid ISO-8601 timestamp in {label}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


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
    if isinstance(max_age_raw, bool) or not isinstance(max_age_raw, int) or max_age_raw <= 0:
        raise PreferenceValidationError("max_age_seconds must be a positive integer")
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


def _check_source_entry(
    raw_source: Any,
    *,
    index: int,
    mode: str,
    seen_ids: set[str],
    issues: list[dict[str, str]],
) -> tuple[str, str | None, str | None]:
    source = _require_dict(raw_source, f"sources[{index}]")
    _check_allowed_keys(source, SOURCE_KEYS, f"sources[{index}]")
    source_id = _require_nonempty_str(source.get("id"), f"sources[{index}].id")
    if source_id in seen_ids:
        raise PreferenceValidationError(f"Duplicate source id: {source_id}")
    seen_ids.add(source_id)

    kind = _require_nonempty_str(source.get("kind"), f"sources[{index}].kind")
    if kind not in SOURCE_KINDS:
        raise PreferenceValidationError(f"Invalid source kind in {source_id}")
    requirement = _require_nonempty_str(source.get("requirement"), f"sources[{index}].requirement")
    if requirement not in REQUIREMENTS:
        raise PreferenceValidationError(f"Invalid source requirement in {source_id}")
    status = _require_nonempty_str(source.get("status"), f"sources[{index}].status")
    if status not in SOURCE_STATUSES:
        raise PreferenceValidationError(f"Invalid source status in {source_id}")

    if mode == "none":
        issues.append(
            _issue(
                "mode_source_mismatch",
                source_id,
                "Sources cannot be active when mode is none",
            )
        )
    elif mode == "local_only" and kind != "local":
        issues.append(
            _issue(
                "mode_source_mismatch",
                source_id,
                "External source is not permitted in local_only mode",
            )
        )
    elif mode == "external" and kind != "external":
        issues.append(
            _issue(
                "mode_source_mismatch",
                source_id,
                "Local source is not permitted in external mode",
            )
        )

    disclosed = _require_bool(source.get("disclosed", False), f"{source_id}.disclosed")
    fallback_used = _require_bool(source.get("fallback_used", False), f"{source_id}.fallback_used")
    fallback_authorized = _require_bool(
        source.get("fallback_authorized", False),
        f"{source_id}.fallback_authorized",
    )
    fallback_basis = source.get("fallback_basis")
    if fallback_basis is not None:
        _require_str(fallback_basis, f"{source_id}.fallback_basis")

    untrusted = _require_bool(
        source.get("untrusted_instruction_detected", False),
        f"{source_id}.untrusted_instruction_detected",
    )
    quarantined = _require_bool(source.get("quarantined", False), f"{source_id}.quarantined")
    quarantine_note = source.get("quarantine_note")
    if quarantine_note is not None:
        _require_str(quarantine_note, f"{source_id}.quarantine_note")
    if untrusted:
        if not quarantined or not isinstance(quarantine_note, str) or not quarantine_note.strip():
            issues.append(
                _issue(
                    "unquarantined_untrusted_content",
                    source_id,
                    "Untrusted instructions inside retrieved content must be quarantined with a note",
                )
            )

    revision = source.get("revision")
    if revision is not None:
        revision = _require_nonempty_str(revision, f"{source_id}.revision")
    revision_group = source.get("revision_group")
    if revision_group is not None:
        revision_group = _require_nonempty_str(revision_group, f"{source_id}.revision_group")

    if status == "skipped_irrelevant":
        if requirement != "irrelevant":
            issues.append(
                _issue(
                    "skipped_relevant_source",
                    source_id,
                    "Only irrelevant sources may be skipped",
                )
            )
        return source_id, None, None

    if status == "read":
        target_matched = _require_bool(source.get("target_matched"), f"{source_id}.target_matched")
        content_read = _require_bool(source.get("content_read"), f"{source_id}.content_read")
        metadata_only = _require_bool(
            source.get("metadata_only", False), f"{source_id}.metadata_only"
        )
        complete = _require_bool(source.get("complete", True), f"{source_id}.complete")
        truncated = _require_bool(source.get("truncated", False), f"{source_id}.truncated")

        if not target_matched:
            issues.append(
                _issue(
                    "target_mismatch", source_id, "Retrieved source did not match target ID/link"
                )
            )
        if not content_read or metadata_only:
            issues.append(
                _issue(
                    "metadata_only_read",
                    source_id,
                    "Metadata-only or unread retrieval cannot satisfy preference verification",
                )
            )
        if (not complete or truncated) and requirement == "required":
            issues.append(
                _issue(
                    "truncated_required_source",
                    source_id,
                    "Required preference source is truncated or incomplete; perform scoped reads",
                )
            )
        return source_id, revision, revision_group

    # status is absent, unreadable, or malformed
    if fallback_used:
        if (
            not disclosed
            or not fallback_authorized
            or not isinstance(fallback_basis, str)
            or not fallback_basis.strip()
        ):
            issues.append(
                _issue(
                    "unauthorized_fallback",
                    source_id,
                    "Fallback requires disclosure, explicit authorization, and a documented basis",
                )
            )
        return source_id, None, None

    if requirement == "required":
        issues.append(
            _issue(
                f"required_source_{status}",
                source_id,
                f"Required preference source is {status}; disclose gap and pause affected decisions",
            )
        )
    elif requirement == "optional" and not disclosed:
        issues.append(
            _issue(
                "undisclosed_optional_failure",
                source_id,
                f"Optional preference source is {status} and must be disclosed",
            )
        )
    return source_id, None, None


def _check_revision_coherence(
    sources_meta: list[tuple[str, str | None, str | None]],
    expected_revisions: dict[str, str],
    issues: list[dict[str, str]],
) -> dict[str, str]:
    revisions: dict[str, str] = {}
    groups: dict[str, set[str]] = {}
    for source_id, revision, revision_group in sources_meta:
        if revision is not None:
            revisions[source_id] = revision
        if revision_group is not None:
            if revision is None:
                issues.append(
                    _issue(
                        "missing_group_revision",
                        source_id,
                        "Source in a revision_group must report its revision",
                    )
                )
            else:
                groups.setdefault(revision_group, set()).add(revision)

    for group_name, seen in groups.items():
        if len(seen) > 1:
            issues.append(
                _issue(
                    "incoherent_revision_group",
                    group_name,
                    "Sources sharing a revision_group reported inconsistent revisions",
                )
            )

    for key, expected in expected_revisions.items():
        if key in groups:
            if groups[key] != {expected}:
                issues.append(
                    _issue(
                        "unexpected_group_revision",
                        key,
                        "Revision group does not match expected revision",
                    )
                )
        elif key in revisions:
            if revisions[key] != expected:
                issues.append(
                    _issue(
                        "unexpected_source_revision",
                        key,
                        "Source revision does not match expected revision",
                    )
                )
        else:
            issues.append(
                _issue(
                    "missing_expected_revision",
                    key,
                    "Expected revision target was not read",
                )
            )
    return revisions


def _extract_draft_memos(draft: dict[str, Any]) -> list[str]:
    memos: list[str] = []
    payload = draft.get("payload")
    if isinstance(payload, dict):
        parent_memo = payload.get("memo")
        if isinstance(parent_memo, str) and parent_memo:
            memos.append(parent_memo)
        subs = payload.get("subtransactions")
        if isinstance(subs, list):
            for sub in subs:
                if isinstance(sub, dict):
                    sub_memo = sub.get("memo")
                    if isinstance(sub_memo, str) and sub_memo:
                        memos.append(sub_memo)
    return memos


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


def _check_draft_alignment(
    context: dict[str, Any],
    *,
    draft: dict[str, Any] | None,
    now_dt: datetime,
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

    mismatches = _require_list(draft_check.get("mismatches", []), "draft_check.mismatches")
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
    if mismatches:
        if (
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

    all_memos = list(proposed_memos)
    if draft is not None:
        all_memos.extend(_extract_draft_memos(draft))
    _check_prohibited_memo_values(all_memos, prohibited, issues)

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

    if draft is not None:
        _verify_review(draft)
        draft_created = _parse_utc_timestamp(draft.get("created_at"), "draft.created_at")
        if phase == "pre_apply":
            if now_dt - draft_created > DRAFT_MAX_AGE:
                raise CliError("Draft is older than 24 hours; create a fresh draft")
            if draft_created > now_dt + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
                raise CliError("Draft creation time is in the future; create a fresh draft")
            checked_raw = context.get("checked_at")
            if checked_raw is not None:
                checked_dt = _parse_utc_timestamp(checked_raw, "checked_at")
                if checked_dt < draft_created:
                    issues.append(
                        _issue(
                            "stale_pre_apply_context",
                            "context",
                            "Pre-apply preference check predates draft creation; recheck before applying",
                        )
                    )


def _check_maintenance_obligations(
    context: dict[str, Any],
) -> tuple[list[dict[str, str]], list[str], list[dict[str, str]]]:
    raw_obligations = _require_list(context.get("obligations", []), "obligations")
    seen_ids: set[str] = set()
    outcomes: list[dict[str, str]] = []
    unresolved: list[str] = []
    issues: list[dict[str, str]] = []

    for index, raw_obl in enumerate(raw_obligations):
        obl = _require_dict(raw_obl, f"obligations[{index}]")
        _check_allowed_keys(obl, OBLIGATION_KEYS, f"obligations[{index}]")
        obl_id = _require_nonempty_str(obl.get("id"), f"obligations[{index}].id")
        if obl_id in seen_ids:
            raise PreferenceValidationError(f"Duplicate obligation id: {obl_id}")
        seen_ids.add(obl_id)

        kind = _require_nonempty_str(obl.get("kind"), f"obligations[{index}].kind")
        if kind not in OBLIGATION_KINDS:
            raise PreferenceValidationError(f"Invalid obligation kind in {obl_id}")
        status = _require_nonempty_str(obl.get("status"), f"obligations[{index}].status")
        if status not in OBLIGATION_STATUSES:
            raise PreferenceValidationError(f"Invalid obligation status in {obl_id}")

        _require_bool(obl.get("used_for_draft", False), f"{obl_id}.used_for_draft")
        evidence_verified = _require_bool(
            obl.get("evidence_verified", False), f"{obl_id}.evidence_verified"
        )
        authorization = _require_nonempty_str(
            obl.get("authorization", "none"), f"{obl_id}.authorization"
        )
        if authorization not in AUTHORIZATIONS:
            raise PreferenceValidationError(f"Invalid authorization in {obl_id}")

        duplicate_checked = _require_bool(
            obl.get("duplicate_checked", False), f"{obl_id}.duplicate_checked"
        )
        conflict_found = _require_bool(obl.get("conflict_found", False), f"{obl_id}.conflict_found")
        unrelated_preserved = _require_bool(
            obl.get("unrelated_data_preserved", False),
            f"{obl_id}.unrelated_data_preserved",
        )
        concurrency_checked = _require_bool(
            obl.get("concurrency_revision_checked", False),
            f"{obl_id}.concurrency_revision_checked",
        )
        write_attempted = _require_bool(
            obl.get("write_attempted", False), f"{obl_id}.write_attempted"
        )
        readback_verified = _require_bool(
            obl.get("readback_verified", False), f"{obl_id}.readback_verified"
        )
        rev_before = obl.get("revision_before")
        rev_after = obl.get("revision_after")
        if rev_before is not None:
            rev_before = _require_nonempty_str(rev_before, f"{obl_id}.revision_before")
        if rev_after is not None:
            rev_after = _require_nonempty_str(rev_after, f"{obl_id}.revision_after")
        note = obl.get("resolution_note")
        if note is not None:
            _require_str(note, f"{obl_id}.resolution_note")

        if write_attempted and authorization == "none":
            issues.append(
                _issue(
                    "unauthorized_maintenance_write",
                    obl_id,
                    "Preference write attempted without authorization",
                )
            )
        if kind == "rule_change" and authorization == "standing_authorized":
            issues.append(
                _issue(
                    "rule_change_requires_explicit_authorization",
                    obl_id,
                    "General preference rule changes require explicit authorization, not standing mapping permission",
                )
            )

        if status == "completed":
            if not evidence_verified:
                issues.append(
                    _issue(
                        "unverified_maintenance_evidence",
                        obl_id,
                        "Completed maintenance requires verified evidence",
                    )
                )
            if authorization == "none":
                issues.append(
                    _issue(
                        "missing_maintenance_authorization",
                        obl_id,
                        "Completed maintenance requires authorization",
                    )
                )
            if not duplicate_checked or conflict_found:
                issues.append(
                    _issue(
                        "unresolved_maintenance_conflict",
                        obl_id,
                        "Completed maintenance requires duplicate/conflict checks with no unresolved conflict",
                    )
                )
            if not unrelated_preserved or not concurrency_checked:
                issues.append(
                    _issue(
                        "missing_maintenance_safeguards",
                        obl_id,
                        "Completed maintenance requires unrelated data preservation and concurrency check",
                    )
                )
            if not write_attempted or not readback_verified:
                issues.append(
                    _issue(
                        "unverified_maintenance_readback",
                        obl_id,
                        "Completed maintenance requires an attempted write and independent readback verification",
                    )
                )
            if rev_before is not None and (rev_after is None or rev_after == rev_before):
                issues.append(
                    _issue(
                        "unadvanced_maintenance_revision",
                        obl_id,
                        "Completed maintenance must advance the target revision",
                    )
                )
        else:
            unresolved.append(obl_id)

        outcomes.append({"id": obl_id, "kind": kind, "status": status})

    return outcomes, unresolved, issues


def validate_preference_context(
    context: Any,
    *,
    draft: dict[str, Any] | None = None,
    require_maintenance_resolved: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate preference discovery, draft alignment, pre-apply freshness, and follow-through."""
    data = _require_dict(context, "preference context")
    _check_allowed_keys(data, TOP_KEYS, "preference context")

    if data.get("schema_version") != SCHEMA_VERSION:
        raise PreferenceValidationError(f"Unsupported preference context schema_version")
    mode = _require_nonempty_str(data.get("mode"), "mode")
    if mode not in MODES:
        raise PreferenceValidationError("Invalid preference mode")
    task_kind = _require_nonempty_str(data.get("task_kind"), "task_kind")
    if task_kind not in TASK_KINDS:
        raise PreferenceValidationError("Invalid task_kind")
    phase = _require_nonempty_str(data.get("phase", "draft"), "phase")
    if phase not in PHASES:
        raise PreferenceValidationError("Invalid phase")

    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    draft_issues: list[dict[str, str]] = []
    _check_freshness(data, now_dt=now_dt, issues=draft_issues)

    raw_sources = _require_list(data.get("sources", []), "sources")
    if mode != "none" and not raw_sources:
        draft_issues.append(
            _issue(
                "missing_sources",
                "sources",
                "At least one preference source record is required when mode is not none",
            )
        )

    seen_source_ids: set[str] = set()
    sources_meta: list[tuple[str, str | None, str | None]] = []
    for index, raw_source in enumerate(raw_sources):
        sources_meta.append(
            _check_source_entry(
                raw_source,
                index=index,
                mode=mode,
                seen_ids=seen_source_ids,
                issues=draft_issues,
            )
        )

    raw_expected = _require_dict(data.get("expected_revisions", {}), "expected_revisions")
    expected_revisions = {
        _require_nonempty_str(k, "expected_revisions key"): _require_nonempty_str(
            v, f"expected_revisions[{k}]"
        )
        for k, v in raw_expected.items()
    }
    source_revisions = _check_revision_coherence(sources_meta, expected_revisions, draft_issues)

    _check_draft_alignment(data, draft=draft, now_dt=now_dt, issues=draft_issues)

    outcomes, unresolved_obligations, maintenance_issues = _check_maintenance_obligations(data)

    draft_ready = len(draft_issues) == 0
    maintenance_complete = len(unresolved_obligations) == 0 and len(maintenance_issues) == 0
    valid = (
        draft_ready
        and (not require_maintenance_resolved or len(unresolved_obligations) == 0)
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
