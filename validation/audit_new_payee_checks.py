# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta

"""Bounded missing-payee fault injection. Synthetic API and temporary state only."""
import copy
import io
import json
import unittest
from unittest.mock import patch

from budget_tools import api, cli
from validation.mutation_support import patch_everywhere


def run(names):
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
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
    suite = "tests.test_new_payee.NewPayeeTests"
    control = run([suite])
    print(json.dumps({"control": control}), flush=True)
    if (
        control["failures"]
        or control["errors"]
        or control.get("skipped", 0)
        or not control["tests"]
    ):
        raise SystemExit("The unmodified new-payee tests must pass")

    request = api.YnabClient.request
    verify = cli._receipt_verification

    def skip_missing_name(exercised):
        def broken(*args):
            exercised.append(True)
            return None

        return patch_everywhere("_require_missing_payee", broken)

    def drop_name_fault(exercised):
        def drop_name(self, method, path, *, params=None, body=None):
            body = copy.deepcopy(body)
            if method == "POST" and body:
                tx = body.get("transaction", {})
                if isinstance(tx, dict) and "payee_name" in tx:
                    exercised.append(True)
                    tx.pop("payee_name", None)
            return request(self, method, path, params=params, body=body)

        return patch.object(api.YnabClient, "request", drop_name)

    def ignore_name_fault(exercised):
        def ignore_name(*args, **kwargs):
            result = verify(*args, **kwargs)
            if "payee_name" in result["mismatches"]:
                exercised.append(True)
                result["mismatches"].pop("payee_name", None)
                result["verified"] = not result["mismatches"]
            return result

        return patch_everywhere("_receipt_verification", ignore_name)

    def forget_payee_fault(exercised):
        def broken(*args):
            exercised.append(True)
            return None

        return patch_everywhere("_record_created_payee", broken)

    faults = [
        (
            "skip_missing_name_checks",
            skip_missing_name,
            [
                "test_new_payee_appearing_before_apply_requires_fresh_review",
                "test_new_payee_appearing_during_429_wait_blocks_retry",
            ],
        ),
        (
            "drop_new_payee_name_in_request",
            drop_name_fault,
            ["test_success_creates_once_then_verifies_and_approves"],
        ),
        (
            "ignore_wrong_payee_name",
            ignore_name_fault,
            ["test_name_changed_before_approval_blocks_approval"],
        ),
        (
            "forget_assigned_payee_id",
            forget_payee_fault,
            [
                "test_same_name_different_id_after_ack_blocks_approval",
                "test_identity_change_during_approval_wait_blocks_approval",
            ],
        ),
    ]
    missed = []
    for name, make_fault, tests in faults:
        targets = [suite + "." + test for test in tests]
        exercised = []
        with make_fault(exercised):
            result = run(targets)
        was_exercised = bool(exercised)
        detected = (
            was_exercised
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
                    "target_tests": targets,
                    "exercised": was_exercised,
                    "detected": detected,
                }
            ),
            flush=True,
        )
        if not detected:
            missed.append(name)
    if missed:
        raise SystemExit("Missed or invalid new-payee faults: " + ", ".join(missed))


if __name__ == "__main__":
    main()
