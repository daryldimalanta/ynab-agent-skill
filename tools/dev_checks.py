# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Repeatable correctness lint, scoped formatting, and guarded-boundary typing."""

from pathlib import Path
import subprocess
import sys

from tools.runtime import bootstrap

ROOT = Path(__file__).absolute().parents[1]
FORMATTED = (
    "budget_tools/scheduled.py",
    "budget_tools/scheduled_workflow.py",
    "budget_tools/categories.py",
    "budget_tools/category_workflow.py",
    "tests/test_scheduled_contract.py",
    "tests/test_scheduled_workflow.py",
    "tests/test_category_creation.py",
    "validation/test_scheduled_safety.py",
    "validation/audit_scheduled_checks.py",
    "validation/test_category_creation_safety.py",
    "validation/audit_category_creation_checks.py",
    "budget_tools/transaction_workflow.py",
    "budget_tools/purchases.py",
    "budget_tools/purchase_memos.py",
    "budget_tools/purchase_workflow.py",
    "tests/test_purchases.py",
    "tests/test_single_category.py",
    "validation/audit_single_category_checks.py",
    "validation/audit_purchase_checks.py",
    "tools/runtime.py",
    "tools/run.py",
    "tools/check_wheel.py",
    "tools/dev_checks.py",
    "tests/test_transaction_workflow.py",
    "tests/test_packaging.py",
    "budget_tools/preferences.py",
    "tests/test_preferences.py",
    "validation/test_preference_safety.py",
    "validation/audit_preference_checks.py",
)


def main():
    commands = (
        ["ruff", "check", "budget_tools", "tools", "tests", "validation"],
        ["ruff", "format", "--check", *FORMATTED],
        ["mypy", "--config-file", "pyproject.toml"],
    )
    for command in commands:
        result = subprocess.run([sys.executable, "-B", "-m", *command], cwd=ROOT)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    bootstrap(ROOT, ["-B", "-m", "tools.dev_checks", *sys.argv[1:]])
    raise SystemExit(main())
