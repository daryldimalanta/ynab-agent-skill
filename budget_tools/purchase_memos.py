# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Readable recovery data for online purchase estimates; memos are never authority."""

from __future__ import annotations

from collections import defaultdict
import json
from typing import Any

from budget_tools.errors import CliError
from budget_tools.receipts import decimal_to_milliunits
from budget_tools.utils import _currency_string

ESTIMATE_HEADER = "Order may post as separate charges"
ESTIMATE_HEADERS = (ESTIMATE_HEADER, "PENDING estimate; May post as separate charges (AI Created)")
ACTUAL_HEADER = "Posted online order charge"


def _money(amount: int) -> str:
    value = _currency_string(amount)
    if value is None:
        raise CliError("Purchase amount is missing")
    return value


def bounded(value: str) -> str:
    if len(value) > 500:
        raise CliError(
            "Purchase context exceeds 500 memo characters; supply a shorter complete description or order evidence; nothing was truncated"
        )
    return value


def row_memo(units: list[dict[str, Any]], *, legacy: bool = False) -> str:
    first = units[0]
    amounts = [u["amount"] for u in units]
    lines = [
        f"Item: {first['item_id']}",
        "Units: " + ",".join(str(u["position"]) for u in units),
        "Amounts: " + ",".join(_money(a) for a in amounts),
        f"Allocation: {first['allocation_basis']}",
    ]
    lines.insert(3 if legacy else 0, f"Description: {first['description']}")
    for key in ("memo", "shipment", "delivery"):
        if first.get(key):
            lines.append(f"{key.capitalize()}: {first[key]}")
    return bounded("\n".join(lines))


def parent_memo(
    model: dict[str, Any],
    remaining: list[str],
    *,
    generation: int,
    replaces: str | None = None,
    pending: bool = True,
) -> str:
    units = model["units"]
    amount = sum(units[k]["amount"] for k in remaining)
    lines = [
        ESTIMATE_HEADER if pending else ACTUAL_HEADER,
        f"Purchase: {model['id']}",
        f"Merchant: {model['merchant']}",
        f"Order: {model['order_reference']}",
        f"Ordered: {model['order_date']}",
        f"Currency: {model['currency']}",
        f"Original: {_currency_string(model['total'])}",
    ]
    if pending:
        lines += [
            f"Covered: {_currency_string(model['total'] - amount)}",
            f"Remaining: {_currency_string(amount)}",
            f"Generation: {generation}",
        ]
        if replaces:
            lines.append(f"Replaces: {replaces}")
        if len({units[k]["category_id"] for k in remaining}) == 1:
            lines.append(item_memo(model, remaining))
        else:
            lines.append("Items: see splits; covered items: linked actual records")
    if model.get("automation_marker"):
        lines.append(model["automation_marker"])
    rendered = bounded("\n".join(lines))
    fields(rendered)
    return rendered


def item_groups(model: dict[str, Any], selected: list[str]) -> list[list[dict[str, Any]]]:
    if (
        not selected
        or len(selected) != len(set(selected))
        or any(k not in model["units"] for k in selected)
    ):
        raise CliError("Purchase allocation must identify known units exactly once")
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for key in selected:
        groups[model["units"][key]["item_id"]].append(model["units"][key])
    return [sorted(group, key=lambda u: u["position"]) for group in groups.values()]


def item_memo(model: dict[str, Any], selected: list[str], *, legacy: bool = False) -> str:
    """Keep complete same-category item context in one bounded parent memo.

    Items arrays contain item ID, positions, decimal amounts, description,
    allocation basis, and optional memo/shipment/delivery (trailing empty fields
    omitted). This is recovery data, never authorization.
    """
    groups = item_groups(model, selected)
    if len(groups) == 1:
        return row_memo(groups[0], legacy=legacy)
    records = []
    for group in groups:
        first = group[0]
        record = [
            first["item_id"],
            [u["position"] for u in group],
            [_money(u["amount"]) for u in group],
            first["description"],
            first["allocation_basis"],
            first.get("memo", ""),
            first.get("shipment", ""),
            first.get("delivery", ""),
        ]
        while len(record) > 5 and record[-1] == "":
            record.pop()
        records.append(record)
    return bounded("Items: " + json.dumps(records, ensure_ascii=False, separators=(",", ":")))


def split_rows(
    model: dict[str, Any], selected: list[str], *, legacy: bool = False
) -> list[dict[str, Any]]:
    """Per-item rows, also used to recognize unchanged legacy posted splits."""
    return [
        {
            "amount": -sum(u["amount"] for u in group),
            "category_id": group[0]["category_id"],
            "memo": row_memo(group, legacy=legacy),
        }
        for group in item_groups(model, selected)
    ]


def allocation_payload(model: dict[str, Any], selected: list[str]) -> dict[str, Any]:
    groups = item_groups(model, selected)
    categories = {unit["category_id"] for group in groups for unit in group}
    if len(categories) == 1:
        return {"category_id": next(iter(categories))}
    return {"category_id": None, "subtransactions": split_rows(model, selected)}


def pending_payload(
    model: dict[str, Any], remaining: list[str], *, generation: int, replaces: str | None = None
) -> dict[str, Any]:
    return {
        "account_id": model["account_id"],
        "payee_id": model["payee_id"],
        "date": model["order_date"],
        "amount": -sum(model["units"][k]["amount"] for k in remaining),
        "approved": False,
        "cleared": "uncleared",
        "flag_color": None,
        "memo": parent_memo(model, remaining, generation=generation, replaces=replaces),
        **allocation_payload(model, remaining),
    }


def actual_memo(
    model: dict[str, Any],
    selected: list[str],
    current: str | None,
    *,
    native: bool,
    split: bool = False,
) -> str:
    marker = "Purchase: " + model["id"]
    if not native and current and marker in current:
        data = fields(current)
        if (
            data.get("Purchase") != model["id"]
            or data.get("Order") != model["order_reference"]
            or data.get("Currency") != model["currency"]
            or data.get("Original") != _currency_string(model["total"])
        ):
            raise CliError(
                "Existing purchase-linked memo is incomplete/inconsistent; review its exact replacement"
            )
        if (
            not split
            and len({model["units"][k]["category_id"] for k in selected}) == 1
            and item_memo(model, selected) not in current
            and item_memo(model, selected, legacy=True) not in current
        ):
            raise CliError(
                "Existing charge lacks complete covered-item memo context; order evidence/manual memo review required"
            )
        return bounded(current)
    model_without_marker = dict(model, automation_marker="")
    lines = [parent_memo(model_without_marker, [], generation=0, pending=False)]
    if not split and len({model["units"][k]["category_id"] for k in selected}) == 1:
        lines.append(item_memo(model, selected))
    if current and not native:
        marker_suffix = model.get("automation_marker")
        original_context = current
        if marker_suffix:
            while original_context.rstrip().endswith(marker_suffix):
                original_context = original_context.rstrip()[: -len(marker_suffix)].rstrip()
        if original_context:
            lines.insert(0, original_context)  # Preserve the complete meaningful existing memo.
    if model.get("automation_marker"):
        lines.append(model["automation_marker"])
    rendered = bounded("\n".join(lines))
    fields(rendered)
    return rendered


def fields(memo: str) -> dict[str, str]:
    result = {}
    for line in memo.splitlines():
        key, separator, value = line.partition(": ")
        if separator:
            if key in result:
                raise CliError("Duplicate recovery memo fields require order evidence")
            result[key] = value
    return result


def parse_row(
    memo: str, amount: int, category_id: str, *, decimal_digits: int
) -> list[dict[str, Any]]:
    data = fields(memo)
    try:
        positions = [int(v) for v in data["Units"].split(",")]
        amounts = [
            decimal_to_milliunits(
                v, field="memo amount", decimal_digits=decimal_digits, positive=True
            )
            for v in data["Amounts"].split(",")
        ]
        item = data["Item"]
        if (
            not item
            or not item.isalnum()
            or len(item) > 12
            or len(positions) != len(amounts)
            or len(set(positions)) != len(positions)
            or any(p < 1 for p in positions)
            or sum(amounts) != -amount
            or data["Allocation"] not in {"observed", "estimated"}
        ):
            raise ValueError("Invalid item recovery data")
        return [
            {
                "id": f"{item}.{p}",
                "item_id": item,
                "position": p,
                "amount": a,
                "category_id": category_id,
                "description": data["Description"],
                "allocation_basis": data["Allocation"],
                "evidence": "Reconstructed from current YNAB memo; original source unavailable",
                "memo": data.get("Memo", ""),
                "shipment": data.get("Shipment", ""),
                "delivery": data.get("Delivery", ""),
            }
            for p, a in zip(positions, amounts, strict=True)
        ]
    except (KeyError, ValueError, TypeError) as exc:
        raise CliError(
            "Incomplete or malformed item memo; original order evidence required"
        ) from exc


def parse_items(
    memo: str, amount: int, category_id: str, *, decimal_digits: int
) -> list[dict[str, Any]]:
    """Read new compact multi-item parents or the original single-item format."""
    data = fields(memo)
    if "Items" not in data:
        return parse_row(memo, amount, category_id, decimal_digits=decimal_digits)
    try:
        if "Item" in data:
            raise ValueError("Conflicting recovery layouts")
        records = json.loads(data["Items"])
        if not isinstance(records, list) or not records:
            raise ValueError("Missing item records")
        result = []
        seen = set()
        for record in records:
            if not isinstance(record, list) or not 5 <= len(record) <= 8:
                raise ValueError("Invalid item record")
            item, positions, amounts, description, basis, *optional = record
            if (
                not isinstance(item, str)
                or item in seen
                or not isinstance(positions, list)
                or not positions
                or any(type(p) is not int for p in positions)
                or not isinstance(amounts, list)
                or not amounts
                or any(not isinstance(a, str) for a in amounts)
                or any(
                    not isinstance(v, str) or not v or not v.isprintable()
                    for v in (description, basis)
                )
                or any(not isinstance(v, str) or (v and not v.isprintable()) for v in optional)
            ):
                raise ValueError("Malformed item fields")
            seen.add(item)
            values = [
                decimal_to_milliunits(
                    a, field="memo amount", decimal_digits=decimal_digits, positive=True
                )
                for a in amounts
            ]
            if len(positions) != len(values):
                raise ValueError("Item positions/amounts differ")
            extra = dict(zip(("memo", "shipment", "delivery"), optional, strict=False))
            # Reuse the strict original unit decoder and its conservation checks.
            unit_rows = [
                {
                    "item_id": item,
                    "position": p,
                    "amount": a,
                    "description": description,
                    "allocation_basis": basis,
                    **extra,
                }
                for p, a in zip(positions, values, strict=True)
            ]
            if not unit_rows:
                raise ValueError("Item positions/amounts differ")
            result.extend(
                parse_row(
                    row_memo(unit_rows), -sum(values), category_id, decimal_digits=decimal_digits
                )
            )
        if sum(u["amount"] for u in result) != -amount:
            raise ValueError("Item amounts do not conserve transaction total")
        return result
    except (ValueError, TypeError, KeyError) as exc:
        raise CliError(
            "Incomplete or malformed item memo; original order evidence required"
        ) from exc
