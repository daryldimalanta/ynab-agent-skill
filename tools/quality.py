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

from tools.consistency import InventoryContract, InventoryError, digest, load_mutation_inventory
from tools.install_skill import InstallError, LocalPaths

ORDINARY_CHECKS = (
    ("tools.checks", "consistency"),
    ("tools.checks", "core"),
    ("tools.checks", "safety"),
)
COMMAND_PREFIX = ("python3", "-B", "-m")
REPORT_SCHEMA_VERSION = 2
SPLIT_SUITES = ("baseline_suite", "added_contract_suite")


_EXECUTION_FIELDS = {"tests", "errors", "skipped"}
_CONTROL_FIELDS = _EXECUTION_FIELDS | {"failed_tests", "first_failure"}
_FAILURE_FIELDS = _CONTROL_FIELDS | {"target_tests", "exercised", "detected"}
_CHECK_FIELDS = {"command", "exit_code", "terminal_status", "passed"}
_REPORT_METADATA = {"python", "platform", "revision", "started_at", "finished_at"}
_REPORT_FIELDS = {"schema_version", "mode", "source_digest", "status", "checks"}


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate structured result key")
    return result


def _decode_result(value):
    return json.loads(value, object_pairs_hook=_unique_object)


def _valid_report_metadata(report):
    for field in _REPORT_METADATA - {"platform"}:
        if field in report and not (isinstance(report[field], str) and report[field].strip()):
            return False
    if "platform" in report:
        system = report["platform"]
        if not (
            isinstance(system, dict)
            and set(system) == {"system", "release", "machine"}
            and all(isinstance(value, str) for value in system.values())
        ):
            return False
    for field in ("started_at", "finished_at"):
        if field in report:
            try:
                if datetime.fromisoformat(report[field]).utcoffset() is None:
                    return False
            except ValueError:
                return False
    return (
        "started_at" not in report
        or "finished_at" not in report
        or datetime.fromisoformat(report["started_at"])
        <= datetime.fromisoformat(report["finished_at"])
    )


def _default_root() -> Path:
    return Path(__file__).absolute().parents[1]


def load_contract(root: Path | str | None = None) -> InventoryContract:
    return load_mutation_inventory(_default_root() if root is None else root)


def __getattr__(name: str):
    if name == "MUTATION_INVENTORY":
        return load_contract().inventory
    if name == "MUTATIONS":
        return load_contract().mutations
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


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
    count_key = "failure_count" if "failure_count" in control else "failures"
    allowed = _CONTROL_FIELDS | {count_key}
    if count_key == "failure_count":
        allowed |= {"detected"}
    return (
        set(control) <= allowed
        and _is_nonneg_int(control.get(count_key))
        and control[count_key] == 0
        and control.get("failed_tests", []) == []
        and control.get("first_failure") is None
        and control.get("detected", False) is False
    )


def _valid_failure_counts(row, field):
    failed = row["failed_tests"]
    # A method can fail several subtests but is listed only once.
    return (
        len(failed) == len(set(failed))
        and len(failed) <= min(row["tests"], row[field])
        and row.get("first_failure", failed[0] if failed else None)
        == (failed[0] if failed else None)
    )


def _valid_split_suite(suite):
    if not isinstance(suite, dict) or not set(suite) <= _FAILURE_FIELDS | {"failure_count"}:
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
    if "failures" in suite or not _valid_failure_counts(suite, "failure_count"):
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
    if any(key in fault for key in SPLIT_SUITES):
        if set(fault) != {"fault", "exercised", "combined_detected", *SPLIT_SUITES}:
            return False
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
    return (
        set(fault) <= _FAILURE_FIELDS | {"fault", "failures"}
        and fault["tests"] == len(fault["target_tests"])
        and _valid_failure_counts(fault, "failures")
        and _matches_targets(fault["failed_tests"], fault["target_tests"])
    )


def _matches_fault_inventory(fault, spec):
    if isinstance(spec, list):
        return (
            fault.get("target_tests") == spec
            and fault.get("tests") == len(spec)
            and set(fault["failed_tests"]) <= set(spec)
        )
    return all(
        key in fault
        and fault[key]["target_tests"] == spec[key]["targets"]
        and set(fault[key]["failed_tests"]) <= set(spec[key]["allowed_failures"])
        for key in SPLIT_SUITES
    )


def _valid_execution_counts(control, faults, *, inventory=None, expectation=None):
    is_split = any(key in faults[0] for key in SPLIT_SUITES)
    if is_split != ("failure_count" in control):
        return False
    if any(any(key in fault for key in SPLIT_SUITES) != is_split for fault in faults):
        return False
    if is_split:
        baseline_counts = {fault["baseline_suite"]["tests"] for fault in faults}
        added_counts = {fault["added_contract_suite"]["tests"] for fault in faults}
        if len(baseline_counts) != 1 or len(added_counts) != 1:
            return False
        baseline_tests = next(iter(baseline_counts))
        added_tests = next(iter(added_counts))
        if baseline_tests + added_tests != control["tests"]:
            return False
        if expectation is not None:
            return (
                expectation.get("kind") == "split"
                and baseline_tests == expectation["baseline_tests"]
                and added_tests == expectation["added_tests"]
                and control["tests"] == expectation["control_tests"]
            )
        return True
    if inventory is not None:
        distinct_targets = {
            m for spec in inventory.values() if isinstance(spec, list) for m in spec
        }
        if control["tests"] < len(distinct_targets):
            return False
    if expectation is not None:
        return (
            expectation.get("kind") == "single"
            and control["tests"] == expectation["control_tests"]
            and all(
                fault["tests"] == expectation["fault_tests"].get(fault["fault"]) for fault in faults
            )
        )
    return True


def _valid_mutation_payload(control, faults, expected, *, inventory=None, expectation=None):
    if not _is_pos_int(expected) or not isinstance(faults, list):
        return False
    if not _valid_control(control):
        return False
    if len(faults) != expected:
        return False
    if not all(_valid_fault_row(fault) for fault in faults):
        return False
    names = {fault["fault"] for fault in faults}
    if len(names) != expected:
        return False
    if inventory is not None and (
        names != inventory.keys()
        or not all(_matches_fault_inventory(fault, inventory[fault["fault"]]) for fault in faults)
    ):
        return False
    return _valid_execution_counts(control, faults, inventory=inventory, expectation=expectation)


def mutation_result(output, expected, *, inventory=None, expectation=None):
    invalid = {"passed": False, "reason": "Missing or invalid structured mutation results"}
    if not isinstance(output, str):
        return invalid
    try:
        rows = [_decode_result(line) for line in output.splitlines() if line.strip()]
        if not rows or not isinstance(rows[0], dict) or set(rows[0]) != {"control"}:
            return invalid
        control = rows[0]["control"]
        faults = rows[1:]
        valid = _valid_mutation_payload(
            control, faults, expected, inventory=inventory, expectation=expectation
        )
        return {"passed": True, "control": control, "faults": faults} if valid else invalid
    except (ValueError, RecursionError):
        return invalid


def _expected_checks(mode, contract: InventoryContract | None = None):
    checks = list(ORDINARY_CHECKS)
    if mode == "full" and contract is not None:
        checks.extend((module, None) for module in contract.inventory)
    return checks


def _report_command(module, kind):
    return (*COMMAND_PREFIX, module, *((kind,) if kind is not None else ()))


def _valid_report_check(entry, module, kind, contract: InventoryContract):
    if (
        entry.get("passed") is not True
        or type(entry.get("exit_code")) is not int
        or entry["exit_code"] != 0
        or entry.get("terminal_status") != "completed"
    ):
        return False
    if kind is None:
        inventory = contract.inventory[module]
        return set(entry) == _CHECK_FIELDS | {"control", "faults"} and _valid_mutation_payload(
            entry.get("control"),
            entry.get("faults"),
            len(inventory),
            inventory=inventory,
            expectation=contract.runner_expectations[module],
        )
    if kind == "consistency":
        return set(entry) == _CHECK_FIELDS | {"issues"} and entry["issues"] == []
    return (
        set(entry) == _CHECK_FIELDS | _EXECUTION_FIELDS | {"failures", "failed_cases"}
        and _is_pos_int(entry.get("tests"))
        and all(
            type(entry.get(key)) is int and entry[key] == 0
            for key in ("failures", "errors", "skipped")
        )
        and entry.get("failed_cases") == []
    )


def _valid_checks(checks, mode, contract: InventoryContract | None):
    if contract is None:
        return False
    expected = {_report_command(*check): check for check in _expected_checks(mode, contract)}
    if not isinstance(checks, list) or len(checks) != len(expected):
        return False
    for entry in checks:
        if not isinstance(entry, dict):
            return False
        command = entry.get("command")
        if not isinstance(command, list) or not all(isinstance(arg, str) for arg in command):
            return False
        check = expected.pop(tuple(command), None)
        if check is None or not _valid_report_check(entry, *check, contract):
            return False
    return not expected


def current(report, source_digest, required_mode=None, *, root=None):
    if (
        not isinstance(report, dict)
        or not _REPORT_FIELDS <= set(report) <= _REPORT_FIELDS | _REPORT_METADATA
    ):
        return False
    mode = report.get("mode")
    if mode not in ("quick", "full") or (required_mode is not None and mode != required_mode):
        return False
    try:
        contract = load_contract(root)
    except (InstallError, InventoryError, ValueError):
        return False
    return (
        type(report.get("schema_version")) is int
        and report["schema_version"] == REPORT_SCHEMA_VERSION
        and report.get("source_digest") == source_digest
        and report.get("status") == "passed"
        and _valid_report_metadata(report)
        and _valid_checks(report.get("checks"), mode, contract)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("quick", "full"))
    parser.add_argument("--check-report", metavar="LOCAL_REPORT")
    args = parser.parse_args()
    root = _default_root()
    safe = LocalPaths()
    try:
        safe.check(root)
        safe.check("/private/tmp")
        before = digest(root)
    except (InstallError, InventoryError, ValueError) as exc:
        if args.check_report:
            print("Report is stale or not passed")
            return 1
        print("Source verification failed: " + str(exc), file=sys.stderr)
        return 1
    try:
        contract: InventoryContract | None = load_mutation_inventory(root)
    except (InstallError, InventoryError, ValueError):
        contract = None
    if args.check_report:
        path = Path(os.path.abspath(args.check_report))
        if path.parent != root / "tmp/quality":
            raise SystemExit("Select a local report under this checkout tmp/quality directory")
        try:
            report = _decode_result(safe.read(path))
        except (InstallError, OSError, ValueError, RecursionError):
            report = None
        valid = contract is not None and current(report, before, args.mode, root=root)
        print("Report is current and passed" if valid else "Report is stale or not passed")
        return 0 if valid else 1
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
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
        for module, kind in _expected_checks(args.mode, contract):
            command = [sys.executable, "-B", "-m", module] + ([kind] if kind else [])
            print("Checking " + (kind or module) + "...", flush=True)
            try:
                completed = subprocess.run(
                    command, cwd=root, env=env, text=True, capture_output=True, timeout=600
                )
                if kind:
                    try:
                        result = _decode_result(completed.stdout)
                        if not isinstance(result, dict):
                            raise ValueError("Check result must be an object")
                    except (ValueError, RecursionError):
                        result = {
                            "passed": False,
                            "reason": "Check did not produce structured results",
                        }
                        print(completed.stderr)
                else:
                    assert contract is not None
                    inventory = contract.inventory[module]
                    result = mutation_result(
                        completed.stdout,
                        len(inventory),
                        inventory=inventory,
                        expectation=contract.runner_expectations[module],
                    )
                result["passed"] = result.get("passed", False) and completed.returncode == 0
                result.update(
                    command=list(_report_command(module, kind)),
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
        "passed"
        if same_source and _valid_checks(report["checks"], args.mode, contract)
        else "failed"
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
