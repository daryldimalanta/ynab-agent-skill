# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Guarded schedule lifecycle, shared by CLI and library callers."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from budget_tools import scheduled
from budget_tools.api import ApiError, YnabClient
from budget_tools.state import StateStore

Record = dict[str, Any]
OPERATIONS = {"scheduled_create", "scheduled_update", "scheduled_delete"}


def now() -> datetime:
    return datetime.now(UTC)


def require_schedule(draft: Record) -> None:
    if (
        draft.get("workflow") != "scheduled_transactions"
        or draft.get("operation") not in OPERATIONS
        or type(draft.get("proposal", {}).get("schema_version")) is not int
        or draft["proposal"]["schema_version"] != 1
    ):
        raise ValueError("Not a supported scheduled transaction draft/version")
    target = draft["proposal"].get("schedule_id")
    if (draft["operation"] == "scheduled_create" and target is not None) or (
        draft["operation"] != "scheduled_create" and (not isinstance(target, str) or not target)
    ):
        raise ValueError("Invalid sealed schedule target")


def check_age(draft: Record) -> None:
    age = now() - datetime.fromisoformat(draft["created_at"])
    if age < timedelta(0) or age > timedelta(hours=24):
        raise ValueError("Schedule drafts expire after 24 hours; review a fresh draft")


def check_authority(draft: Record, confirm: str | None) -> None:
    if confirm != draft["id"]:
        raise ValueError("--confirm must match the schedule draft id")
    if draft["status"] != "pending":
        raise ValueError("Only pending schedules can be applied; reconcile attempted writes")
    check_age(draft)


def revalidate(client: YnabClient, store: StateStore, draft: Record) -> None:
    check_age(draft)
    if store.configured_plan_id() != draft["plan_id"]:
        raise ValueError("Selected plan changed; select the reviewed plan")
    plan = draft["plan_id"]
    if draft["operation"] == "scheduled_create":
        scheduled.check_duplicates(client, store, draft)
    else:
        before = scheduled.read_one(client, plan, draft["proposal"]["schedule_id"])
        scheduled.writable(before)
        if scheduled.fingerprint(before) != draft["before_fingerprint"]:
            raise ValueError("Schedule changed or advanced after review; prepare a fresh draft")
        from budget_tools import utils

        utils._resolve_account(client, plan, before["account_id"])
    if draft["operation"] != "scheduled_delete":
        scheduled.validate_payload(client, plan, draft["payload"])


def verification(draft: Record, record: Record) -> Record:
    mismatches: Record = {}
    expected = draft["payload"]
    target = draft["proposal"].get("schedule_id") or draft.get("result_id")
    values = {key: value for key, value in expected.items() if key != "payee_name"}
    values["id"] = target
    values["date_next"] = values.pop("date")
    values.update(deleted=False, transfer_account_id=None, subtransactions=[])
    values["date_first"] = (draft.get("before_detail") or {}).get("date_first", expected["date"])
    if expected.get("payee_name") is not None:
        values["payee_id"] = draft.get("result_payee_id")
        if not values["payee_id"] or record.get("payee_name") != expected["payee_name"]:
            mismatches["payee_name"] = "New payee name/identity does not match review"
    for key, value in values.items():
        if record.get(key) != value:
            mismatches[key] = {"expected": value, "actual": record.get(key)}
    return {"verified": not mismatches, "mismatches": mismatches}


def require_account_visibility(client: YnabClient, plan: str, account_id: str) -> None:
    from budget_tools import utils

    utils._resolve_account(client, plan, account_id)


def readback(client: YnabClient, store: StateStore, draft: Record) -> Record:
    plan = draft["plan_id"]
    target = draft["proposal"].get("schedule_id") or draft.get("result_id")
    if not isinstance(target, str) or not target:
        raise ValueError(
            "Creation id is unknown; independent evidence is required; never recreate or guess"
        )
    if draft["operation"] == "scheduled_delete":
        # Establish visibility even when a tombstone is returned. A scoped 404
        # does not establish which client caused absence.
        require_account_visibility(client, plan, draft["before_detail"]["account_id"])
        try:
            record = scheduled.read_one(client, plan, target)
        except ApiError as exc:
            if exc.status != 404:
                raise
            record = {"id": target, "deleted": True, "evidence": "absent with account visibility"}
        result = {
            "verified": record.get("id") == target and record.get("deleted") is True,
            "mismatches": {}
            if record.get("deleted") is True
            else {"deleted": "Schedule still exists"},
        }
    else:
        record = scheduled.read_one(client, plan, target)
        if draft["payload"].get("payee_name") is not None and not draft.get("result_payee_id"):
            name = draft["payload"]["payee_name"]
            matches = [
                p for p in client.get_payees(plan) if not p.get("deleted") and p.get("name") == name
            ]
            if (
                len(matches) == 1
                and matches[0].get("id") == record.get("payee_id")
                and record.get("payee_name") == name
                and not matches[0].get("transfer_account_id")
            ):
                # Exact known target plus independent payee lookup can recover
                # a lost assignment response without a second write.
                draft["result_payee_id"] = matches[0]["id"]
        result = verification(draft, record)
    draft.update(
        readback=record,
        verification=result,
        status="applied" if result["verified"] else "verification_failed",
        stage="verified" if result["verified"] else "readback_conflict",
    )
    store.save_draft(draft)
    store.append_audit(
        {
            "draft_id": draft["id"],
            "operation": draft["operation"],
            "status": draft["status"],
            "schedule_id": target,
            "verified": result["verified"],
            "at": store.now(),
        }
    )
    if not result["verified"]:
        raise ValueError("Schedule readback differs from review; reconcile without replaying")
    return draft


def execute(
    store: StateStore,
    draft_id: str,
    *,
    client_factory: Callable[[], YnabClient],
    command: str = "apply",
    confirm: str | None = None,
) -> Record:
    store.require_terms_acknowledged()
    with store.exclusive_lock("draft:" + draft_id):
        draft = store.load_draft(draft_id)
        require_schedule(draft)
        if command not in {"apply", "reconcile", "cancel"}:
            raise ValueError("Schedule drafts cannot resume; reconcile attempted writes")
        with store.exclusive_lock("scheduled-plan:" + draft["plan_id"]):
            if command == "cancel":
                if draft["status"] != "pending" or draft.get("write_may_have_occurred"):
                    raise ValueError("Only an unattempted pending schedule can be canceled")
                draft.update(status="canceled", stage="locally_canceled")
                store.save_draft(draft)
                return draft
            if command == "reconcile":
                if draft["status"] not in scheduled.ATTEMPTED:
                    raise ValueError("Only attempted schedule writes can be reconciled")
                # Read the sealed plan even if the active plan has changed.
                return readback(client_factory(), store, draft)
            check_authority(draft, confirm)
            client = client_factory()
            revalidate(client, store, draft)

            def before_send() -> None:
                check_age(draft)
                if store.configured_plan_id() != draft["plan_id"]:
                    raise ValueError("Selected plan changed before the scheduled write")
                if draft["operation"] != "scheduled_delete":
                    scheduled.future_date(draft["payload"]["date"])
                draft.update(status="applying", stage="write_started", write_may_have_occurred=True)
                store.save_draft(draft)

            def rejected_429() -> None:
                draft.update(status="pending", stage="rate_limited", write_may_have_occurred=False)
                store.save_draft(draft)

            try:
                with client.write_guard(
                    lambda: revalidate(client, store, draft), before_send, rejected_429
                ):
                    if draft["operation"] == "scheduled_create":
                        saved = client.create_scheduled_transaction(
                            draft["plan_id"], draft["payload"]
                        )
                    elif draft["operation"] == "scheduled_update":
                        saved = client.update_scheduled_transaction(
                            draft["plan_id"], draft["proposal"]["schedule_id"], draft["payload"]
                        )
                    else:
                        saved = client.delete_scheduled_transaction(
                            draft["plan_id"], draft["proposal"]["schedule_id"]
                        )
                    identity = saved.get("id")
                    if not isinstance(identity, str) or not identity:
                        raise ValueError("Scheduled write returned no identity")
                    if draft["operation"] == "scheduled_create":
                        draft["result_id"] = identity
                        if draft["payload"].get("payee_name") is not None:
                            draft["result_payee_id"] = saved.get("payee_id")
                    elif identity != draft["proposal"]["schedule_id"]:
                        raise ValueError("Scheduled write returned wrong identity")
                    if (
                        draft["operation"] == "scheduled_update"
                        and draft["payload"].get("payee_name") is not None
                    ):
                        draft["result_payee_id"] = saved.get("payee_id")
                    draft.update(status="verification_pending", stage="write_acknowledged")
                    store.save_draft(draft)
            except ApiError as exc:
                rejected = exc.status is not None and 400 <= exc.status < 500
                draft.update(
                    status="failed" if rejected else "uncertain",
                    stage="write_rejected" if rejected else "write_uncertain",
                )
                if exc.status == 429:
                    draft.update(status="pending", stage="rate_limited")
                store.save_draft(draft)
                raise
            except BaseException:
                # Includes interrupts and local persistence failures. The
                # pre-send durable applying record already forbids replay.
                if draft.get("write_may_have_occurred"):
                    draft.update(status="uncertain", stage="write_uncertain")
                    store.save_draft(draft)
                raise
            return readback(client, store, draft)
