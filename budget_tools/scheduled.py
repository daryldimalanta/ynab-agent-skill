# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Scheduled template reads and immutable intent; never posts occurrences."""

from __future__ import annotations

import calendar
import copy
import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from typing import Any

from budget_tools import utils
from budget_tools.api import YnabClient
from budget_tools.state import StateStore

Record = dict[str, Any]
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
FLAGS = ("red", "orange", "yellow", "green", "blue", "purple", None)
FIELDS = (
    "account_id",
    "date",
    "frequency",
    "amount",
    "payee_id",
    "category_id",
    "memo",
    "flag_color",
)
MATERIAL = (
    "id",
    "account_id",
    "date_first",
    "date_next",
    "frequency",
    "amount",
    "payee_id",
    "category_id",
    "memo",
    "flag_color",
    "transfer_account_id",
    "deleted",
    "subtransactions",
)
ATTEMPTED = {"applying", "uncertain", "verification_pending", "verification_failed", "applied"}


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def iso_date(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("An explicit ISO date is required")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Invalid scheduled ISO date") from exc
    if parsed.isoformat() != value:
        raise ValueError("Scheduled dates require YYYY-MM-DD")
    return value


def future_date(value: Any) -> str:
    result = iso_date(value)
    today = utc_today()
    # Calendar-year bound, conservatively clamped for February 29.
    year = today.year + 5
    end = date(year, today.month, min(today.day, calendar.monthrange(year, today.month)[1]))
    if not today < date.fromisoformat(result) <= end:
        raise ValueError("Schedule date must be future UTC and at most five calendar years ahead")
    return result


def detail(value: Any) -> Record:
    if not isinstance(value, dict):
        raise ValueError("Malformed scheduled transaction")
    for field in ("id", "account_id", "account_name"):
        if not isinstance(value.get(field), str) or not value[field]:
            raise ValueError("Malformed scheduled identity/account")
    if type(value.get("amount")) is not int or type(value.get("deleted")) is not bool:
        raise ValueError("Malformed scheduled amount/deletion state")
    iso_date(value.get("date_first"))
    iso_date(value.get("date_next"))
    if value.get("frequency") not in FREQUENCIES:
        raise ValueError("Unsupported scheduled frequency")
    rows = value.get("subtransactions")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Malformed scheduled split details")
    for field in (
        "payee_id",
        "category_id",
        "memo",
        "flag_color",
        "transfer_account_id",
        "payee_name",
    ):
        if value.get(field) is not None and not isinstance(value[field], str):
            raise ValueError("Malformed scheduled nullable field")
    result = copy.deepcopy(value)
    result["amount_currency"] = utils._currency_string(value["amount"])
    return result


def read_one(client: YnabClient, plan: str, schedule_id: str) -> Record:
    result = detail(client.get_scheduled_transaction(plan, schedule_id))
    if result["id"] != schedule_id:
        raise ValueError("Scheduled identity mismatch")
    return result


def read_list(
    client: YnabClient,
    plan: str,
    *,
    account: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int | None = None,
) -> Record:
    if since is not None:
        iso_date(since)
    if until is not None:
        iso_date(until)
    if since and until and since > until:
        raise ValueError("Start date must not follow end date")
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("Limit must be positive")
    account_id = utils._resolve_account(client, plan, account)["id"] if account else None
    rows = [detail(row) for row in client.get_scheduled_transactions(plan)]
    rows = [
        r
        for r in rows
        if not r["deleted"]
        and (account_id is None or r["account_id"] == account_id)
        and (since is None or r["date_next"] >= since)
        and (until is None or r["date_next"] <= until)
    ]
    rows.sort(key=lambda r: (r["date_next"], r["id"]))
    return {
        "scheduled_transactions": rows[:limit],
        "candidate_count": len(rows),
        "truncated": limit is not None and len(rows) > limit,
        "date_basis": "date_next only; not a projection of every occurrence",
    }


def snapshot(record: Record) -> Record:
    return {key: copy.deepcopy(record.get(key)) for key in MATERIAL}


def fingerprint(record: Record) -> str:
    raw = json.dumps(snapshot(record), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def writable(record: Record) -> None:
    detail(record)
    if record["deleted"] or record.get("transfer_account_id") or record["subtransactions"]:
        raise ValueError("Deleted, transfer and split schedules cannot be mutated")


def payload_from(record: Record) -> Record:
    return {
        field: copy.deepcopy(record.get("date_next" if field == "date" else field))
        for field in FIELDS
    }


def validate_payload(client: YnabClient, plan: str, payload: Record) -> None:
    if set(payload) - set(FIELDS) - {"payee_name"} or not set(FIELDS) <= set(payload):
        raise ValueError("Unsupported or incomplete scheduled payload")
    future_date(payload["date"])
    if payload["frequency"] not in FREQUENCIES:
        raise ValueError("Unsupported scheduled frequency")
    amount = payload["amount"]
    if type(amount) is not int or abs(amount) > 9007199254740991:
        raise ValueError("Scheduled amount must be an exact supported integer")
    digits = client.get_plan_settings(plan).get("currency_format", {}).get("decimal_digits")
    if type(digits) is not int or not 0 <= digits <= 3 or amount % (10 ** (3 - digits)):
        raise ValueError("Scheduled amount exceeds plan currency precision")
    utils._resolve_account(client, plan, payload["account_id"])
    if payload["category_id"] is not None:
        utils._resolve_category(client, plan, payload["category_id"])
    if payload["memo"] is not None and (
        not isinstance(payload["memo"], str) or len(payload["memo"]) > 500
    ):
        raise ValueError("Scheduled memo must contain at most 500 characters")
    if payload["flag_color"] not in FLAGS:
        raise ValueError("Unsupported scheduled flag")
    if payload.get("payee_name") is not None:
        name = payload["payee_name"]
        if not isinstance(name, str) or len(name) > 200 or payload["payee_id"] is not None:
            raise ValueError(
                "Scheduled new payee requires null id and a name of at most 200 characters"
            )
        utils._require_missing_payee(client, plan, name)
    elif payload["payee_id"] is not None:
        payee = utils._resolve_payee(client, plan, payload["payee_id"])
        transfers = {a.get("transfer_payee_id") for a in client.get_accounts(plan)}
        if (
            payee.get("transfer_account_id")
            or payee["id"] in transfers
            or str(payee.get("name", "")).casefold().startswith("transfer:")
        ):
            raise ValueError("Transfer payees are unsupported for schedule writes")


def check_duplicates(client: YnabClient, store: StateStore, draft: Record) -> None:
    proposal = draft["proposal"]
    plan = draft["plan_id"]
    for item in store.list_drafts():
        if item["id"] == draft["id"] or item.get("operation") != "scheduled_create":
            continue
        other = store.load_draft(item["id"])
        if other["plan_id"] != plan:
            continue
        if other["status"] in ATTEMPTED - {"applied"}:
            raise ValueError(
                "An unresolved scheduled creation exists; reconcile it before creating"
            )
        if (
            proposal.get("source_deletion")
            and other["proposal"].get("source_deletion") == proposal["source_deletion"]
            and other["status"] not in {"failed", "canceled"}
        ):
            raise ValueError("This deleted schedule already has a recreation draft; inspect it")
    candidates = []
    p = draft["payload"]
    for raw in client.get_scheduled_transactions(plan):
        r = detail(raw)
        if not r["deleted"] and all(
            r.get(k) == p.get(k) for k in ("account_id", "amount", "payee_id", "category_id")
        ):
            candidates.append(r["id"])
    if candidates and not proposal.get("duplicate_reason"):
        raise ValueError(
            "Possible duplicate scheduled templates; inspect them and explicitly review duplicate intent: "
            + ", ".join(candidates)
        )
    if candidates != proposal.get("duplicate_candidates", candidates):
        raise ValueError("Duplicate candidates changed after review; prepare a fresh draft")
    proposal.setdefault("duplicate_candidates", candidates)


def create_draft(
    client: YnabClient,
    store: StateStore,
    action: str,
    changes: Record,
    *,
    schedule_id: str | None = None,
    account: str | None = None,
    reason: str | None = None,
    duplicate_reason: str | None = None,
    source_deletion: str | None = None,
) -> Record:
    plan = utils._selected_plan(store)
    if action not in {"create", "update", "delete"}:
        raise ValueError("Unsupported schedule operation")
    if duplicate_reason is not None and (
        not duplicate_reason.strip() or len(duplicate_reason) > 500
    ):
        raise ValueError("Duplicate intent requires a reason of 1-500 characters")
    before = read_one(client, plan, schedule_id) if schedule_id else None
    if action != "create" and before is None:
        raise ValueError("Schedule id is required")
    if before:
        writable(before)
        utils._resolve_account(client, plan, before["account_id"])
    if action == "delete":
        if not account or not reason or not reason.strip() or len(reason) > 500:
            raise ValueError(
                "Schedule deletion requires exact account and reason of 1-500 characters"
            )
        if utils._resolve_account(client, plan, account)["id"] != before["account_id"]:  # type: ignore[index]
            raise ValueError("Deletion account does not match schedule")
        payload: Record = {}
    else:
        if action == "update" and not changes:
            raise ValueError("At least one explicit schedule change is required")
        payload = payload_from(before) if before else {}
        payload.update(copy.deepcopy(changes))
        validate_payload(client, plan, payload)
    draft: Record = {
        "id": str(uuid.uuid4()),
        "operation": "scheduled_" + action,
        "workflow": "scheduled_transactions",
        "created_at": store.now(),
        "status": "pending",
        "plan_id": plan,
        "payload": payload,
        "proposal": {
            "schema_version": 1,
            "schedule_id": schedule_id,
            "reason": reason,
            "duplicate_reason": duplicate_reason,
            "source_deletion": source_deletion,
        },
        "before_detail": before,
        "before_fingerprint": fingerprint(before) if before else None,
        "before_summary": snapshot(before) if before else None,
        "summary": {
            "resource": "scheduled_transaction",
            "account_id": payload.get("account_id") or (before or {}).get("account_id"),
            "result": payload,
            "warning": "Changes future scheduled entries; does not pay a bill or cancel a merchant service.",
        },
        "changes": copy.deepcopy(changes),
    }
    if action == "create":
        check_duplicates(client, store, draft)
    store.save_draft(draft)
    return draft


def recreate(client: YnabClient, store: StateStore, deletion_id: str, value: str) -> Record:
    original = store.load_draft(deletion_id)
    if (
        original.get("workflow") != "scheduled_transactions"
        or original.get("operation") != "scheduled_delete"
        or original["status"] != "applied"
        or not original.get("verification", {}).get("verified")
    ):
        raise ValueError("Only verified scheduled deletions can be recreated")
    if original["plan_id"] != utils._selected_plan(store):
        raise ValueError("Select the original plan before recreation")
    before = original["before_detail"]
    writable(before)
    payload = payload_from(before)
    payload["date"] = future_date(value)
    return create_draft(client, store, "create", payload, source_deletion=deletion_id)
