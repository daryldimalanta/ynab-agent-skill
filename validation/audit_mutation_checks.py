# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta

"""Bounded test-effectiveness experiment; mutates functions in memory only.

Run from the workspace: python3 -m validation.audit_mutation_checks
No production file changes, personal data, credentials, or live API calls.
The result is targeted sensitivity evidence, not a general mutation score.
"""
import copy
import io
import json
import re
import unittest
from unittest.mock import patch

from budget_tools import api
from validation.mutation_support import patch_everywhere

BASELINE = ["tests.test_budget_tools", "tests.test_receipts", "tests.test_receipt_creation",
            "validation.test_receipt_workflow_requirements", "validation.test_post_implementation_safety",
            "validation.test_repair_safety"]
ADDED = ["tests.test_receipt_contract_workflow"]


def run(names):
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    failures = result.failures
    failed_tests = list(
        dict.fromkeys(getattr(case, "test_case", case).id() for case, _ in failures)
    )
    return {
        "tests": result.testsRun,
        "detected": bool(failures) and not result.errors and not result.skipped,
        "failure_count": len(failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "failed_tests": failed_tests,
        "first_failure": failed_tests[0] if failed_tests else None,
    }


def request_fault(kind, exercised):
    original = api.YnabClient.request

    def broken(self, method, path, *, params=None, body=None):
        params, body = copy.deepcopy(params), copy.deepcopy(body)
        if kind == "drop_until_date" and params and "until_date" in params:
            exercised.append(True)
            params.pop("until_date", None)
        if kind == "lose_account_scope":
            rewritten = re.sub(r"/accounts/[^/]+/transactions$", "/transactions", path)
            if rewritten != path:
                exercised.append(True)
                path = rewritten
        if kind == "wrong_write_wrapper" and method in {"POST", "PUT"} and body and "transaction" in body:
            exercised.append(True)
            body = body.get("transaction", body)
        if kind == "drop_split_memos" and body and "transaction" in body:
            for line in body["transaction"].get("subtransactions", []):
                if "memo" in line:
                    exercised.append(True)
                line.pop("memo", None)
        if kind == "drop_parent_marker" and body and "transaction" in body:
            memo = body["transaction"].get("memo")
            suffix = " (Example Marker)"
            if isinstance(memo, str) and memo.endswith(suffix):
                exercised.append(True)
                body["transaction"]["memo"] = memo[: -len(suffix)]
        return original(self, method, path, params=params, body=body)

    return patch.object(api.YnabClient, "request", broken)


def main():
    control = run(BASELINE + ADDED)
    print(json.dumps({"control": control}), flush=True)
    if (
        control["failure_count"]
        or control["errors"]
        or control.get("skipped", 0)
        or not control["tests"]
    ):
        raise SystemExit("Unmodified tests must pass before mutation results can be interpreted")
    invalid = []
    for name in (
        "drop_until_date",
        "lose_account_scope",
        "wrong_write_wrapper",
        "drop_split_memos",
        "drop_parent_marker",
        "skip_expiry",
        "skip_receipt_verification",
    ):
        exercised = []
        if name == "skip_expiry":
            def _skip_expiry(draft):
                exercised.append(True)
                return None

            mutation = patch_everywhere("_check_draft_age", _skip_expiry)
        elif name == "skip_receipt_verification":
            def _skip_verify(*args, **kwargs):
                exercised.append(True)
                return {"verified": True, "mismatches": {}}

            mutation = patch_everywhere("_receipt_verification", _skip_verify)
        else:
            mutation = request_fault(name, exercised)

        with mutation:
            exercised.clear()
            baseline = dict(run(BASELINE))
            baseline["exercised"] = bool(exercised)
            baseline["target_tests"] = list(BASELINE)

            exercised.clear()
            added = dict(run(ADDED))
            added["exercised"] = bool(exercised)
            added["target_tests"] = list(ADDED)

        def _suite_clean(suite_result):
            return (
                bool(suite_result["tests"])
                and suite_result["errors"] == 0
                and suite_result.get("skipped", 0) == 0
                and not (suite_result["failure_count"] > 0 and not suite_result["exercised"])
            )

        baseline["detected"] = (
            _suite_clean(baseline) and baseline["exercised"] and baseline["failure_count"] > 0
        )
        added["detected"] = (
            _suite_clean(added) and added["exercised"] and added["failure_count"] > 0
        )
        combined_exercised = baseline["exercised"] or added["exercised"]
        detected = (
            _suite_clean(baseline)
            and _suite_clean(added)
            and combined_exercised
            and (baseline["detected"] or added["detected"])
        )
        print(
            json.dumps(
                {
                    "fault": name,
                    "baseline_suite": baseline,
                    "added_contract_suite": added,
                    "exercised": combined_exercised,
                    "combined_detected": detected,
                }
            ),
            flush=True,
        )
        if not detected:
            invalid.append(name)
    if invalid:
        raise SystemExit("Missed or invalid general faults: " + ", ".join(invalid))


if __name__ == "__main__":
    main()
