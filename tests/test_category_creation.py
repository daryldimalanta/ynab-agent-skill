# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Independent synthetic contract tests for reviewed category creation."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import copy
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import uuid

from budget_tools import categories, category_workflow as workflow, cli
from budget_tools.api import YnabClient
from budget_tools.state import StateStore, TERMS_VERSION
from tools import install_skill

PLAN_A = "20000000-0000-4000-8000-000000000001"
PLAN_B = "20000000-0000-4000-8000-000000000002"
GROUP_A = "10000000-0000-4000-8000-000000000001"
GROUP_EMPTY = "10000000-0000-4000-8000-000000000002"
GROUP_HIDDEN = "10000000-0000-4000-8000-000000000003"
GROUP_DELETED = "10000000-0000-4000-8000-000000000004"
GROUP_INTERNAL = "10000000-0000-4000-8000-000000000005"
GROUP_SYSTEM = "10000000-0000-4000-8000-000000000006"
GROUP_OVERLAP = "10000000-0000-4000-8000-000000000007"
GROUP_DUP_1 = "10000000-0000-4000-8000-000000000008"
GROUP_DUP_2 = "10000000-0000-4000-8000-000000000009"
GROUP_EXACT_1 = "10000000-0000-4000-8000-000000000010"
GROUP_EXACT_2 = "10000000-0000-4000-8000-000000000011"
GROUP_INTERNAL_MASTER = "10000000-0000-4000-8000-000000000012"
GROUP_HIDDEN_SYS = "10000000-0000-4000-8000-000000000013"
GROUP_OTHER_PLAN = "10000000-0000-4000-8000-000000000099"
CAT_EXISTING = "30000000-0000-4000-8000-000000000001"
CAT_HIDDEN = "30000000-0000-4000-8000-000000000002"
CAT_DELETED = "30000000-0000-4000-8000-000000000003"
CAT_OTHER_GROUP = "30000000-0000-4000-8000-000000000004"


class CategoryServer:
    """Offline synthetic YNAB categories server with independent request recording."""

    def __init__(self) -> None:
        self.groups: list[dict] = [
            {
                "id": GROUP_A,
                "name": "Example Home",
                "hidden": False,
                "deleted": False,
                "categories": [
                    {
                        "id": CAT_EXISTING,
                        "category_group_id": GROUP_A,
                        "name": "Existing Synthetic",
                        "hidden": False,
                        "deleted": False,
                    },
                    {
                        "id": CAT_HIDDEN,
                        "category_group_id": GROUP_A,
                        "name": "Café Hidden",
                        "hidden": True,
                        "deleted": False,
                    },
                    {
                        "id": CAT_DELETED,
                        "category_group_id": GROUP_A,
                        "name": "Retired Tombstone",
                        "hidden": False,
                        "deleted": True,
                    },
                ],
            },
            {
                "id": GROUP_EMPTY,
                "name": "Example Empty Parent",
                "hidden": False,
                "deleted": False,
                "categories": [],
            },
            {
                "id": GROUP_OVERLAP,
                "name": "Example Home Repairs",
                "hidden": False,
                "deleted": False,
                "categories": [
                    {
                        "id": CAT_OTHER_GROUP,
                        "category_group_id": GROUP_OVERLAP,
                        "name": "Shared Label",
                        "hidden": False,
                        "deleted": False,
                    }
                ],
            },
            {
                "id": GROUP_HIDDEN,
                "name": "Hidden Group",
                "hidden": True,
                "deleted": False,
                "categories": [],
            },
            {
                "id": GROUP_DELETED,
                "name": "Deleted Group",
                "hidden": False,
                "deleted": True,
                "categories": [],
            },
            {
                "id": GROUP_INTERNAL,
                "name": "Flagged Internal",
                "hidden": False,
                "deleted": False,
                "internal": True,
                "categories": [],
            },
            {
                "id": GROUP_SYSTEM,
                "name": "Credit Card Payments",
                "hidden": False,
                "deleted": False,
                "categories": [],
            },
            {
                "id": GROUP_DUP_1,
                "name": "Example Shared",
                "hidden": False,
                "deleted": False,
                "categories": [],
            },
            {
                "id": GROUP_DUP_2,
                "name": "example shared",
                "hidden": False,
                "deleted": False,
                "categories": [],
            },
            {
                "id": GROUP_EXACT_1,
                "name": "Example Exact Twin",
                "hidden": False,
                "deleted": False,
                "categories": [],
            },
            {
                "id": GROUP_EXACT_2,
                "name": "Example Exact Twin",
                "hidden": False,
                "deleted": False,
                "categories": [],
            },
            {
                "id": GROUP_INTERNAL_MASTER,
                "name": "Internal Master Category",
                "hidden": False,
                "deleted": False,
                "categories": [],
            },
            {
                "id": GROUP_HIDDEN_SYS,
                "name": "Hidden Categories",
                "hidden": False,
                "deleted": False,
                "categories": [],
            },
        ]
        self.requests: list[tuple[str, str, dict | None]] = []
        self.error: int | BaseException | None = None
        self.error_body: bytes | None = None
        self.after_write = None
        self.fail_reads = False
        self.bad_success = False
        self.bad_success_body: bytes | None = None
        self.post_override_id: str | None = None
        self.drop_response_after_commit = False
        self.next_id = 10

    @property
    def writes(self) -> list[tuple[str, str, dict | None]]:
        return [r for r in self.requests if r[0] != "GET"]

    def transport(self, method, url, headers, body, timeout):
        u = urlsplit(url)
        payload = json.loads(body) if body else None
        self.requests.append((method, u.path, payload))
        prefix = f"/v1/plans/{PLAN_A}/categories"
        if u.path != prefix:
            return 404, b'{"error":{"name":"resource_not_found"}}'

        if method == "GET":
            if self.fail_reads and self.writes:
                return 503, b'{"error":{"name":"service_unavailable"}}'
            return 200, json.dumps(
                {"data": {"category_groups": copy.deepcopy(self.groups)}}
            ).encode()

        if method != "POST":
            return 405, b'{"error":{"name":"method_not_allowed"}}'

        if self.error is not None:
            err = self.error
            self.error = None
            if isinstance(err, BaseException):
                raise err
            raw = self.error_body or b'{"error":{"name":"fictional_rejection"}}'
            return err, raw

        if not isinstance(payload, dict) or set(payload) != {"category"}:
            return 400, b'{"error":{"name":"bad_request"}}'
        fields = payload["category"]
        if set(fields) != {"name", "category_group_id"}:
            return 400, b'{"error":{"name":"bad_request"}}'

        target_group = next(
            (g for g in self.groups if g["id"] == fields["category_group_id"]), None
        )
        if target_group is None:
            return 404, b'{"error":{"name":"resource_not_found"}}'

        self.next_id += 1
        created = {
            "id": f"30000000-0000-4000-8000-{self.next_id:012d}",
            "category_group_id": target_group["id"],
            "name": fields["name"],
            "hidden": False,
            "deleted": False,
        }
        target_group["categories"].append(created)
        if self.after_write:
            self.after_write(created)
        if self.drop_response_after_commit:
            raise TimeoutError("Synthetic dropped response after server commit")
        if self.bad_success:
            return 201, self.bad_success_body or b"{}"
        returned = dict(created, id=self.post_override_id) if self.post_override_id else created
        return 201, json.dumps({"data": {"category": returned}}).encode()


class CategoryFixture:
    def setUp(self) -> None:
        base = os.environ.get("YNAB_TEST_TEMP") or "/private/tmp"
        self.temp = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(self.temp.cleanup)
        self.mount_patch = patch("budget_tools.state.assert_local_storage")
        self.mount_patch.start()
        self.addCleanup(self.mount_patch.stop)
        self.store = StateStore(Path(self.temp.name) / "state")
        self.store.save_config(
            {
                "terms_acknowledged_version": TERMS_VERSION,
                "plan_id": PLAN_A,
                "plan_name": "Example Plan A",
            }
        )
        self.server = CategoryServer()
        self.client = YnabClient("SYNTHETIC-TOKEN", transport=self.server.transport)

    def command(self, *argv: str) -> tuple[int, object, str]:
        out = io.StringIO()
        err = io.StringIO()
        with (
            patch("budget_tools.utils._client", return_value=self.client),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = cli.main(list(argv), store=self.store)
        raw = out.getvalue().strip()
        return code, (json.loads(raw) if raw else None), err.getvalue()

    def draft(self, *args: str) -> str:
        code, result, err = self.command("categories", "draft-create", *args)
        self.assertEqual(code, 0, err)
        assert isinstance(result, dict)
        return str(result["id"])

    def apply(self, draft_id: str, *extra: str) -> tuple[int, object, str]:
        return self.command("drafts", "apply", draft_id, "--confirm", draft_id, *extra)


class CategoryCreationContractTests(CategoryFixture, unittest.TestCase):
    def test_bare_categories_golden_contract_and_parser_rejections(self) -> None:
        code, bare, err = self.command("categories")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            bare,
            [
                {
                    "id": CAT_EXISTING,
                    "group": "Example Home",
                    "name": "Existing Synthetic",
                    "hidden": False,
                    "deleted": False,
                },
                {
                    "id": CAT_HIDDEN,
                    "group": "Example Home",
                    "name": "Café Hidden",
                    "hidden": True,
                    "deleted": False,
                },
                {
                    "id": CAT_OTHER_GROUP,
                    "group": "Example Home Repairs",
                    "name": "Shared Label",
                    "hidden": False,
                    "deleted": False,
                },
            ],
        )

        for help_args in (["categories", "--help"], ["categories", "draft-create", "--help"]):
            out = io.StringIO()
            with redirect_stdout(out):
                with self.assertRaises(SystemExit) as caught:
                    cli.main(help_args, store=self.store)
            self.assertEqual(caught.exception.code, 0)
            self.assertIn("draft-create", out.getvalue())

        bad_cli = [
            ("categories", "draft-create", "--name", "Alpha"),
            ("categories", "draft-create", "--group", "Example Home"),
            (
                "categories",
                "draft-create",
                "--name",
                "Alpha",
                "--group",
                "Example Home",
                "--group-id",
                GROUP_A,
            ),
        ]
        for argv in bad_cli:
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    cli.main(list(argv), store=self.store)
            self.assertEqual(caught.exception.code, 2)

        before_reqs = len(self.server.requests)
        bad_inputs = [
            ("--name", "", "--group", "Example Home"),
            ("--name", "   ", "--group", "Example Home"),
            ("--name", " Leading", "--group", "Example Home"),
            ("--name", "Trailing ", "--group", "Example Home"),
            ("--name", "Line\nBreak", "--group", "Example Home"),
            ("--name", "Tab\tChar", "--group", "Example Home"),
            ("--name", "Null\x00Char", "--group", "Example Home"),
            ("--name", "Zero\u200bWidth", "--group", "Example Home"),
            ("--name", "Valid Name", "--group-id", "not-a-uuid"),
            ("--name", "Valid Name", "--group-id", "../escape"),
        ]
        for argv in bad_inputs:
            code, _, err = self.command("categories", "draft-create", *argv)
            self.assertEqual(code, 1, argv)
            self.assertTrue(err.strip(), argv)
        self.assertEqual(len(self.server.requests), before_reqs)

    def test_parent_group_selection_empty_group_and_eligibility(self) -> None:
        # Empty parent group succeeds even though utils._category_records omits empty groups.
        draft_empty = self.draft("--name", "First Child", "--group", "Example Empty Parent")
        code, shown, err = self.command("drafts", "show", draft_empty)
        self.assertEqual(code, 0, err)
        assert isinstance(shown, dict)
        self.assertEqual(shown["category_review"]["category_group_id"], GROUP_EMPTY)
        self.assertEqual(shown["category_review"]["category_group_name"], "Example Empty Parent")

        # Exact matching distinguishes overlapping names.
        draft_home = self.draft("--name", "Overlap Check", "--group", "Example Home")
        _, shown_home, _ = self.command("drafts", "show", draft_home)
        assert isinstance(shown_home, dict)
        self.assertEqual(shown_home["category_review"]["category_group_id"], GROUP_A)

        # Case mismatch without exact group name fails; ambiguous casefold group requires --group-id.
        self.assertEqual(
            self.command(
                "categories", "draft-create", "--name", "Case Test", "--group", "example home"
            )[0],
            1,
        )
        code, _, err = self.command(
            "categories", "draft-create", "--name", "Shared Test", "--group", "Example Shared"
        )
        self.assertEqual(code, 1)
        self.assertIn("--group-id", err)
        self.assertIn(GROUP_DUP_1, err)
        self.assertIn(GROUP_DUP_2, err)

        draft_disambiguated = self.draft("--name", "Shared Test", "--group-id", GROUP_DUP_2)
        _, shown_dup, _ = self.command("drafts", "show", draft_disambiguated)
        assert isinstance(shown_dup, dict)
        self.assertEqual(shown_dup["category_review"]["category_group_id"], GROUP_DUP_2)

        # Two eligible groups with identical exact names also require --group-id.
        code, _, err = self.command(
            "categories", "draft-create", "--name", "Twin Test", "--group", "Example Exact Twin"
        )
        self.assertEqual(code, 1)
        self.assertIn("--group-id", err)
        draft_twin = self.draft("--name", "Twin Test", "--group-id", GROUP_EXACT_2)
        _, shown_twin, _ = self.command("drafts", "show", draft_twin)
        assert isinstance(shown_twin, dict)
        self.assertEqual(shown_twin["category_review"]["category_group_id"], GROUP_EXACT_2)

        # Missing, hidden, deleted, internal, system-managed, and cross-plan IDs all fail with 0 POSTs.
        for args in (
            ("--group", "Nonexistent Group"),
            ("--group", "Hidden Group"),
            ("--group-id", GROUP_HIDDEN),
            ("--group", "Deleted Group"),
            ("--group-id", GROUP_DELETED),
            ("--group", "Flagged Internal"),
            ("--group-id", GROUP_INTERNAL),
            ("--group", "Credit Card Payments"),
            ("--group-id", GROUP_SYSTEM),
            ("--group", "Internal Master Category"),
            ("--group-id", GROUP_INTERNAL_MASTER),
            ("--group", "Hidden Categories"),
            ("--group-id", GROUP_HIDDEN_SYS),
            ("--group-id", GROUP_OTHER_PLAN),
        ):
            code, _, _ = self.command("categories", "draft-create", "--name", "Blocked Item", *args)
            self.assertEqual(code, 1, args)
        self.assertEqual(self.server.writes, [])

    def test_duplicate_collision_tombstone_and_cross_group_rules(self) -> None:
        # Active same-group and case-variant refused distinctly.
        for candidate in ("Existing Synthetic", "existing synthetic"):
            code, _, err = self.command(
                "categories", "draft-create", "--name", candidate, "--group", "Example Home"
            )
            self.assertEqual(code, 1)
            self.assertIn("already exists", err)
            self.assertIn("not created by this workflow", err)

        # Hidden child with NFC/NFD Unicode equivalence refused.
        for candidate in ("Café Hidden", "cafe\u0301 hidden"):
            code, _, err = self.command(
                "categories", "draft-create", "--name", candidate, "--group", "Example Home"
            )
            self.assertEqual(code, 1)
            self.assertIn("hidden", err.lower())
            self.assertIn("not created by this workflow", err)

        # Deleted tombstone alone does not block creation.
        tombstone_draft = self.draft("--name", "Retired Tombstone", "--group", "Example Home")
        self.assertTrue(tombstone_draft)

        # Same child name in a different group stays in the selected parent.
        cross_draft = self.draft("--name", "Shared Label", "--group", "Example Home")
        _, shown, _ = self.command("drafts", "show", cross_draft)
        assert isinstance(shown, dict)
        self.assertEqual(shown["category_review"]["category_group_id"], GROUP_A)
        self.assertEqual(self.server.writes, [])

    def test_happy_path_cli_preserves_spelling_and_separates_seal_from_result_id(self) -> None:
        raw_name = "Café & Books — Tier 1!"
        draft_id = self.draft("--name", raw_name, "--group", "Example Empty Parent")
        saved_before = self.store.load_draft(draft_id)
        digest_before = saved_before["review_digest"]
        self.assertEqual(saved_before["workflow"], "category_creation")
        self.assertEqual(saved_before["operation"], "category_create")

        code, shown, err = self.command("drafts", "show", draft_id)
        self.assertEqual(code, 0, err)
        assert isinstance(shown, dict)
        self.assertEqual(
            shown["category_review"],
            {
                "plan_id": PLAN_A,
                "plan_name": "Example Plan A",
                "category_group_id": GROUP_EMPTY,
                "category_group_name": "Example Empty Parent",
                "name": raw_name,
            },
        )
        self.assertEqual(
            shown["apply_command"],
            f"ynab-agent-skill drafts apply {draft_id} --confirm {draft_id}",
        )

        self.server.requests.clear()
        code, applied, err = self.apply(draft_id)
        self.assertEqual(code, 0, err)
        assert isinstance(applied, dict)
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(applied["stage"], "verified")
        self.assertTrue(applied["verification"]["verified"])
        self.assertEqual(applied["readback"]["name"], raw_name)
        self.assertEqual(applied["readback"]["category_group_id"], GROUP_EMPTY)

        # GET before POST, exactly 1 minimal POST, independent GET after POST.
        self.assertEqual([r[0] for r in self.server.requests], ["GET", "POST", "GET"])
        self.assertEqual(self.server.requests[1][1], f"/v1/plans/{PLAN_A}/categories")
        self.assertEqual(
            self.server.requests[1][2],
            {"category": {"name": raw_name, "category_group_id": GROUP_EMPTY}},
        )

        saved_after = self.store.load_draft(draft_id)
        self.assertEqual(saved_after["review_digest"], digest_before)
        self.assertEqual(saved_after["result_id"], applied["result_id"])

    def test_multi_category_batch_and_second_host_resume_independence(self) -> None:
        d1 = self.draft("--name", "Batch One", "--group", "Example Empty Parent")
        d2 = self.draft("--name", "Batch Two", "--group", "Example Empty Parent")
        d3 = self.draft("--name", "Batch Three", "--group", "Example Empty Parent")

        code, listed, err = self.command("drafts", "list")
        self.assertEqual(code, 0, err)
        assert isinstance(listed, list)
        self.assertEqual({item["id"] for item in listed}, {d1, d2, d3})

        # Apply d1 successfully.
        self.assertEqual(self.apply(d1)[0], 0)
        # Interrupt d2 after server commit with dropped response.
        self.server.drop_response_after_commit = True
        self.assertEqual(self.apply(d2)[0], 1)
        self.server.drop_response_after_commit = False
        self.assertEqual(len(self.server.writes), 2)

        # Second host / fresh StateStore on same root sees d1 applied, d2 uncertain, d3 pending.
        second_store = StateStore(self.store.root)
        self.assertEqual(second_store.load_draft(d1)["status"], "applied")
        self.assertEqual(second_store.load_draft(d2)["status"], "uncertain")
        self.assertEqual(second_store.load_draft(d3)["status"], "pending")

        # Reconcile d2 (no replay) and apply d3 independently.
        with patch("budget_tools.utils._client", return_value=self.client):
            with redirect_stderr(io.StringIO()):
                rc_rec = cli.main(["drafts", "reconcile", d2], store=second_store)
            self.assertEqual(rc_rec, 1)
            self.assertEqual(
                second_store.load_draft(d2)["verification"]["authorship"], "unresolved"
            )
            self.assertEqual(len(self.server.writes), 2)

            out3 = io.StringIO()
            with redirect_stdout(out3):
                rc_3 = cli.main(["drafts", "apply", d3, "--confirm", d3], store=second_store)
            self.assertEqual(rc_3, 0)
            self.assertEqual(json.loads(out3.getvalue())["status"], "applied")
        self.assertEqual(len(self.server.writes), 3)

    def test_legacy_pending_draft_loads_and_dispatches_unchanged(self) -> None:
        legacy_id = "00000000-0000-4000-8000-000000000001"
        legacy = {
            "id": legacy_id,
            "operation": "budget_assign",
            "workflow": "budget_planning",
            "created_at": "2001-01-01T00:00:00+00:00",
            "plan_id": PLAN_A,
            "payload": {"budgeted": 10000},
            "proposal": {"month": "2001-01-01", "category_id": CAT_EXISTING},
            "before_detail": {},
            "before_summary": {},
            "changes": {},
            "summary": "Legacy synthetic assignment",
        }
        # Frozen with the base checkout’s seal implementation.
        legacy["review_digest"] = "11c8baf03af9d012646fbea9b3122ef5bd0a5681b87a4a4d7fac9b662289ce2e"
        legacy["status"] = "pending"
        self.store._atomic_json(self.store.draft_path(legacy_id), legacy)
        loaded = self.store.load_draft(legacy_id)
        self.assertEqual(loaded["review_digest"], legacy["review_digest"])
        code, shown, err = self.command("drafts", "show", legacy_id)
        self.assertEqual(code, 0, err)
        assert isinstance(shown, dict)
        self.assertEqual(shown["operation"], "budget_assign")
        with patch("budget_tools.planning.execute", return_value=legacy) as dispatch:
            self.assertEqual(self.apply(legacy_id)[0], 0)
        self.assertEqual(dispatch.call_args.args, (self.store, legacy_id))
        self.assertEqual(dispatch.call_args.kwargs["confirm"], legacy_id)

    def test_dual_host_installer_parity_and_synthetic_cli_execution(self) -> None:
        root = Path(__file__).absolute().parents[1]
        temp_home = Path(self.temp.name) / "synthetic_home"
        temp_home.mkdir(mode=0o700)
        codex_canary = f"CANARY-PREF-CODEX-{uuid.uuid4().hex}"
        agy_canary = f"CANARY-PREF-AGY-{uuid.uuid4().hex}"
        for rel, canary in (
            (".codex/skills/ynab-agent-skill/references/local-preferences.md", codex_canary),
            (".gemini/config/skills/ynab-agent-skill/references/local-preferences.md", agy_canary),
        ):
            pref = temp_home / rel
            pref.parent.mkdir(parents=True, exist_ok=True)
            pref.write_text(f"Use this executable: `{root / 'bin/ynab-agent-skill'}`\n# {canary}\n")
            pref.chmod(0o600)

        with patch.object(
            install_skill.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "disk on / (apfs, local)\n", ""),
        ):
            install_skill.install(root, temp_home, "both")

        codex_dir = temp_home / ".codex/skills/ynab-agent-skill"
        agy_dir = temp_home / ".gemini/config/skills/ynab-agent-skill"
        for name in install_skill.SKILL_FILES:
            source_bytes = (root / "skills/ynab-agent-skill" / name).read_bytes()
            self.assertEqual((codex_dir / name).read_bytes(), source_bytes, name)
            self.assertEqual((agy_dir / name).read_bytes(), source_bytes, name)

        codex_pref = (codex_dir / "references/local-preferences.md").read_text()
        agy_pref = (agy_dir / "references/local-preferences.md").read_text()
        self.assertIn(codex_canary, codex_pref)
        self.assertIn(agy_canary, agy_pref)

        def launch(path, *args):
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(sys, "argv", [path, *args]),
                patch.object(sys, "path", sys.path.copy()),
                patch("budget_tools.cli.StateStore", return_value=self.store),
                patch("budget_tools.utils._client", return_value=self.client),
                redirect_stdout(out),
                redirect_stderr(err),
                self.assertRaises(SystemExit) as stopped,
            ):
                runpy.run_path(path, run_name="__main__")
            return stopped.exception.code, json.loads(out.getvalue() or "null"), err.getvalue()

        # Exercise the executable recorded in each host's preferences against isolated fake state.
        for host_name, pref_text in (("codex", codex_pref), ("antigravity", agy_pref)):
            match = re.search(r"`([^`]+ynab-agent-skill)`", pref_text)
            assert match is not None
            self.assertEqual(Path(match.group(1)), root / "bin/ynab-agent-skill")
            code, _, _ = launch(
                match.group(1),
                "categories",
                "draft-create",
                "--name",
                f"Host {host_name}",
                "--group",
                "Example Shared",
            )
            self.assertEqual(code, 1)
            code, drafted, err = launch(
                match.group(1),
                "categories",
                "draft-create",
                "--name",
                f"Host {host_name}",
                "--group",
                "Example Empty Parent",
            )
            self.assertEqual(code, 0, err)
            draft_id = drafted["id"]
            code, applied, err = launch(
                match.group(1), "drafts", "apply", draft_id, "--confirm", draft_id
            )
            self.assertEqual(code, 0, err)
            assert isinstance(applied, dict)
            self.assertEqual(applied["status"], "applied")
