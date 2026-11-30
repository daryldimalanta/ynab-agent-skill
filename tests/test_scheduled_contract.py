# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Independent fictional scheduled endpoint contract; no production oracles."""

from __future__ import annotations

import copy
import io
import json
import socket
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from budget_tools import scheduled, scheduled_workflow as workflow
from budget_tools.api import YnabClient
from budget_tools.cli import main
from budget_tools.state import StateStore, TERMS_VERSION, _review_digest

FREQUENCIES = (
    "never",
    "daily",
    "weekly",
    "everyOtherWeek",
    "twiceAMonth",
    "every4Weeks",
    "monthly",
    "everyOtherMonth",
    "every3Months",
    "every4Months",
    "twiceAYear",
    "yearly",
    "everyOtherYear",
)
EXPECTED = {
    "account_id": "account-a",
    "date": "2001-02-01",
    "frequency": "monthly",
    "amount": -12340,
    "payee_id": "payee-a",
    "category_id": "category-a",
    "memo": "Fictional service",
    "flag_color": None,
}


class ScheduleServer:
    def __init__(self):
        self.records = {
            "schedule-a": {
                "id": "schedule-a",
                "account_id": "account-a",
                "account_name": "Example Account A",
                "date_first": "2000-12-01",
                "date_next": "2001-02-01",
                "frequency": "monthly",
                "amount": -12340,
                "payee_id": "payee-a",
                "payee_name": "Example Payee A",
                "category_id": "category-a",
                "category_name": "Example Category A",
                "memo": "Fictional service",
                "flag_color": None,
                "transfer_account_id": None,
                "deleted": False,
                "subtransactions": [],
            }
        }
        self.accounts = [
            {"id": "account-a", "name": "Example Account A", "closed": False, "deleted": False},
            {"id": "account-b", "name": "Example Account B", "closed": False, "deleted": False},
        ]
        self.payees = [{"id": "payee-a", "name": "Example Payee A", "deleted": False}]
        self.groups = [
            {
                "name": "Example Group A",
                "categories": [
                    {"id": "category-a", "name": "Example Category A"},
                    {"id": "category-b", "name": "Example Category B"},
                ],
            }
        ]
        self.requests = []
        self.error = None
        self.after_write = None
        self.fail_reads = False
        self.bad_success = False
        self.scope_missing = False
        self.next_id = 1

    @property
    def writes(self):
        return [r for r in self.requests if r[0] != "GET"]

    def transport(self, method, url, headers, body, timeout):
        u = urlsplit(url)
        payload = json.loads(body) if body else None
        self.requests.append((method, u.path, payload))
        prefix = "/v1/plans/plan-a"
        root = prefix + "/scheduled_transactions"

        def response(value, status=200):
            return status, json.dumps({"data": value}).encode()

        if method == "GET":
            if self.fail_reads and self.writes:
                return 503, b"{}"
            if u.path == prefix + "/accounts":
                return (404, b"{}") if self.scope_missing else response({"accounts": self.accounts})
            if u.path == prefix + "/payees":
                return response({"payees": self.payees})
            if u.path == prefix + "/categories":
                return response({"category_groups": self.groups})
            if u.path == prefix + "/settings":
                return response({"settings": {"currency_format": {"decimal_digits": 2}}})
            if u.path == root:
                assert not u.query, "unsupported server-side filters"
                return response(
                    {
                        "scheduled_transactions": [
                            r for r in self.records.values() if not r["deleted"]
                        ],
                        "server_knowledge": 1,
                    }
                )
            if u.path.startswith(root + "/"):
                r = self.records.get(u.path[len(root) + 1 :])
                if r is None or r["deleted"]:
                    return 404, b"{}"
                return response({"scheduled_transaction": r})
            return 404, b"{}"
        if not (u.path == root or u.path.startswith(root + "/")):
            return 400, b"{}"
        if self.error:
            e = self.error
            self.error = None
            if isinstance(e, BaseException):
                raise e
            return e, b'{"error":{"name":"fictional_rejection"}}'
        if method in {"POST", "PUT"}:
            if not isinstance(payload, dict) or set(payload) != {"scheduled_transaction"}:
                return 400, b"{}"
            fields = payload["scheduled_transaction"]
            if not {"account_id", "date"} <= set(fields):
                return 400, b"{}"
            if not set(fields) <= {
                "account_id",
                "date",
                "frequency",
                "amount",
                "payee_id",
                "payee_name",
                "category_id",
                "memo",
                "flag_color",
            }:
                return 400, b"{}"
            if method == "POST":
                sid = "created-" + str(self.next_id)
                self.next_id += 1
                r = {
                    "id": sid,
                    "date_first": fields["date"],
                    "deleted": False,
                    "subtransactions": [],
                    "transfer_account_id": None,
                    "account_name": "Example Account A",
                    "category_name": "Example Category A",
                }
                self.records[sid] = r
            else:
                sid = u.path[len(root) + 1 :]
                r = self.records[sid]
            r.update({k: v for k, v in fields.items() if k != "date"})
            r["date_next"] = fields["date"]
            if fields.get("payee_name"):
                r["payee_id"] = "created-payee"
                r["payee_name"] = fields["payee_name"]
                self.payees.append({"id": "created-payee", "name": fields["payee_name"]})
            else:
                r["payee_name"] = next(
                    (p["name"] for p in self.payees if p["id"] == r.get("payee_id")), None
                )
        else:
            assert method == "DELETE"
            r = self.records[u.path[len(root) + 1 :]]
            r["deleted"] = True
        if self.after_write:
            self.after_write(r)
        if self.bad_success:
            return 200, b"{}"
        return response({"scheduled_transaction": r}, 201 if method == "POST" else 200)


class ScheduleFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.patches = [
            patch("budget_tools.state.assert_local_storage"),
            patch("budget_tools.scheduled.utc_today", return_value=date(2001, 1, 1)),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.store = StateStore(Path(self.temp.name) / "state")
        self.store.save_config({"terms_acknowledged_version": TERMS_VERSION, "plan_id": "plan-a"})
        self.server = ScheduleServer()
        self.client = YnabClient("synthetic-token", transport=self.server.transport)

    def command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch("budget_tools.utils._client", return_value=self.client),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = main(list(args), store=self.store)
        return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()

    def draft(self, action="draft-update", *args):
        if action == "draft-create":
            options = [
                "--account",
                "account-a",
                "--date",
                "2001-03-01",
                "--frequency",
                "monthly",
                "--outflow",
                "12.34",
                "--category",
                "category-a",
                "--payee",
                "payee-a",
                "--duplicate-reason",
                "Independent fictional new schedule requested",
            ]
        elif action == "draft-delete":
            options = ["schedule-a", "--account", "account-a", "--reason", "Fictional cancellation"]
        else:
            options = ["schedule-a", "--memo", "Changed fictional memo"]
        code, result, error = self.command("scheduled-transactions", action, *(args or options))
        self.assertEqual(code, 0, error)
        return result["id"]

    def apply(self, draft):
        return self.command("drafts", "apply", draft, "--confirm", draft)


class ScheduledContractTests(ScheduleFixture, unittest.TestCase):
    def test_reads_keep_split_details_and_never_fetch_each_parent(self):
        r = self.server.records["schedule-a"]
        r["subtransactions"] = [{"id": "line-a", "amount": -12340, "memo": "Line context"}]
        code, out, error = self.command(
            "scheduled-transactions",
            "list",
            "--since",
            "2001-02-01",
            "--until",
            "2001-02-01",
            "--limit",
            "1",
        )
        self.assertEqual(code, 0, error)
        self.assertEqual(out["candidate_count"], 1)
        self.assertEqual(out["scheduled_transactions"][0]["subtransactions"], r["subtransactions"])
        self.assertEqual(
            [x[1] for x in self.server.requests], ["/v1/plans/plan-a/scheduled_transactions"]
        )
        self.assertFalse(self.server.writes)
        self.assertEqual(
            self.command("scheduled-transactions", "get", "schedule-a")[1]["date_first"],
            "2000-12-01",
        )

    def test_list_filter_limit_and_empty(self):
        r = copy.deepcopy(self.server.records["schedule-a"])
        r["id"] = "schedule-b"
        r["date_next"] = "2001-03-01"
        self.server.records[r["id"]] = r
        out = self.command("scheduled-transactions", "list", "--limit", "1")[1]
        self.assertEqual(out["candidate_count"], 2)
        self.assertTrue(out["truncated"])
        self.assertEqual(
            self.command("scheduled-transactions", "list", "--since", "2002-01-01")[1][
                "candidate_count"
            ],
            0,
        )
        self.assertEqual(
            self.command(
                "scheduled-transactions", "list", "--since", "2002-01-01", "--until", "2001-01-01"
            )[0],
            1,
        )

    def test_exact_update_payload_preserves_every_unmodified_field(self):
        d = self.draft()
        self.assertFalse(self.server.writes)
        result = self.apply(d)
        self.assertEqual(result[0], 0, result[2])
        expected = dict(EXPECTED, memo="Changed fictional memo")
        self.assertEqual(
            self.server.writes,
            [
                (
                    "PUT",
                    "/v1/plans/plan-a/scheduled_transactions/schedule-a",
                    {"scheduled_transaction": expected},
                )
            ],
        )
        self.assertEqual(result[1]["status"], "applied")
        self.assertEqual(self.server.records["schedule-a"]["date_first"], "2000-12-01")
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(len(self.server.writes), 1)

    def test_create_all_frequencies_exact_amount_and_no_posted_writes(self):
        self.server.records = {}
        for i, frequency in enumerate(FREQUENCIES):
            with self.subTest(frequency=frequency):
                d = self.draft(
                    "draft-create",
                    "--account",
                    "account-a",
                    "--date",
                    f"2001-03-{i + 1:02}",
                    "--frequency",
                    frequency,
                    "--inflow",
                    "12.34",
                    "--category",
                    "category-a",
                    "--payee",
                    "payee-a",
                    "--duplicate-reason",
                    "Separate frequency contract examples",
                )
                result = self.apply(d)
                self.assertEqual(result[0], 0, result[2])
                self.assertEqual(
                    self.server.writes[-1][2]["scheduled_transaction"]["frequency"], frequency
                )
                self.assertEqual(
                    self.server.writes[-1][2]["scheduled_transaction"]["amount"], 12340
                )
        self.assertEqual(len(self.server.writes), 13)

    def test_created_id_is_progress_and_seal_stays_unchanged(self):
        d = self.draft("draft-create")
        before = self.store.load_draft(d)
        self.assertEqual(self.apply(d)[0], 0)
        after = self.store.load_draft(d)
        self.assertEqual(after["review_digest"], before["review_digest"])
        self.assertEqual(after["result_id"], "created-1")
        self.assertNotIn("transaction_id", after)

    def test_new_payee_name_and_explicit_clear_fields(self):
        d = self.draft(
            "draft-update",
            "schedule-a",
            "--new-payee",
            "Example Newly Confirmed Payee",
            "--clear-memo",
            "--uncategorized",
            "--clear-flag",
        )
        result = self.apply(d)
        self.assertEqual(result[0], 0, result[2])
        self.assertEqual(result[1]["readback"]["payee_id"], "created-payee")
        payload = self.server.writes[-1][2]["scheduled_transaction"]
        self.assertIsNone(payload["memo"])
        self.assertIsNone(payload["category_id"])
        self.assertIsNone(payload["payee_id"])
        self.assertEqual(payload["payee_name"], "Example Newly Confirmed Payee")

    def test_zero_placeholder_is_explicit(self):
        d = self.draft(
            "draft-create",
            "--account",
            "account-a",
            "--date",
            "2001-03-01",
            "--frequency",
            "never",
            "--outflow",
            "0",
            "--uncategorized",
            "--no-payee",
        )
        self.assertEqual(self.apply(d)[0], 0)
        self.assertEqual(self.server.writes[0][2]["scheduled_transaction"]["amount"], 0)

    def test_delete_and_recreate_require_new_draft_and_date(self):
        d = self.draft("draft-delete")
        result = self.apply(d)
        self.assertEqual(result[0], 0, result[2])
        self.assertEqual(self.server.writes[0][0], "DELETE")
        code, out, error = self.command(
            "scheduled-transactions", "draft-recreate", d, "--date", "2001-05-01"
        )
        self.assertEqual(code, 0, error)
        self.assertEqual(len(self.server.writes), 1)
        recreated = self.apply(out["id"])
        self.assertEqual(recreated[0], 0, recreated[2])
        self.assertEqual(self.server.writes[-1][2]["scheduled_transaction"]["date"], "2001-05-01")
        self.assertEqual(
            self.command("scheduled-transactions", "draft-recreate", d, "--date", "2001-05-01")[0],
            1,
        )

    def test_cancel_only_never_attempted_and_resume_unsupported(self):
        d = self.draft()
        self.assertEqual(self.command("scheduled-transactions", "cancel-draft", d)[0], 0)
        self.assertEqual(self.apply(d)[0], 1)
        self.assertFalse(self.server.writes)
        self.assertEqual(self.command("drafts", "resume", d, "--confirm", d)[0], 1)

    def test_exact_account_payee_category_and_date_changes(self):
        d = self.draft(
            "draft-update",
            "schedule-a",
            "--account",
            "account-b",
            "--date",
            "2001-04-30",
            "--frequency",
            "twiceAMonth",
            "--category",
            "category-b",
            "--inflow",
            "1.23",
            "--flag",
            "blue",
        )
        result = self.apply(d)
        self.assertEqual(result[0], 0, result[2])
        p = self.server.writes[-1][2]["scheduled_transaction"]
        self.assertEqual(
            (
                p["account_id"],
                p["date"],
                p["frequency"],
                p["category_id"],
                p["amount"],
                p["flag_color"],
            ),
            ("account-b", "2001-04-30", "twiceAMonth", "category-b", 1230, "blue"),
        )

    def test_dates_amounts_limits_and_schema_reject_without_write(self):
        for changes in (
            {"date": "2001-01-01"},
            {"date": "2000-12-31"},
            {"date": "2006-01-02"},
            {"date": "2001-2-1"},
            {"amount": True},
            {"amount": 1.2},
            {"amount": 1},
            {"memo": "x" * 501},
            {"frequency": "paused"},
            {"approved": True},
            {"flag_color": "invalid"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    scheduled.create_draft(
                        self.client, self.store, "create", dict(EXPECTED, **changes)
                    )
        self.assertFalse(self.server.writes)
        self.assertEqual(scheduled.future_date("2006-01-01"), "2006-01-01")
        with patch("budget_tools.scheduled.utc_today", return_value=date(2000, 2, 29)):
            self.assertEqual(scheduled.future_date("2005-02-28"), "2005-02-28")
            with self.assertRaises(ValueError):
                scheduled.future_date("2005-03-01")

    def test_split_transfer_and_inactive_resources_rejected(self):
        for changes in (
            {"subtransactions": [{"amount": -12340}]},
            {"transfer_account_id": "account-b"},
            {"deleted": True},
        ):
            self.server.records["schedule-a"].update(changes)
            self.assertEqual(
                self.command("scheduled-transactions", "draft-update", "schedule-a", "--memo", "x")[
                    0
                ],
                1,
            )
            self.server.records["schedule-a"].update(
                subtransactions=[], transfer_account_id=None, deleted=False
            )
        self.server.accounts[0]["closed"] = True
        self.assertEqual(
            self.command("scheduled-transactions", "draft-update", "schedule-a", "--memo", "x")[0],
            1,
        )
        self.assertFalse(self.server.writes)

    def test_payee_schedule_limit_distinct_from_ordinary_limit(self):
        for name in ("X" * 201, " padded ", "Transfer: Example Account"):
            self.assertEqual(
                self.command(
                    "scheduled-transactions", "draft-update", "schedule-a", "--new-payee", name
                )[0],
                1,
            )
        self.assertFalse(self.server.writes)

    def test_ids_missing_and_malformed_responses_do_not_fallback(self):
        self.assertEqual(self.command("scheduled-transactions", "get", "../schedule-a")[0], 1)
        self.assertEqual(
            self.command("scheduled-transactions", "get", "schedule-a_2001-02-01")[0], 1
        )
        self.assertTrue(all("/transactions/" not in x[1] for x in self.server.requests))
        with patch.object(
            self.client, "request", return_value={"data": {"scheduled_transactions": [{}]}}
        ):
            self.assertEqual(self.command("scheduled-transactions", "list")[0], 1)
        self.assertFalse(self.server.writes)

    def test_flag_only_update_preserves_full_memo_category_and_recurrence(self):
        d = self.draft("draft-update", "schedule-a", "--flag", "blue")
        result = self.apply(d)
        self.assertEqual(result[0], 0, result[2])
        self.assertEqual(
            self.server.writes,
            [
                (
                    "PUT",
                    "/v1/plans/plan-a/scheduled_transactions/schedule-a",
                    {"scheduled_transaction": dict(EXPECTED, flag_color="blue")},
                )
            ],
        )

    def test_schedule_payee_memo_boundaries_and_account_filter(self):
        self.assertEqual(
            self.command("scheduled-transactions", "list", "--account", "account-b")[1][
                "candidate_count"
            ],
            0,
        )
        d = self.draft("draft-update", "schedule-a", "--new-payee", "X" * 200, "--memo", "M" * 500)
        result = self.apply(d)
        self.assertEqual(result[0], 0, result[2])
        self.assertEqual(result[1]["readback"]["memo"], "M" * 500)

    def test_transfer_payee_and_hidden_payment_categories_rejected(self):
        self.server.accounts[1]["transfer_payee_id"] = "payee-a"
        self.assertEqual(
            self.command("scheduled-transactions", "draft-update", "schedule-a", "--memo", "x")[0],
            1,
        )
        self.server.accounts[1].pop("transfer_payee_id")
        self.server.groups[0]["hidden"] = True
        self.assertEqual(
            self.command("scheduled-transactions", "draft-update", "schedule-a", "--memo", "x")[0],
            1,
        )
        self.server.groups[0]["hidden"] = False
        self.server.groups[0]["name"] = "Credit Card Payments"
        self.assertEqual(
            self.command("scheduled-transactions", "draft-update", "schedule-a", "--memo", "x")[0],
            1,
        )
        self.assertFalse(self.server.writes)
