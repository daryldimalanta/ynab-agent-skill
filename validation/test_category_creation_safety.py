# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Independent safety, concurrency, crash-recovery, and privacy requirements."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from datetime import timedelta
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch
import uuid

from budget_tools import (
    categories,
    category_workflow as workflow,
    cli,
    planning,
    purchase_workflow,
    scheduled_workflow,
    transaction_workflow,
)
from budget_tools.api import ApiError, YnabClient
from budget_tools.errors import CliError
from budget_tools.state import StateError, StateStore
from tests.test_category_creation import (
    CategoryFixture,
    CategoryServer,
    GROUP_A,
    GROUP_EMPTY,
    GROUP_HIDDEN,
    PLAN_A,
    PLAN_B,
)


class CategoryCreationSafetyTests(CategoryFixture, unittest.TestCase):
    def execute(self, draft_id: str, **options):
        return workflow.execute(
            self.store, draft_id, client_factory=lambda: self.client, confirm=draft_id, **options
        )

    def test_confirmation_terms_expiry_and_cross_workflow_guards_precede_client(self) -> None:
        d1 = self.draft("--name", "Alpha", "--group", "Example Empty Parent")
        d2 = self.draft("--name", "Beta", "--group", "Example Empty Parent")
        factory = Mock(side_effect=AssertionError("client constructed before authorization"))

        for bad_confirm in (None, "wrong", d2):
            with self.assertRaises(ValueError):
                workflow.execute(self.store, d1, client_factory=factory, confirm=bad_confirm)

        with self.assertRaises(ValueError):
            workflow.execute(self.store, d1, client_factory=factory, command="resume", confirm=d1)
        with self.assertRaises(CliError):
            transaction_workflow.execute(self.store, d1, client_factory=factory, confirm=d1)
        with self.assertRaises(ValueError):
            scheduled_workflow.execute(self.store, d1, client_factory=factory, confirm=d1)
        with self.assertRaises(ValueError):
            planning.execute(self.store, d1, client_factory=factory, confirm=d1)
        with self.assertRaises(CliError):
            purchase_workflow.execute(self.store, d1, client_factory=factory, confirm=d1)

        # CLI-only mismatched confirmation flags rejected before execution.
        for bad_flag in (
            ("--confirm-protected", d1),
            ("--confirm-adopt", d1),
        ):
            code, _, _ = self.apply(d1, *bad_flag)
            self.assertEqual(code, 1)

        with patch.object(workflow, "now", return_value=workflow.now() + timedelta(hours=25)):
            with self.assertRaises(ValueError):
                workflow.execute(self.store, d1, client_factory=factory, confirm=d1)

        saved_cfg = self.store.load_config()
        self.store.save_config({})
        with self.assertRaises(StateError):
            workflow.execute(self.store, d1, client_factory=factory, confirm=d1)
        self.store.save_config(saved_cfg)

        factory.assert_not_called()
        self.assertEqual(self.server.writes, [])

    def test_tampered_seal_and_unknown_schema_fail_before_api(self) -> None:
        d = self.draft("--name", "Seal Target", "--group", "Example Empty Parent")
        path = self.store.draft_path(d)
        original = path.read_text()
        for field, value in (
            ("payload", {"name": "Tampered", "category_group_id": GROUP_EMPTY}),
            (
                "proposal",
                {"schema_version": 1, "category_group_id": GROUP_A, "name": "Seal Target"},
            ),
            ("plan_id", PLAN_B),
            ("operation", "update"),
            ("workflow", "generic"),
        ):
            data = json.loads(original)
            data[field] = value
            path.write_text(json.dumps(data))
            path.chmod(0o600)
            factory = Mock()
            with self.assertRaises(StateError):
                workflow.execute(self.store, d, client_factory=factory, confirm=d)
            factory.assert_not_called()
        path.write_text(original)
        path.chmod(0o600)

        item = self.store.load_draft(d)
        item.pop("review_digest")
        bad_id = "22222222-2222-4000-8000-000000000001"
        item["id"] = bad_id
        item["proposal"]["schema_version"] = 2
        self.store.save_draft(item)
        self.assertEqual(self.apply(bad_id)[0], 1)
        self.assertEqual(self.server.writes, [])

    def test_cli_tampered_seal_stops_every_request(self) -> None:
        d = self.draft("--name", "CLI Seal Target", "--group", "Example Empty Parent")
        path = self.store.draft_path(d)
        item = json.loads(path.read_text())
        item["payload"]["name"] = "Tampered Name"
        item["proposal"]["name"] = "Tampered Name"
        path.write_text(json.dumps(item))
        path.chmod(0o600)
        before = len(self.server.requests)
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(len(self.server.requests), before)
        self.assertEqual(self.server.writes, [])

    def test_readback_mismatches_block_verification_and_never_replay(self) -> None:
        def move_to_other_group(c):
            self.server.groups[1]["categories"].remove(c)
            c["category_group_id"] = GROUP_A
            self.server.groups[0]["categories"].append(c)

        cases = (
            (
                "wrong_id",
                lambda c: setattr(
                    self.server, "post_override_id", "30000000-0000-4000-8000-999999999999"
                ),
            ),
            ("wrong_child_group_id", lambda c: c.update({"category_group_id": GROUP_A})),
            ("moved_to_other_group", move_to_other_group),
            ("wrong_name", lambda c: c.update({"name": "Different Name"})),
            ("hidden_child", lambda c: c.update({"hidden": True})),
            ("deleted_child", lambda c: c.update({"deleted": True})),
            (
                "parent_renamed",
                lambda c: self.server.groups[1].update({"name": "Renamed Empty Parent"}),
            ),
        )
        for idx, (label, mutate) in enumerate(cases):
            self.server = CategoryServer()
            self.client = YnabClient("SYNTHETIC-TOKEN", transport=self.server.transport)
            d = self.draft("--name", f"Readback {idx}", "--group", "Example Empty Parent")
            self.server.after_write = mutate
            code, _, _ = self.apply(d)
            self.assertEqual(code, 1, label)
            saved = self.store.load_draft(d)
            self.assertEqual(saved["status"], "verification_failed", label)
            self.assertEqual(len(self.server.writes), 1, label)
            # Subsequent apply or resume issues zero POSTs.
            self.assertEqual(self.apply(d)[0], 1)
            self.assertEqual(self.command("drafts", "resume", d, "--confirm", d)[0], 1)
            self.assertEqual(len(self.server.writes), 1, label)

        # Missing data on readback leaves status verification_pending (never applied) and never replays.
        self.server = CategoryServer()
        self.client = YnabClient("SYNTHETIC-TOKEN", transport=self.server.transport)
        d_missing = self.draft("--name", "Missing Readback Data", "--group", "Example Empty Parent")
        orig_transport = self.server.transport

        def missing_get(method, url, headers, body, timeout):
            if method == "GET" and self.server.writes:
                return 200, b"{}"
            return orig_transport(method, url, headers, body, timeout)

        self.client = YnabClient("SYNTHETIC-TOKEN", transport=missing_get)
        self.assertEqual(self.apply(d_missing)[0], 1)
        saved_missing = self.store.load_draft(d_missing)
        self.assertEqual(saved_missing["status"], "verification_pending")
        self.assertEqual(len(self.server.writes), 1)
        self.assertEqual(self.apply(d_missing)[0], 1)
        self.assertEqual(len(self.server.writes), 1)

    def test_stale_state_and_429_wait_revalidation_stop_writes(self) -> None:
        # 1. Parent renamed/hidden/deleted, duplicate appeared, or plan switched after review.
        for label, mutate in (
            ("parent_renamed", lambda: self.server.groups[1].update({"name": "Changed Name"})),
            ("parent_hidden", lambda: self.server.groups[1].update({"hidden": True})),
            ("parent_deleted", lambda: self.server.groups[1].update({"deleted": True})),
            (
                "duplicate_appeared",
                lambda: self.server.groups[1]["categories"].append(
                    {
                        "id": "30000000-0000-4000-8000-000000000555",
                        "category_group_id": GROUP_EMPTY,
                        "name": "Stale Check",
                        "hidden": True,
                        "deleted": False,
                    }
                ),
            ),
            (
                "plan_switched",
                lambda: self.store.save_config(
                    {
                        "terms_acknowledged_version": self.store.load_config()[
                            "terms_acknowledged_version"
                        ],
                        "plan_id": PLAN_B,
                        "plan_name": "Example Plan B",
                    }
                ),
            ),
        ):
            self.setUp()
            d = self.draft("--name", "Stale Check", "--group", "Example Empty Parent")
            mutate()
            self.assertEqual(self.apply(d)[0], 1, label)
            self.assertEqual(self.server.writes, [], label)

        # 2. Confirmed 429 retry revalidates and stops when duplicate appears during wait.
        self.setUp()
        d = self.draft("--name", "Wait Duplicate", "--group", "Example Empty Parent")

        class Limiter429:
            wait = False

            def acquire(inner):
                if inner.wait:
                    inner.wait = False
                    self.server.groups[1]["categories"].append(
                        {
                            "id": "30000000-0000-4000-8000-000000000777",
                            "category_group_id": GROUP_EMPTY,
                            "name": "Wait Duplicate",
                            "hidden": False,
                            "deleted": False,
                        }
                    )
                    return True
                return False

            def observe(inner, status, headers):
                inner.wait = status == 429

        self.client._rate_limiter = Limiter429()
        self.server.error = 429
        self.assertEqual(self.apply(d)[0], 1)
        # Only the initial 429-rejected POST was sent; zero creations occurred.
        self.assertEqual(len(self.server.writes), 1)
        self.assertEqual(len(self.server.groups[1]["categories"]), 1)

        # 3. Late plan switch inside capacity acquire before send prevents POST.
        self.setUp()
        d_late = self.draft("--name", "Late Plan Switch", "--group", "Example Empty Parent")

        class LatePlanLimiter:
            def acquire(inner):
                if self.client._write_guard is not None:
                    cfg = self.store.load_config()
                    cfg["plan_id"] = PLAN_B
                    self.store.save_config(cfg)
                return False

            def observe(inner, status, headers):
                pass

        self.client._rate_limiter = LatePlanLimiter()
        self.assertEqual(self.apply(d_late)[0], 1)
        self.assertEqual(self.server.writes, [])

        # 4. Expiry during capacity wait aborts without POST.
        self.setUp()
        d_exp = self.draft("--name", "Expiry Wait", "--group", "Example Empty Parent")
        with ExitStack() as stack:

            class ExpiryLimiter:
                done = False

                def acquire(inner):
                    if inner.done or self.client._write_guard is None:
                        return False
                    inner.done = True
                    stack.enter_context(
                        patch.object(
                            workflow, "now", return_value=workflow.now() + timedelta(hours=25)
                        )
                    )
                    return True

                def observe(inner, status, headers):
                    pass

            self.client._rate_limiter = ExpiryLimiter()
            self.assertEqual(self.apply(d_exp)[0], 1)
            self.assertEqual(self.server.writes, [])

    def test_definitive_rejections_vs_uncertain_outcomes_and_crash_boundaries(self) -> None:
        # Definitive 400/401/403 -> 1 attempted POST, status='failed', zero replay.
        for status in (400, 401, 403):
            self.setUp()
            d = self.draft("--name", f"Definitive {status}", "--group", "Example Empty Parent")
            self.server.error = status
            self.assertEqual(self.apply(d)[0], 1)
            saved = self.store.load_draft(d)
            self.assertEqual(saved["status"], "failed")
            self.assertFalse(saved["write_may_have_occurred"])
            self.assertEqual(len(self.server.writes), 1)
            self.assertEqual(self.apply(d)[0], 1)
            self.assertEqual(len(self.server.writes), 1)

        # Pre-send save_draft failure sends 0 POSTs.
        self.setUp()
        d_disk = self.draft("--name", "PreSend Disk", "--group", "Example Empty Parent")
        orig_save = self.store.save_draft

        def fail_presend(item):
            if item.get("status") in {"applying", "uncertain"}:
                raise OSError("Synthetic pre-send disk error")
            orig_save(item)

        with patch.object(self.store, "save_draft", side_effect=fail_presend):
            self.assertEqual(self.apply(d_disk)[0], 1)
        self.assertEqual(self.server.writes, [])

        # Timeout before response, 5xx, malformed 201 JSON, missing id, and KeyboardInterrupt.
        for label, setup_fn, expected_code in (
            ("timeout", lambda: setattr(self.server, "error", socket.timeout()), 1),
            ("503", lambda: setattr(self.server, "error", 503), 1),
            ("malformed_201", lambda: setattr(self.server, "bad_success", True), 1),
            (
                "missing_id",
                lambda: (
                    setattr(self.server, "bad_success", True),
                    setattr(
                        self.server,
                        "bad_success_body",
                        b'{"data":{"category":{"name":"Missing ID"}}}',
                    ),
                ),
                1,
            ),
            (
                "interrupt",
                lambda: setattr(
                    self.server,
                    "after_write",
                    lambda r: (_ for _ in ()).throw(KeyboardInterrupt()),
                ),
                130,
            ),
        ):
            self.setUp()
            d = self.draft("--name", f"Uncertain {label}", "--group", "Example Empty Parent")
            setup_fn()
            code, _, _ = self.apply(d)
            self.assertEqual(code, expected_code, label)
            saved = self.store.load_draft(d)
            self.assertEqual(saved["status"], "uncertain", label)
            self.assertEqual(len(self.server.writes), 1, label)
            self.assertEqual(self.apply(d)[0], 1, label)
            self.assertEqual(self.command("drafts", "resume", d, "--confirm", d)[0], 1, label)
            self.assertEqual(len(self.server.writes), 1, label)

    def test_durable_destination_block_after_dropped_commit_and_empty_preflight(self) -> None:
        # Prepare two distinct drafts for the same destination.
        d1 = self.draft("--name", "Durable Item", "--group", "Example Empty Parent")
        d2 = self.draft("--name", "durable item", "--group", "Example Empty Parent")

        # Commit on server for d1 then drop response.
        self.server.drop_response_after_commit = True
        self.assertEqual(self.apply(d1)[0], 1)
        self.server.drop_response_after_commit = False
        self.assertEqual(len(self.server.writes), 1)
        self.assertEqual(self.store.load_draft(d1)["status"], "uncertain")

        # Restart with a fresh StateStore and a server returning an empty category list on GET.
        fresh_store = StateStore(self.store.root)
        self.server.groups[1]["categories"] = []
        with patch("budget_tools.utils._client", return_value=self.client):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                # Applying d2 must issue ZERO additional POSTs.
                rc_d2 = cli.main(["drafts", "apply", d2, "--confirm", d2], store=fresh_store)
                # Drafting a third equivalent item must also be blocked.
                rc_d3 = cli.main(
                    [
                        "categories",
                        "draft-create",
                        "--name",
                        "DURABLE ITEM",
                        "--group-id",
                        GROUP_EMPTY,
                    ],
                    store=fresh_store,
                )
        self.assertEqual(rc_d2, 1)
        self.assertEqual(rc_d3, 1)
        self.assertEqual(len(self.server.writes), 1)

    def test_known_id_failed_readback_and_unknown_id_reconcile(self) -> None:
        # 1. Known returned ID + failed GET readback -> verification_pending, reconcile recovers with GETs only.
        d = self.draft("--name", "Readback Recover", "--group", "Example Empty Parent")
        self.server.fail_reads = True
        self.assertEqual(self.apply(d)[0], 1)
        saved = self.store.load_draft(d)
        self.assertEqual(saved["status"], "verification_pending")
        self.assertTrue(saved["result_id"])
        self.assertEqual(len(self.server.writes), 1)
        # Cannot apply again.
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(len(self.server.writes), 1)

        # Reconcile succeeds even after >24h and active plan change, using GET only.
        self.server.fail_reads = False
        cfg = self.store.load_config()
        cfg["plan_id"] = PLAN_B
        self.store.save_config(cfg)
        with patch.object(workflow, "now", return_value=workflow.now() + timedelta(hours=30)):
            code, reconciled, err = self.command("drafts", "reconcile", d)
        self.assertEqual(code, 0, err)
        assert isinstance(reconciled, dict)
        self.assertEqual(reconciled["status"], "applied")
        self.assertEqual(reconciled["verification"]["authorship"], "presence_verified_by_id")
        self.assertEqual(len(self.server.writes), 1)
        # Re-applying an already verified draft is rejected with zero writes.
        self.assertEqual(self.apply(d)[0], 1)
        self.assertEqual(len(self.server.writes), 1)

        # 2. Unknown ID with matching server candidate -> reports candidate, leaves authorship unresolved.
        self.setUp()
        d_unk = self.draft("--name", "Candidate Match", "--group", "Example Empty Parent")
        self.server.drop_response_after_commit = True
        self.assertEqual(self.apply(d_unk)[0], 1)
        self.server.drop_response_after_commit = False
        code, _, err = self.command("drafts", "reconcile", d_unk)
        self.assertEqual(code, 1)
        self.assertIn("unresolved", err.lower())
        saved_unk = self.store.load_draft(d_unk)
        self.assertEqual(saved_unk["status"], "uncertain")
        self.assertEqual(saved_unk["verification"]["authorship"], "unresolved")
        self.assertEqual(len(saved_unk["candidates"]), 1)
        self.assertEqual(len(self.server.writes), 1)

    def test_lock_ordering_and_cross_process_serialization(self) -> None:
        # 1. Verify exact lock ordering on apply and reconcile.
        d = self.draft("--name", "Lock Order", "--group", "Example Empty Parent")
        held: list[str] = []
        observed_orders: list[list[str]] = []
        original_lock = self.store.exclusive_lock

        @contextmanager
        def tracked_lock(scope: str):
            with original_lock(scope):
                held.append(scope)
                observed_orders.append(list(held))
                try:
                    yield
                finally:
                    held.pop()

        with patch.object(self.store, "exclusive_lock", side_effect=tracked_lock):
            self.assertEqual(self.apply(d)[0], 0)
            expected = [["draft:" + d], ["draft:" + d, "category-plan:" + PLAN_A]]
            self.assertEqual(observed_orders, expected)
            observed_orders.clear()
            self.assertEqual(self.command("drafts", "reconcile", d)[0], 0)
            self.assertEqual(observed_orders, expected)

        # 2. Cross-process race: same draft applied concurrently & two distinct drafts for same destination.
        for mode in ("same_draft", "distinct_drafts"):
            self.setUp()
            d_a = self.draft("--name", "Concurrent Item", "--group", "Example Empty Parent")
            d_b = (
                d_a
                if mode == "same_draft"
                else self.draft("--name", "concurrent item", "--group", "Example Empty Parent")
            )
            shared = Path(self.temp.name) / "server.json"
            shared.write_text(json.dumps({"groups": self.server.groups, "writes": 0}))
            script = r"""
import json, sys
from pathlib import Path
from unittest.mock import patch
from budget_tools import category_workflow
from budget_tools.api import YnabClient
from budget_tools.state import StateStore
from tests.test_category_creation import CategoryServer

state_dir, shared_path, draft_id, ready_path = map(Path, sys.argv[1:])
with patch("budget_tools.state.assert_local_storage"):
    store = StateStore(state_dir)
    server = CategoryServer()
    def transport(method, *args):
        state = json.loads(shared_path.read_text())
        server.groups = state["groups"]
        res = server.transport(method, *args)
        if method != "GET":
            state["groups"] = server.groups
            state["writes"] += 1
            shared_path.write_text(json.dumps(state))
        return res
    client = YnabClient("SYNTHETIC-TOKEN", transport=transport)
    ready_path.write_text("ready")
    try:
        category_workflow.execute(store, str(draft_id), client_factory=lambda: client, confirm=str(draft_id))
    except ValueError:
        sys.exit(1)
"""
            children = []
            try:
                with self.store.exclusive_lock("category-plan:" + PLAN_A):
                    for idx, target_id in enumerate((d_a, d_b)):
                        ready = Path(self.temp.name) / f"ready-{mode}-{idx}"
                        children.append(
                            subprocess.Popen(
                                [
                                    sys.executable,
                                    "-c",
                                    script,
                                    str(self.store.root),
                                    str(shared),
                                    target_id,
                                    str(ready),
                                ],
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                text=True,
                            )
                        )
                    deadline = time.monotonic() + 10
                    while not all(
                        (Path(self.temp.name) / f"ready-{mode}-{idx}").exists() for idx in (0, 1)
                    ):
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.01)
                    self.assertEqual(json.loads(shared.read_text())["writes"], 0)
                    self.assertTrue(all(child.poll() is None for child in children))
                outputs = [child.communicate(timeout=10) for child in children]
                self.assertEqual(sorted(child.returncode for child in children), [0, 1], outputs)
                self.assertEqual(json.loads(shared.read_text())["writes"], 1, mode)
                if mode == "distinct_drafts":
                    self.assertEqual(
                        sorted(self.store.load_draft(x)["status"] for x in (d_a, d_b)),
                        ["applied", "pending"],
                    )
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                    child.communicate(timeout=5)

    def test_synthetic_privacy_canaries_never_leak_in_errors_or_state(self) -> None:
        cred_canary = f"CANARY-CRED-{uuid.uuid4().hex}"
        err_canary = f"CANARY-ERR-{uuid.uuid4().hex}"
        self.client = YnabClient(cred_canary, transport=self.server.transport)
        d = self.draft("--name", "Canary Guard", "--group", "Example Empty Parent")
        self.server.error = 400
        self.server.error_body = json.dumps(
            {"error": {"name": cred_canary, "detail": f"Private canary {err_canary}"}}
        ).encode()
        code, _, stderr = self.apply(d)
        self.assertEqual(code, 1)
        self.assertNotIn(cred_canary, stderr)
        self.assertNotIn(err_canary, stderr)
        draft_text = self.store.draft_path(d).read_text()
        self.assertNotIn(cred_canary, draft_text)
        self.assertNotIn(err_canary, draft_text)

    def test_restart_from_every_durable_checkpoint_boundary(self) -> None:
        # 1. Hard crash right after before_send (status='applying', write_may_have_occurred=True).
        d_crash = self.draft("--name", "Hard Crash Boundary", "--group", "Example Empty Parent")
        d_sibling = self.draft("--name", "hard crash boundary", "--group", "Example Empty Parent")
        draft_obj = self.store.load_draft(d_crash)
        draft_obj.update(status="applying", stage="write_started", write_may_have_occurred=True)
        self.store.save_draft(draft_obj)

        fresh_store = StateStore(self.store.root)
        with patch("budget_tools.utils._client", return_value=self.client):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rc_apply = cli.main(
                    ["drafts", "apply", d_crash, "--confirm", d_crash], store=fresh_store
                )
                rc_sib = cli.main(
                    ["drafts", "apply", d_sibling, "--confirm", d_sibling], store=fresh_store
                )
                rc_rec = cli.main(["drafts", "reconcile", d_crash], store=fresh_store)
        self.assertEqual(rc_apply, 1)
        self.assertEqual(rc_sib, 1)
        self.assertEqual(rc_rec, 1)
        self.assertEqual(self.server.writes, [])
        reloaded = fresh_store.load_draft(d_crash)
        self.assertEqual(reloaded["status"], "uncertain")
        self.assertEqual(reloaded["verification"]["authorship"], "unresolved")

        # 2. Restart from status='pending', stage='rate_limited' after interrupted 429 wait.
        self.setUp()
        d_429 = self.draft("--name", "Interrupted 429 Boundary", "--group", "Example Empty Parent")
        draft_429 = self.store.load_draft(d_429)
        draft_429.update(
            status="pending",
            stage="rate_limited",
            write_may_have_occurred=False,
            error={"status": 429, "name": "too_many_requests"},
        )
        self.store.save_draft(draft_429)
        code, applied, err = self.apply(d_429)
        self.assertEqual(code, 0, err)
        assert isinstance(applied, dict)
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(len(self.server.writes), 1)

        # 3. HTTP 408 request timeout after before_send transitions to uncertain (never failed).
        self.setUp()
        d_408 = self.draft("--name", "Timeout 408 Boundary", "--group", "Example Empty Parent")
        self.server.error = 408
        self.assertEqual(self.apply(d_408)[0], 1)
        saved_408 = self.store.load_draft(d_408)
        self.assertEqual(saved_408["status"], "uncertain")
        self.assertTrue(saved_408["write_may_have_occurred"])
        self.assertEqual(len(self.server.writes), 1)
        self.assertEqual(self.apply(d_408)[0], 1)
        self.assertEqual(len(self.server.writes), 1)

    def test_damaged_operation_cannot_hide_an_unresolved_destination(self) -> None:
        first = self.draft("--name", "Interrupted", "--group-id", GROUP_EMPTY)
        sibling = self.draft("--name", "Interrupted", "--group-id", GROUP_EMPTY)
        self.server.drop_response_after_commit = True
        self.assertEqual(self.apply(first)[0], 1)
        path = self.store.draft_path(first)
        record = json.loads(path.read_text())
        record["operation"] = "another_operation"
        path.write_text(json.dumps(record))
        self.server.groups[1]["categories"].clear()
        _, _, error = self.apply(sibling)
        self.assertIn("Reviewed draft content changed", error)
        self.assertEqual(len(self.server.writes), 1)

    def test_incomplete_readback_and_invalid_identity_do_not_verify(self) -> None:
        first = self.draft("--name", "Incomplete", "--group-id", GROUP_EMPTY)
        self.server.after_write = lambda child: child.pop("hidden")
        self.assertEqual(self.apply(first)[0], 1)
        self.assertEqual(self.command("drafts", "reconcile", first)[0], 1)
        known = self.store.load_draft(first)
        self.assertEqual(known["status"], "verification_failed")
        self.assertNotIn("authorship", known["verification"])

        self.server.after_write = None
        second = self.draft("--name", "Invalid ID", "--group-id", GROUP_EMPTY)
        self.server.post_override_id = "invalid-placeholder"
        self.assertEqual(self.apply(second)[0], 1)
        self.assertNotIn("result_id", self.store.load_draft(second))
        self.assertEqual(self.command("drafts", "reconcile", second)[0], 1)
        self.assertEqual(self.store.load_draft(second)["verification"]["authorship"], "unresolved")
        self.assertEqual(len(self.server.writes), 2)
