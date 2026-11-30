# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Independent no-replay, authorization, compatibility and lifecycle requirements."""

from __future__ import annotations

import copy
import json
import socket
import unittest
from contextlib import contextmanager, ExitStack
from datetime import date, timedelta
from unittest.mock import Mock, patch

from budget_tools import scheduled, scheduled_workflow as workflow, transaction_workflow, planning
from budget_tools.api import ApiError
from budget_tools.state import StateError, _review_digest
from budget_tools.errors import CliError
from tests.test_scheduled_contract import ScheduleFixture, EXPECTED


class ScheduledSafetyTests(ScheduleFixture, unittest.TestCase):
    def execute(self, draft, **options):
        return workflow.execute(
            self.store, draft, client_factory=lambda: self.client, confirm=draft, **options
        )

    def test_confirmation_terms_and_expiry_precede_client_creation(self):
        d = self.draft()
        factory = Mock(side_effect=AssertionError("client created before authorization"))
        with self.assertRaises(ValueError):
            workflow.execute(self.store, d, client_factory=factory, confirm="wrong")
        with patch.object(workflow, "now", return_value=workflow.now() + timedelta(hours=25)):
            with self.assertRaises(ValueError):
                workflow.execute(self.store, d, client_factory=factory, confirm=d)
        self.store.save_config({})
        with self.assertRaises(StateError):
            workflow.execute(self.store, d, client_factory=factory, confirm=d)
        factory.assert_not_called()
        self.assertFalse(self.server.writes)

    def test_each_sealed_field_tamper_blocks_before_api(self):
        d = self.draft()
        p = self.store.draft_path(d)
        original = p.read_text()
        for field, value in [
            ("payload", dict(EXPECTED, memo="tampered")),
            ("operation", "scheduled_delete"),
            ("proposal", {"schema_version": 1, "schedule_id": "other"}),
            ("plan_id", "other-plan"),
        ]:
            item = json.loads(original)
            item[field] = value
            p.write_text(json.dumps(item))
            p.chmod(0o600)
            factory = Mock()
            with self.assertRaises(StateError):
                workflow.execute(self.store, d, client_factory=factory, confirm=d)
            factory.assert_not_called()
        p.write_text(original)

    def test_stale_next_date_and_material_changes_prevent_all_writes(self):
        for field, value in [
            ("date_next", "2001-03-01"),
            ("frequency", "weekly"),
            ("amount", -56780),
            ("memo", "External change"),
            ("category_id", "category-b"),
            ("account_id", "account-b"),
            ("flag_color", "blue"),
            ("payee_id", None),
            ("date_first", "2000-11-01"),
        ]:
            original = copy.deepcopy(self.server.records["schedule-a"])
            d = self.draft()
            self.server.records["schedule-a"][field] = value
            result = self.apply(d)
            self.assertEqual(result[0], 1, (field, result))
            self.assertFalse(self.server.writes, field)
            self.server.records["schedule-a"] = original

    def test_selected_plan_change_and_new_payee_appearance_stop_write(self):
        d = self.draft()
        c = self.store.load_config()
        c["plan_id"] = "plan-b"
        self.store.save_config(c)
        self.assertEqual(self.apply(d)[0], 1)
        self.assertFalse(self.server.writes)
        c["plan_id"] = "plan-a"
        self.store.save_config(c)
        d = self.draft("draft-update", "schedule-a", "--new-payee", "Example Future Payee")
        self.server.payees.append({"id": "payee-b", "name": "Example Future Payee"})
        self.assertEqual(self.apply(d)[0], 1)
        self.assertFalse(self.server.writes)

    def test_readback_exact_values_and_shape_are_independently_verified(self):
        for field, value in [
            ("category_id", "category-b"),
            ("memo", "Incorrect"),
            ("amount", -12350),
            ("frequency", "weekly"),
            ("date_next", "2001-04-01"),
            ("date_first", "2001-02-01"),
            ("account_id", "account-b"),
            ("payee_id", None),
            ("flag_color", "red"),
            ("subtransactions", [{"amount": -12340}]),
            ("transfer_account_id", "account-b"),
        ]:
            self.server.records["schedule-a"].update(copy.deepcopy(self.original_record()))
            d = self.draft()
            self.server.after_write = lambda record, f=field, v=value: record.update({f: v})
            result = self.apply(d)
            self.assertEqual(result[0], 1, (field, result))
            self.assertEqual(self.store.load_draft(d)["status"], "verification_failed", field)
        self.assertEqual(len(self.server.writes), 11)

    @staticmethod
    def original_record():
        from tests.test_scheduled_contract import ScheduleServer

        return ScheduleServer().records["schedule-a"]

    def test_lost_create_response_never_replays_or_guesses_id(self):
        d = self.draft("draft-create")
        self.server.after_write = lambda record: (_ for _ in ()).throw(socket.timeout())
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(self.store.load_draft(d)["status"], "uncertain")
        self.server.after_write = None
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(self.command("drafts", "reconcile", d)[0], 1)
        self.assertEqual(self.command("scheduled-transactions", "cancel-draft", d)[0], 1)
        self.assertEqual(len(self.server.writes), 1)
        # Even an explicit duplicate reason cannot bypass an unresolved create.
        self.assertEqual(
            self.command(
                "scheduled-transactions",
                "draft-create",
                "--account",
                "account-a",
                "--date",
                "2001-06-01",
                "--frequency",
                "monthly",
                "--inflow",
                "99",
                "--category",
                "category-a",
                "--payee",
                "payee-a",
                "--duplicate-reason",
                "Different proposed amount",
            )[0],
            1,
        )

    def test_known_id_readback_failure_recovers_with_gets_only(self):
        d = self.draft("draft-create")
        self.server.fail_reads = True
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(self.store.load_draft(d)["status"], "verification_pending")
        self.server.fail_reads = False
        before = len(self.server.writes)
        result = self.command("drafts", "reconcile", d)
        self.assertEqual(result[0], 0, result[2])
        self.assertEqual(len(self.server.writes), before)
        self.assertEqual(self.apply(d)[0], 1)

    def test_malformed_success_keeps_uncertainty_and_no_retry(self):
        d = self.draft()
        self.server.bad_success = True
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(self.store.load_draft(d)["status"], "uncertain")
        self.server.bad_success = False
        self.assertEqual(self.command("drafts", "reconcile", d)[0], 0)
        self.assertEqual(len(self.server.writes), 1)

    def test_wrong_created_id_blocks_readback(self):
        d = self.draft("draft-create")
        original = self.client.create_scheduled_transaction

        def wrong(*args):
            response = original(*args)
            return dict(response, id="nonexistent-id")

        with patch.object(self.client, "create_scheduled_transaction", side_effect=wrong):
            result = self.apply(d)
        self.assertEqual(result[0], 1)
        self.assertNotEqual(self.store.load_draft(d)["status"], "applied")
        self.assertEqual(len(self.server.writes), 1)

    def test_new_payee_wrong_name_blocks_verification(self):
        d = self.draft("draft-update", "schedule-a", "--new-payee", "Example Confirmed Name")
        self.server.after_write = lambda r: r.update(payee_name="Different Name")
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(self.store.load_draft(d)["status"], "verification_failed")

    def test_delete_404_requires_account_visibility_and_no_replay(self):
        d = self.draft("draft-delete")
        self.server.after_write = lambda r: setattr(self.server, "scope_missing", True)
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(self.store.load_draft(d)["status"], "verification_pending")
        self.assertEqual(self.command("drafts", "reconcile", d)[0], 1)
        self.server.scope_missing = False
        self.assertEqual(self.command("drafts", "reconcile", d)[0], 0)
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(len(self.server.writes), 1)

    def test_missing_one_time_or_advanced_recurring_is_not_recreated(self):
        d = self.draft("draft-create")
        self.assertEqual(self.apply(d)[0], 0)
        self.server.records["created-1"]["date_next"] = "2001-04-01"
        self.assertEqual(self.command("drafts", "reconcile", d)[0], 1)
        self.server.records.pop("created-1")
        self.assertEqual(self.command("drafts", "reconcile", d)[0], 1)
        self.assertEqual(len(self.server.writes), 1)

    def test_definite_rejection_and_server_failure_are_not_retried(self):
        for error, status in [
            (400, "failed"),
            (401, "failed"),
            (403, "failed"),
            (500, "uncertain"),
            (503, "uncertain"),
        ]:
            d = self.draft()
            self.server.error = error
            self.assertEqual(self.apply(d)[0], 1)
            self.assertEqual(self.store.load_draft(d)["status"], status)
            self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(len(self.server.writes), 5)

    def test_429_revalidation_and_rate_capacity_wait(self):
        d = self.draft()

        class Limiter:
            def __init__(inner):
                inner.wait = False

            def acquire(inner):
                if inner.wait:
                    inner.wait = False
                    self.server.records["schedule-a"]["date_next"] = "2001-03-01"
                    return True
                return False

            def observe(inner, status, headers):
                inner.wait = status == 429

        self.client._rate_limiter = Limiter()
        self.server.error = 429
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(len(self.server.writes), 1)  # only the definite rejected send
        self.assertEqual(self.server.records["schedule-a"]["memo"], "Fictional service")

    def test_capacity_wait_expiry_and_future_date_are_rechecked(self):
        for change in ("expiry", "date"):
            d = self.draft()
            with ExitStack() as stack:

                class Limiter:
                    done = False

                    def acquire(inner):
                        if inner.done or self.client._write_guard is None:
                            return False
                        inner.done = True
                        if change == "expiry":
                            stack.enter_context(
                                patch.object(
                                    workflow,
                                    "now",
                                    return_value=workflow.now() + timedelta(hours=25),
                                )
                            )
                        else:
                            stack.enter_context(
                                patch.object(scheduled, "utc_today", return_value=date(2001, 2, 1))
                            )
                        return True

                    def observe(inner, status, headers):
                        pass

                self.client._rate_limiter = Limiter()
                self.assertEqual(self.apply(d)[0], 1)
                self.assertFalse(self.server.writes)

    def test_two_drafts_and_pending_creates_recheck_under_plan_lock(self):
        first = self.draft()
        second = self.draft()
        self.assertEqual(self.apply(first)[0], 0)
        self.assertEqual(self.apply(second)[0], 1)
        self.assertEqual(len(self.server.writes), 1)
        self.server.records = {}
        args = (
            "draft-create",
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
        )
        a = self.draft(*args)
        b = self.draft(*args)
        self.assertEqual(self.apply(a)[0], 0)
        self.assertEqual(self.apply(b)[0], 1)
        self.assertEqual(len(self.server.writes), 2)

    def test_duplicate_intent_is_reviewed_and_candidate_changes_stop_apply(self):
        args = (
            "scheduled-transactions",
            "draft-create",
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
        )
        self.assertEqual(self.command(*args)[0], 1)
        code, result, error = self.command(
            *args, "--duplicate-reason", "Separate fictional contract"
        )
        self.assertEqual(code, 0, error)
        self.assertEqual(
            result["schedule_review"]["intent"]["duplicate_candidates"], ["schedule-a"]
        )
        self.server.records["schedule-b"] = dict(self.server.records["schedule-a"], id="schedule-b")
        self.assertEqual(self.apply(result["id"])[0], 1)
        self.assertFalse(self.server.writes)

    def test_write_started_persisted_and_locks_held_before_send(self):
        d = self.draft()
        held = []
        original = self.store.exclusive_lock

        @contextmanager
        def tracked(scope):
            with original(scope):
                held.append(scope)
                try:
                    yield
                finally:
                    held.pop()

        def inspect(record):
            current = self.store.load_draft(d)
            self.assertEqual(current["status"], "applying")
            self.assertTrue(current["write_may_have_occurred"])
            self.assertEqual(held, ["draft:" + d, "scheduled-plan:plan-a"])

        self.server.after_write = inspect
        with patch.object(self.store, "exclusive_lock", side_effect=tracked):
            self.assertEqual(self.apply(d)[0], 0)

    def test_pre_send_persistence_failure_sends_nothing(self):
        d = self.draft()
        original = self.store.save_draft

        def fail(item):
            if item["status"] in {"applying", "uncertain"}:
                raise OSError("Fictional disk error")
            original(item)

        with patch.object(self.store, "save_draft", side_effect=fail):
            self.assertEqual(self.apply(d)[0], 1)
        self.assertFalse(self.server.writes)

    def test_interrupt_after_server_mutation_can_only_reconcile(self):
        d = self.draft()
        self.server.after_write = lambda r: (_ for _ in ()).throw(KeyboardInterrupt())
        self.assertEqual(self.apply(d)[0], 130)
        self.assertEqual(self.store.load_draft(d)["status"], "uncertain")
        self.server.after_write = None
        self.assertEqual(self.command("drafts", "reconcile", d)[0], 0)
        self.assertEqual(len(self.server.writes), 1)

    def test_schedule_and_posted_library_routes_reject_each_others_drafts(self):
        d = self.draft()
        factory = Mock()
        with self.assertRaises(ValueError):
            workflow.execute(self.store, d, client_factory=factory, command="resume", confirm=d)
        with self.assertRaises(CliError):
            transaction_workflow.execute(self.store, d, client_factory=factory, confirm=d)
        factory.assert_not_called()
        item = self.store.load_draft(d)
        item.pop("review_digest")
        item["id"] = "11111111-1111-1111-1111-111111111111"
        item["workflow"] = "generic"
        item["operation"] = "update"
        self.store.save_draft(item)
        with self.assertRaises(ValueError):
            workflow.execute(self.store, item["id"], client_factory=factory, confirm=item["id"])
        factory.assert_not_called()

    def test_unknown_schema_fails_closed_and_legacy_seal_algorithm_unchanged(self):
        d = self.draft()
        item = self.store.load_draft(d)
        item.pop("review_digest")
        item["id"] = "22222222-2222-2222-2222-222222222222"
        item["proposal"]["schema_version"] = 2
        self.store.save_draft(item)
        self.assertEqual(self.apply(item["id"])[0], 1)
        self.assertFalse(self.server.writes)
        # Independently pinned pre-feature serialization; no schedule-specific fields are added globally.
        legacy = {
            "id": "00000000-0000-0000-0000-000000000000",
            "operation": "update",
            "workflow": "generic",
            "created_at": "2001-01-01T00:00:00+00:00",
            "plan_id": "plan-a",
            "transaction_id": "posted_2001-01-01",
            "payload": {"memo": "Fictional legacy memo"},
        }
        import hashlib

        fields = (
            "id",
            "operation",
            "workflow",
            "created_at",
            "plan_id",
            "payload",
            "proposal",
            "before_fingerprint",
            "before_invariants",
            "before_summary",
            "before_detail",
            "changes",
            "summary",
            "transaction_id",
        )
        independent = {k: legacy.get(k) for k in fields}
        expected = hashlib.sha256(
            json.dumps(independent, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
        self.assertEqual(_review_digest(legacy), expected)
        legacy["review_digest"] = expected
        legacy["status"] = "pending"
        self.store.save_draft(legacy)
        self.assertEqual(self.store.load_draft(legacy["id"])["review_digest"], expected)

    def test_cli_tampered_seal_stops_every_request(self):
        d = self.draft()
        path = self.store.draft_path(d)
        item = json.loads(path.read_text())
        item["payload"]["memo"] = "Tampered fictional memo"
        path.write_text(json.dumps(item))
        before = len(self.server.requests)
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(len(self.server.requests), before)
        self.assertFalse(self.server.writes)

    def test_uncertain_new_payee_update_recovers_identity_by_independent_gets(self):
        d = self.draft(
            "draft-update", "schedule-a", "--new-payee", "Example Confirmed Recovery Payee"
        )
        self.server.after_write = lambda record: (_ for _ in ()).throw(socket.timeout())
        self.assertEqual(self.apply(d)[0], 1)
        self.server.after_write = None
        result = self.command("drafts", "reconcile", d)
        self.assertEqual(result[0], 0, result[2])
        self.assertEqual(self.store.load_draft(d)["result_payee_id"], "created-payee")
        self.assertEqual(len(self.server.writes), 1)
        self.assertTrue(
            any(
                path.endswith("/payees")
                for method, path, payload in self.server.requests
                if method == "GET"
            )
        )

    def test_late_plan_change_before_transport_prevents_send(self):
        d = self.draft()

        class Limiter:
            def acquire(inner):
                if self.client._write_guard is not None:
                    config = self.store.load_config()
                    config["plan_id"] = "plan-b"
                    self.store.save_config(config)
                return False

            def observe(inner, status, headers):
                pass

        self.client._rate_limiter = Limiter()
        self.assertEqual(self.apply(d)[0], 1)
        self.assertFalse(self.server.writes)
