# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Read-only parent-group resolution, collision checks, and sealed category drafts."""

from __future__ import annotations

import re
import unicodedata
import uuid
from typing import Any

from budget_tools import utils
from budget_tools.api import YnabClient
from budget_tools.state import StateStore

Record = dict[str, Any]
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SYSTEM_GROUP_KEYS = frozenset(
    {
        "internal master category",
        "credit card payments",
        "hidden categories",
    }
)
UNRESOLVED_ATTEMPTED = frozenset(
    {"applying", "uncertain", "verification_pending", "verification_failed"}
)
ATTEMPTED = UNRESOLVED_ATTEMPTED | {"applied"}


def collision_key(value: str) -> str:
    """Normalize names conservatively for equivalence checks without altering stored spelling."""
    return unicodedata.normalize("NFC", value).strip().casefold()


def validate_group_id(group_id: str) -> str:
    if not isinstance(group_id, str) or not UUID_RE.fullmatch(group_id):
        raise ValueError("Invalid category group UUID")
    return group_id.lower()


def _validate_printable_name(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must not be empty")
    if value != value.strip():
        raise ValueError(f"{label} must not have leading or trailing whitespace")
    if not value.isprintable() or any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError(f"{label} must not contain control or non-printable characters")
    if len(value) > 500:
        raise ValueError(f"{label} must be at most 500 characters")
    return value


def validate_category_name(name: str) -> str:
    return _validate_printable_name(name, label="Category name")


def validate_draft_inputs(
    store: StateStore,
    *,
    name: str,
    group_name: str | None = None,
    group_id: str | None = None,
) -> tuple[str, str]:
    plan_id = utils._selected_plan(store)
    clean_name = validate_category_name(name)
    if (group_name is None) == (group_id is None):
        raise ValueError("Specify exactly one of --group or --group-id")
    if group_id is not None:
        validate_group_id(group_id)
    if group_name is not None:
        _validate_printable_name(group_name, label="Group name")
    return plan_id, clean_name


def validate_groups_response(groups: Any) -> list[Record]:
    if not isinstance(groups, list):
        raise ValueError("Malformed category groups response")
    validated: list[Record] = []
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("Malformed category group record in response")
        gid = group.get("id")
        gname = group.get("name")
        children = group.get("categories")
        if (
            not isinstance(gid, str)
            or not gid
            or not isinstance(gname, str)
            or not gname
            or not isinstance(children, list)
            or any(not isinstance(child, dict) for child in children)
        ):
            raise ValueError("Malformed category group fields in response")
        validated.append(group)
    return validated


def group_is_eligible(group: Record) -> bool:
    if group.get("hidden") or group.get("deleted") or group.get("internal"):
        return False
    name = group.get("name")
    if not isinstance(name, str) or collision_key(name) in SYSTEM_GROUP_KEYS:
        return False
    return True


def resolve_parent_group(
    groups: list[Record],
    *,
    group_name: str | None = None,
    group_id: str | None = None,
) -> Record:
    if (group_name is None) == (group_id is None):
        raise ValueError("Specify exactly one of --group or --group-id")
    if group_id is not None:
        target_id = validate_group_id(group_id)
        matches = [g for g in groups if str(g.get("id", "")).lower() == target_id]
        if not matches:
            raise ValueError("Category group id was not found in the selected plan")
        if len(matches) > 1:
            raise ValueError("Malformed duplicate category group id in response")
        match = matches[0]
        if not group_is_eligible(match):
            raise ValueError(
                f"Category group {match['name']!r} ({match['id']}) is hidden, deleted, "
                "internal, or system-managed and cannot accept new categories"
            )
        return match

    assert group_name is not None
    _validate_printable_name(group_name, label="Group name")
    target_nfc = unicodedata.normalize("NFC", group_name)
    target_key = collision_key(group_name)
    eligible = [g for g in groups if group_is_eligible(g)]
    exact_eligible = [g for g in eligible if unicodedata.normalize("NFC", g["name"]) == target_nfc]
    folded_eligible = [g for g in eligible if collision_key(g["name"]) == target_key]
    if len(exact_eligible) > 1 or len(folded_eligible) > 1:
        choices = ", ".join(f"{g['name']!r} ({g['id']})" for g in folded_eligible)
        raise ValueError(
            f"Multiple eligible category groups matched {group_name!r}; "
            f"specify --group-id UUID from these choices: {choices}"
        )
    if len(exact_eligible) == 1:
        return exact_eligible[0]
    if not folded_eligible and any(collision_key(g["name"]) == target_key for g in groups):
        raise ValueError(
            f"Category group {group_name!r} is hidden, deleted, internal, "
            "or system-managed and cannot accept new categories"
        )
    if len(folded_eligible) == 1:
        raise ValueError(
            f"No category group matched exact casing {group_name!r} "
            f"(found {folded_eligible[0]['name']!r}); pass the exact group name or --group-id"
        )
    raise ValueError(f"No eligible category group exactly matched {group_name!r}")


def check_group_collision(group: Record, name: str) -> None:
    target_key = collision_key(name)
    for child in group["categories"]:
        cid = child.get("id")
        cname = child.get("name")
        if not isinstance(cid, str) or not cid or not isinstance(cname, str):
            raise ValueError("Malformed category record in response")
        if child.get("deleted"):
            continue
        if collision_key(cname) == target_key:
            state_label = (
                "hidden"
                if child.get("hidden")
                else "internal"
                if child.get("internal")
                else "active"
            )
            raise ValueError(
                f"Category {cname!r} ({cid}, {state_label}) already exists in group "
                f"{group['name']!r} ({group['id']}); "
                "existing category was not created by this workflow"
            )


def check_unresolved_destination(
    store: StateStore,
    *,
    plan_id: str,
    category_group_id: str,
    name: str,
    exclude_draft_id: str | None = None,
) -> None:
    target_key = collision_key(name)
    for item in store.list_drafts():
        item_id = item.get("id")
        if (
            not isinstance(item_id, str)
            or item_id == exclude_draft_id
            or (
                item.get("operation") != "category_create"
                and item.get("status") not in UNRESOLVED_ATTEMPTED
            )
        ):
            continue
        other = store.load_draft(item_id)
        if other.get("operation") != "category_create" or other.get("plan_id") != plan_id:
            continue
        other_payload = other.get("payload") or {}
        if str(other_payload.get("category_group_id", "")).lower() != category_group_id.lower():
            continue
        other_name = other_payload.get("name")
        if not isinstance(other_name, str) or collision_key(other_name) != target_key:
            continue
        status = other.get("status")
        if status in UNRESOLVED_ATTEMPTED or (
            other.get("write_may_have_occurred") and status not in {"applied", "failed"}
        ):
            raise ValueError(
                f"An unresolved category creation attempt ({item_id}, status={status}) "
                f"already targets {name!r} in group {category_group_id}; "
                f"run drafts reconcile {item_id} instead of replaying"
            )


def create_draft(
    client: YnabClient,
    store: StateStore,
    *,
    name: str,
    group_name: str | None = None,
    group_id: str | None = None,
) -> Record:
    plan_id, clean_name = validate_draft_inputs(
        store, name=name, group_name=group_name, group_id=group_id
    )
    groups = validate_groups_response(client.get_categories(plan_id))
    group = resolve_parent_group(groups, group_name=group_name, group_id=group_id)
    check_group_collision(group, clean_name)
    with store.exclusive_lock("category-plan:" + plan_id):
        check_unresolved_destination(
            store,
            plan_id=plan_id,
            category_group_id=group["id"],
            name=clean_name,
        )
        config = store.load_config()
        raw_plan_name = config.get("plan_name")
        plan_name = raw_plan_name if isinstance(raw_plan_name, str) and raw_plan_name else None
        draft: Record = {
            "id": str(uuid.uuid4()),
            "workflow": "category_creation",
            "operation": "category_create",
            "created_at": store.now(),
            "status": "pending",
            "stage": "drafted",
            "plan_id": plan_id,
            "payload": {
                "name": clean_name,
                "category_group_id": group["id"],
            },
            "proposal": {
                "schema_version": 1,
                "plan_id": plan_id,
                "plan_name": plan_name,
                "category_group_id": group["id"],
                "category_group_name": group["name"],
                "name": clean_name,
                "normalized_name": collision_key(clean_name),
            },
            "before_detail": {
                "category_group_id": group["id"],
                "category_group_name": group["name"],
            },
            "before_summary": {
                "plan_id": plan_id,
                "plan_name": plan_name,
                "category_group_id": group["id"],
                "category_group_name": group["name"],
            },
            "changes": {
                "category_group_id": group["id"],
                "category_group_name": group["name"],
                "name": clean_name,
            },
            "summary": {
                "resource": "category",
                "plan_id": plan_id,
                "plan_name": plan_name,
                "category_group_id": group["id"],
                "category_group_name": group["name"],
                "name": clean_name,
            },
        }
        store.save_draft(draft)
        return draft
