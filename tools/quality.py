# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Reproducible offline checks. Reports remain local and contain no raw test output."""

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from tools.consistency import digest
from tools.install_skill import LocalPaths

MUTATIONS = (
    ("validation.audit_mutation_checks", 7),
    ("validation.audit_new_payee_checks", 4),
    ("validation.audit_transaction_read_checks", 10),
    ("validation.audit_budget_planning_checks", 7),
    ("validation.audit_purchase_checks", 8),
    ("validation.audit_single_category_checks", 5),
    ("validation.audit_scheduled_checks", 18),
    ("validation.audit_category_creation_checks", 12),
    ("validation.audit_preference_checks", 23),
)


def _is_nonneg_int(value):
    return type(value) is int and value >= 0


def _is_pos_int(value):
    return type(value) is int and value >= 1


def _is_bool(value):
    return type(value) is bool


def _valid_test_id_list(value, *, non_empty):
    if not isinstance(value, list):
        return False
    if non_empty and not value:
        return False
    return all(
        isinstance(item, str)
        and bool(item.strip())
        and " " not in item
        and "\n" not in item
        and "\r" not in item
        for item in value
    )


def _matches_targets(failed_tests, target_tests):
    if not failed_tests or not target_tests:
        return False
    return all(
        any(fid == target or fid.startswith(target + ".") for target in target_tests)
        for fid in failed_tests
    )


def _valid_control(control):
    if not isinstance(control, dict):
        return False
    if not _is_pos_int(control.get("tests")):
        return False
    if not (_is_nonneg_int(control.get("errors")) and control["errors"] == 0):
        return False
    if not (_is_nonneg_int(control.get("skipped")) and control["skipped"] == 0):
        return False
    has_failure_field = False
    for key in ("failures", "failure_count"):
        if key in control:
            has_failure_field = True
            if not (_is_nonneg_int(control[key]) and control[key] == 0):
                return False
    if not has_failure_field:
        return False
    return not ("failed_tests" in control and control["failed_tests"] != [])


def _valid_split_suite(suite):
    if not isinstance(suite, dict):
        return False
    if not _is_pos_int(suite.get("tests")):
        return False
    if not _is_nonneg_int(suite.get("failure_count")):
        return False
    if not (_is_nonneg_int(suite.get("errors")) and suite["errors"] == 0):
        return False
    if not (_is_nonneg_int(suite.get("skipped")) and suite["skipped"] == 0):
        return False
    if not (_is_bool(suite.get("exercised")) and _is_bool(suite.get("detected"))):
        return False
    if not _valid_test_id_list(suite.get("target_tests"), non_empty=True):
        return False
    if not _valid_test_id_list(suite.get("failed_tests"), non_empty=suite["failure_count"] > 0):
        return False
    if suite["failure_count"] == 0:
        return suite["failed_tests"] == [] and suite["detected"] is False
    return (
        suite["exercised"] is True
        and suite["detected"] is True
        and _matches_targets(suite["failed_tests"], suite["target_tests"])
    )


def _valid_fault_row(fault):
    if not isinstance(fault, dict):
        return False
    name = fault.get("fault")
    if not isinstance(name, str) or not name.strip():
        return False
    if "baseline_suite" in fault or "added_contract_suite" in fault:
        baseline = fault.get("baseline_suite")
        added = fault.get("added_contract_suite")
        if not (_valid_split_suite(baseline) and _valid_split_suite(added)):
            return False
        if not (_is_bool(fault.get("exercised")) and fault["exercised"] is True):
            return False
        if not (_is_bool(fault.get("combined_detected")) and fault["combined_detected"] is True):
            return False
        if fault["exercised"] != (baseline["exercised"] or added["exercised"]):
            return False
        return (baseline["detected"] and baseline["failure_count"] >= 1) or (
            added["detected"] and added["failure_count"] >= 1
        )
    if not _is_pos_int(fault.get("tests")):
        return False
    if not _is_pos_int(fault.get("failures")):
        return False
    if not (_is_nonneg_int(fault.get("errors")) and fault["errors"] == 0):
        return False
    if not (_is_nonneg_int(fault.get("skipped")) and fault["skipped"] == 0):
        return False
    if not (_is_bool(fault.get("exercised")) and fault["exercised"] is True):
        return False
    if not (_is_bool(fault.get("detected")) and fault["detected"] is True):
        return False
    if not _valid_test_id_list(fault.get("target_tests"), non_empty=True):
        return False
    if not _valid_test_id_list(fault.get("failed_tests"), non_empty=True):
        return False
    return _matches_targets(fault["failed_tests"], fault["target_tests"])


def _valid_mutation_payload(control, faults, expected):
    if not _is_pos_int(expected) or not isinstance(faults, list):
        return False
    if not _valid_control(control):
        return False
    if len(faults) != expected:
        return False
    if not all(_valid_fault_row(fault) for fault in faults):
        return False
    return len({fault["fault"] for fault in faults}) == expected


def mutation_result(output, expected):
    try:
        rows = [json.loads(line) for line in output.splitlines() if line.strip()]
        if not rows or not isinstance(rows[0], dict) or "control" not in rows[0]:
            return {"passed": False, "reason": "Missing or invalid structured mutation results"}
        control = rows[0]["control"]
        faults = rows[1:]
        valid = _valid_mutation_payload(control, faults, expected)
        return {"passed": bool(valid), "control": control, "faults": faults}
    except (ValueError, KeyError, IndexError, TypeError):
        return {"passed": False, "reason": "Missing or invalid structured mutation results"}


def _valid_report_check(entry):
    if not isinstance(entry, dict):
        return False
    if not (
        entry.get("passed") is True
        and entry.get("exit_code") == 0
        and entry.get("terminal_status") == "completed"
    ):
        return False
    mutation_map = dict(MUTATIONS)
    command = entry.get("command")
    module = (
        command[3]
        if isinstance(command, list)
        and len(command) == 4
        and command[:3] == ["python3", "-B", "-m"]
        else None
    )
    if module in mutation_map or "faults" in entry or "control" in entry:
        expected = mutation_map.get(module)
        if expected is None:
            faults = entry.get("faults")
            expected = len(faults) if isinstance(faults, list) else 0
        return _valid_mutation_payload(entry.get("control"), entry.get("faults"), expected)
    if "tests" in entry:
        return (
            _is_pos_int(entry.get("tests"))
            and _is_nonneg_int(entry.get("failures"))
            and entry["failures"] == 0
            and _is_nonneg_int(entry.get("errors"))
            and entry["errors"] == 0
            and _is_nonneg_int(entry.get("skipped"))
            and entry["skipped"] == 0
        )
    return True


def current(report, source_digest, required_mode=None):
    checks = report.get("checks", [])
    expected = 3 + len(MUTATIONS) if report.get("mode") == "full" else 3
    return (
        (required_mode is None or report.get("mode") == required_mode)
        and report.get("source_digest") == source_digest
        and report.get("status") == "passed"
        and isinstance(checks, list)
        and len(checks) == expected
        and all(_valid_report_check(r) for r in checks)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("quick", "full"))
    parser.add_argument("--check-report", metavar="LOCAL_REPORT")
    args = parser.parse_args()
    root = Path(__file__).absolute().parents[1]
    safe = LocalPaths()
    safe.check(root)
    safe.check("/private/tmp")
    before = digest(root)
    if args.check_report:
        path = Path(os.path.abspath(args.check_report))
        if path.parent != root / "tmp/quality":
            raise SystemExit("Select a local report under this checkout tmp/quality directory")
        report = json.loads(safe.read(path))
        valid = current(report, before, args.mode)
        print("Report is current and passed" if valid else "Report is stale or not passed")
        return 0 if valid else 1
    report = {
        "schema_version": 1,
        "mode": args.mode,
        "started_at": datetime.now(UTC).isoformat(),
        "source_digest": before,
        "python": platform.python_version(),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
        },
        "checks": [],
        "status": "incomplete",
    }
    git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, text=True, capture_output=True)
    report["revision"] = git.stdout.strip() if git.returncode == 0 else "uncommitted"
    checks = [("tools.checks", "consistency"), ("tools.checks", "core"), ("tools.checks", "safety")]
    if args.mode == "full":
        checks.extend((module, None) for module, _ in MUTATIONS)
    with tempfile.TemporaryDirectory(prefix="ynab-offline-", dir="/private/tmp") as temporary:
        env = os.environ.copy()
        env.update(
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONPYCACHEPREFIX=temporary + "/pycache",
            TMPDIR=temporary,
            YNAB_TEST_SOURCE=str(root),
            YNAB_TEST_TEMP=temporary,
            YNAB_TEST_HOME=str(Path.home()),
            PYTHONPATH=str(root / "tools/offline_guard") + os.pathsep + str(root),
        )
        for module, kind in checks:
            command = [sys.executable, "-B", "-m", module] + ([kind] if kind else [])
            print("Checking " + (kind or module) + "...", flush=True)
            try:
                completed = subprocess.run(
                    command, cwd=root, env=env, text=True, capture_output=True, timeout=600
                )
                if kind:
                    try:
                        result = json.loads(completed.stdout)
                    except ValueError:
                        result = {
                            "passed": False,
                            "reason": "Check did not produce structured results",
                        }
                        print(completed.stderr)
                else:
                    result = mutation_result(completed.stdout, dict(MUTATIONS)[module])
                result["passed"] = result.get("passed", False) and completed.returncode == 0
                result.update(
                    command=["python3", "-B", "-m", module] + ([kind] if kind else []),
                    exit_code=completed.returncode,
                    terminal_status="completed",
                )
            except subprocess.TimeoutExpired:
                result = {
                    "passed": False,
                    "command": ["python3", "-B", "-m", module],
                    "exit_code": None,
                    "terminal_status": "timed_out",
                }
            report["checks"].append(result)
            print("  " + ("passed" if result["passed"] else "FAILED"), flush=True)
    try:
        same_source = before == digest(root)
    except ValueError:
        same_source = False
    report["status"] = (
        "passed" if all(r["passed"] for r in report["checks"]) and same_source else "failed"
    )
    if not same_source:
        report["source_changed"] = True
    report["finished_at"] = datetime.now(UTC).isoformat()
    # Fixed local output only, excluded from Git and the source digest.
    output = safe.check(root / "tmp/quality")
    if output.is_symlink() or output.parent.is_symlink():
        raise SystemExit("Refusing linked report directory")
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = output / (datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    with name.open("x") as stream:
        json.dump(report, stream, indent=2)
    name.chmod(0o600)
    print("Report: " + str(name.relative_to(root)))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    from tools.runtime import bootstrap

    bootstrap(Path(__file__).absolute().parents[1], ["-B", "-m", "tools.quality", *sys.argv[1:]])
    sys.exit(main())
