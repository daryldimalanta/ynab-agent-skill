# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Exercised category-creation faults must cause relevant behavioral assertion failures."""

from __future__ import annotations

from contextlib import contextmanager
import io
import json
import unittest
from unittest.mock import patch

from budget_tools import categories, category_workflow as workflow, state
from budget_tools.api import YnabClient

CONTRACT = "tests.test_category_creation.CategoryCreationContractTests."
SAFETY = "validation.test_category_creation_safety.CategoryCreationSafetyTests."
ALT_GROUP = "10000000-0000-4000-8000-000000000001"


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


def main() -> None:
    original_create = YnabClient.create_category
    original_guard = YnabClient.write_guard
    original_readback = workflow.readback
    original_execute = workflow.execute

    def wrong_parent(client, plan_id, *, name, category_group_id):
        return original_create(client, plan_id, name=name, category_group_id=ALT_GROUP)

    @contextmanager
    def skip_wait_validation(client, revalidate, before_send, rejected):
        with original_guard(client, lambda: None, before_send, rejected):
            yield

    def replay_uncertain(store, draft_id, **kwargs):
        draft = store.load_draft(draft_id)
        if kwargs.get("command", "apply") == "apply" and draft["status"] == "uncertain":
            kwargs["client_factory"]().create_category(
                draft["plan_id"],
                name=draft["payload"]["name"],
                category_group_id=draft["payload"]["category_group_id"],
            )
            return draft
        return original_execute(store, draft_id, **kwargs)

    def dispatch_twice(store, draft_id, **kwargs):
        draft = store.load_draft(draft_id)
        if kwargs.get("command", "apply") == "apply" and draft["status"] == "applied":
            return kwargs["client_factory"]().create_category(
                draft["plan_id"],
                name=draft["payload"]["name"],
                category_group_id=draft["payload"]["category_group_id"],
            )
        return original_execute(store, draft_id, **kwargs)

    def write_during_readback(client, store, draft, *, from_reconcile=False):
        if from_reconcile:
            client.create_category(
                draft["plan_id"],
                name=draft["payload"]["name"],
                category_group_id=draft["payload"]["category_group_id"],
            )
        return original_readback(client, store, draft, from_reconcile=from_reconcile)

    def extra_post_field(client, plan_id, *, name, category_group_id):
        response = client.request(
            "POST",
            f"/plans/{plan_id}/categories",
            body={
                "category": {
                    "name": name,
                    "category_group_id": category_group_id,
                    "note": "Unexpected extra field",
                }
            },
        )
        return response["data"]["category"]

    faults = [
        (
            "substitute_wrong_parent_id",
            YnabClient,
            "create_category",
            wrong_parent,
            CONTRACT + "test_happy_path_cli_preserves_spelling_and_separates_seal_from_result_id",
        ),
        (
            "skip_duplicate_check",
            categories,
            "check_group_collision",
            lambda *a: None,
            CONTRACT + "test_duplicate_collision_tombstone_and_cross_group_rules",
        ),
        (
            "skip_post_wait_revalidation",
            YnabClient,
            "write_guard",
            skip_wait_validation,
            SAFETY + "test_stale_state_and_429_wait_revalidation_stop_writes",
        ),
        (
            "bypass_confirmation",
            workflow,
            "check_authority",
            lambda *a: None,
            SAFETY + "test_confirmation_terms_expiry_and_cross_workflow_guards_precede_client",
        ),
        (
            "bypass_expiry",
            workflow,
            "check_age",
            lambda *a: None,
            SAFETY + "test_confirmation_terms_expiry_and_cross_workflow_guards_precede_client",
        ),
        (
            "bypass_review_seal",
            state,
            "_verify_review",
            lambda *a: None,
            SAFETY + "test_cli_tampered_seal_stops_every_request",
        ),
        (
            "trust_post_without_readback",
            workflow,
            "verification",
            lambda draft, groups: (
                {"verified": True, "mismatches": {}},
                {"id": draft.get("result_id")},
            ),
            SAFETY + "test_readback_mismatches_block_verification_and_never_replay",
        ),
        (
            "replay_uncertain_write",
            workflow,
            "execute",
            replay_uncertain,
            SAFETY + "test_definitive_rejections_vs_uncertain_outcomes_and_crash_boundaries",
        ),
        (
            "skip_durable_destination_block",
            categories,
            "check_unresolved_destination",
            lambda *a, **kw: None,
            SAFETY + "test_durable_destination_block_after_dropped_commit_and_empty_preflight",
        ),
        (
            "dispatch_verified_draft_twice",
            workflow,
            "execute",
            dispatch_twice,
            SAFETY + "test_known_id_failed_readback_and_unknown_id_reconcile",
        ),
        (
            "reconcile_sends_write",
            workflow,
            "readback",
            write_during_readback,
            SAFETY + "test_known_id_failed_readback_and_unknown_id_reconcile",
        ),
        (
            "extra_fields_in_post_body",
            YnabClient,
            "create_category",
            extra_post_field,
            CONTRACT + "test_happy_path_cli_preserves_spelling_and_separates_seal_from_result_id",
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
        raise SystemExit("Category creation controls must pass before mutation")

    invalid = []
    for name, module, symbol, broken, test in faults:
        exercised: list[bool] = []

        def tracked(*args, **kwargs):
            exercised.append(True)
            return broken(*args, **kwargs)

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
        raise SystemExit("Missed or invalid category creation faults: " + ", ".join(invalid))


if __name__ == "__main__":
    main()
