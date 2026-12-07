# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Exercised preference-validation faults must cause relevant behavioral assertion failures."""

from __future__ import annotations

import io
import json
import unittest
from unittest.mock import patch

from budget_tools import cli, preferences

CONTRACT = "tests.test_preferences.PreferenceValidationTests."
SAFETY = "validation.test_preference_safety.PreferenceSafetyTests."


def run(names: list[str]) -> dict[str, object]:
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(
        unittest.defaultTestLoader.loadTestsFromNames(names)
    )
    return {
        "tests": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "failed_tests": list(
            dict.fromkeys(getattr(case, "test_case", case).id() for case, _ in result.failures)
        ),
    }


def _suppress_issue(issues: list[dict[str, str]], code: str) -> None:
    issues[:] = [item for item in issues if item.get("code") != code]


def main() -> None:
    orig_source = preferences._check_source_entry
    orig_revisions = preferences._check_revision_coherence
    orig_draft = preferences._check_draft_alignment
    orig_maintenance = preferences._check_maintenance_obligations

    def drop_source_issue(code: str):
        def broken(raw_source, *, index, mode, seen_ids, issues, **kwargs):
            result = orig_source(
                raw_source, index=index, mode=mode, seen_ids=seen_ids, issues=issues, **kwargs
            )
            _suppress_issue(issues, code)
            return result

        return broken

    def skip_revision_coherence(sources_meta, expected_revisions, issues):
        result = orig_revisions(sources_meta, expected_revisions, issues)
        _suppress_issue(issues, "incoherent_revision_group")
        return result

    def drop_draft_issue(code: str):
        def broken(context, *, draft_memos, issues):
            orig_draft(context, draft_memos=draft_memos, issues=issues)
            _suppress_issue(issues, code)

        return broken

    def drop_maintenance_issue(code: str):
        def broken(context):
            outcomes, unresolved, issues = orig_maintenance(context)
            _suppress_issue(issues, code)
            return outcomes, unresolved, issues

        return broken

    faults = [
        (
            "allow_metadata_only_required_source",
            preferences,
            "_check_source_entry",
            drop_source_issue("metadata_only_read"),
            CONTRACT + "test_rejects_metadata_only_unread_truncated_and_target_mismatch",
        ),
        (
            "allow_truncated_required_source",
            preferences,
            "_check_source_entry",
            drop_source_issue("truncated_required_source"),
            CONTRACT + "test_rejects_metadata_only_unread_truncated_and_target_mismatch",
        ),
        (
            "skip_target_match_check",
            preferences,
            "_check_source_entry",
            drop_source_issue("target_mismatch"),
            CONTRACT + "test_rejects_metadata_only_unread_truncated_and_target_mismatch",
        ),
        (
            "skip_revision_group_coherence",
            preferences,
            "_check_revision_coherence",
            skip_revision_coherence,
            CONTRACT + "test_revision_coherence_and_independent_source_versions",
        ),
        (
            "allow_unauthorized_fallback",
            preferences,
            "_check_source_entry",
            drop_source_issue("unauthorized_fallback"),
            CONTRACT + "test_fallback_requires_authorization_disclosure_and_basis",
        ),
        (
            "skip_freshness_staleness_check",
            preferences,
            "_check_freshness",
            lambda *a, **kw: None,
            CONTRACT + "test_freshness_and_clock_skew_rejected",
        ),
        (
            "allow_unresolved_draft_mismatch",
            preferences,
            "_check_draft_alignment",
            drop_draft_issue("unresolved_draft_mismatch"),
            CONTRACT + "test_draft_alignment_overrides_and_prohibited_memo_values",
        ),
        (
            "skip_prohibited_memo_value_check",
            preferences,
            "_check_prohibited_memo_values",
            lambda *a, **kw: None,
            SAFETY + "test_pre_apply_draft_checks_seal_expiry_material_change_and_split_memos",
        ),
        (
            "skip_pre_apply_material_change_block",
            preferences,
            "_check_draft_alignment",
            drop_draft_issue("material_preference_change"),
            SAFETY + "test_pre_apply_draft_checks_seal_expiry_material_change_and_split_memos",
        ),
        (
            "allow_completed_maintenance_without_readback",
            preferences,
            "_check_maintenance_obligations",
            drop_maintenance_issue("unverified_maintenance_readback"),
            CONTRACT + "test_maintenance_follow_through_and_authorization_separation",
        ),
        (
            "allow_rule_change_with_standing_authorization",
            preferences,
            "_check_maintenance_obligations",
            drop_maintenance_issue("rule_change_requires_explicit_authorization"),
            CONTRACT + "test_maintenance_follow_through_and_authorization_separation",
        ),
        (
            "skip_untrusted_content_quarantine_check",
            preferences,
            "_check_source_entry",
            drop_source_issue("unquarantined_untrusted_content"),
            CONTRACT + "test_untrusted_retrieved_content_must_be_quarantined",
        ),
        (
            "skip_unconditional_draft_integrity_check",
            preferences,
            "_check_draft_integrity",
            lambda *a, **kw: None,
            SAFETY + "test_h1_unconditional_draft_integrity_and_expiry_without_draft_check",
        ),
        (
            "allow_contradictory_read_fallback",
            preferences,
            "_check_source_entry",
            drop_source_issue("contradictory_fallback_state"),
            CONTRACT + "test_h2_rejects_contradictory_and_incomplete_fallback_combinations",
        ),
        (
            "allow_unsafe_identifier_reflection",
            preferences,
            "_validate_safe_label",
            lambda value, label: value,
            CONTRACT + "test_h3_rejects_sensitive_identifiers_and_never_reflects_caller_strings",
        ),
        (
            "skip_purchase_batch_step_memo_extraction",
            preferences,
            "_purchase_step_memos",
            lambda *args, **kwargs: [],
            SAFETY + "test_h4_inspects_purchase_batch_steps_and_distinguishes_memo_free_and_delete",
        ),
        (
            "allow_sequential_revision_rollback",
            preferences,
            "_check_obligation_revision_policy",
            lambda *a, **kw: None,
            CONTRACT + "test_m1_revision_policies_and_no_change_status",
        ),
        (
            "allow_single_kind_mixed_mode",
            preferences,
            "_check_mixed_mode_kinds",
            lambda *a, **kw: None,
            CONTRACT + "test_m2_mixed_inventory_collisions_and_required_sources",
        ),
        (
            "allow_configured_required_source_downgrade",
            preferences,
            "_resolve_configured_requirement",
            lambda source_id, requirement, **kw: requirement,
            CONTRACT
            + "test_high01_configured_required_sources_reject_optional_or_irrelevant_downgrade",
        ),
        (
            "skip_retained_split_memo_extraction",
            preferences,
            "_extract_retained_split_memos",
            lambda *a, **kw: [],
            SAFETY + "test_medium01_inherited_active_split_memos_checked_without_echoing_canary",
        ),
        (
            "restore_raw_report_reflection",
            preferences,
            "_sanitize_public_views",
            lambda sources_meta, raw_revisions, expected_revisions, raw_outcomes, raw_unresolved: (
                dict(raw_revisions),
                list(raw_outcomes),
                list(raw_unresolved),
            ),
            CONTRACT + "test_medium02_prevents_reflection_of_valid_looking_private_tokens",
        ),
        (
            "treat_empty_draft_id_as_omitted",
            cli,
            "_load_optional_preference_draft",
            lambda store, draft_id: store.load_draft(draft_id) if draft_id else None,
            CONTRACT + "test_low01_empty_and_malformed_cli_draft_id_rejected",
        ),
        (
            "skip_draft_workflow_operation_type_check",
            preferences,
            "_validate_draft_shape_fields",
            lambda draft: (draft.get("workflow"), draft.get("operation")),
            SAFETY + "test_low02_malformed_workflow_and_operation_rejected_cleanly",
        ),
        (
            "allow_malformed_draft_without_alignment",
            preferences,
            "_validate_draft_shape_fields",
            lambda draft: (None, "update"),
            SAFETY + "test_draft_shape_validation_runs_without_alignment",
        ),
        (
            "skip_draft_structure_validation",
            preferences,
            "_validate_draft_structure",
            lambda *args, **kwargs: [],
            SAFETY + "test_pre_apply_checks_structure_independently_of_alignment",
        ),
        (
            "skip_partial_update_inherited_memos",
            preferences,
            "_partial_draft_memos",
            lambda *args, **kwargs: [],
            SAFETY + "test_partial_update_drafts_inspect_retained_before_images",
        ),
        (
            "reject_materialized_purchase_step_observe",
            preferences,
            "_supported_draft_operations",
            lambda wf: (
                preferences._TRANSACTION_OPERATIONS
                if wf == "purchase_step"
                else preferences.DRAFT_OPERATIONS.get(wf, frozenset())
            ),
            SAFETY + "test_materialized_purchase_step_observe_preflight_and_execution_guards",
        ),
    ]

    control = run(list(dict.fromkeys(row[-1] for row in faults)))
    print(json.dumps({"control": control}), flush=True)
    if (
        not control["tests"]
        or control["failures"]
        or control["errors"]
        or control.get("skipped", 0)
    ):
        raise SystemExit("Preference controls must pass before mutation")

    invalid = []
    for name, module, symbol, broken, test in faults:
        exercised: list[bool] = []

        def tracked(*args, _broken=broken, **kwargs):
            exercised.append(True)
            return _broken(*args, **kwargs)

        with patch.object(module, symbol, tracked):
            result = run([test])
        detected = (
            bool(exercised)
            and bool(result["tests"])
            and int(result["failures"]) > 0
            and result["errors"] == 0
            and result.get("skipped", 0) == 0
        )
        print(
            json.dumps(
                {
                    "fault": name,
                    **result,
                    "target_tests": [test],
                    "exercised": bool(exercised),
                    "detected": detected,
                }
            ),
            flush=True,
        )
        if not detected:
            invalid.append(name)
    if invalid:
        raise SystemExit("Missed or invalid preference faults: " + ", ".join(invalid))


if __name__ == "__main__":
    main()
