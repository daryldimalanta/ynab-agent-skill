# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Guarded category creation lifecycle, shared by CLI and library callers."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from budget_tools import categories
from budget_tools.api import ApiError, YnabClient
from budget_tools.state import StateStore

Record = dict[str, Any]


def now() -> datetime:
    return datetime.now(UTC)


def require_category_draft(draft: Record) -> None:
    proposal = draft.get("proposal")
    payload = draft.get("payload")
    if (
        draft.get("workflow") != "category_creation"
        or draft.get("operation") != "category_create"
        or not isinstance(proposal, dict)
        or type(proposal.get("schema_version")) is not int
        or proposal["schema_version"] != 1
        or not isinstance(draft.get("plan_id"), str)
        or not draft["plan_id"]
        or not isinstance(payload, dict)
        or set(payload) != {"name", "category_group_id"}
    ):
        raise ValueError("Not a supported category creation draft/version")
    if payload.get("category_group_id") != proposal.get("category_group_id") or payload.get(
        "name"
    ) != proposal.get("name"):
        raise ValueError("Category draft payload does not match sealed proposal")
    categories.validate_group_id(payload["category_group_id"])
    categories.validate_category_name(payload["name"])


def check_age(draft: Record) -> None:
    created = datetime.fromisoformat(draft["created_at"])
    if created.tzinfo is None:
        raise ValueError("Category draft timestamp must include a timezone")
    age = now() - created
    if age < timedelta(0) or age > timedelta(hours=24):
        raise ValueError("Category drafts expire after 24 hours; review a fresh draft")


def check_authority(draft: Record, confirm: str | None) -> None:
    if confirm != draft["id"]:
        raise ValueError("--confirm must match the category draft id")
    if draft.get("status") != "pending" or draft.get("write_may_have_occurred"):
        raise ValueError(
            "Only unattempted pending category drafts can be applied; reconcile attempted writes"
        )
    check_age(draft)


def revalidate(client: YnabClient, store: StateStore, draft: Record) -> None:
    check_age(draft)
    if store.configured_plan_id() != draft["plan_id"]:
        raise ValueError("Selected plan changed; select the reviewed plan")
    expected_plan_name = draft["proposal"].get("plan_name")
    if expected_plan_name is not None:
        current_plan_name = store.load_config().get("plan_name")
        if current_plan_name is not None and current_plan_name != expected_plan_name:
            raise ValueError(
                "Selected plan display name changed after review; prepare a fresh draft"
            )
    categories.check_unresolved_destination(
        store,
        plan_id=draft["plan_id"],
        category_group_id=draft["payload"]["category_group_id"],
        name=draft["payload"]["name"],
        exclude_draft_id=draft["id"],
    )
    groups = categories.validate_groups_response(client.get_categories(draft["plan_id"]))
    parent = categories.resolve_parent_group(groups, group_id=draft["payload"]["category_group_id"])
    if parent["name"] != draft["proposal"].get("category_group_name"):
        raise ValueError("Parent category group was renamed after review; prepare a fresh draft")
    categories.check_group_collision(parent, draft["payload"]["name"])


def verification(draft: Record, groups: list[Record]) -> tuple[Record, Record | None]:
    target_id = draft.get("result_id")
    mismatches: Record = {}
    matches: list[tuple[Record, Record]] = []
    for group in groups:
        for child in group["categories"]:
            if child.get("id") == target_id:
                matches.append((group, child))
    if len(matches) != 1:
        mismatches["id"] = {"expected": target_id, "actual": None}
        return {"verified": False, "mismatches": mismatches}, None

    group, child = matches[0]
    expected_group_id = draft["payload"]["category_group_id"]
    expected_group_name = draft["proposal"].get("category_group_name")
    expected_name = draft["payload"]["name"]

    child_group_id = child.get("category_group_id")
    if group.get("id") != expected_group_id or (
        child_group_id is not None and child_group_id != expected_group_id
    ):
        mismatches["category_group_id"] = {
            "expected": expected_group_id,
            "actual": child_group_id if child_group_id is not None else group.get("id"),
        }
    if group.get("name") != expected_group_name:
        mismatches["category_group_name"] = {
            "expected": expected_group_name,
            "actual": group.get("name"),
        }
    if not categories.group_is_eligible(group):
        mismatches["group_eligible"] = {"expected": True, "actual": False}
    if child.get("name") != expected_name:
        mismatches["name"] = {"expected": expected_name, "actual": child.get("name")}
    if (
        child.get("deleted") is not False
        or child.get("hidden") is not False
        or child.get("internal")
    ):
        mismatches["active"] = {
            "expected": True,
            "actual": {
                "deleted": child.get("deleted"),
                "hidden": child.get("hidden"),
                "internal": bool(child.get("internal")),
            },
        }
    readback_record = {
        "id": child.get("id"),
        "name": child.get("name"),
        "category_group_id": group.get("id"),
        "category_group_name": group.get("name"),
        "hidden": bool(child.get("hidden")),
        "deleted": bool(child.get("deleted")),
    }
    return {"verified": not mismatches, "mismatches": mismatches}, readback_record


def find_candidates(draft: Record, groups: list[Record]) -> list[Record]:
    target_key = categories.collision_key(draft["payload"]["name"])
    target_group_id = draft["payload"]["category_group_id"]
    found: list[Record] = []
    for group in groups:
        for child in group["categories"]:
            if child.get("deleted"):
                continue
            cname = child.get("name")
            if isinstance(cname, str) and categories.collision_key(cname) == target_key:
                found.append(
                    {
                        "id": child.get("id"),
                        "name": cname,
                        "category_group_id": group.get("id"),
                        "category_group_name": group.get("name"),
                        "hidden": bool(child.get("hidden")),
                        "in_target_group": group.get("id") == target_group_id,
                    }
                )
    return found


def readback(
    client: YnabClient,
    store: StateStore,
    draft: Record,
    *,
    from_reconcile: bool = False,
) -> Record:
    groups = categories.validate_groups_response(client.get_categories(draft["plan_id"]))
    target_id = draft.get("result_id")
    if not isinstance(target_id, str) or not target_id:
        found = find_candidates(draft, groups)
        draft.update(
            status="uncertain",
            stage="candidates_reported" if found else "no_trusted_id",
            candidates=found,
            verification={
                "verified": False,
                "authorship": "unresolved",
                "candidate_count": len(found),
            },
            last_reconciled_at=store.now(),
        )
        store.save_draft(draft)
        target_candidates = [str(item["id"]) for item in found if item.get("in_target_group")]
        suffix = (
            f" (matching candidates in target group: {', '.join(target_candidates)})"
            if target_candidates
            else ""
        )
        raise ValueError(
            "Category creation id is unknown; authorship remains unresolved"
            + suffix
            + "; inspect with drafts show and do not replay"
        )

    result, record = verification(draft, groups)
    if from_reconcile and result["verified"]:
        result["authorship"] = "presence_verified_by_id"
    draft.update(
        readback=record,
        verification=result,
        status="applied" if result["verified"] else "verification_failed",
        stage="verified" if result["verified"] else "readback_conflict",
        last_reconciled_at=store.now(),
    )
    store.save_draft(draft)
    store.append_audit(
        {
            "draft_id": draft["id"],
            "operation": draft["operation"],
            "plan_id": draft["plan_id"],
            "category_group_id": draft["payload"]["category_group_id"],
            "category_id": target_id,
            "status": draft["status"],
            "verified": result["verified"],
            "at": store.now(),
        }
    )
    if not result["verified"]:
        raise ValueError(
            "Category readback differs from reviewed intent; reconcile without replaying"
        )
    return draft


def execute(
    store: StateStore,
    draft_id: str,
    *,
    client_factory: Callable[[], YnabClient],
    command: str = "apply",
    confirm: str | None = None,
) -> Record:
    """Apply once or reconcile read-only. Never replay an attempted category creation."""
    store.require_terms_acknowledged()
    with store.exclusive_lock("draft:" + draft_id):
        draft = store.load_draft(draft_id)
        require_category_draft(draft)
        if command not in {"apply", "reconcile"}:
            raise ValueError("Category drafts cannot resume; reconcile attempted writes")
        with store.exclusive_lock("category-plan:" + draft["plan_id"]):
            if command == "reconcile":
                if draft.get("status") not in categories.ATTEMPTED:
                    raise ValueError("Only attempted category writes can be reconciled")
                return readback(client_factory(), store, draft, from_reconcile=True)

            check_authority(draft, confirm)
            client = client_factory()
            revalidate(client, store, draft)

            def before_send() -> None:
                check_age(draft)
                if store.configured_plan_id() != draft["plan_id"]:
                    raise ValueError("Selected plan changed before the category write")
                categories.check_unresolved_destination(
                    store,
                    plan_id=draft["plan_id"],
                    category_group_id=draft["payload"]["category_group_id"],
                    name=draft["payload"]["name"],
                    exclude_draft_id=draft["id"],
                )
                draft.update(status="applying", stage="write_started", write_may_have_occurred=True)
                store.save_draft(draft)

            def rejected_429() -> None:
                draft.update(status="pending", stage="rate_limited", write_may_have_occurred=False)
                store.save_draft(draft)

            try:
                with client.write_guard(
                    lambda: revalidate(client, store, draft), before_send, rejected_429
                ):
                    saved = client.create_category(
                        draft["plan_id"],
                        name=draft["payload"]["name"],
                        category_group_id=draft["payload"]["category_group_id"],
                    )
                    identity = saved.get("id")
                    if not isinstance(identity, str) or not categories.UUID_RE.fullmatch(identity):
                        raise ValueError("Category write returned no valid category UUID")
                    draft["result_id"] = identity
                    draft.update(status="verification_pending", stage="write_acknowledged")
                    store.save_draft(draft)
            except ApiError as exc:
                was_in_flight = bool(draft.get("write_may_have_occurred"))
                if exc.status == 429:
                    draft.update(
                        status="pending",
                        stage="rate_limited",
                        write_may_have_occurred=False,
                        error={"status": 429},
                    )
                elif not was_in_flight:
                    draft.update(
                        status="pending",
                        stage="revalidation_failed",
                        write_may_have_occurred=False,
                        error={"status": exc.status},
                    )
                elif exc.status in {400, 401, 403, 404, 409, 422}:
                    draft.update(
                        status="failed",
                        stage="write_rejected",
                        write_may_have_occurred=False,
                        error={"status": exc.status},
                    )
                else:
                    draft.update(
                        status="uncertain",
                        stage="write_uncertain",
                        write_may_have_occurred=True,
                        error={"status": exc.status},
                    )
                store.save_draft(draft)
                raise
            except BaseException:
                if draft.get("write_may_have_occurred") and draft.get("status") not in {
                    "verification_pending",
                    "applied",
                    "verification_failed",
                }:
                    draft.update(status="uncertain", stage="write_uncertain")
                    store.save_draft(draft)
                raise
            return readback(client, store, draft)
