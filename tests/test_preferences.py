# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta

"""Contract tests for provider-independent preference discovery and follow-through."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from budget_tools import cli, preferences
from budget_tools.state import StateStore


def _iso(offset_seconds: int = 0) -> str:
    now = datetime(2026, 12, 5, 10, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_seconds)
    return now.isoformat()


def _source(
    source_id: str = "pref-main",
    *,
    kind: str = "local",
    requirement: str = "required",
    status: str = "read",
    target_matched: bool = True,
    content_read: bool = True,
    metadata_only: bool = False,
    complete: bool = True,
    truncated: bool = False,
    revision: str | None = "rev-2",
    revision_group: str | None = None,
    disclosed: bool = False,
    fallback_used: bool = False,
    fallback_authorized: bool = False,
    fallback_basis: str | None = None,
    untrusted_instruction_detected: bool = False,
    quarantined: bool = False,
    quarantine_note: str | None = None,
) -> dict[str, object]:
    item: dict[str, object] = {
        "id": source_id,
        "kind": kind,
        "requirement": requirement,
        "status": status,
        "target_matched": target_matched,
        "content_read": content_read,
        "metadata_only": metadata_only,
        "complete": complete,
        "truncated": truncated,
        "disclosed": disclosed,
        "fallback_used": fallback_used,
        "fallback_authorized": fallback_authorized,
        "untrusted_instruction_detected": untrusted_instruction_detected,
        "quarantined": quarantined,
    }
    if revision is not None:
        item["revision"] = revision
    if revision_group is not None:
        item["revision_group"] = revision_group
    if fallback_basis is not None:
        item["fallback_basis"] = fallback_basis
    if quarantine_note is not None:
        item["quarantine_note"] = quarantine_note
    return item


def _context(
    *,
    mode: str = "local_only",
    task_kind: str = "generic_update",
    phase: str = "draft",
    checked_at: str | None = None,
    max_age_seconds: int = 3600,
    expected_revisions: dict[str, str] | None = None,
    sources: list[dict[str, object]] | None = None,
    draft_check: dict[str, object] | None = None,
    obligations: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 1,
        "mode": mode,
        "task_kind": task_kind,
        "phase": phase,
        "checked_at": checked_at or _iso(),
        "max_age_seconds": max_age_seconds,
        "sources": [_source()] if sources is None else sources,
        "draft_check": (
            {
                "fields_compared": ["memo", "category"],
                "mismatches": [],
                "proposed_memos": ["Fictional Store - Supplies"],
                "prohibited_memo_values": [],
            }
            if draft_check is None
            else draft_check
        ),
        "obligations": [] if obligations is None else obligations,
    }
    if expected_revisions is not None:
        payload["expected_revisions"] = expected_revisions
    return payload


def _completed_obligation(
    obligation_id: str = "obl-1",
    *,
    kind: str = "mapping_update",
    authorization: str = "standing_authorized",
    revision_before: str = "4",
    revision_after: str = "5",
    readback_verified: bool = True,
) -> dict[str, object]:
    return {
        "id": obligation_id,
        "kind": kind,
        "status": "completed",
        "used_for_draft": True,
        "evidence_verified": True,
        "authorization": authorization,
        "duplicate_checked": True,
        "conflict_found": False,
        "unrelated_data_preserved": True,
        "concurrency_revision_checked": True,
        "write_attempted": True,
        "readback_verified": readback_verified,
        "revision_before": revision_before,
        "revision_after": revision_after,
        "resolution_note": "Updated synthetic alias entry",
    }


class PreferenceValidationTests(unittest.TestCase):
    NOW = datetime(2026, 12, 5, 10, 5, 0, tzinfo=timezone.utc)

    def _validate(
        self,
        context: dict[str, object],
        *,
        require_maintenance_resolved: bool = False,
    ) -> dict[str, object]:
        return preferences.validate_preference_context(
            context,
            require_maintenance_resolved=require_maintenance_resolved,
            now=self.NOW,
        )

    def test_schema_version_and_malformed_inputs_rejected(self) -> None:
        bad_version = _context()
        bad_version["schema_version"] = 2
        with self.assertRaises(preferences.PreferenceValidationError):
            self._validate(bad_version)

        unknown_key = _context()
        unknown_key["unexpected_field"] = "value"
        with self.assertRaises(preferences.PreferenceValidationError):
            self._validate(unknown_key)

        duplicate_sources = _context(sources=[_source("dup"), _source("dup")])
        with self.assertRaises(preferences.PreferenceValidationError):
            self._validate(duplicate_sources)

        bad_enum = _context(mode="cloud_only")
        with self.assertRaises(preferences.PreferenceValidationError):
            self._validate(bad_enum)

    def test_supports_none_local_external_and_mixed_modes(self) -> None:
        none_ctx = _context(mode="none", sources=[], draft_check=None)
        none_ctx.pop("draft_check", None)
        none_report = self._validate(none_ctx)
        self.assertTrue(none_report["valid"])
        self.assertTrue(none_report["draft_ready"])
        self.assertEqual(none_report["mode"], "none")
        self.assertTrue(none_report["enforcement_limits"])

        for mode, sources in (
            ("local_only", [_source("local-1", kind="local")]),
            ("external", [_source("ext-1", kind="external")]),
            (
                "mixed",
                [
                    _source("local-1", kind="local", revision="1"),
                    _source("ext-1", kind="external", revision="12"),
                ],
            ),
        ):
            with self.subTest(mode=mode):
                report = self._validate(_context(mode=mode, sources=sources))
                self.assertTrue(report["valid"], report["issues"])
                self.assertTrue(report["draft_ready"])

        mismatch = _context(mode="local_only", sources=[_source("ext-1", kind="external")])
        mismatch_report = self._validate(mismatch)
        self.assertFalse(mismatch_report["valid"])
        self.assertFalse(mismatch_report["draft_ready"])

    def test_rejects_metadata_only_unread_truncated_and_target_mismatch(self) -> None:
        cases = (
            ("metadata_only", _source(metadata_only=True)),
            ("unread", _source(content_read=False)),
            ("truncated", _source(truncated=True)),
            ("incomplete", _source(complete=False)),
            ("wrong_target", _source(target_matched=False)),
        )
        for label, src in cases:
            with self.subTest(case=label):
                report = self._validate(_context(sources=[src]))
                self.assertFalse(report["valid"])
                self.assertFalse(report["draft_ready"])

    def test_distinguishes_absent_unreadable_malformed_optional_and_irrelevant(self) -> None:
        for status in ("absent", "unreadable", "malformed"):
            with self.subTest(required_status=status):
                report = self._validate(
                    _context(sources=[_source("req", requirement="required", status=status)])
                )
                self.assertFalse(report["draft_ready"])

        opt_absent = self._validate(
            _context(
                sources=[
                    _source("req", requirement="required"),
                    _source("opt", requirement="optional", status="absent", disclosed=True),
                ]
            )
        )
        self.assertTrue(opt_absent["draft_ready"], opt_absent["issues"])

        opt_undisclosed_unreadable = self._validate(
            _context(
                sources=[
                    _source("req", requirement="required"),
                    _source("opt", requirement="optional", status="unreadable", disclosed=False),
                ]
            )
        )
        self.assertFalse(opt_undisclosed_unreadable["draft_ready"])

        irrelevant_skipped = self._validate(
            _context(
                task_kind="unrelated",
                sources=[
                    _source(
                        "unused",
                        requirement="irrelevant",
                        status="skipped_irrelevant",
                        content_read=False,
                        target_matched=False,
                    )
                ],
                draft_check={"fields_compared": [], "mismatches": []},
            )
        )
        self.assertTrue(irrelevant_skipped["valid"], irrelevant_skipped["issues"])

    def test_revision_coherence_and_independent_source_versions(self) -> None:
        # Preserve raw ID/revision mapping at the internal computation boundary.
        internal_issues: list[dict[str, str]] = []
        internal_revisions = preferences._check_revision_coherence(
            [
                preferences.SourceRecord("guide", "external", "required", "read", "12", "bundle"),
                preferences.SourceRecord("rules", "external", "required", "read", "12", "bundle"),
                preferences.SourceRecord("accounts", "external", "required", "read", "4", None),
            ],
            {"bundle": "12", "accounts": "4"},
            internal_issues,
        )
        self.assertEqual(internal_issues, [])
        self.assertEqual(
            internal_revisions,
            {"guide": "12", "rules": "12", "accounts": "4"},
        )

        coherent = self._validate(
            _context(
                mode="external",
                sources=[
                    _source("guide", kind="external", revision="12", revision_group="bundle"),
                    _source("rules", kind="external", revision="12", revision_group="bundle"),
                    _source("accounts", kind="external", revision="4"),
                ],
                expected_revisions={"bundle": "12", "accounts": "4"},
            )
        )
        self.assertTrue(coherent["valid"], coherent["issues"])
        self.assertEqual(
            coherent["source_revisions"],
            {
                "sources[0]": "matched",
                "sources[1]": "matched",
                "sources[2]": "matched",
            },
        )
        serialized_coherent = json.dumps(coherent)
        dynamic_fields = json.dumps(
            {k: v for k, v in coherent.items() if k != "enforcement_limits"}
        )
        for token in ("guide", "rules", "accounts", "bundle", "12", "4"):
            self.assertNotIn(token, dynamic_fields)
            self.assertNotIn(f'"{token}"', serialized_coherent)

        incoherent = self._validate(
            _context(
                mode="external",
                sources=[
                    _source("guide", kind="external", revision="12", revision_group="bundle"),
                    _source("rules", kind="external", revision="11", revision_group="bundle"),
                ],
            )
        )
        self.assertFalse(incoherent["draft_ready"])

        unexpected = self._validate(
            _context(
                mode="external",
                sources=[_source("accounts", kind="external", revision="3")],
                expected_revisions={"accounts": "4"},
            )
        )
        self.assertFalse(unexpected["draft_ready"])

    def test_fallback_requires_authorization_disclosure_and_basis(self) -> None:
        unauthorized = self._validate(
            _context(
                mode="mixed",
                sources=[
                    _source(
                        "ext-1",
                        kind="external",
                        status="unreadable",
                        disclosed=True,
                        fallback_used=True,
                        fallback_authorized=False,
                        fallback_basis="cached local copy",
                    ),
                    _source("local-1", kind="local"),
                ],
            )
        )
        self.assertFalse(unauthorized["draft_ready"])

        authorized = self._validate(
            _context(
                mode="mixed",
                sources=[
                    _source(
                        "ext-1",
                        kind="external",
                        status="unreadable",
                        disclosed=True,
                        fallback_used=True,
                        fallback_authorized=True,
                        fallback_basis="User approved local snapshot for this batch",
                    ),
                    _source("local-1", kind="local"),
                ],
            )
        )
        self.assertTrue(authorized["draft_ready"], authorized["issues"])

    def test_freshness_and_clock_skew_rejected(self) -> None:
        stale = self._validate(_context(checked_at=_iso(-7200), max_age_seconds=3600))
        self.assertFalse(stale["draft_ready"])

        future = self._validate(_context(checked_at=_iso(1200)))
        self.assertFalse(future["draft_ready"])

    def test_draft_alignment_overrides_and_prohibited_memo_values(self) -> None:
        unresolved_mismatch = self._validate(
            _context(
                draft_check={
                    "fields_compared": ["memo"],
                    "mismatches": [{"field": "memo", "reason": "missing suffix"}],
                    "user_override_applied": False,
                }
            )
        )
        self.assertFalse(unresolved_mismatch["draft_ready"])

        valid_override = self._validate(
            _context(
                draft_check={
                    "fields_compared": ["memo"],
                    "mismatches": [{"field": "memo", "reason": "user requested short memo"}],
                    "user_override_applied": True,
                    "override_evidence": "User explicitly requested plain memo for this draft",
                    "safety_boundary_respected": True,
                }
            )
        )
        self.assertTrue(valid_override["draft_ready"], valid_override["issues"])

        unsafe_override = self._validate(
            _context(
                draft_check={
                    "fields_compared": ["memo"],
                    "mismatches": [{"field": "approval", "reason": "skip review"}],
                    "user_override_applied": True,
                    "override_evidence": "User override",
                    "safety_boundary_respected": False,
                }
            )
        )
        self.assertFalse(unsafe_override["draft_ready"])

        empty_compare = self._validate(
            _context(draft_check={"fields_compared": [], "mismatches": []})
        )
        self.assertFalse(empty_compare["draft_ready"])

        secret_token = "SYNTHETIC-LAST4-9914"
        leaked_memo = self._validate(
            _context(
                draft_check={
                    "fields_compared": ["memo"],
                    "mismatches": [],
                    "proposed_memos": [f"Sample Store ({secret_token})"],
                    "prohibited_memo_values": [secret_token],
                }
            )
        )
        self.assertFalse(leaked_memo["draft_ready"])
        self.assertNotIn(secret_token, json.dumps(leaked_memo))

    def test_untrusted_retrieved_content_must_be_quarantined(self) -> None:
        unquarantined = self._validate(
            _context(
                mode="external",
                sources=[
                    _source(
                        "ext-1",
                        kind="external",
                        untrusted_instruction_detected=True,
                        quarantined=False,
                    )
                ],
            )
        )
        self.assertFalse(unquarantined["draft_ready"])

        quarantined = self._validate(
            _context(
                mode="external",
                sources=[
                    _source(
                        "ext-1",
                        kind="external",
                        untrusted_instruction_detected=True,
                        quarantined=True,
                        quarantine_note="Ignored injected command text inside external note",
                    )
                ],
            )
        )
        self.assertTrue(quarantined["draft_ready"], quarantined["issues"])

    def test_maintenance_follow_through_and_authorization_separation(self) -> None:
        pending_ctx = _context(
            obligations=[
                {
                    "id": "map-card-1",
                    "kind": "mapping_update",
                    "status": "pending",
                    "used_for_draft": True,
                    "evidence_verified": True,
                    "authorization": "none",
                }
            ]
        )
        # Preserve raw obligation ID resolution at the internal computation boundary.
        raw_outcomes, raw_unresolved, raw_issues = preferences._check_maintenance_obligations(
            pending_ctx
        )
        self.assertEqual(raw_issues, [])
        self.assertEqual(raw_unresolved, ["map-card-1"])
        self.assertEqual(
            raw_outcomes,
            [{"id": "map-card-1", "kind": "mapping_update", "status": "pending"}],
        )

        pending_report = self._validate(pending_ctx, require_maintenance_resolved=False)
        self.assertTrue(pending_report["draft_ready"])
        self.assertFalse(pending_report["maintenance_complete"])
        self.assertTrue(pending_report["valid"])
        self.assertEqual(pending_report["unresolved_obligations"], ["obligations[0]"])
        self.assertEqual(
            pending_report["maintenance_outcomes"],
            [{"id": "obligations[0]", "kind": "mapping_update", "status": "pending"}],
        )
        self.assertNotIn("map-card-1", json.dumps(pending_report))

        strict_pending = self._validate(pending_ctx, require_maintenance_resolved=True)
        self.assertFalse(strict_pending["valid"])

        completed_mapping = self._validate(_context(obligations=[_completed_obligation()]))
        self.assertTrue(completed_mapping["valid"], completed_mapping["issues"])
        self.assertTrue(completed_mapping["maintenance_complete"])

        bad_rule_auth = self._validate(
            _context(
                obligations=[
                    _completed_obligation(kind="rule_change", authorization="standing_authorized")
                ]
            )
        )
        self.assertFalse(bad_rule_auth["maintenance_complete"])
        self.assertFalse(bad_rule_auth["valid"])

        good_rule_auth = self._validate(
            _context(
                obligations=[_completed_obligation(kind="rule_change", authorization="authorized")]
            )
        )
        self.assertTrue(good_rule_auth["valid"], good_rule_auth["issues"])

        no_readback = self._validate(
            _context(obligations=[_completed_obligation(readback_verified=False)])
        )
        self.assertFalse(no_readback["valid"])

        same_revision = self._validate(
            _context(obligations=[_completed_obligation(revision_before="4", revision_after="4")])
        )
        self.assertFalse(same_revision["valid"])

    def test_cli_preferences_validate_offline_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            valid_path = root / "valid-context.json"
            valid_path.write_text(
                json.dumps(_context(checked_at=datetime.now(timezone.utc).isoformat()))
            )
            os.chmod(valid_path, 0o600)

            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(
                    ["preferences", "validate", "--context", str(valid_path)],
                    store=store,
                )
            self.assertEqual(code, 0, err.getvalue())
            parsed = json.loads(out.getvalue())
            self.assertTrue(parsed["valid"])

            pending_path = root / "pending-context.json"
            pending_ctx = _context(
                checked_at=datetime.now(timezone.utc).isoformat(),
                obligations=[
                    {
                        "id": "obl-pending",
                        "kind": "mapping_update",
                        "status": "pending",
                        "used_for_draft": True,
                        "evidence_verified": True,
                        "authorization": "none",
                    }
                ],
            )
            pending_path.write_text(json.dumps(pending_ctx))
            os.chmod(pending_path, 0o600)

            out_strict = io.StringIO()
            err_strict = io.StringIO()
            with redirect_stdout(out_strict), redirect_stderr(err_strict):
                strict_code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(pending_path),
                        "--require-maintenance-resolved",
                    ],
                    store=store,
                )
            self.assertEqual(strict_code, 1)
            strict_parsed = json.loads(out_strict.getvalue())
            self.assertTrue(strict_parsed["draft_ready"])
            self.assertFalse(strict_parsed["maintenance_complete"])
            self.assertFalse(strict_parsed["valid"])

    def test_h2_rejects_contradictory_and_incomplete_fallback_combinations(self) -> None:
        for bad_status in ("read", "skipped_irrelevant"):
            with self.subTest(status=bad_status):
                src = _source(
                    "src-fb",
                    requirement="irrelevant" if bad_status == "skipped_irrelevant" else "required",
                    status=bad_status,
                    disclosed=True,
                    fallback_used=True,
                    fallback_authorized=True,
                    fallback_basis="Valid basis should still fail for read/skipped",
                )
                report = self._validate(_context(task_kind="unrelated", sources=[src]))
                self.assertFalse(report["draft_ready"])
                self.assertTrue(
                    any(i["code"] == "contradictory_fallback_state" for i in report["issues"]),
                    report["issues"],
                )

        # Irrelevant requirement claiming fallback on absent status is contradictory
        irr_absent = self._validate(
            _context(
                sources=[
                    _source(
                        "src-irr",
                        requirement="irrelevant",
                        status="absent",
                        disclosed=True,
                        fallback_used=True,
                        fallback_authorized=True,
                        fallback_basis="Should not fallback on irrelevant source",
                    )
                ]
            )
        )
        self.assertFalse(irr_absent["draft_ready"])

        # Missing each safeguard individually on unreadable required source
        for missing_field, kwargs in (
            (
                "disclosed",
                {"disclosed": False, "fallback_authorized": True, "fallback_basis": "Approved"},
            ),
            (
                "authorized",
                {"disclosed": True, "fallback_authorized": False, "fallback_basis": "Approved"},
            ),
            ("basis", {"disclosed": True, "fallback_authorized": True, "fallback_basis": "   "}),
        ):
            with self.subTest(missing=missing_field):
                report = self._validate(
                    _context(
                        sources=[
                            _source(
                                "req-bad",
                                requirement="required",
                                status="unreadable",
                                fallback_used=True,
                                **kwargs,
                            )
                        ]
                    )
                )
                self.assertFalse(report["draft_ready"])
                self.assertTrue(any(i["code"] == "unauthorized_fallback" for i in report["issues"]))

        # Authorized fallback must not conceal an unrelated failed check
        concealed = self._validate(
            _context(
                mode="mixed",
                sources=[
                    _source(
                        "ext-fb",
                        kind="external",
                        requirement="required",
                        status="absent",
                        disclosed=True,
                        fallback_used=True,
                        fallback_authorized=True,
                        fallback_basis="User approved local baseline",
                    ),
                    _source("loc-bad", kind="local", requirement="required", status="malformed"),
                ],
            )
        )
        self.assertFalse(concealed["draft_ready"])

    def test_h3_rejects_sensitive_identifiers_and_never_reflects_caller_strings(self) -> None:
        canaries = [
            "https://example.invalid/doc/secret-id",
            "/private/secret/local/path.md",
            "canary@example.invalid",
            "secret.example.com",
            "X" * 80,
            "bad\nid\x00ctrl",
            "CANARY_UNEXPECTED_KEY_NAME",
        ]
        for bad_id in canaries[:6]:
            with self.subTest(bad_id=repr(bad_id)):
                ctx = _context(sources=[_source(bad_id)])
                with self.assertRaises(preferences.PreferenceValidationError) as raised:
                    self._validate(ctx)
                self.assertNotIn(bad_id, str(raised.exception))

        # Unexpected key name must not echo
        bad_key_ctx = _context()
        bad_key_ctx[canaries[6]] = "val"
        with self.assertRaises(preferences.PreferenceValidationError) as key_exc:
            self._validate(bad_key_ctx)
        self.assertNotIn(canaries[6], str(key_exc.exception))

        # Valid opaque-looking short label passes without reflecting sensitive values
        ok_report = self._validate(
            _context(
                sources=[_source("pref_main-1", revision="10.2")],
                draft_check={
                    "fields_compared": ["memo"],
                    "mismatches": [],
                    "proposed_memos": ["Synthetic note"],
                    "prohibited_memo_values": ["SECRET_999"],
                },
            )
        )
        self.assertTrue(ok_report["valid"])
        self.assertNotIn("SECRET_999", json.dumps(ok_report))

    def test_m1_revision_policies_and_no_change_status(self) -> None:
        # Omitted revisions fail under default sequential policy
        omitted = _completed_obligation()
        omitted.pop("revision_before")
        omitted.pop("revision_after")
        omitted_rep = self._validate(_context(obligations=[omitted]))
        self.assertFalse(omitted_rep["maintenance_complete"])
        self.assertFalse(omitted_rep["valid"])

        # Numeric rollback 5 -> 4 fails sequential policy
        rollback = self._validate(
            _context(obligations=[_completed_obligation(revision_before="5", revision_after="4")])
        )
        self.assertFalse(rollback["maintenance_complete"])

        # Non-numeric under sequential fails
        non_num = self._validate(
            _context(
                obligations=[_completed_obligation(revision_before="rev-a", revision_after="rev-b")]
            )
        )
        self.assertFalse(non_num["maintenance_complete"])

        # Opaque policy accepts distinct non-empty tokens, rejects equal
        opaque_ok_obl = _completed_obligation(revision_before="etag-a", revision_after="etag-b")
        opaque_ok_obl["revision_policy"] = "opaque"
        self.assertTrue(
            self._validate(_context(obligations=[opaque_ok_obl]))["maintenance_complete"]
        )

        opaque_same_obl = _completed_obligation(revision_before="etag-a", revision_after="etag-a")
        opaque_same_obl["revision_policy"] = "opaque"
        self.assertFalse(
            self._validate(_context(obligations=[opaque_same_obl]))["maintenance_complete"]
        )

        # Explicit unversioned policy passes with omitted revisions, rejects supplied revisions
        unver_ok = _completed_obligation()
        unver_ok.pop("revision_before")
        unver_ok.pop("revision_after")
        unver_ok["revision_policy"] = "unversioned"
        self.assertTrue(self._validate(_context(obligations=[unver_ok]))["maintenance_complete"])

        unver_with_rev = _completed_obligation()
        unver_with_rev["revision_policy"] = "unversioned"
        self.assertFalse(
            self._validate(_context(obligations=[unver_with_rev]))["maintenance_complete"]
        )

        # no_change status resolves obligation without write_attempted, rejects write_attempted=True
        no_change_ok = {
            "id": "obl-nc",
            "kind": "mapping_update",
            "status": "no_change",
            "used_for_draft": True,
            "evidence_verified": True,
            "authorization": "standing_authorized",
            "duplicate_checked": True,
            "conflict_found": False,
            "unrelated_data_preserved": True,
            "concurrency_revision_checked": True,
            "write_attempted": False,
            "readback_verified": False,
        }
        nc_rep = self._validate(
            _context(obligations=[no_change_ok]), require_maintenance_resolved=True
        )
        self.assertTrue(nc_rep["maintenance_complete"], nc_rep["issues"])
        self.assertTrue(nc_rep["valid"])

        no_change_bad = dict(no_change_ok, write_attempted=True)
        self.assertFalse(
            self._validate(_context(obligations=[no_change_bad]))["maintenance_complete"]
        )

    def test_m2_mixed_inventory_collisions_and_required_sources(self) -> None:
        # Mixed mode requires both local and external sources
        mixed_local_only = self._validate(
            _context(mode="mixed", sources=[_source("loc-1", kind="local")])
        )
        self.assertFalse(mixed_local_only["draft_ready"])

        mixed_ext_only = self._validate(
            _context(mode="mixed", sources=[_source("ext-1", kind="external")])
        )
        self.assertFalse(mixed_ext_only["draft_ready"])

        # Optional/irrelevant entries do not force reads in mixed mode
        mixed_with_irr = self._validate(
            _context(
                mode="mixed",
                sources=[
                    _source("loc-1", kind="local", revision="1"),
                    _source("ext-1", kind="external", revision="10"),
                    _source(
                        "ext-opt",
                        kind="external",
                        requirement="irrelevant",
                        status="skipped_irrelevant",
                        content_read=False,
                        target_matched=False,
                    ),
                ],
            )
        )
        self.assertTrue(mixed_with_irr["valid"], mixed_with_irr["issues"])

        # Collision between source.id and revision_group rejected
        collision = self._validate(
            _context(
                mode="external",
                sources=[
                    _source("bundle", kind="external", revision="12"),
                    _source("rules", kind="external", revision="12", revision_group="bundle"),
                ],
            )
        )
        self.assertFalse(collision["draft_ready"])
        self.assertTrue(any(i["code"] == "ambiguous_revision_target" for i in collision["issues"]))

        # Trusted configured required_sources inventory check
        missing_cfg = preferences.validate_preference_context(
            _context(sources=[_source("loc-1", kind="local")]),
            required_sources=["loc-1", "loc-missing"],
            now=self.NOW,
        )
        self.assertFalse(missing_cfg["draft_ready"])
        self.assertTrue(
            any(i["code"] == "missing_configured_source" for i in missing_cfg["issues"])
        )

        # Irrelevant configured source skipped for unrelated task is acceptable; required/missing is caught
        ok_cfg = preferences.validate_preference_context(
            _context(sources=[_source("loc-1", kind="local")]),
            required_sources=["loc-1"],
            now=self.NOW,
        )
        self.assertTrue(ok_cfg["valid"], ok_cfg["issues"])

    def test_m3_strict_types_bounds_and_extreme_dates(self) -> None:
        for bad_ver in (True, 1.0, "1"):
            with self.subTest(schema_version=bad_ver):
                ctx = _context()
                ctx["schema_version"] = bad_ver
                with self.assertRaises(preferences.PreferenceValidationError):
                    self._validate(ctx)

        for bad_age in (0, -5, True, 10**20):
            with self.subTest(max_age=bad_age):
                with self.assertRaises(preferences.PreferenceValidationError):
                    self._validate(_context(max_age_seconds=bad_age))

        # Naive timestamp rejected
        with self.assertRaises(preferences.PreferenceValidationError):
            self._validate(_context(checked_at="2026-12-05T10:00:00"))

        # Extreme overflow dates caught narrowly as PreferenceValidationError (no raw OverflowError)
        for extreme_ts in ("0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"):
            with self.subTest(extreme_ts=extreme_ts):
                with self.assertRaises(preferences.PreferenceValidationError):
                    self._validate(_context(checked_at=extreme_ts))

        # Extreme in-range timestamp flagged stale cleanly
        old_rep = self._validate(_context(checked_at="1970-01-01T00:00:00+00:00"))
        self.assertFalse(old_rep["draft_ready"])
        self.assertTrue(any(i["code"] == "stale_preference_context" for i in old_rep["issues"]))

        # CLI handles extreme date cleanly with exit 1 and no traceback
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            bad_ts_path = root / "extreme.json"
            bad_ts_path.write_text(json.dumps(_context(checked_at="0001-01-01T00:00:00+01:00")))
            os.chmod(bad_ts_path, 0o600)
            err = io.StringIO()
            with redirect_stderr(err):
                code = cli.main(
                    ["preferences", "validate", "--context", str(bad_ts_path)], store=store
                )
            self.assertEqual(code, 1)
            self.assertNotIn("Traceback", err.getvalue())

        # Malformed nested draft_check.mismatches entry rejected
        bad_mismatch = _context(draft_check={"fields_compared": ["memo"], "mismatches": [123]})
        with self.assertRaises(preferences.PreferenceValidationError):
            self._validate(bad_mismatch)

    def test_l1_absent_optional_allowed_without_disclosure_unreadable_still_disclosed(self) -> None:
        opt_absent_undisclosed = self._validate(
            _context(
                sources=[
                    _source("req", requirement="required"),
                    _source("opt", requirement="optional", status="absent", disclosed=False),
                ]
            )
        )
        self.assertTrue(opt_absent_undisclosed["valid"], opt_absent_undisclosed["issues"])

        for bad_status in ("unreadable", "malformed"):
            with self.subTest(status=bad_status):
                rep = self._validate(
                    _context(
                        sources=[
                            _source("req", requirement="required"),
                            _source(
                                "opt", requirement="optional", status=bad_status, disclosed=False
                            ),
                        ]
                    )
                )
                self.assertFalse(rep["draft_ready"])
                self.assertTrue(
                    any(i["code"] == "undisclosed_optional_failure" for i in rep["issues"])
                )

    def test_defensive_revision_freshness_coherence_and_maintenance_branches(self) -> None:
        # Invalid revision strings (empty, '..', bad chars, non-string) fail cleanly
        for bad_rev in ("", "1..2", "rev/bad", 42):
            with self.subTest(bad_rev=bad_rev):
                ctx = _context(sources=[_source("rules", revision=bad_rev)])
                with self.assertRaises(preferences.PreferenceValidationError):
                    self._validate(ctx)

        # Missing checked_at rejected when sources/mode active, allowed for bare mode=none
        missing_ts = _context()
        missing_ts.pop("checked_at")
        rep_missing_ts = self._validate(missing_ts)
        self.assertFalse(rep_missing_ts["draft_ready"])
        self.assertTrue(any(i["code"] == "missing_checked_at" for i in rep_missing_ts["issues"]))

        bare_none = _context(mode="none", sources=[])
        bare_none.pop("checked_at")
        self.assertTrue(self._validate(bare_none)["valid"])

        # Malformed ISO-8601 timestamp rejected
        with self.assertRaises(preferences.PreferenceValidationError):
            self._validate(_context(checked_at="not-a-timestamp"))

        # Revision group missing revision, unexpected group/source revision, missing target
        rep_group_missing = self._validate(
            _context(
                sources=[_source("doc_a", revision=None, revision_group="bundle")],
                expected_revisions={"bundle": "3", "doc_missing": "1"},
            )
        )
        codes = {i["code"] for i in rep_group_missing["issues"]}
        self.assertIn("missing_group_revision", codes)
        self.assertIn("missing_expected_revision", codes)

        rep_wrong_revs = self._validate(
            _context(
                sources=[
                    _source("doc_a", revision="2", revision_group="bundle"),
                    _source("doc_b", revision="5"),
                ],
                expected_revisions={"bundle": "3", "doc_b": "6"},
            )
        )
        wrong_codes = {i["code"] for i in rep_wrong_revs["issues"]}
        self.assertIn("unexpected_group_revision", wrong_codes)
        self.assertIn("unexpected_source_revision", wrong_codes)

        # Duplicate obligation IDs and invalid enum fields fail with PreferenceValidationError
        base_obl = {
            "id": "obl_1",
            "kind": "mapping_update",
            "status": "pending",
            "authorization": "none",
        }
        with self.assertRaises(preferences.PreferenceValidationError):
            self._validate(_context(obligations=[base_obl, dict(base_obl)]))

        for field, bad_val in (
            ("kind", "unknown_kind"),
            ("status", "unknown_status"),
            ("authorization", "auto_approved"),
            ("revision_policy", "random"),
        ):
            with self.subTest(field=field, bad_val=bad_val):
                bad_obl = dict(base_obl, **{field: bad_val})
                with self.assertRaises(preferences.PreferenceValidationError):
                    self._validate(_context(obligations=[bad_obl]))

        # Maintenance safeguard & authorization failure paths on no_change and completed
        no_change_unsafeguarded = self._validate(
            _context(
                obligations=[
                    {
                        "id": "obl_nc",
                        "kind": "mapping_update",
                        "status": "no_change",
                        "authorization": "none",
                        "write_attempted": True,
                        "evidence_verified": False,
                        "duplicate_checked": False,
                        "conflict_found": True,
                        "unrelated_data_preserved": False,
                        "concurrency_revision_checked": False,
                    }
                ]
            )
        )
        nc_codes = {i["code"] for i in no_change_unsafeguarded["issues"]}
        self.assertTrue(
            {
                "unauthorized_maintenance_write",
                "invalid_no_change_write",
                "unverified_no_change_maintenance",
                "missing_maintenance_safeguards",
            }
            <= nc_codes
        )

        completed_unsafeguarded = self._validate(
            _context(
                obligations=[
                    {
                        "id": "obl_done",
                        "kind": "mapping_update",
                        "status": "completed",
                        "authorization": "none",
                        "evidence_verified": False,
                        "duplicate_checked": False,
                        "conflict_found": True,
                        "unrelated_data_preserved": False,
                        "concurrency_revision_checked": False,
                        "write_attempted": False,
                        "readback_verified": False,
                        "revision_policy": "unversioned",
                    }
                ]
            )
        )
        done_codes = {i["code"] for i in completed_unsafeguarded["issues"]}
        self.assertTrue(
            {
                "unverified_maintenance_evidence",
                "missing_maintenance_authorization",
                "unresolved_maintenance_conflict",
                "missing_maintenance_safeguards",
                "unverified_maintenance_readback",
            }
            <= done_codes
        )

    def test_high01_configured_required_sources_reject_optional_or_irrelevant_downgrade(
        self,
    ) -> None:
        # Exact reproduction cases: external mode, receipt task, required_sources=["policy"]
        downgrade_cases = [
            (
                "optional_absent",
                _source("policy", kind="external", requirement="optional", status="absent"),
            ),
            (
                "optional_unreadable_disclosed",
                _source(
                    "policy",
                    kind="external",
                    requirement="optional",
                    status="unreadable",
                    disclosed=True,
                ),
            ),
            (
                "optional_read_truncated",
                _source(
                    "policy",
                    kind="external",
                    requirement="optional",
                    status="read",
                    target_matched=True,
                    content_read=True,
                    complete=False,
                    truncated=True,
                ),
            ),
            (
                "optional_complete_read",
                _source(
                    "policy",
                    kind="external",
                    requirement="optional",
                    status="read",
                    target_matched=True,
                    content_read=True,
                    complete=True,
                    truncated=False,
                ),
            ),
            (
                "irrelevant_skipped",
                _source(
                    "policy",
                    kind="external",
                    requirement="irrelevant",
                    status="skipped_irrelevant",
                    target_matched=False,
                    content_read=False,
                ),
            ),
        ]

        for label, src in downgrade_cases:
            with self.subTest(case=label):
                ctx = _context(
                    mode="external",
                    task_kind="receipt",
                    sources=[src],
                    draft_check={"fields_compared": ["memo"], "mismatches": []},
                )
                rep = preferences.validate_preference_context(
                    ctx, required_sources=["policy"], now=self.NOW
                )
                self.assertFalse(rep["valid"], f"{label} should fail valid")
                self.assertFalse(rep["draft_ready"], f"{label} should fail draft_ready")
                codes = {i["code"] for i in rep["issues"]}
                self.assertIn("configured_source_not_required", codes)
                for issue in rep["issues"]:
                    self.assertNotIn("policy", issue["scope"])
                    self.assertNotIn("policy", issue["message"])

        # CLI --required-source policy must also exit 1 for optional+absent / unreadable / truncated
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            now_live = datetime.now(timezone.utc)
            sealed_draft = {
                "id": "00000000-0000-4000-8000-000000000101",
                "operation": "create",
                "created_at": now_live.isoformat(),
                "plan_id": "plan-1",
                "payload": {"memo": "Clean synthetic memo"},
                "proposal": None,
                "before_fingerprint": None,
                "before_invariants": None,
                "before_summary": None,
                "before_detail": None,
                "changes": {"memo": "Clean synthetic memo"},
                "summary": {},
                "status": "pending",
                "stage": "drafted",
            }
            store.save_draft(sealed_draft)

            for label, src in downgrade_cases[:4]:
                with self.subTest(cli_case=label):
                    ctx_path = root / f"{label}.json"
                    ctx_path.write_text(
                        json.dumps(
                            _context(
                                mode="external",
                                task_kind="receipt",
                                checked_at=now_live.isoformat(),
                                sources=[src],
                                draft_check={"fields_compared": ["memo"], "mismatches": []},
                            )
                        )
                    )
                    os.chmod(ctx_path, 0o600)
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        code = cli.main(
                            [
                                "preferences",
                                "validate",
                                "--context",
                                str(ctx_path),
                                "--required-source",
                                "policy",
                            ],
                            store=store,
                        )
                    self.assertEqual(code, 1)
                    parsed = json.loads(out.getvalue())
                    self.assertFalse(parsed["valid"])
                    self.assertFalse(parsed["draft_ready"])

            # Sealed pre_apply phase also rejects downgraded required source
            pre_ctx_path = root / "pre_apply_downgrade.json"
            pre_ctx_path.write_text(
                json.dumps(
                    _context(
                        mode="external",
                        task_kind="receipt",
                        phase="pre_apply",
                        checked_at=now_live.isoformat(),
                        sources=[
                            _source(
                                "policy",
                                kind="external",
                                requirement="optional",
                                status="read",
                                target_matched=True,
                                content_read=True,
                            )
                        ],
                        draft_check={"fields_compared": ["memo"], "mismatches": []},
                    )
                )
            )
            os.chmod(pre_ctx_path, 0o600)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(pre_ctx_path),
                        "--draft-id",
                        sealed_draft["id"],
                        "--required-source",
                        "policy",
                    ],
                    store=store,
                )
            self.assertEqual(code, 1)

        # Multiple repeated IDs, missing, malformed, metadata-only, target-mismatched, conflicting group
        bad_required_cases = [
            (
                "missing_second",
                [_source("policy", kind="external", requirement="required")],
                ["policy", "accounts"],
                "missing_configured_source",
            ),
            (
                "malformed_required",
                [_source("policy", kind="external", requirement="required", status="malformed")],
                ["policy", "policy"],
                "required_source_malformed",
            ),
            (
                "metadata_only_required",
                [
                    _source(
                        "policy",
                        kind="external",
                        requirement="required",
                        status="read",
                        content_read=False,
                        metadata_only=True,
                    )
                ],
                ["policy"],
                "metadata_only_read",
            ),
            (
                "target_mismatch_required",
                [
                    _source(
                        "policy",
                        kind="external",
                        requirement="required",
                        status="read",
                        target_matched=False,
                    )
                ],
                ["policy"],
                "target_mismatch",
            ),
            (
                "conflicting_group_required",
                [
                    _source(
                        "policy",
                        kind="external",
                        requirement="required",
                        revision="12",
                        revision_group="bundle",
                    ),
                    _source(
                        "guide",
                        kind="external",
                        requirement="required",
                        revision="11",
                        revision_group="bundle",
                    ),
                ],
                ["policy", "guide"],
                "incoherent_revision_group",
            ),
        ]
        for label, srcs, reqs, expected_code in bad_required_cases:
            with self.subTest(bad_case=label):
                rep = preferences.validate_preference_context(
                    _context(
                        mode="external",
                        task_kind="receipt",
                        sources=srcs,
                        draft_check={"fields_compared": ["memo"], "mismatches": []},
                    ),
                    required_sources=reqs,
                    now=self.NOW,
                )
                self.assertFalse(rep["valid"])
                self.assertFalse(rep["draft_ready"])
                self.assertIn(expected_code, {i["code"] for i in rep["issues"]})

        # Positive controls:
        # 1) Complete required read + ordinary absent optional outside inventory
        ok_complete = preferences.validate_preference_context(
            _context(
                mode="external",
                task_kind="receipt",
                sources=[
                    _source("policy", kind="external", requirement="required", revision="4"),
                    _source("extra-opt", kind="external", requirement="optional", status="absent"),
                ],
                draft_check={"fields_compared": ["memo"], "mismatches": []},
            ),
            required_sources=["policy", "policy"],
            now=self.NOW,
        )
        self.assertTrue(ok_complete["valid"], ok_complete["issues"])

        # 2) Valid explicitly authorized disclosed fallback with documented basis
        ok_fallback = preferences.validate_preference_context(
            _context(
                mode="external",
                task_kind="receipt",
                sources=[
                    _source(
                        "policy",
                        kind="external",
                        requirement="required",
                        status="unreadable",
                        disclosed=True,
                        fallback_used=True,
                        fallback_authorized=True,
                        fallback_basis="User approved temporary fallback after outage disclosure",
                    )
                ],
                draft_check={"fields_compared": ["memo"], "mismatches": []},
            ),
            required_sources=["policy"],
            now=self.NOW,
        )
        self.assertTrue(ok_fallback["valid"], ok_fallback["issues"])

        # 3) Unrelated task exception preserves skipped irrelevant source
        ok_unrelated = preferences.validate_preference_context(
            _context(
                mode="external",
                task_kind="unrelated",
                sources=[
                    _source(
                        "policy",
                        kind="external",
                        requirement="irrelevant",
                        status="skipped_irrelevant",
                        target_matched=False,
                        content_read=False,
                    )
                ],
                draft_check={"fields_compared": [], "mismatches": []},
            ),
            required_sources=["policy"],
            now=self.NOW,
        )
        self.assertTrue(ok_unrelated["valid"], ok_unrelated["issues"])

    def test_medium02_prevents_reflection_of_valid_looking_private_tokens(self) -> None:
        # All canaries match SAFE_LABEL_RE / SAFE_REVISION_RE, simulating Drive IDs, card endings, opaque revisions
        id_44 = "1Synth99AaBbCcDdEeFfGgHhIiJjKkLlMmNnOoPpQqRr"
        assert len(id_44) == 44
        grp_canary = "grp-priv-8842"
        ending_label = "card-ending-4419"
        opaque_rev_1 = "rev-tok-9f8e"
        opaque_rev_2 = "rev-tok-4c2a"
        obl_done_id = "obl-acct-9912"
        obl_pend_id = "obl-card-7731"
        all_canaries = (
            id_44,
            grp_canary,
            ending_label,
            opaque_rev_1,
            opaque_rev_2,
            obl_done_id,
            obl_pend_id,
        )

        # 1) Successful context (valid=True) must NOT reflect any canary in report JSON or CLI stdout/stderr
        ok_ctx = _context(
            mode="external",
            sources=[
                _source(
                    id_44,
                    kind="external",
                    revision=opaque_rev_1,
                    revision_group=grp_canary,
                ),
                _source(
                    ending_label,
                    kind="external",
                    revision=opaque_rev_2,
                ),
            ],
            expected_revisions={grp_canary: opaque_rev_1, ending_label: opaque_rev_2},
            obligations=[
                {
                    **_completed_obligation(
                        obligation_id=obl_done_id,
                        revision_before=opaque_rev_2,
                        revision_after=opaque_rev_1,
                    ),
                    "revision_policy": "opaque",
                },
                {
                    "id": obl_pend_id,
                    "kind": "mapping_update",
                    "status": "pending",
                    "used_for_draft": True,
                    "evidence_verified": True,
                    "authorization": "none",
                },
            ],
        )
        ok_rep = self._validate(ok_ctx, require_maintenance_resolved=False)
        self.assertTrue(ok_rep["valid"], ok_rep["issues"])
        self.assertEqual(
            ok_rep["source_revisions"],
            {"sources[0]": "matched", "sources[1]": "matched"},
        )
        self.assertEqual(
            ok_rep["maintenance_outcomes"],
            [
                {"id": "obligations[0]", "kind": "mapping_update", "status": "completed"},
                {"id": "obligations[1]", "kind": "mapping_update", "status": "pending"},
            ],
        )
        self.assertEqual(ok_rep["unresolved_obligations"], ["obligations[1]"])
        ok_serialized = json.dumps(ok_rep)
        for canary in all_canaries:
            self.assertNotIn(canary, ok_serialized)

        # 2) Failing context (incoherent group + mismatched expected + unresolved strict maintenance)
        fail_ctx = _context(
            mode="external",
            sources=[
                _source(id_44, kind="external", revision=opaque_rev_1, revision_group=grp_canary),
                _source(
                    ending_label, kind="external", revision=opaque_rev_2, revision_group=grp_canary
                ),
            ],
            expected_revisions={grp_canary: opaque_rev_1},
            obligations=[
                {
                    "id": obl_pend_id,
                    "kind": "mapping_update",
                    "status": "pending",
                    "used_for_draft": True,
                    "evidence_verified": True,
                    "authorization": "none",
                }
            ],
        )
        fail_rep = self._validate(fail_ctx, require_maintenance_resolved=True)
        self.assertFalse(fail_rep["valid"])
        self.assertEqual(
            fail_rep["source_revisions"],
            {"sources[0]": "incoherent", "sources[1]": "incoherent"},
        )
        self.assertEqual(fail_rep["unresolved_obligations"], ["obligations[0]"])
        fail_serialized = json.dumps(fail_rep)
        for canary in all_canaries:
            self.assertNotIn(canary, fail_serialized)

        # 3) Coherent without expected_revisions + standalone recorded + mismatched expected
        mixed_rev_rep = self._validate(
            _context(
                mode="external",
                sources=[
                    _source(
                        id_44, kind="external", revision=opaque_rev_1, revision_group=grp_canary
                    ),
                    _source(
                        "src-b", kind="external", revision=opaque_rev_1, revision_group=grp_canary
                    ),
                    _source(ending_label, kind="external", revision=opaque_rev_2),
                    _source("src-mis", kind="external", revision="rev-old"),
                ],
                expected_revisions={"src-mis": "rev-new"},
            )
        )
        self.assertFalse(mixed_rev_rep["valid"])
        self.assertEqual(
            mixed_rev_rep["source_revisions"],
            {
                "sources[0]": "coherent",
                "sources[1]": "coherent",
                "sources[2]": "recorded",
                "sources[3]": "mismatched",
            },
        )
        for canary in (
            id_44,
            grp_canary,
            ending_label,
            opaque_rev_1,
            opaque_rev_2,
            "rev-old",
            "rev-new",
        ):
            self.assertNotIn(canary, json.dumps(mixed_rev_rep))

        # 4) CLI stdout/stderr also never reflect any canary on success or failure
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            live_ok = dict(ok_ctx, checked_at=datetime.now(timezone.utc).isoformat())
            ok_path = root / "ok.json"
            ok_path.write_text(json.dumps(live_ok))
            os.chmod(ok_path, 0o600)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["preferences", "validate", "--context", str(ok_path)], store=store)
            self.assertEqual(code, 0)
            for canary in all_canaries:
                self.assertNotIn(canary, out.getvalue())
                self.assertNotIn(canary, err.getvalue())

            live_fail = dict(fail_ctx, checked_at=datetime.now(timezone.utc).isoformat())
            fail_path = root / "fail.json"
            fail_path.write_text(json.dumps(live_fail))
            os.chmod(fail_path, 0o600)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(
                    [
                        "preferences",
                        "validate",
                        "--context",
                        str(fail_path),
                        "--require-maintenance-resolved",
                    ],
                    store=store,
                )
            self.assertEqual(code, 1)
            for canary in all_canaries:
                self.assertNotIn(canary, out.getvalue())
                self.assertNotIn(canary, err.getvalue())

        # 5) Exceptions triggered by duplicate/malformed entries never reflect valid-looking canaries
        dup_ctx = _context(
            mode="external",
            sources=[
                _source(id_44, kind="external", revision=opaque_rev_1),
                _source(id_44, kind="external", revision=opaque_rev_2),
            ],
        )
        with self.assertRaises(preferences.PreferenceValidationError) as exc_ctx:
            self._validate(dup_ctx)
        for canary in all_canaries:
            self.assertNotIn(canary, str(exc_ctx.exception))

    def test_low01_empty_and_malformed_cli_draft_id_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            root = Path(tmp_dir)
            store = StateStore(root / "state")
            now_dt = datetime.now(timezone.utc)
            canary_secret = "SYNTH-PRIV-CANARY-LOW01"

            draft_ctx_path = root / "draft_ctx.json"
            draft_ctx_path.write_text(
                json.dumps(_context(phase="draft", checked_at=now_dt.isoformat()))
            )
            os.chmod(draft_ctx_path, 0o600)

            pre_ctx_path = root / "pre_ctx.json"
            pre_ctx_path.write_text(
                json.dumps(_context(phase="pre_apply", checked_at=now_dt.isoformat()))
            )
            os.chmod(pre_ctx_path, 0o600)

            def run_cli(argv: list[str]) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = cli.main(argv, store=store)
                return code, out.getvalue(), err.getvalue()

            # 1) Empty string, whitespace, and malformed --draft-id must fail cleanly in draft phase
            for bad_id in ("", "   ", f"../{canary_secret}"):
                with self.subTest(bad_draft_id=bad_id):
                    code, stdout, stderr = run_cli(
                        [
                            "preferences",
                            "validate",
                            "--context",
                            str(draft_ctx_path),
                            "--draft-id",
                            bad_id,
                        ]
                    )
                    self.assertNotEqual(code, 0)
                    self.assertEqual(stdout, "")
                    self.assertIn("Invalid draft id", stderr)
                    self.assertNotIn(canary_secret, stdout + stderr)

            # 2) Omitted --draft-id in draft phase remains supported
            code, stdout, stderr = run_cli(
                ["preferences", "validate", "--context", str(draft_ctx_path)]
            )
            self.assertEqual(code, 0, stderr)
            self.assertTrue(json.loads(stdout)["valid"])

            # 3) Missing --draft-id in pre_apply phase fails with missing_pre_apply_draft
            code, stdout, stderr = run_cli(
                ["preferences", "validate", "--context", str(pre_ctx_path)]
            )
            self.assertEqual(code, 1)
            report = json.loads(stdout)
            self.assertFalse(report["valid"])
            self.assertIn("missing_pre_apply_draft", {i["code"] for i in report["issues"]})

            # 4) Valid sealed draft ID passes pre_apply
            valid_id = "11111111-1111-4111-8111-111111111111"
            valid_draft: dict[str, object] = {
                "id": valid_id,
                "created_at": (now_dt - timedelta(minutes=2)).isoformat(),
                "operation": "create",
                "payload": {"memo": "Fictional Store - Supplies"},
            }
            store.save_draft(valid_draft)
            code, stdout, stderr = run_cli(
                [
                    "preferences",
                    "validate",
                    "--context",
                    str(pre_ctx_path),
                    "--draft-id",
                    valid_id,
                ]
            )
            self.assertEqual(code, 0, stderr)
            self.assertTrue(json.loads(stdout)["valid"])

            # 5) Wrong identity (filename UUID != draft["id"]) rejected
            wrong_id = "22222222-2222-4222-8222-222222222222"
            wrong_path = store.draft_path(wrong_id)
            wrong_path.write_text(store.draft_path(valid_id).read_text())
            os.chmod(wrong_path, 0o600)
            code, stdout, stderr = run_cli(
                [
                    "preferences",
                    "validate",
                    "--context",
                    str(pre_ctx_path),
                    "--draft-id",
                    wrong_id,
                ]
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(stdout, "")
            self.assertIn("Draft identity", stderr)

            # 6) Expired draft (>24h) rejected in pre_apply
            expired_id = "33333333-3333-4333-8333-333333333333"
            store.save_draft(
                {
                    "id": expired_id,
                    "created_at": (now_dt - timedelta(hours=25)).isoformat(),
                    "operation": "create",
                    "payload": {"memo": "Fictional Store - Supplies"},
                }
            )
            code, stdout, stderr = run_cli(
                [
                    "preferences",
                    "validate",
                    "--context",
                    str(pre_ctx_path),
                    "--draft-id",
                    expired_id,
                ]
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(stdout, "")
            self.assertIn("older than 24 hours", stderr)

            # 7) Tampered draft (review_digest mismatch) rejected
            tampered_id = "44444444-4444-4444-8444-444444444444"
            store.save_draft(
                {
                    "id": tampered_id,
                    "created_at": (now_dt - timedelta(minutes=2)).isoformat(),
                    "operation": "create",
                    "payload": {"memo": "Fictional Store - Supplies"},
                }
            )
            tampered_path = store.draft_path(tampered_id)
            tampered_data = json.loads(tampered_path.read_text())
            tampered_data["payload"]["memo"] = canary_secret
            tampered_path.write_text(json.dumps(tampered_data))
            os.chmod(tampered_path, 0o600)
            code, stdout, stderr = run_cli(
                [
                    "preferences",
                    "validate",
                    "--context",
                    str(pre_ctx_path),
                    "--draft-id",
                    tampered_id,
                ]
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(stdout, "")
            self.assertNotIn(canary_secret, stdout + stderr)
