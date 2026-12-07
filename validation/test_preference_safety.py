# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta

"""Safety, storage, seal, pre-apply, and privacy canary tests for preferences."""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from unittest.mock import patch

from budget_tools import (
    cli,
    preferences,
    purchase_workflow,
    purchases,
    transaction_workflow,
    utils,
)
from budget_tools.state import REVIEW_FIELDS, StateError, StateStore, TERMS_VERSION


def _draft(
    store: StateStore,
    *,
    draft_id: str = "00000000-0000-4000-8000-000000000010",
    created_at: datetime | None = None,
    parent_memo: str = "Synthetic Store",
    split_memos: list[str] | None = None,
) -> dict[str, object]:
    now = created_at or datetime.now(timezone.utc)
    subtransactions = (
        [{"category_id": "cat-1", "amount": -1000, "memo": m} for m in split_memos]
        if split_memos
        else []
    )
    payload: dict[str, object] = {
        "account_id": "acc-1",
        "date": "2001-01-30",
        "amount": -1000,
        "memo": parent_memo,
    }
    if subtransactions:
        payload["subtransactions"] = subtransactions
    record = {
        "id": draft_id,
        "operation": "update",
        "workflow": "transactions",
        "created_at": now.isoformat(),
        "plan_id": "plan-1",
        "transaction_id": "tx-1",
        "payload": payload,
        "proposal": None,
        "before_fingerprint": "fp-1",
        "before_invariants": {},
        "before_summary": {},
        "before_detail": {},
        "changes": {"memo": parent_memo},
        "summary": {"operation": "update"},
        "status": "pending",
        "stage": "drafted",
    }
    store.save_draft(record)
    return record


def _valid_context(
    *,
    phase: str = "pre_apply",
    checked_at: datetime | None = None,
    material_preference_change: bool = False,
    prohibited_memo_values: list[str] | None = None,
    extra_source: dict[str, object] | None = None,
) -> dict[str, object]:
    ts = (checked_at or datetime.now(timezone.utc)).isoformat()
    sources: list[dict[str, object]] = [
        {
            "id": "pref-main",
            "kind": "local",
            "requirement": "required",
            "status": "read",
            "target_matched": True,
            "content_read": True,
            "metadata_only": False,
            "complete": True,
            "truncated": False,
            "revision": "2",
        }
    ]
    if extra_source:
        sources.append(extra_source)
    return {
        "schema_version": 1,
        "mode": "local_only",
        "task_kind": "generic_update",
        "phase": phase,
        "checked_at": ts,
        "max_age_seconds": 3600,
        "sources": sources,
        "draft_check": {
            "fields_compared": ["memo"],
            "mismatches": [],
            "proposed_memos": ["Synthetic Store"],
            "prohibited_memo_values": prohibited_memo_values or [],
            "material_preference_change": material_preference_change,
        },
        "obligations": [],
    }


class PreferenceSafetyTests(unittest.TestCase):
    def test_rejects_unsafe_context_permissions_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            world_readable = root / "context.json"
            world_readable.write_text(json.dumps(_valid_context(phase="draft")))
            os.chmod(world_readable, 0o644)

            err = io.StringIO()
            with redirect_stderr(err):
                code = cli.main(
                    ["preferences", "validate", "--context", str(world_readable)],
                    store=store,
                )
            self.assertEqual(code, 1)

            os.chmod(world_readable, 0o600)
            link_path = root / "link.json"
            link_path.symlink_to(world_readable)
            err_link = io.StringIO()
            with redirect_stderr(err_link):
                link_code = cli.main(
                    ["preferences", "validate", "--context", str(link_path)],
                    store=store,
                )
            self.assertEqual(link_code, 1)

    def test_pre_apply_draft_checks_seal_expiry_material_change_and_split_memos(self) -> None:
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            now = datetime.now(timezone.utc)
            saved = _draft(
                store,
                created_at=now - timedelta(minutes=10),
                parent_memo="Synthetic parent memo",
                split_memos=["Line A", "Card ending 8842 leaked"],
            )
            before_bytes = store.draft_path(saved["id"]).read_bytes()

            ctx_path = root / "ctx.json"
            ctx_path.write_text(
                json.dumps(
                    _valid_context(
                        phase="pre_apply",
                        checked_at=now,
                        prohibited_memo_values=["8842"],
                    )
                )
            )
            os.chmod(ctx_path, 0o600)

            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(ctx_path),
                        "--draft-id",
                        saved["id"],
                    ],
                    store=store,
                )
            self.assertEqual(code, 1)
            report = json.loads(out.getvalue())
            self.assertFalse(report["draft_ready"])
            self.assertTrue(any(i["code"] == "prohibited_memo_value" for i in report["issues"]))
            self.assertNotIn("8842", out.getvalue())
            self.assertEqual(store.draft_path(saved["id"]).read_bytes(), before_bytes)

            # Material change blocks pre-apply
            ctx_path.write_text(
                json.dumps(
                    _valid_context(
                        phase="pre_apply",
                        checked_at=now,
                        material_preference_change=True,
                    )
                )
            )
            os.chmod(ctx_path, 0o600)
            out_mat = io.StringIO()
            with redirect_stdout(out_mat):
                mat_code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(ctx_path),
                        "--draft-id",
                        saved["id"],
                    ],
                    store=store,
                )
            self.assertEqual(mat_code, 1)
            self.assertTrue(
                any(
                    i["code"] == "material_preference_change"
                    for i in json.loads(out_mat.getvalue())["issues"]
                )
            )

            # Context checked before draft creation is stale for pre_apply
            ctx_path.write_text(
                json.dumps(
                    _valid_context(
                        phase="pre_apply",
                        checked_at=now - timedelta(minutes=20),
                    )
                )
            )
            os.chmod(ctx_path, 0o600)
            out_stale = io.StringIO()
            with redirect_stdout(out_stale):
                stale_code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(ctx_path),
                        "--draft-id",
                        saved["id"],
                    ],
                    store=store,
                )
            self.assertEqual(stale_code, 1)
            self.assertTrue(
                any(
                    i["code"] == "stale_pre_apply_context"
                    for i in json.loads(out_stale.getvalue())["issues"]
                )
            )

            # Tampered draft seal fails closed
            tampered = json.loads(before_bytes.decode("utf-8"))
            tampered["payload"]["memo"] = "Tampered memo"
            store.draft_path(saved["id"]).write_text(json.dumps(tampered))
            err_tamper = io.StringIO()
            with redirect_stderr(err_tamper):
                tamper_code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(ctx_path),
                        "--draft-id",
                        saved["id"],
                    ],
                    store=store,
                )
            self.assertEqual(tamper_code, 1)

            # Expired draft fails pre_apply
            expired = _draft(
                store,
                draft_id="00000000-0000-4000-8000-000000000011",
                created_at=now - timedelta(hours=25),
            )
            ctx_path.write_text(json.dumps(_valid_context(phase="pre_apply", checked_at=now)))
            os.chmod(ctx_path, 0o600)
            err_exp = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err_exp):
                exp_code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(ctx_path),
                        "--draft-id",
                        expired["id"],
                    ],
                    store=store,
                )
            self.assertEqual(exp_code, 1)

    def test_synthetic_privacy_canaries_never_echo_in_output(self) -> None:
        canaries = [
            "CANARY_SECRET_CARD_4419",
            "CANARY_MEMO_PRIVATE_VENUE",
            "CANARY_FALLBACK_PATH_TOKEN",
            "CANARY_OVERRIDE_REASON_TOKEN",
            "CANARY_QUARANTINE_TEXT_TOKEN",
            "CANARY_OBLIGATION_NOTE_TOKEN",
        ]
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            ctx = {
                "schema_version": 1,
                "mode": "mixed",
                "task_kind": "receipt",
                "phase": "draft",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "max_age_seconds": 3600,
                "sources": [
                    {
                        "id": "ext-rules",
                        "kind": "external",
                        "requirement": "required",
                        "status": "unreadable",
                        "disclosed": True,
                        "fallback_used": True,
                        "fallback_authorized": True,
                        "fallback_basis": canaries[2],
                        "untrusted_instruction_detected": True,
                        "quarantined": True,
                        "quarantine_note": canaries[4],
                    },
                    {
                        "id": "local-rules",
                        "kind": "local",
                        "requirement": "required",
                        "status": "read",
                        "target_matched": True,
                        "content_read": True,
                        "revision": "1",
                    },
                ],
                "draft_check": {
                    "fields_compared": ["memo"],
                    "mismatches": [{"field": "memo", "reason": canaries[3]}],
                    "user_override_applied": True,
                    "override_evidence": canaries[3],
                    "safety_boundary_respected": True,
                    "proposed_memos": [f"{canaries[1]} {canaries[0]}"],
                    "prohibited_memo_values": [canaries[0]],
                },
                "obligations": [
                    {
                        "id": "obl-canary",
                        "kind": "mapping_update",
                        "status": "pending",
                        "used_for_draft": True,
                        "evidence_verified": True,
                        "authorization": "none",
                        "resolution_note": canaries[5],
                    }
                ],
            }
            ctx_path = root / "canary-ctx.json"
            ctx_path.write_text(json.dumps(ctx))
            os.chmod(ctx_path, 0o600)

            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                cli.main(["preferences", "validate", "--context", str(ctx_path)], store=store)
            combined = out.getvalue() + err.getvalue()
            for canary in canaries:
                self.assertNotIn(canary, combined)

    def test_h1_unconditional_draft_integrity_and_expiry_without_draft_check(self) -> None:
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            now = datetime.now(timezone.utc)

            # Expired sealed draft with mode=none, task_kind=review, phase=pre_apply, NO draft_check
            expired = _draft(
                store,
                draft_id="00000000-0000-4000-8000-000000000021",
                created_at=now - timedelta(hours=24, seconds=1),
            )
            ctx_no_check = {
                "schema_version": 1,
                "mode": "none",
                "task_kind": "review",
                "phase": "pre_apply",
                "checked_at": now.isoformat(),
                "sources": [],
                "obligations": [],
            }
            ctx_path = root / "no-check.json"
            ctx_path.write_text(json.dumps(ctx_no_check))
            os.chmod(ctx_path, 0o600)

            err_exp = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err_exp):
                exp_code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(ctx_path),
                        "--draft-id",
                        expired["id"],
                    ],
                    store=store,
                )
            self.assertEqual(exp_code, 1)

            # Future-dated draft (>5m) rejected
            future_draft = _draft(
                store,
                draft_id="00000000-0000-4000-8000-000000000022",
                created_at=now + timedelta(minutes=6),
            )
            err_fut = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err_fut):
                fut_code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(ctx_path),
                        "--draft-id",
                        future_draft["id"],
                    ],
                    store=store,
                )
            self.assertEqual(fut_code, 1)

            # Exact 24h boundary passes in mode=none pre_apply without draft_check (also null/empty/unrelated)
            boundary_ok = _draft(
                store,
                draft_id="00000000-0000-4000-8000-000000000023",
                created_at=now - timedelta(hours=23, minutes=59),
            )
            for label, variant in (
                ("omitted", ctx_no_check),
                ("null", dict(ctx_no_check, draft_check=None)),
                ("empty_unrelated", dict(ctx_no_check, task_kind="unrelated", draft_check={})),
            ):
                with self.subTest(variant=label):
                    rep = preferences.validate_preference_context(
                        variant, draft=boundary_ok, now=now
                    )
                    self.assertTrue(rep["valid"], rep["issues"])

            # Exact 5m future skew boundary passes; 5m+1s fails
            skew_ok = _draft(
                store,
                draft_id="00000000-0000-4000-8000-000000000024",
                created_at=now + timedelta(minutes=5),
            )
            skew_ctx = dict(ctx_no_check, checked_at=(now + timedelta(minutes=5)).isoformat())
            self.assertTrue(
                preferences.validate_preference_context(skew_ctx, draft=skew_ok, now=now)["valid"]
            )
            skew_bad = _draft(
                store,
                draft_id="00000000-0000-4000-8000-000000000025",
                created_at=now + timedelta(minutes=5, seconds=1),
            )
            with self.assertRaises(preferences.CliError):
                preferences.validate_preference_context(skew_ctx, draft=skew_bad, now=now)

            # Missing draft ID fails integrity check
            missing_id = json.loads(store.draft_path(boundary_ok["id"]).read_text())
            missing_id["id"] = ""
            with self.assertRaises(StateError):
                preferences.validate_preference_context(ctx_no_check, draft=missing_id, now=now)

            # Direct library call with tampered seal and omitted draft_check fails
            tampered = json.loads(store.draft_path(boundary_ok["id"]).read_text())
            tampered["payload"]["memo"] = "Altered directly"

            with self.assertRaises(StateError):
                preferences.validate_preference_context(ctx_no_check, draft=tampered, now=now)

            # pre_apply without draft fails
            no_draft_rep = preferences.validate_preference_context(
                ctx_no_check, draft=None, now=now
            )
            self.assertFalse(no_draft_rep["draft_ready"])
            self.assertTrue(
                any(i["code"] == "missing_pre_apply_draft" for i in no_draft_rep["issues"])
            )

    def test_h4_inspects_purchase_batch_steps_and_distinguishes_memo_free_and_delete(self) -> None:
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            store = StateStore(Path(tmp_dir) / "state")
            now = datetime.now(timezone.utc)
            secret = "4419"

            def _save_purchase(draft_id: str, steps: list[dict[str, object]]) -> dict[str, object]:
                rec = {
                    "id": draft_id,
                    "operation": "purchase_reconcile",
                    "workflow": "purchase_batch",
                    "created_at": now.isoformat(),
                    "plan_id": "plan-1",
                    "payload": {"steps": steps},
                    "proposal": {"model": {"id": "p-1"}},
                    "before_fingerprint": "fp-p",
                    "before_invariants": {},
                    "before_summary": {},
                    "before_detail": {},
                    "changes": {},
                    "summary": {"purchase_id": "p-1"},
                    "status": "pending",
                    "stage": "drafted",
                }
                store.save_draft(rec)
                return rec

            # Secret in later child parent memo
            batch_parent = _save_purchase(
                "00000000-0000-4000-8000-000000000031",
                [
                    {
                        "id": "s1",
                        "operation": "update",
                        "role": "actual",
                        "payload": {"memo": "Clean actual"},
                    },
                    {
                        "id": "s2",
                        "operation": "create",
                        "role": "pending",
                        "payload": {"memo": f"Remainder {secret}"},
                    },
                ],
            )
            before_bytes = store.draft_path(batch_parent["id"]).read_bytes()
            ctx = _valid_context(phase="pre_apply", checked_at=now, prohibited_memo_values=[secret])
            rep_parent = preferences.validate_preference_context(ctx, draft=batch_parent, now=now)
            self.assertFalse(rep_parent["draft_ready"])
            self.assertTrue(any(i["code"] == "prohibited_memo_value" for i in rep_parent["issues"]))
            self.assertEqual(store.draft_path(batch_parent["id"]).read_bytes(), before_bytes)

            # Secret only in later child split memo
            batch_split = _save_purchase(
                "00000000-0000-4000-8000-000000000032",
                [
                    {
                        "id": "s1",
                        "operation": "create",
                        "role": "pending",
                        "payload": {
                            "memo": "Clean",
                            "subtransactions": [{"memo": f"Split {secret}"}],
                        },
                    },
                ],
            )
            rep_split = preferences.validate_preference_context(ctx, draft=batch_split, now=now)
            self.assertFalse(rep_split["draft_ready"])

            # Delete-only before-image containing secret must NOT be treated as proposed write
            batch_clean_retire = _save_purchase(
                "00000000-0000-4000-8000-000000000033",
                [
                    {
                        "id": "s1",
                        "operation": "create",
                        "role": "pending",
                        "payload": {"memo": "Clean remainder"},
                    },
                    {
                        "id": "s2",
                        "operation": "delete",
                        "role": "retire",
                        "payload": {},
                        "delete_proposal": {"original_transaction": {"memo": f"Old {secret}"}},
                    },
                ],
            )
            rep_clean = preferences.validate_preference_context(
                ctx, draft=batch_clean_retire, now=now
            )
            self.assertTrue(rep_clean["valid"], rep_clean["issues"])

            # Legitimate memo-free draft (budget_assign) passes cleanly
            budget_draft = {
                "id": "00000000-0000-4000-8000-000000000034",
                "operation": "budget_assign",
                "workflow": "budget_planning",
                "created_at": now.isoformat(),
                "plan_id": "plan-1",
                "payload": {"month": "2001-02", "category_id": "cat-1", "budgeted": 1000},
                "proposal": {},
                "before_fingerprint": "fp-b",
                "before_invariants": {},
                "before_summary": {},
                "before_detail": {},
                "changes": {},
                "summary": {},
                "status": "pending",
                "stage": "drafted",
            }
            store.save_draft(budget_draft)
            rep_budget = preferences.validate_preference_context(ctx, draft=budget_draft, now=now)
            self.assertTrue(rep_budget["valid"], rep_budget["issues"])

            # Generic update without memo inherits before_detail memo
            inherited_draft = {
                "id": "00000000-0000-4000-8000-000000000035",
                "operation": "update",
                "workflow": "transactions",
                "created_at": now.isoformat(),
                "plan_id": "plan-1",
                "transaction_id": "tx-9",
                "payload": {"category_id": "cat-2"},
                "proposal": None,
                "before_fingerprint": "fp-i",
                "before_invariants": {},
                "before_summary": {"memo": f"Existing {secret}"},
                "before_detail": {"memo": f"Existing {secret}"},
                "changes": {"category": "Example"},
                "summary": {},
                "status": "pending",
                "stage": "drafted",
            }
            store.save_draft(inherited_draft)
            rep_inherited = preferences.validate_preference_context(
                ctx, draft=inherited_draft, now=now
            )
            self.assertFalse(rep_inherited["draft_ready"])

            # Malformed purchase_batch steps fails cleanly
            malformed_batch = _save_purchase("00000000-0000-4000-8000-000000000036", [])
            with self.assertRaises(preferences.PreferenceValidationError):
                preferences.validate_preference_context(ctx, draft=malformed_batch, now=now)

    def test_medium01_inherited_active_split_memos_checked_without_echoing_canary(self) -> None:
        canary = "CANARY-SPLIT-8821"
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            store = StateStore(Path(tmp_dir) / "state")
            store.save_config({"terms_acknowledged_version": TERMS_VERSION, "plan_id": "plan-1"})

            class FakeClient:
                def __init__(self, tx: dict[str, object]) -> None:
                    self._tx = tx

                def get_transaction(self, plan_id: str, transaction_id: str) -> dict[str, object]:
                    assert plan_id == "plan-1" and transaction_id == self._tx["id"]
                    return self._tx

            base_tx = {
                "id": "tx-split-1",
                "account_id": "acc-1",
                "date": "2026-11-15",
                "amount": -25000,
                "payee_id": "payee-1",
                "payee_name": "Synthetic Mart",
                "category_id": None,
                "memo": "Clean parent memo",
                "cleared": "cleared",
                "approved": False,
                "flag_color": None,
                "deleted": False,
                "transfer_account_id": None,
                "transfer_transaction_id": None,
                "matched_transaction_id": None,
                "import_id": None,
                "subtransactions": [
                    {
                        "id": "sub-1",
                        "amount": -10000,
                        "category_id": "cat-1",
                        "payee_id": None,
                        "memo": "First clean split",
                        "deleted": False,
                    },
                    {
                        "id": "sub-2",
                        "amount": -15000,
                        "category_id": "cat-2",
                        "payee_id": None,
                        "memo": f"Second split {canary}",
                        "deleted": False,
                    },
                ],
            }

            # Build real generic flag-only update draft via actual CLI draft builder
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(utils, "_client", return_value=FakeClient(base_tx)),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                code = cli.main(
                    ["transactions", "draft-update", "tx-split-1", "--flag", "blue"],
                    store=store,
                )
            self.assertEqual(code, 0, err.getvalue())
            draft_id = json.loads(out.getvalue())["id"]
            draft = store.load_draft(draft_id)
            before_bytes = store.draft_path(draft_id).read_bytes()
            self.assertIn(canary, json.dumps(draft["before_invariants"]["subtransactions"]))

            now = datetime.now(timezone.utc) + timedelta(seconds=2)
            ctx = _valid_context(
                phase="pre_apply",
                checked_at=now,
                prohibited_memo_values=[canary],
            )
            ctx["draft_check"]["fields_compared"] = ["flag", "memo"]
            rep = preferences.validate_preference_context(ctx, draft=draft, now=now)
            self.assertFalse(rep["valid"], "Retained second split canary must fail valid")
            self.assertFalse(rep["draft_ready"], "Retained second split canary must fail readiness")
            self.assertIn("prohibited_memo_value", {i["code"] for i in rep["issues"]})
            self.assertNotIn(canary, json.dumps(rep))
            self.assertEqual(store.draft_path(draft_id).read_bytes(), before_bytes)

            # Third/later active split row with canary is also caught
            third_tx = json.loads(json.dumps(base_tx))
            third_tx["id"] = "tx-split-3"
            third_tx["subtransactions"][1]["memo"] = "Second clean split"
            third_tx["subtransactions"].append(
                {
                    "id": "sub-3",
                    "amount": -5000,
                    "category_id": "cat-3",
                    "payee_id": None,
                    "memo": f"Third split {canary}",
                    "deleted": False,
                }
            )
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(utils, "_client", return_value=FakeClient(third_tx)),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                self.assertEqual(
                    cli.main(
                        ["transactions", "draft-update", "tx-split-3", "--flag", "blue"],
                        store=store,
                    ),
                    0,
                )
            third_draft = store.load_draft(json.loads(out.getvalue())["id"])
            rep_third = preferences.validate_preference_context(ctx, draft=third_draft, now=now)
            self.assertFalse(rep_third["draft_ready"])
            self.assertIn("prohibited_memo_value", {i["code"] for i in rep_third["issues"]})

            # Clean retained splits pass
            clean_tx = json.loads(json.dumps(base_tx))
            clean_tx["id"] = "tx-split-clean"
            clean_tx["subtransactions"][1]["memo"] = "Second clean split"
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(utils, "_client", return_value=FakeClient(clean_tx)),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                self.assertEqual(
                    cli.main(
                        ["transactions", "draft-update", "tx-split-clean", "--flag", "blue"],
                        store=store,
                    ),
                    0,
                )
            clean_draft = store.load_draft(json.loads(out.getvalue())["id"])
            rep_clean = preferences.validate_preference_context(ctx, draft=clean_draft, now=now)
            self.assertTrue(rep_clean["valid"], rep_clean["issues"])

            # Deleted split row containing canary is ignored when active rows are clean
            deleted_split_tx = json.loads(json.dumps(clean_tx))
            deleted_split_tx["id"] = "tx-split-delrow"
            deleted_split_tx["subtransactions"].append(
                {
                    "id": "sub-del",
                    "amount": -1000,
                    "category_id": "cat-3",
                    "payee_id": None,
                    "memo": f"Deleted old {canary}",
                    "deleted": True,
                }
            )
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(utils, "_client", return_value=FakeClient(deleted_split_tx)),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                self.assertEqual(
                    cli.main(
                        ["transactions", "draft-update", "tx-split-delrow", "--flag", "blue"],
                        store=store,
                    ),
                    0,
                )
            delrow_draft = store.load_draft(json.loads(out.getvalue())["id"])
            rep_delrow = preferences.validate_preference_context(ctx, draft=delrow_draft, now=now)
            self.assertTrue(rep_delrow["valid"], rep_delrow["issues"])

            # Explicit parent --clear-memo clears old forbidden parent memo when active splits are clean
            dirty_parent_clean_splits = json.loads(json.dumps(clean_tx))
            dirty_parent_clean_splits["id"] = "tx-clear-parent"
            dirty_parent_clean_splits["memo"] = f"Old parent {canary}"
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(utils, "_client", return_value=FakeClient(dirty_parent_clean_splits)),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                self.assertEqual(
                    cli.main(
                        ["transactions", "draft-update", "tx-clear-parent", "--clear-memo"],
                        store=store,
                    ),
                    0,
                )
            cleared_draft = store.load_draft(json.loads(out.getvalue())["id"])
            rep_cleared = preferences.validate_preference_context(ctx, draft=cleared_draft, now=now)
            self.assertTrue(rep_cleared["valid"], rep_cleared["issues"])

            # Explicit replacement of subtransactions removing old canary passes; introducing canary fails
            def _save_update(
                draft_uuid: str, payload: dict[str, object], inv_subs: object
            ) -> dict[str, object]:
                rec = {
                    "id": draft_uuid,
                    "operation": "update",
                    "created_at": (now - timedelta(seconds=2)).isoformat(),
                    "plan_id": "plan-1",
                    "transaction_id": "tx-synth",
                    "payload": payload,
                    "proposal": None,
                    "before_fingerprint": "fp-x",
                    "before_invariants": {"memo": "Clean parent", "subtransactions": inv_subs},
                    "before_summary": {"memo": "Clean parent"},
                    "before_detail": None,
                    "changes": {},
                    "summary": {},
                    "status": "pending",
                    "stage": "drafted",
                }
                store.save_draft(rec)
                return rec

            replaced_clean = _save_update(
                "00000000-0000-4000-8000-000000000201",
                {"subtransactions": [{"memo": "Replaced clean split"}]},
                [{"memo": f"Old {canary}", "deleted": False}],
            )
            self.assertTrue(
                preferences.validate_preference_context(ctx, draft=replaced_clean, now=now)["valid"]
            )

            replaced_dirty = _save_update(
                "00000000-0000-4000-8000-000000000202",
                {"subtransactions": [{"memo": f"New {canary}"}]},
                [{"memo": "Old clean", "deleted": False}],
            )
            self.assertFalse(
                preferences.validate_preference_context(ctx, draft=replaced_dirty, now=now)[
                    "draft_ready"
                ]
            )

            # Malformed before_invariants.subtransactions fails cleanly with PreferenceValidationError
            for idx, bad_subs in enumerate(
                (
                    "not-a-list",
                    [123],
                    [{"memo": 999, "deleted": False}],
                    [{"memo": "ok", "deleted": "no"}],
                )
            ):
                with self.subTest(bad_subs=bad_subs):
                    malformed = _save_update(
                        f"00000000-0000-4000-8000-00000000021{idx}",
                        {"flag_color": "blue"},
                        bad_subs,
                    )
                    with self.assertRaises(preferences.PreferenceValidationError):
                        preferences.validate_preference_context(ctx, draft=malformed, now=now)

    def test_draft_shape_validation_runs_without_alignment(self) -> None:
        now = datetime.now(timezone.utc)
        base = {
            "schema_version": 1,
            "mode": "none",
            "task_kind": "generic_update",
            "phase": "pre_apply",
            "checked_at": now.isoformat(),
        }
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            store = StateStore(Path(tmp_dir) / "state")
            context_path = Path(tmp_dir) / "context.json"
            for index, invalid in enumerate(
                (
                    {"workflow": ["synthetic"]},
                    {"workflow": {}},
                    {"workflow": ""},
                    {"operation": []},
                    {"operation": {}},
                    {"operation": ""},
                )
            ):
                draft = {
                    "id": f"00000000-0000-4000-8000-{index:012d}",
                    "operation": "update",
                    "created_at": now.isoformat(),
                    **invalid,
                }
                store.save_draft(draft)
                field = next(iter(invalid))
                for context in (
                    base,
                    {**base, "draft_check": None},
                    {**base, "draft_check": {}},
                    {**base, "task_kind": "unrelated"},
                    {**base, "phase": "draft"},
                ):
                    with self.subTest(field=field, context=context):
                        with self.assertRaisesRegex(
                            preferences.PreferenceValidationError, f"draft.{field}"
                        ):
                            preferences.validate_preference_context(context, draft=draft, now=now)
                        context_path.write_text(json.dumps(context))
                        context_path.chmod(0o600)
                        out, err = io.StringIO(), io.StringIO()
                        with redirect_stdout(out), redirect_stderr(err):
                            code = cli.main(
                                [
                                    "preferences",
                                    "validate",
                                    "--context",
                                    str(context_path),
                                    "--draft-id",
                                    draft["id"],
                                ],
                                store=store,
                            )
                        self.assertEqual(code, 1)
                        self.assertEqual(out.getvalue(), "")
                        self.assertIn(f"draft.{field}", err.getvalue())
                        self.assertNotIn("Traceback", err.getvalue())

    def test_pre_apply_checks_structure_independently_of_alignment(self) -> None:
        now = datetime.now(timezone.utc)
        applicable = _valid_context(checked_at=now)
        plain = {
            "schema_version": 1,
            "mode": "none",
            "task_kind": "unrelated",
            "phase": "pre_apply",
            "checked_at": now.isoformat(),
        }
        cases = (
            ({"workflow": "SYNTH-CANARY", "operation": "unknown"}, "draft.workflow/operation"),
            ({"workflow": "SYNTH-CANARY", "operation": "update"}, "draft.workflow/operation"),
            ({"workflow": "category_creation", "operation": "unknown"}, "draft.workflow/operation"),
            (
                {"workflow": "receipt_split", "operation": "scheduled_update"},
                "draft.workflow/operation",
            ),
            ({}, "draft.payload"),
            ({"payload": None}, "draft.payload"),
            ({"payload": ["SYNTH-CANARY"]}, "draft.payload"),
            ({"payload": {"subtransactions": [1]}}, "draft.payload.subtransactions"),
            *(
                (
                    {
                        "workflow": "purchase_batch",
                        "operation": "purchase_create",
                        "payload": {"steps": steps},
                    },
                    "draft.payload.steps",
                )
                for steps in (
                    [],
                    ["bad"],
                    [{"operation": "unknown"}],
                    [{"operation": "create", "payload": []}],
                    [{"operation": "delete", "payload": []}],
                )
            ),
        )
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            store = StateStore(Path(tmp_dir) / "state")
            path = Path(tmp_dir) / "context.json"
            for index, (fields, message) in enumerate(cases):
                draft = {
                    "id": f"00000000-0000-4000-8000-{index:012d}",
                    "operation": "update",
                    "created_at": now.isoformat(),
                    **fields,
                }
                store.save_draft(draft)
                for context in (plain, {**plain, "task_kind": "generic_update"}, applicable):
                    for alignment in ("omitted", "null", "empty", "populated"):
                        check = dict(context)
                        if alignment == "omitted":
                            check.pop("draft_check", None)
                        else:
                            check["draft_check"] = {
                                "null": None,
                                "empty": {},
                                "populated": applicable["draft_check"],
                            }[alignment]
                        path.write_text(json.dumps(check))
                        path.chmod(0o600)
                        with self.subTest(case=index, mode=check["mode"], alignment=alignment):
                            with self.assertRaises(preferences.PreferenceValidationError) as cm:
                                preferences.validate_preference_context(check, draft=draft, now=now)
                            self.assertIn(message, str(cm.exception))
                            out, err = io.StringIO(), io.StringIO()
                            with redirect_stdout(out), redirect_stderr(err):
                                code = cli.main(
                                    [
                                        "preferences",
                                        "validate",
                                        "--context",
                                        str(path),
                                        "--draft-id",
                                        draft["id"],
                                    ],
                                    store=store,
                                )
                            self.assertEqual(code, 1)
                            self.assertEqual(out.getvalue(), "")
                            self.assertIn(message, err.getvalue())
                            self.assertNotIn("Traceback", err.getvalue())
                            self.assertNotIn("SYNTH-CANARY", err.getvalue())

    def test_preflight_accepts_builder_generated_purchase_shapes(self) -> None:
        now = datetime.now(timezone.utc)
        applicable = _valid_context(checked_at=now, prohibited_memo_values=["READ-ONLY-CANARY"])
        contexts = (
            applicable,
            {
                "schema_version": 1,
                "mode": "none",
                "task_kind": "unrelated",
                "phase": "pre_apply",
                "checked_at": now.isoformat(),
            },
        )
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            store = StateStore(Path(tmp_dir) / "state")
            for index, operation in enumerate(
                ("purchase_create", "purchase_reconcile", "purchase_adopt")
            ):
                model = {
                    "id": f"00000000-0000-4000-8000-{index:012d}",
                    "plan_id": "plan-1",
                    "units": {"unit": {}},
                }
                steps = []
                if operation != "purchase_adopt":
                    steps.append(
                        purchases.child_shape(
                            "create",
                            model,
                            {"date": "2001-01-30", "amount": -1000, "category_id": "cat-1"},
                        )
                    )
                if operation == "purchase_reconcile":
                    steps.append(
                        purchases.child_shape(
                            "observe",
                            model,
                            {"memo": "READ-ONLY-CANARY"},
                            {"id": "tx-1", "date": "2001-01-30", "amount": -1000},
                        )
                    )
                draft = purchases.batch(store, model, operation, steps, {})
                for context in contexts:
                    context = {**context, "checked_at": datetime.now(timezone.utc).isoformat()}
                    with self.subTest(operation=operation, mode=context["mode"]):
                        report = preferences.validate_preference_context(
                            context,
                            draft=store.load_draft(draft["id"]),
                            now=datetime.now(timezone.utc),
                        )
                        self.assertTrue(report["valid"], report["issues"])

    def test_partial_and_nonobject_drafts(self) -> None:
        now = datetime.now(timezone.utc)
        context = {
            "schema_version": 1,
            "mode": "none",
            "task_kind": "unrelated",
            "phase": "draft",
            "checked_at": now.isoformat(),
        }
        for draft in ([], "SYNTH-CANARY", 42):
            with self.subTest(kind=type(draft)):
                with self.assertRaisesRegex(preferences.PreferenceValidationError, "draft must"):
                    preferences.validate_preference_context(context, draft=draft, now=now)
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            store = StateStore(Path(tmp_dir) / "state")
            draft = {
                "id": "00000000-0000-4000-8000-000000000012",
                "operation": "update",
                "created_at": now.isoformat(),
            }
            store.save_draft(draft)
            self.assertTrue(
                preferences.validate_preference_context(context, draft=draft, now=now)["valid"]
            )
            draft["payload"] = None
            store.save_draft(draft)
            with self.assertRaisesRegex(preferences.PreferenceValidationError, "draft.payload"):
                preferences.validate_preference_context(context, draft=draft, now=now)

    def test_low02_malformed_workflow_and_operation_rejected_cleanly(self) -> None:
        canary = "SYNTH-LOW02-CANARY-TOKEN"
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            now = datetime.now(timezone.utc)
            ctx = _valid_context(phase="pre_apply", checked_at=now)
            ctx_path = root / "ctx.json"
            ctx_path.write_text(json.dumps(ctx))
            os.chmod(ctx_path, 0o600)

            def _seal(
                draft_uuid: str,
                *,
                workflow: object = None,
                include_workflow: bool = True,
                operation: object = "update",
                payload: dict[str, object] | None = None,
            ) -> dict[str, object]:
                rec: dict[str, object] = {
                    "id": draft_uuid,
                    "created_at": (now - timedelta(seconds=5)).isoformat(),
                    "operation": operation,
                    "payload": {"memo": "Clean memo"} if payload is None else payload,
                }
                if include_workflow:
                    rec["workflow"] = workflow
                store.ensure()
                reviewed = {field: rec.get(field) for field in REVIEW_FIELDS}
                if not isinstance(operation, str) or operation not in {"create", "receipt_create"}:
                    reviewed["transaction_id"] = rec.get("transaction_id")
                raw = json.dumps(reviewed, sort_keys=True, separators=(",", ":"), allow_nan=False)
                rec["review_digest"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                draft_path = store.draft_path(draft_uuid)
                draft_path.write_text(json.dumps(rec))
                os.chmod(draft_path, 0o600)
                return rec

            malformed_cases: list[tuple[str, dict[str, object]]] = [
                (
                    "list_workflow",
                    _seal(
                        "00000000-0000-4000-8000-000000000301",
                        workflow=[canary],
                        operation="update",
                    ),
                ),
                (
                    "dict_workflow_with_memo_free_op",
                    _seal(
                        "00000000-0000-4000-8000-000000000302",
                        workflow={"bad": canary},
                        operation="delete",
                    ),
                ),
                (
                    "list_operation",
                    _seal(
                        "00000000-0000-4000-8000-000000000303",
                        include_workflow=False,
                        operation=[canary],
                    ),
                ),
                (
                    "dict_operation_with_memo_free_workflow",
                    _seal(
                        "00000000-0000-4000-8000-000000000304",
                        workflow="transaction_delete",
                        operation={"bad": canary},
                    ),
                ),
                (
                    "empty_workflow_string",
                    _seal(
                        "00000000-0000-4000-8000-000000000305",
                        workflow="   ",
                        operation="delete",
                    ),
                ),
                (
                    "empty_operation_string_with_memo_free_workflow",
                    _seal(
                        "00000000-0000-4000-8000-000000000306",
                        workflow="transaction_delete",
                        operation="",
                    ),
                ),
            ]

            for label, bad_draft in malformed_cases:
                with self.subTest(case=label):
                    try:
                        preferences.validate_preference_context(ctx, draft=bad_draft, now=now)
                    except preferences.PreferenceValidationError as exc:
                        self.assertNotIn(canary, str(exc))
                        self.assertNotIn("Traceback", str(exc))
                    except TypeError as exc:
                        self.fail(
                            f"Unhashable TypeError leaked instead of PreferenceValidationError: {exc}"
                        )
                    else:
                        self.fail(f"Expected PreferenceValidationError for malformed draft {label}")

                    # CLI path must also fail cleanly without traceback or canary reflection
                    out, err = io.StringIO(), io.StringIO()
                    try:
                        with redirect_stdout(out), redirect_stderr(err):
                            code = cli.main(
                                [
                                    "preferences",
                                    "validate",
                                    "--context",
                                    str(ctx_path),
                                    "--draft-id",
                                    str(bad_draft["id"]),
                                ],
                                store=store,
                            )
                    except TypeError as exc:
                        self.fail(f"CLI leaked TypeError for {label}: {exc}")
                    self.assertNotEqual(code, 0)
                    self.assertEqual(out.getvalue(), "")
                    self.assertNotIn("Traceback", err.getvalue())
                    self.assertNotIn(canary, out.getvalue() + err.getvalue())

            # Positive controls: missing workflow on generic draft, memo-free delete, and legacy split
            generic_no_wf = _seal(
                "00000000-0000-4000-8000-000000000311",
                include_workflow=False,
                operation="update",
                payload={"memo": "Clean generic update"},
            )
            self.assertTrue(
                preferences.validate_preference_context(ctx, draft=generic_no_wf, now=now)["valid"]
            )

            memo_free_delete = _seal(
                "00000000-0000-4000-8000-000000000312",
                workflow="transaction_delete",
                operation="delete",
                payload={},
            )
            self.assertTrue(
                preferences.validate_preference_context(ctx, draft=memo_free_delete, now=now)[
                    "valid"
                ]
            )

            legacy_split = _seal(
                "00000000-0000-4000-8000-000000000313",
                workflow="receipt_split",
                operation="receipt_split",
                payload={"memo": "Clean receipt", "subtransactions": [{"memo": "Line 1"}]},
            )
            self.assertTrue(
                preferences.validate_preference_context(ctx, draft=legacy_split, now=now)["valid"]
            )

            # StateStore.save_draft itself also hashes malformed operation without TypeError
            saved_list_op: dict[str, object] = {
                "id": "00000000-0000-4000-8000-000000000314",
                "created_at": (now - timedelta(seconds=5)).isoformat(),
                "operation": [canary],
                "payload": {"memo": "Clean memo"},
            }
            store.save_draft(saved_list_op)
            loaded_list_op = store.load_draft("00000000-0000-4000-8000-000000000314")
            try:
                preferences.validate_preference_context(ctx, draft=loaded_list_op, now=now)
            except preferences.PreferenceValidationError as exc:
                self.assertNotIn(canary, str(exc))
            except TypeError as exc:
                self.fail(
                    f"Unhashable TypeError leaked instead of PreferenceValidationError: {exc}"
                )
            else:
                self.fail("Expected PreferenceValidationError for saved list operation")

    def test_partial_update_drafts_inspect_retained_before_images(self) -> None:
        canary = "SYNTH-PARTIAL-UPD-CANARY"
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            ctx_path = root / "ctx.json"
            created = datetime.now(timezone.utc) - timedelta(seconds=10)
            now = datetime.now(timezone.utc)

            def _write_ctx(payload: dict[str, object]) -> None:
                ctx_path.write_text(json.dumps(payload))
                ctx_path.chmod(0o600)

            def _run_cli(draft_id: str) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = cli.main(
                        [
                            "preferences",
                            "validate",
                            "--context",
                            str(ctx_path),
                            "--draft-id",
                            draft_id,
                        ],
                        store=store,
                    )
                return rc, out.getvalue(), err.getvalue()

            applicable_draft_ctx = _valid_context(
                phase="draft",
                checked_at=now,
                prohibited_memo_values=[canary],
            )
            none_draft_ctx: dict[str, object] = {
                "schema_version": 1,
                "mode": "none",
                "task_kind": "generic_update",
                "phase": "draft",
                "checked_at": now.isoformat(),
            }

            # 1. Original failing reproduction: omitted payload + prohibited parent memo + non-list splits
            repro = {
                "id": "00000000-0000-4000-8000-000000000501",
                "operation": "update",
                "created_at": created.isoformat(),
                "before_invariants": {
                    "memo": f"Retained {canary}",
                    "subtransactions": "NOT-A-LIST",
                },
            }
            store.save_draft(repro)
            repro_path = store.draft_path(str(repro["id"]))
            repro_bytes_before = repro_path.read_bytes()
            loaded_repro = store.load_draft(str(repro["id"]))

            for check_ctx in (
                applicable_draft_ctx,
                none_draft_ctx,
                {**none_draft_ctx, "draft_check": None},
            ):
                _write_ctx(check_ctx)
                with self.assertRaisesRegex(
                    preferences.PreferenceValidationError,
                    r"draft\.payload\.inherited\.subtransactions",
                ) as cm:
                    preferences.validate_preference_context(check_ctx, draft=loaded_repro, now=now)
                self.assertNotIn(canary, str(cm.exception))
                rc, out_s, err_s = _run_cli(str(repro["id"]))
                self.assertEqual(rc, 1)
                self.assertEqual(out_s, "")
                self.assertNotIn("Traceback", err_s)
                self.assertNotIn(canary, err_s)
            self.assertEqual(repro_path.read_bytes(), repro_bytes_before)

            # 2. Structural errors isolated: malformed splits alone, malformed memo type, bad row,
            #    bad deleted flag, and non-object before-image containers (even without draft_check)
            structural_cases: tuple[tuple[dict[str, object], str], ...] = (
                (
                    {"before_invariants": {"subtransactions": "NOT-A-LIST"}},
                    r"draft\.payload\.inherited\.subtransactions",
                ),
                (
                    {"before_invariants": {"memo": 999}},
                    r"draft\.payload\.inherited\.memo",
                ),
                (
                    {"before_invariants": {"subtransactions": [canary]}},
                    r"draft\.payload\.inherited\.subtransactions\[0\]",
                ),
                (
                    {"before_invariants": {"subtransactions": [{"memo": "ok", "deleted": "no"}]}},
                    r"draft\.payload\.inherited\.subtransactions\[0\]\.deleted",
                ),
                ({"before_detail": [canary]}, r"draft\.before_detail"),
                ({"before_invariants": canary}, r"draft\.before_invariants"),
                ({"before_summary": 123}, r"draft\.before_summary"),
                (
                    {"payload": {"flag_color": "blue"}, "before_invariants": [canary]},
                    r"draft\.before_invariants",
                ),
            )
            for idx, (extra_fields, expected_pattern) in enumerate(structural_cases, start=2):
                bad_rec: dict[str, object] = {
                    "id": f"00000000-0000-4000-8000-0000000005{idx:02d}",
                    "operation": "update",
                    "created_at": created.isoformat(),
                    **extra_fields,
                }
                store.save_draft(bad_rec)
                loaded_bad = store.load_draft(str(bad_rec["id"]))
                for ctx_variant in (none_draft_ctx, applicable_draft_ctx):
                    with self.subTest(case=idx, mode=ctx_variant["mode"]):
                        _write_ctx(ctx_variant)
                        with self.assertRaisesRegex(
                            preferences.PreferenceValidationError, expected_pattern
                        ) as cm:
                            preferences.validate_preference_context(
                                ctx_variant, draft=loaded_bad, now=now
                            )
                        self.assertNotIn(canary, str(cm.exception))
                        rc, out_s, err_s = _run_cli(str(bad_rec["id"]))
                        self.assertEqual(rc, 1)
                        self.assertEqual(out_s, "")
                        self.assertNotIn(canary, err_s)

            # 3. Well-formed splits across supported inheriting update workflow/operation pairs:
            #    prohibited parent memo vs prohibited active split vs clean/deleted/shadowed controls
            inheriting_pairs: tuple[tuple[str | None, str], ...] = (
                (None, "update"),
                ("transactions", "update"),
                ("scheduled_transactions", "scheduled_update"),
                ("purchase_step", "update"),
            )
            seq = 20
            for wf, op in inheriting_pairs:
                for kind, before_fields, expect_ready in (
                    (
                        "prohibited_parent",
                        {
                            "before_invariants": {
                                "memo": f"Parent {canary}",
                                "subtransactions": [{"memo": "Clean split", "deleted": False}],
                            }
                        },
                        False,
                    ),
                    (
                        "prohibited_active_split",
                        {
                            "before_invariants": {
                                "memo": "Clean parent",
                                "subtransactions": [{"memo": f"Split {canary}", "deleted": False}],
                            }
                        },
                        False,
                    ),
                    (
                        "deleted_split_ignored_and_clean_retained",
                        {
                            "before_invariants": {
                                "memo": "Clean parent",
                                "subtransactions": [
                                    {"memo": f"Deleted {canary}", "deleted": True},
                                    {"memo": "Active clean", "deleted": False},
                                ],
                            }
                        },
                        True,
                    ),
                    (
                        "shadowed_stale_container_not_merged",
                        {
                            "before_detail": {
                                "memo": "Higher-priority clean",
                                "subtransactions": [{"memo": "Fresh clean", "deleted": False}],
                            },
                            "before_invariants": {
                                "memo": f"Shadowed {canary}",
                                "subtransactions": [
                                    {"memo": f"Shadowed split {canary}", "deleted": False}
                                ],
                            },
                            "before_summary": {"memo": f"Summary {canary}"},
                        },
                        True,
                    ),
                    (
                        "explicit_null_clear_in_higher_priority_container",
                        {
                            "before_detail": {"memo": None, "subtransactions": None},
                            "before_summary": {"memo": f"Cleared {canary}"},
                        },
                        True,
                    ),
                    ("absent_before_images", {}, True),
                ):
                    seq += 1
                    rec: dict[str, object] = {
                        "id": f"00000000-0000-4000-8000-0000000005{seq:02d}",
                        "operation": op,
                        "created_at": created.isoformat(),
                        **before_fields,
                    }
                    if wf is not None:
                        rec["workflow"] = wf
                    store.save_draft(rec)
                    rec_path = store.draft_path(str(rec["id"]))
                    before_disk = rec_path.read_bytes()
                    loaded = store.load_draft(str(rec["id"]))
                    with self.subTest(wf=wf, op=op, kind=kind):
                        _write_ctx(applicable_draft_ctx)
                        rep = preferences.validate_preference_context(
                            applicable_draft_ctx, draft=loaded, now=now
                        )
                        self.assertEqual(rep["draft_ready"], expect_ready, rep["issues"])
                        self.assertEqual(rep["valid"], expect_ready, rep["issues"])
                        if not expect_ready:
                            self.assertEqual(rep["issues"][0]["code"], "prohibited_memo_value")
                        self.assertNotIn(canary, json.dumps(rep))
                        rc, out_s, err_s = _run_cli(str(rec["id"]))
                        self.assertEqual(rc, 0 if expect_ready else 1)
                        self.assertNotIn(canary, out_s + err_s)

                        # When prohibited rules are unconfigured (mode="none"), well-formed records pass
                        _write_ctx(none_draft_ctx)
                        rep_none = preferences.validate_preference_context(
                            none_draft_ctx, draft=loaded, now=now
                        )
                        self.assertTrue(rep_none["valid"])
                        self.assertEqual(rec_path.read_bytes(), before_disk)

            # 4. Omitted update payload in pre_apply still fails; explicit null/str/list payloads fail;
            #    delete-only before-image with canary is never treated as a proposed write.
            pre_apply_ctx = _valid_context(
                phase="pre_apply", checked_at=now, prohibited_memo_values=[canary]
            )
            partial_for_pre = store.load_draft("00000000-0000-4000-8000-000000000523")
            with self.assertRaisesRegex(preferences.PreferenceValidationError, r"draft\.payload"):
                preferences.validate_preference_context(
                    pre_apply_ctx, draft=partial_for_pre, now=now
                )

            for idx_bad_p, bad_p in enumerate((None, canary, [canary]), start=80):
                bad_p_rec: dict[str, object] = {
                    "id": f"00000000-0000-4000-8000-0000000005{idx_bad_p:02d}",
                    "operation": "update",
                    "created_at": created.isoformat(),
                    "payload": bad_p,
                }
                store.save_draft(bad_p_rec)
                with self.assertRaisesRegex(
                    preferences.PreferenceValidationError, r"draft\.payload"
                ) as cm:
                    preferences.validate_preference_context(
                        applicable_draft_ctx,
                        draft=store.load_draft(str(bad_p_rec["id"])),
                        now=now,
                    )
                self.assertNotIn(canary, str(cm.exception))

            del_draft: dict[str, object] = {
                "id": "00000000-0000-4000-8000-000000000590",
                "workflow": "transaction_delete",
                "operation": "delete",
                "created_at": created.isoformat(),
                "before_detail": {"memo": f"Deleted {canary}"},
                "before_invariants": {"memo": f"Deleted {canary}"},
            }
            store.save_draft(del_draft)
            self.assertTrue(
                preferences.validate_preference_context(
                    pre_apply_ctx, draft=store.load_draft(str(del_draft["id"])), now=now
                )["valid"]
            )

    def test_materialized_purchase_step_observe_preflight_and_execution_guards(self) -> None:
        obs_canary = "SYNTH-OBS-READONLY-CANARY"
        write_canary = "SYNTH-WRITABLE-STEP-CANARY"
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            store.save_config({"terms_acknowledged_version": TERMS_VERSION, "plan_id": "plan-1"})
            ctx_path = root / "ctx.json"

            model = {
                "id": "00000000-0000-4000-8000-000000000600",
                "plan_id": "plan-1",
                "account_id": "acc-1",
                "units": {"u1": {}},
            }
            snapshot = {
                "id": "tx-obs-1",
                "account_id": "acc-1",
                "date": "2001-01-30",
                "amount": -1000,
                "payee_id": "payee-1",
                "category_id": "cat-1",
                "memo": f"Existing {obs_canary}",
                "cleared": "cleared",
                "approved": True,
                "deleted": False,
                "subtransactions": [],
            }
            obs_step = purchases.child_shape(
                "observe", model, {"memo": f"Existing {obs_canary}"}, snapshot
            )
            create_step = purchases.child_shape(
                "create",
                model,
                {
                    "account_id": "acc-1",
                    "date": "2001-01-31",
                    "amount": -2000,
                    "category_id": "cat-1",
                    "memo": "Clean pending estimate",
                },
            )
            parent = purchases.batch(
                store, model, "purchase_reconcile", [obs_step, create_step], {}
            )
            materialized_obs = purchase_workflow.ensure_child(store, parent, obs_step)
            materialized_create = purchase_workflow.ensure_child(store, parent, create_step)
            reloaded_obs = store.load_draft(str(materialized_obs["id"]))
            self.assertEqual(reloaded_obs["workflow"], "purchase_step")
            self.assertEqual(reloaded_obs["operation"], "observe")

            now = datetime.now(timezone.utc)
            for phase in ("draft", "pre_apply"):
                applicable = _valid_context(
                    phase=phase,
                    checked_at=now,
                    prohibited_memo_values=[obs_canary, write_canary],
                )
                plain: dict[str, object] = {
                    "schema_version": 1,
                    "mode": "none",
                    "task_kind": "unrelated",
                    "phase": phase,
                    "checked_at": now.isoformat(),
                }
                # Parent batch passes
                parent_rep = preferences.validate_preference_context(
                    applicable, draft=store.load_draft(str(parent["id"])), now=now
                )
                self.assertTrue(parent_rep["valid"], parent_rep["issues"])

                # Materialized standalone purchase_step observe child passes API and CLI in both phases
                for check_ctx in (applicable, plain):
                    ctx_path.write_text(json.dumps(check_ctx))
                    ctx_path.chmod(0o600)
                    with self.subTest(phase=phase, mode=check_ctx["mode"]):
                        try:
                            child_rep = preferences.validate_preference_context(
                                check_ctx, draft=reloaded_obs, now=now
                            )
                        except preferences.PreferenceValidationError as exc:
                            self.fail(
                                f"Valid materialized purchase_step observe child failed: {exc}"
                            )
                        self.assertTrue(child_rep["valid"], child_rep["issues"])
                        self.assertTrue(child_rep["draft_ready"])
                        self.assertNotIn(obs_canary, json.dumps(child_rep))

                        out, err = io.StringIO(), io.StringIO()
                        with redirect_stdout(out), redirect_stderr(err):
                            rc = cli.main(
                                [
                                    "preferences",
                                    "validate",
                                    "--context",
                                    str(ctx_path),
                                    "--draft-id",
                                    str(reloaded_obs["id"]),
                                ],
                                store=store,
                            )
                        self.assertEqual(rc, 0, err.getvalue())

                # Context's own proposed_memos still undergo normal prohibited-value checks
                dirty_ctx = _valid_context(
                    phase=phase,
                    checked_at=now,
                    prohibited_memo_values=[obs_canary],
                )
                dirty_dc = dict(dirty_ctx["draft_check"])  # type: ignore[arg-type]
                dirty_dc["proposed_memos"] = [f"Proposed {obs_canary}"]
                dirty_ctx["draft_check"] = dirty_dc
                try:
                    dirty_rep = preferences.validate_preference_context(
                        dirty_ctx, draft=reloaded_obs, now=now
                    )
                except preferences.PreferenceValidationError as exc:
                    self.fail(f"Valid materialized purchase_step observe child failed: {exc}")
                self.assertFalse(dirty_rep["draft_ready"])
                self.assertEqual(dirty_rep["issues"][0]["code"], "prohibited_memo_value")

            # Mixed parent batch with an observe step and a dirty writable step still flags writable memo
            dirty_write_step = purchases.child_shape(
                "create",
                model,
                {
                    "account_id": "acc-1",
                    "date": "2001-01-31",
                    "amount": -2000,
                    "category_id": "cat-1",
                    "memo": f"Writable {write_canary}",
                },
            )
            mixed_model = {
                "id": "00000000-0000-4000-8000-000000000601",
                "plan_id": "plan-1",
                "account_id": "acc-1",
                "units": {"u1": {}},
            }
            mixed_parent = purchases.batch(
                store, mixed_model, "purchase_reconcile", [obs_step, dirty_write_step], {}
            )
            fresh_now = datetime.now(timezone.utc)
            mixed_ctx = _valid_context(
                phase="pre_apply",
                checked_at=fresh_now,
                prohibited_memo_values=[obs_canary, write_canary],
            )
            mixed_rep = preferences.validate_preference_context(
                mixed_ctx, draft=store.load_draft(str(mixed_parent["id"])), now=fresh_now
            )
            self.assertFalse(mixed_rep["draft_ready"])
            self.assertEqual(mixed_rep["issues"][0]["code"], "prohibited_memo_value")

            # Missing payload in pre_apply and malformed payloads on purchase_step observe fail
            created_ts = (fresh_now - timedelta(seconds=5)).isoformat()
            no_payload_obs: dict[str, object] = {
                "id": "00000000-0000-4000-8000-000000000610",
                "workflow": "purchase_step",
                "operation": "observe",
                "created_at": created_ts,
            }
            store.save_draft(no_payload_obs)
            with self.assertRaisesRegex(preferences.PreferenceValidationError, r"draft\.payload"):
                preferences.validate_preference_context(
                    mixed_ctx, draft=store.load_draft(str(no_payload_obs["id"])), now=fresh_now
                )
            for idx_p, bad_p in enumerate((None, [obs_canary], obs_canary, 42), start=11):
                bad_obs: dict[str, object] = {
                    "id": f"00000000-0000-4000-8000-0000000006{idx_p:02d}",
                    "workflow": "purchase_step",
                    "operation": "observe",
                    "created_at": created_ts,
                    "payload": bad_p,
                }
                store.save_draft(bad_obs)
                for ph in ("draft", "pre_apply"):
                    ph_ctx = _valid_context(phase=ph, checked_at=fresh_now)
                    with self.assertRaisesRegex(
                        preferences.PreferenceValidationError, r"draft\.payload"
                    ) as cm:
                        preferences.validate_preference_context(
                            ph_ctx, draft=store.load_draft(str(bad_obs["id"])), now=fresh_now
                        )
                    self.assertNotIn(obs_canary, str(cm.exception))

            # Generic, transactions, receipt, purchase_batch, and unknown workflows with observe fail
            for idx_wf, bad_wf in enumerate(
                (None, "transactions", "receipt_split", "purchase_batch", "unknown_wf"), start=20
            ):
                bad_wf_rec: dict[str, object] = {
                    "id": f"00000000-0000-4000-8000-0000000006{idx_wf:02d}",
                    "operation": "observe",
                    "created_at": created_ts,
                    "payload": {},
                }
                if bad_wf is not None:
                    bad_wf_rec["workflow"] = bad_wf
                store.save_draft(bad_wf_rec)
                with self.assertRaisesRegex(
                    preferences.PreferenceValidationError, r"draft\.workflow/operation"
                ):
                    preferences.validate_preference_context(
                        mixed_ctx, draft=store.load_draft(str(bad_wf_rec["id"])), now=fresh_now
                    )

            # Direct child execution, resume, and reconcile remain strictly blocked before any transport call
            transport_calls: list[str] = []

            def forbidden_client() -> object:
                transport_calls.append("client_created")
                raise AssertionError("Transport client must never be constructed")

            for command in ("apply", "resume", "reconcile"):
                with self.assertRaisesRegex(
                    preferences.CliError, "Not a supported transaction draft"
                ):
                    transaction_workflow.execute(
                        store,
                        str(reloaded_obs["id"]),
                        command=command,
                        confirm=str(reloaded_obs["id"]),
                        client_factory=forbidden_client,  # type: ignore[arg-type]
                    )
                cli_args = ["drafts", command, str(reloaded_obs["id"])]
                if command in {"apply", "resume"}:
                    cli_args.extend(["--confirm", str(reloaded_obs["id"])])
                out, err = io.StringIO(), io.StringIO()
                with (
                    patch.object(utils, "_client", side_effect=forbidden_client),
                    redirect_stdout(out),
                    redirect_stderr(err),
                ):
                    rc = cli.main(cli_args, store=store)
                self.assertEqual(rc, 1)

            with self.assertRaisesRegex(
                preferences.CliError, "Purchase child drafts cannot execute directly"
            ):
                purchase_workflow.require_step_authority(
                    store, store.load_draft(str(materialized_create["id"]))
                )
            with self.assertRaisesRegex(
                preferences.CliError, "Purchase child drafts cannot execute directly"
            ):
                transaction_workflow.execute(
                    store,
                    str(materialized_create["id"]),
                    command="apply",
                    confirm=str(materialized_create["id"]),
                    client_factory=forbidden_client,  # type: ignore[arg-type]
                )
            self.assertEqual(transport_calls, [])
