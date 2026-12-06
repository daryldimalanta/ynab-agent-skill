# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Exercised schedule faults must cause relevant behavioral assertion failures."""

import io
import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from budget_tools import scheduled, scheduled_workflow as workflow, state, transaction_workflow
from budget_tools.api import YnabClient

CONTRACT = "tests.test_scheduled_contract.ScheduledContractTests."
SAFETY = "validation.test_scheduled_safety.ScheduledSafetyTests."


def run(names):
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


def main():
    original_payload = scheduled.payload_from
    original_create = YnabClient.create_scheduled_transaction
    original_guard = YnabClient.write_guard
    original_readback = workflow.readback
    original_execute = workflow.execute

    def omit(field):
        def broken(record):
            value = original_payload(record)
            value.pop(field, None)
            return value

        return broken

    def wrong_path(client, plan):
        return client.request("GET", f"/plans/{plan}/transactions")["data"]["transactions"]

    def wrong_wrapper(client, plan, target, payload):
        return client._scheduled_response(
            client.request(
                "PUT",
                f"/plans/{plan}/scheduled_transactions/{target}",
                body={"transaction": payload},
            )
        )

    @contextmanager
    def skip_wait_validation(client, revalidate, before_send, rejected):
        with original_guard(client, lambda: None, before_send, rejected):
            yield

    def wrong_amount(client, plan, payload):
        return original_create(client, plan, dict(payload, amount=-payload["amount"]))

    def wrong_id(client, plan, payload):
        return dict(original_create(client, plan, payload), id="nonexistent-id")

    def write_during_readback(client, store, draft):
        if draft["operation"] == "scheduled_update":
            client.update_scheduled_transaction(
                draft["plan_id"], draft["proposal"]["schedule_id"], draft["payload"]
            )
        elif draft["operation"] == "scheduled_create" and draft.get("result_id"):
            client.update_scheduled_transaction(
                draft["plan_id"], draft["result_id"], draft["payload"]
            )
        return original_readback(client, store, draft)

    def replay(store, draft_id, **kwargs):
        draft = store.load_draft(draft_id)
        if kwargs.get("command", "apply") == "apply" and draft["status"] == "uncertain":
            kwargs["client_factory"]().create_scheduled_transaction(
                draft["plan_id"], draft["payload"]
            )
            return draft
        return original_execute(store, draft_id, **kwargs)

    def posted_route(store, draft_id, **kwargs):
        return transaction_workflow.execute(store, draft_id, **kwargs)

    faults = [
        (
            "wrong_resource_endpoint",
            YnabClient,
            "get_scheduled_transactions",
            wrong_path,
            CONTRACT + "test_reads_keep_split_details_and_never_fetch_each_parent",
        ),
        (
            "wrong_request_wrapper",
            YnabClient,
            "update_scheduled_transaction",
            wrong_wrapper,
            CONTRACT + "test_exact_update_payload_preserves_every_unmodified_field",
        ),
        *[
            (
                f"drop_update_{field}",
                scheduled,
                "payload_from",
                omit(field),
                CONTRACT + "test_flag_only_update_preserves_full_memo_category_and_recurrence",
            )
            for field in ("date", "frequency", "memo", "category_id")
        ],
        (
            "ignore_template_advancement",
            scheduled,
            "fingerprint",
            lambda r: "constant",
            SAFETY + "test_stale_next_date_and_material_changes_prevent_all_writes",
        ),
        (
            "bypass_confirmation",
            workflow,
            "check_authority",
            lambda *a: None,
            SAFETY + "test_confirmation_terms_and_expiry_precede_client_creation",
        ),
        (
            "bypass_expiry",
            workflow,
            "check_age",
            lambda *a: None,
            SAFETY + "test_confirmation_terms_and_expiry_precede_client_creation",
        ),
        (
            "bypass_review_seal",
            state,
            "_verify_review",
            lambda *a: None,
            SAFETY + "test_cli_tampered_seal_stops_every_request",
        ),
        (
            "skip_post_wait_validation",
            YnabClient,
            "write_guard",
            skip_wait_validation,
            SAFETY + "test_429_revalidation_and_rate_capacity_wait",
        ),
        (
            "wrong_signed_amount",
            YnabClient,
            "create_scheduled_transaction",
            wrong_amount,
            CONTRACT + "test_create_all_frequencies_exact_amount_and_no_posted_writes",
        ),
        (
            "wrong_created_id",
            YnabClient,
            "create_scheduled_transaction",
            wrong_id,
            CONTRACT + "test_created_id_is_progress_and_seal_stays_unchanged",
        ),
        (
            "ignore_readback_mismatch",
            workflow,
            "verification",
            lambda *a: {"verified": True, "mismatches": {}},
            SAFETY + "test_readback_exact_values_and_shape_are_independently_verified",
        ),
        (
            "skip_deletion_visibility",
            workflow,
            "require_account_visibility",
            lambda *a: None,
            SAFETY + "test_delete_404_requires_account_visibility_and_no_replay",
        ),
        (
            "replay_uncertain_creation",
            workflow,
            "execute",
            replay,
            SAFETY + "test_lost_create_response_never_replays_or_guesses_id",
        ),
        (
            "reconcile_sends_write",
            workflow,
            "readback",
            write_during_readback,
            SAFETY + "test_known_id_readback_failure_recovers_with_gets_only",
        ),
        (
            "dispatch_schedule_to_posted_workflow",
            workflow,
            "execute",
            posted_route,
            CONTRACT + "test_exact_update_payload_preserves_every_unmodified_field",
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
        raise SystemExit("Schedule controls must pass before mutation")
    invalid = []
    for name, module, symbol, broken, test in faults:
        exercised = []

        def tracked(*args, **kwargs):
            exercised.append(True)
            return broken(*args, **kwargs)

        with patch.object(module, symbol, tracked):
            result = run([test])
        detected = (
            bool(exercised)
            and bool(result["tests"])
            and result["failures"] > 0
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
        raise SystemExit("Missed or invalid schedule faults: " + ", ".join(invalid))


if __name__ == "__main__":
    main()
