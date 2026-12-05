# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta

"""Safety, storage, seal, pre-apply, and privacy canary tests for preferences."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from budget_tools import cli
from budget_tools.state import StateStore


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
            with redirect_stderr(err_exp):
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
