# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Single-category HTTP regressions, entirely fictional and offline."""

import copy
import json
import socket
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from budget_tools import transactions
from budget_tools.api import YnabClient
from budget_tools.state import StateStore, TERMS_VERSION
from tests import test_receipt_contract_workflow as contract
from validation.test_post_implementation_safety import OfflineCase


class RegularServer(contract.ContractServer):
    def __init__(self):
        super().__init__()
        self.corrupt = None
        self.reject_approval = False
        self.lose_write = False
        self.id_only = False
        self.failed_readback = False

    def transport(self, method, url, headers, body, timeout):
        payload = json.loads(body) if body else None
        if method == "POST" and payload and not payload["transaction"].get("subtransactions"):
            assert url == "https://api.ynab.com" + contract.BASE + "/transactions"
            assert set(payload) == {"transaction"}
            changes = payload["transaction"]
            assert changes["category_id"] == contract.FOOD
            assert changes["approved"] is False
            assert "subtransactions" not in changes
            self.calls.append((method, contract.BASE + "/transactions", {}, copy.deepcopy(payload)))
            created = dict(copy.deepcopy(self.records[contract.TX]), **changes)
            created.update(id="new-synthetic-entry", import_id=None, cleared="uncleared")
            self.records[created["id"]] = created
            result = self.response(
                {"transaction_ids": [created["id"]]} if self.id_only else {"transaction": created},
                201,
            )
        elif (
            method == "PUT"
            and payload["transaction"] == {"approved": True}
            and self.reject_approval
        ):
            self.calls.append((method, contract.BASE + "/transactions/" + contract.TX, {}, payload))
            return 400, b'{"error":{"name":"synthetic-rejection"}}'
        else:
            if method == "GET" and self.failed_readback and self.writes():
                self.failed_readback = False
                raise socket.timeout()
            result = super().transport(method, url, headers, body, timeout)
        if method in {"PUT", "POST"} and payload["transaction"] != {"approved": True}:
            target = self.records["new-synthetic-entry" if method == "POST" else contract.TX]
            if self.corrupt:
                self.corrupt(target)
            if self.lose_write:
                raise socket.timeout()
        return result


class SingleCategoryReceiptTests(OfflineCase):
    run_cli = contract.ReceiptContractWorkflow.run_cli
    ok = contract.ReceiptContractWorkflow.ok
    save_proposal = contract.ReceiptContractWorkflow.save_proposal

    def setUp(self):
        super().setUp()
        temporary = tempfile.TemporaryDirectory(dir="/private/tmp")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = StateStore(self.root / "state")
        self.store.save_config(
            {"terms_acknowledged_version": TERMS_VERSION, "plan_id": contract.PLAN}
        )
        self.server = RegularServer()
        self.client = YnabClient("SYNTHETIC-AUDIT-ONLY", transport=self.server.transport)
        self.value = contract.raw_proposal()
        # Different references deliberately resolve to the exact same category ID.
        self.value["allocations"][1]["category"] = contract.FOOD
        self.value["parent_memo"] = "Bread, fruit, less food coupon; soap plus sales tax"
        self.path = self.root / "proposal.json"

    def draft(self):
        self.save_proposal()
        return self.ok(
            "transactions", "draft-receipt-categorize", contract.TX, "--proposal", str(self.path)
        )

    def apply(self, draft):
        return self.ok("drafts", "apply", draft["id"], "--confirm", draft["id"])

    def create(self, *, refund=False):
        return self.ok(*self.create_args(refund=refund))

    def create_args(self, *, refund=False):
        self.value["transaction_id"] = None
        self.save_proposal()
        return (
            "transactions",
            "draft-receipt-create",
            "--account",
            "Example Account B",
            "--payee",
            "Example Shop",
            "--date",
            "2001-02-02",
            "--inflow" if refund else "--outflow",
            "28.80",
            "--proposal",
            str(self.path),
        )

    def test_same_resolved_category_routes_to_regular_and_blocks_explicit_split(self):
        self.save_proposal()
        assessment = self.ok(
            "transactions", "assess-receipt", contract.TX, "--proposal", str(self.path)
        )
        self.assertEqual(assessment["route"], "draft_categorization_available")
        self.assertEqual(assessment["next_command"], "transactions draft-receipt-categorize")
        code, _, error = self.run_cli(
            "transactions", "draft-receipt-split", contract.TX, "--proposal", str(self.path)
        )
        self.assertEqual(code, 1)
        self.assertIn("draft-receipt-categorize", error)
        self.assertEqual(self.server.writes(), [])

    def preserve_proposal(self):
        self.value.update(version=2, preserve_split_structure=True, parent_memo=None)
        self.value["expected"]["amount_milliunits"] = -60000
        self.server.records[contract.TX]["amount"] = -60000
        self.value["receipt"].update(total="60.00", components=[], tenders=[])
        self.value["allocations"] = [
            dict(row, amount=amount, memo=memo, evidence="Synthetic invoice line")
            for row, amount, memo in zip(
                [*self.value["allocations"], self.value["allocations"][0]],
                ["25.00", "20.00", "15.00"],
                ["Service A", "Service B", "Service C"],
                strict=True,
            )
        ]

    def split_draft(self):
        self.save_proposal()
        return self.ok(
            "transactions", "draft-receipt-split", contract.TX, "--proposal", str(self.path)
        )

    def test_preserve_same_category_split_and_verify_before_approval(self):
        self.preserve_proposal()
        self.save_proposal()
        assessment = self.ok(
            "transactions", "assess-receipt", contract.TX, "--proposal", str(self.path)
        )
        self.assertEqual(assessment["route"], "draft_split_available")
        self.assertEqual(assessment["next_command"], "transactions draft-receipt-split")
        self.assertIs(assessment["proposal"]["preserve_split_structure"], True)
        self.assertEqual(
            self.run_cli(
                "transactions",
                "draft-receipt-categorize",
                contract.TX,
                "--proposal",
                str(self.path),
            )[0],
            1,
        )
        draft = self.split_draft()
        self.assertEqual(draft["summary"]["transaction_shape"], "split")
        self.assertEqual(draft["summary"]["category_count"], 1)
        self.assertEqual(draft["summary"]["allocation_count"], 3)
        for section in ("summary", "changes", "receipt_review"):
            self.assertIs(draft[section]["preserve_split_structure"], True)
        self.assertEqual(self.server.writes(), [])
        self.assertEqual(self.apply(draft)["stage"], "verified_approval")
        rows = [
            {"category_id": contract.FOOD, "amount": amount, "memo": memo}
            for amount, memo in [
                (-25000, "Service A"),
                (-20000, "Service B"),
                (-15000, "Service C"),
            ]
        ]
        first, second = self.server.writes()
        self.assertEqual(
            first[3],
            {
                "transaction": {
                    "category_id": None,
                    "memo": "Keep invoice note",
                    "approved": False,
                    "subtransactions": rows,
                }
            },
        )
        self.assertEqual(second[3], {"transaction": {"approved": True}})
        self.assertTrue(
            any(
                call[0] == "GET"
                for call in self.server.calls[
                    self.server.calls.index(first) + 1 : self.server.calls.index(second)
                ]
            )
        )
        persisted = self.server.records[contract.TX]["subtransactions"]
        self.assertCountEqual([{key: row[key] for key in rows[0]} for row in persisted], rows)

    def test_preservation_requires_valid_version_shape_and_evidence(self):
        self.preserve_proposal()
        baseline = copy.deepcopy(self.value)
        for label, change, message in [
            ("old version", lambda v: v.update(version=1), "requires proposal version 2"),
            ("null", lambda v: v.update(preserve_split_structure=None), "true or false"),
            ("integer", lambda v: v.update(preserve_split_structure=1), "true or false"),
            ("string", lambda v: v.update(preserve_split_structure="true"), "true or false"),
            ("array", lambda v: v.update(preserve_split_structure=[]), "true or false"),
            ("object", lambda v: v.update(preserve_split_structure={}), "true or false"),
            (
                "one row",
                lambda v: v.update(allocations=[dict(v["allocations"][0], amount="60.00")]),
                "at least two",
            ),
            (
                "multiple IDs",
                lambda v: v["allocations"][1].update(category=contract.SUPPLIES),
                "one resolved category",
            ),
            ("unbalanced", lambda v: v["allocations"][1].update(amount="10.00"), "reconcile"),
            ("no evidence", lambda v: v["allocations"][1].update(evidence=" "), "non-empty"),
        ]:
            with self.subTest(label=label):
                self.value = copy.deepcopy(baseline)
                change(self.value)
                self.save_proposal()
                code, _, error = self.run_cli(
                    "transactions", "assess-receipt", contract.TX, "--proposal", str(self.path)
                )
                self.assertEqual(code, 1)
                self.assertIn(message, error)
        self.value = baseline
        self.value["preserve_split_structure"] = False
        self.assertEqual(self.draft()["summary"]["transaction_shape"], "regular")
        self.value = baseline
        self.value["preserve_split_structure"] = True
        with patch("budget_tools.transactions._resolve_category", return_value={"id": None}):
            self.save_proposal()
            code, _, error = self.run_cli(
                "transactions", "assess-receipt", contract.TX, "--proposal", str(self.path)
            )
        self.assertEqual(code, 1)
        self.assertIn("one resolved category", error)
        self.assertEqual(self.server.writes(), [])

    def test_preservation_is_unavailable_for_creation_and_protected_targets(self):
        self.preserve_proposal()
        self.save_proposal()
        self.server.records[contract.TX]["approved"] = True
        code, _, error = self.run_cli(
            "transactions", "draft-receipt-split", contract.TX, "--proposal", str(self.path)
        )
        self.assertEqual(code, 1)
        self.assertIn("unapproved", error)
        self.value["expected"]["amount_milliunits"] = -28800
        code, _, error = self.run_cli(*self.create_args())
        self.assertEqual(code, 1)
        self.assertIn("requires an existing transaction", error)
        self.assertEqual(self.server.writes(), [])

    def test_sealed_preservation_requires_matching_intent_and_rows(self):
        self.preserve_proposal()
        original = self.split_draft()
        for change in (
            lambda draft: draft["summary"].pop("preserve_split_structure"),
            lambda draft: draft["changes"].update(preserve_split_structure=False),
            lambda draft: draft["payload"]["subtransactions"][0].update(memo="Different"),
        ):
            stored = self.store.load_draft(original["id"])
            stored.pop("review_digest")
            stored["id"] = str(uuid.uuid4())
            change(stored)
            self.store.save_draft(stored)
            code, _, message = self.run_cli(
                "drafts", "apply", stored["id"], "--confirm", stored["id"]
            )
            self.assertEqual(code, 1)
            self.assertIn("matching reviewed conversion draft", message)
            self.assertEqual(self.server.writes(), [])

    def test_preservation_marker_cannot_be_added_after_sealing(self):
        original = self.draft()
        path = self.store.draft_path(original["id"])
        stored = json.loads(path.read_text())
        for key in ("changes", "summary", "proposal"):
            stored[key]["preserve_split_structure"] = True
        path.write_text(json.dumps(stored))
        code, _, error = self.run_cli(
            "drafts", "apply", original["id"], "--confirm", original["id"]
        )
        self.assertEqual(code, 1)
        self.assertIn("Reviewed draft content changed", error)
        self.assertEqual(self.server.writes(), [])

    def test_balanced_corrupt_preserved_rows_block_approval(self):
        self.preserve_proposal()
        baseline = copy.deepcopy(self.server.records[contract.TX])

        def merge(rows):
            rows[0]["amount"] += rows.pop()["amount"]

        def redistribute(rows):
            rows[0]["amount"] += 1000
            rows[1]["amount"] -= 1000

        def duplicate(rows):
            rows[0]["amount"] -= 15000
            rows.append(copy.deepcopy(rows[-1]))

        for corrupt in (merge, redistribute, duplicate, lambda rows: rows[0].update(memo="Other")):
            with self.subTest(corrupt=corrupt.__name__):
                self.server.corrupt = lambda record: corrupt(record["subtransactions"])
                count = len(self.server.writes())
                result = self.apply(self.split_draft())
                self.assertEqual(result["stage"], "categorization_verification_failed")
                self.assertFalse(self.server.records[contract.TX]["approved"])
                self.assertEqual(len(self.server.writes()), count + 1)
                self.server.records[contract.TX] = copy.deepcopy(baseline)

    def test_preserved_split_recovers_without_replaying_and_checks_row_multiplicity(self):
        self.preserve_proposal()
        self.value["allocations"][1].update(amount="15.00", memo="Service C")
        self.value["allocations"][0]["amount"] = "30.00"
        draft = self.split_draft()
        self.server.lose_write = True
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.server.lose_write = False
        self.assertEqual(len(self.server.writes()), 1)
        self.assertEqual(self.ok("drafts", "reconcile", draft["id"])["status"], "approval_pending")
        self.assertEqual(
            self.ok("drafts", "resume", draft["id"], "--confirm", draft["id"])["stage"],
            "verified_approval",
        )
        self.assertEqual(len(self.server.writes()), 2)
        self.assertEqual(self.server.writes()[1][3], {"transaction": {"approved": True}})

    def test_preserved_existing_split_is_assessed_and_never_rewritten(self):
        self.preserve_proposal()
        first = self.split_draft()
        self.server.records[contract.TX].update(self.store.load_draft(first["id"])["payload"])
        self.assertEqual(
            self.ok("transactions", "assess-receipt", contract.TX, "--proposal", str(self.path))[
                "route"
            ],
            "existing_split_matches",
        )
        self.assertEqual(
            self.run_cli(
                "transactions", "draft-receipt-split", contract.TX, "--proposal", str(self.path)
            )[0],
            1,
        )
        approval = self.ok(
            "transactions", "draft-receipt-approval", contract.TX, "--proposal", str(self.path)
        )
        self.assertEqual(self.apply(approval)["stage"], "verified_approval")
        self.assertEqual(
            [row[3] for row in self.server.writes()], [{"transaction": {"approved": True}}]
        )

    def test_multiple_items_one_category_exact_payload_and_separate_approval(self):
        before = copy.deepcopy(self.server.records[contract.TX])
        draft = self.draft()
        self.assertEqual(draft["summary"]["transaction_shape"], "regular")
        self.assertEqual(draft["summary"]["category_count"], 1)
        self.assertEqual(len(draft["receipt_review"]["allocations"]), 2)
        result = self.apply(draft)
        self.assertEqual(result["stage"], "verified_approval")
        writes = self.server.writes()
        self.assertEqual(
            writes[0][3],
            {
                "transaction": {
                    "category_id": contract.FOOD,
                    "memo": self.value["parent_memo"],
                    "approved": False,
                }
            },
        )
        self.assertEqual(writes[1][3], {"transaction": {"approved": True}})
        current = self.server.records[contract.TX]
        self.assertEqual(current["subtransactions"], [])
        for key in ("id", "date", "amount", "account_id", "payee_id", "import_id", "cleared"):
            self.assertEqual(current[key], before[key])

    def test_one_allocation_is_regular_and_no_approval_intent_stops_after_readback(self):
        self.value["allocations"] = [dict(self.value["allocations"][0], amount="28.80")]
        self.value["approve_after_verification"] = False
        result = self.apply(self.draft())
        self.assertEqual(result["stage"], "verified_categorization")
        self.assertEqual(len(self.server.writes()), 1)
        self.assertFalse(self.server.records[contract.TX]["approved"])
        self.assertEqual(self.server.records[contract.TX]["category_id"], contract.FOOD)
        self.assertEqual(self.server.records[contract.TX]["subtransactions"], [])

    def test_regular_creation_and_refund_keep_exact_amount_without_split_rows(self):
        for refund in (False, True):
            with self.subTest(refund=refund):
                self.value["expected"]["amount_milliunits"] = 28800 if refund else -28800
                result = self.apply(self.create(refund=refund))
                self.assertEqual(result["stage"], "verified_approval")
                saved = self.server.records["new-synthetic-entry"]
                self.assertEqual(saved["amount"], 28800 if refund else -28800)
                self.assertEqual(saved["category_id"], contract.FOOD)
                self.assertEqual(saved["subtransactions"], [])

    def test_memo_preserve_clear_and_exact_500_character_boundary(self):
        for memo, expected in ((None, "Keep invoice note"), ("", ""), ("x" * 500, "x" * 500)):
            with self.subTest(memo_length=len(memo) if memo is not None else None):
                self.server.records[contract.TX].update(approved=False, memo="Keep invoice note")
                self.value["parent_memo"] = memo
                self.apply(self.draft())
                self.assertEqual(self.server.records[contract.TX]["memo"], expected)
        self.server.records[contract.TX]["approved"] = False
        self.value["parent_memo"] = "x" * 501
        self.save_proposal()
        code, _, error = self.run_cli(
            "transactions", "draft-receipt-categorize", contract.TX, "--proposal", str(self.path)
        )
        self.assertEqual(code, 1)
        self.assertIn("500", error)

    def test_wrong_category_or_unexpected_split_blocks_approval(self):
        for corrupt in (
            lambda tx: tx.update(category_id=contract.SUPPLIES),
            lambda tx: tx.update(
                category_id="split-category",
                category_name="Split",
                subtransactions=[
                    {
                        "category_id": contract.FOOD,
                        "amount": -28800,
                        "memo": self.value["parent_memo"],
                    }
                ],
            ),
            lambda tx: tx.update(
                subtransactions=[
                    {"category_id": contract.FOOD, "amount": -28800, "memo": "Unexpected row"}
                ]
            ),
            lambda tx: tx.update(memo="Lost invoice purpose"),
            lambda tx: tx.update(amount=-28810),
        ):
            with self.subTest(corrupt=corrupt):
                draft = self.draft()
                baseline = copy.deepcopy(self.server.records[contract.TX])
                start = len(self.server.writes())
                self.server.corrupt = corrupt
                result = self.apply(draft)
                self.assertEqual(result["stage"], "categorization_verification_failed")
                self.assertFalse(self.server.records[contract.TX]["approved"])
                self.assertEqual(len(self.server.writes()), start + 1)
                self.server.records[contract.TX] = baseline
                self.server.corrupt = None

    def test_approval_failure_resume_only_approves_once_without_recategorizing(self):
        draft = self.draft()
        self.server.reject_approval = True
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.assertEqual(self.ok("drafts", "reconcile", draft["id"])["status"], "approval_pending")
        self.server.reject_approval = False
        self.assertEqual(
            self.ok("drafts", "resume", draft["id"], "--confirm", draft["id"])["stage"],
            "verified_approval",
        )
        self.assertEqual(
            sum("category_id" in row[3]["transaction"] for row in self.server.writes()), 1
        )

    def test_lost_update_response_reconciles_without_replay(self):
        draft = self.draft()
        self.server.lose_write = True
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.server.lose_write = False
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.assertEqual(self.ok("drafts", "reconcile", draft["id"])["status"], "approval_pending")
        self.ok("drafts", "resume", draft["id"], "--confirm", draft["id"])
        self.assertEqual(len(self.server.writes()), 2)

    def test_lost_create_response_never_recreates_or_guesses_id(self):
        draft = self.create()
        self.server.lose_write = True
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.assertEqual(self.run_cli("drafts", "reconcile", draft["id"])[0], 1)
        self.assertEqual(len(self.server.writes()), 1)
        self.assertIsNone(self.store.load_draft(draft["id"])["transaction_id"])

    def test_id_only_create_ack_survives_failed_readback(self):
        draft = self.create()
        self.server.id_only = True
        self.server.failed_readback = True
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.assertEqual(
            self.store.load_draft(draft["id"])["transaction_id"], "new-synthetic-entry"
        )
        self.assertEqual(self.ok("drafts", "reconcile", draft["id"])["status"], "approval_pending")
        self.ok("drafts", "resume", draft["id"], "--confirm", draft["id"])
        self.assertEqual(sum(row[0] == "POST" for row in self.server.writes()), 1)

    def test_changed_state_expiry_confirmation_and_seal_block_writes(self):
        draft = self.draft()
        self.assertEqual(self.run_cli("drafts", "apply", draft["id"], "--confirm", "wrong")[0], 1)
        with patch("budget_tools.transaction_workflow.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(timezone.utc) + timedelta(hours=25)
            self.assertEqual(
                self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
            )
        self.server.records[contract.TX]["memo"] = "Edited externally"
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        path = self.store.draft_path(draft["id"])
        stored = json.loads(path.read_text())
        stored["payload"]["category_id"] = contract.SUPPLIES
        path.write_text(json.dumps(stored))
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.assertEqual(self.server.writes(), [])

    def test_existing_splits_and_approved_records_are_not_collapsed(self):
        self.server.records[contract.TX]["subtransactions"] = [
            {"amount": -28800, "category_id": contract.FOOD, "memo": "Existing split"}
        ]
        self.save_proposal()
        self.assertEqual(
            self.ok("transactions", "assess-receipt", contract.TX, "--proposal", str(self.path))[
                "route"
            ],
            "manual_split_correction_required",
        )
        self.assertEqual(
            self.run_cli(
                "transactions",
                "draft-receipt-categorize",
                contract.TX,
                "--proposal",
                str(self.path),
            )[0],
            1,
        )
        self.server.records[contract.TX].update(subtransactions=[], approved=True)
        self.assertEqual(
            self.ok("transactions", "assess-receipt", contract.TX, "--proposal", str(self.path))[
                "route"
            ],
            "already_approved",
        )
        self.assertEqual(
            self.run_cli(
                "transactions",
                "draft-receipt-categorize",
                contract.TX,
                "--proposal",
                str(self.path),
            )[0],
            1,
        )
        self.assertEqual(self.server.writes(), [])

    def test_two_categories_require_split_route(self):
        self.value = contract.raw_proposal()
        self.save_proposal()
        self.assertEqual(
            self.run_cli(
                "transactions",
                "draft-receipt-categorize",
                contract.TX,
                "--proposal",
                str(self.path),
            )[0],
            1,
        )
        self.assertEqual(
            self.ok("transactions", "assess-receipt", contract.TX, "--proposal", str(self.path))[
                "route"
            ],
            "draft_split_available",
        )
        self.assertEqual(self.server.writes(), [])

    def test_legacy_pending_single_category_split_needs_fresh_review_but_reconcile_uses_original_payload(
        self,
    ):
        self.value = contract.raw_proposal()
        self.save_proposal()
        draft = self.ok(
            "transactions", "draft-receipt-split", contract.TX, "--proposal", str(self.path)
        )
        stored = self.store.load_draft(draft["id"])
        stored.pop("review_digest")
        stored["id"] = str(uuid.uuid4())
        draft["id"] = stored["id"]
        for row in stored["payload"]["subtransactions"]:
            row["category_id"] = contract.FOOD
        for row in stored["proposal"]["allocations"]:
            row["category_id"] = contract.FOOD
        self.store.save_draft(stored)
        self.assertEqual(
            self.run_cli("drafts", "apply", draft["id"], "--confirm", draft["id"])[0], 1
        )
        self.assertEqual(self.server.writes(), [])
        stored.update(status="uncertain", stage="write_uncertain")
        self.store.save_draft(stored)
        self.server.records[contract.TX].update(copy.deepcopy(stored["payload"]))
        self.assertEqual(self.ok("drafts", "reconcile", draft["id"])["status"], "approval_pending")
        self.ok("drafts", "resume", draft["id"], "--confirm", draft["id"])
        self.assertEqual(self.server.writes()[0][3], {"transaction": {"approved": True}})

    def test_legacy_approval_only_draft_preserves_existing_single_category_split(self):
        self.value = contract.raw_proposal()
        self.save_proposal()
        original = self.ok(
            "transactions", "draft-receipt-split", contract.TX, "--proposal", str(self.path)
        )
        source = self.store.load_draft(original["id"])
        for row in source["payload"]["subtransactions"]:
            row["category_id"] = contract.FOOD
        for allocation in source["proposal"]["allocations"]:
            allocation["category_id"] = contract.FOOD
        self.server.records[contract.TX].update(copy.deepcopy(source["payload"]))
        before = copy.deepcopy(self.server.records[contract.TX])
        legacy = transactions._receipt_draft_shape(
            draft_id=str(uuid.uuid4()),
            operation="receipt_approval",
            plan_id=contract.PLAN,
            current=before,
            proposal=source["proposal"],
            payload=source["payload"],
            created_at=self.store.now(),
        )
        self.store.save_draft(legacy)
        result = self.apply(legacy)
        self.assertEqual(result["stage"], "verified_approval")
        self.assertEqual(
            [row[3] for row in self.server.writes()], [{"transaction": {"approved": True}}]
        )
        self.assertEqual(
            self.server.records[contract.TX]["subtransactions"], before["subtransactions"]
        )
