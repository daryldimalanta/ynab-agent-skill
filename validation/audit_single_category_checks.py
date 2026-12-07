# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Single-category regressions must detect exercised policy and verification faults."""

import io
import json
import unittest
from unittest.mock import patch

from budget_tools import purchase_memos, transactions, transaction_workflow
from validation.mutation_support import patch_everywhere

RECEIPTS = "tests.test_single_category.SingleCategoryReceiptTests."
PURCHASES = "tests.test_purchases.PurchaseTests."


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
    original_payload = transactions._receipt_payload
    original_verification = transactions._receipt_verification

    def force_receipt_split(proposal, current):
        payload = original_payload(proposal, current)
        payload.update(
            category_id=None,
            subtransactions=[
                {
                    "category_id": row["category_id"],
                    "amount": row["amount_milliunits"],
                    "memo": row["memo"],
                }
                for row in proposal["allocations"]
            ],
        )
        return payload

    def force_purchase_split(model, selected):
        return {"category_id": None, "subtransactions": purchase_memos.split_rows(model, selected)}

    def ignore_field(field):
        def broken(*args, **kwargs):
            result = original_verification(*args, **kwargs)
            result["mismatches"].pop(field, None)
            result["verified"] = not result["mismatches"]
            return result

        return broken

    faults = [
        (
            "force_single_category_receipt_split",
            transactions,
            "_receipt_payload",
            force_receipt_split,
            RECEIPTS + "test_same_resolved_category_routes_to_regular_and_blocks_explicit_split",
        ),
        (
            "force_single_category_purchase_split",
            purchase_memos,
            "allocation_payload",
            force_purchase_split,
            PURCHASES + "test_same_category_draft_payload_has_direct_category",
        ),
        (
            "ignore_regular_parent_category",
            None,
            "_receipt_verification",
            ignore_field("category_id"),
            RECEIPTS + "test_wrong_category_or_unexpected_split_blocks_approval",
        ),
        (
            "ignore_unexpected_split_rows",
            None,
            "_receipt_verification",
            ignore_field("subtransactions"),
            RECEIPTS + "test_wrong_category_or_unexpected_split_blocks_approval",
        ),
        (
            "ignore_same_category_split_opt_in",
            transactions,
            "_receipt_payload",
            lambda proposal, current: original_payload(
                dict(proposal, preserve_split_structure=False), current
            ),
            RECEIPTS + "test_preserve_same_category_split_and_verify_before_approval",
        ),
        (
            "allow_inconsistent_same_category_split_intent",
            transaction_workflow,
            "_require_receipt_category_shape",
            lambda *a: None,
            RECEIPTS + "test_sealed_preservation_requires_matching_intent_and_rows",
        ),
        (
            "allow_same_category_purchase_split_at_apply",
            transaction_workflow,
            "require_category_shape",
            lambda *a: None,
            PURCHASES + "test_legacy_pending_same_category_purchase_split_requires_fresh_batch",
        ),
        (
            "allow_obsolete_single_category_split",
            transaction_workflow,
            "require_category_shape",
            lambda *a: None,
            RECEIPTS
            + "test_legacy_pending_single_category_split_needs_fresh_review_but_reconcile_uses_original_payload",
        ),
    ]
    control = run([row[-1] for row in faults])
    print(json.dumps({"control": control}), flush=True)
    if (
        not control["tests"]
        or control["failures"]
        or control["errors"]
        or control.get("skipped", 0)
    ):
        raise SystemExit("Unmodified single-category controls must pass before fault injection")
    invalid = []
    for name, module, symbol, broken, test in faults:
        if module is None:
            exercised_calls = []

            def tracked(*args, **kwargs):
                exercised_calls.append(True)
                return broken(*args, **kwargs)

            with patch_everywhere(symbol, tracked):
                result = run([test])
            exercised = bool(exercised_calls)
        else:
            with patch.object(module, symbol, side_effect=broken) as injected:
                result = run([test])
            exercised = injected.call_count > 0
        detected = (
            exercised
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
                    "exercised": exercised,
                    "detected": detected,
                }
            ),
            flush=True,
        )
        if not detected:
            invalid.append(name)
    if invalid:
        raise SystemExit("Missed or invalid single-category faults: " + ", ".join(invalid))


if __name__ == "__main__":
    main()
