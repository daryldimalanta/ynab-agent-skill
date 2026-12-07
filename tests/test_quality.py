# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import consistency, quality


_WHOLE_CLASS_SUITES = {
    "validation.audit_new_payee_checks": "tests.test_new_payee.NewPayeeTests",
    "validation.audit_transaction_read_checks": "tests.test_transaction_reads.PostedTransactionTests",
    "validation.audit_budget_planning_checks": "tests.test_budget_planning.BudgetPlanningTests",
}
_DIRECT_LIST_RUNNERS = {
    "validation.audit_purchase_checks",
    "validation.audit_single_category_checks",
}


def _count_unittest_targets(names):
    loader = unittest.defaultTestLoader
    return loader.loadTestsFromNames(list(names)).countTestCases()


def _legacy_impossible_counts_report(mode):
    completed = {"passed": True, "exit_code": 0, "terminal_status": "completed"}
    prefix = ["python3", "-B", "-m", "tools.checks"]
    checks = [dict(completed, command=prefix + ["consistency"], issues=[])]
    counts = {"tests": 1, "failures": 0, "errors": 0, "skipped": 0}
    for kind in ("core", "safety"):
        checks.append(dict(completed, command=prefix + [kind], failed_cases=[], **counts))
    if mode == "full":
        root = Path(__file__).absolute().parents[1]
        raw_inv = json.loads((root / "tools/mutation_inventory.json").read_text())
        for module, inventory in raw_inv.items():
            faults = []
            for name, spec in inventory.items():
                if isinstance(spec, list):
                    faults.append(
                        dict(
                            counts,
                            fault=name,
                            failures=1,
                            exercised=True,
                            detected=True,
                            target_tests=list(spec),
                            failed_tests=spec[:1],
                        )
                    )
                else:
                    row = {"fault": name, "exercised": True, "combined_detected": True}
                    for key, expected in spec.items():
                        failed = expected["allowed_failures"][:1]
                        row[key] = {
                            "tests": 1,
                            "failure_count": len(failed),
                            "errors": 0,
                            "skipped": 0,
                            "target_tests": list(expected["targets"]),
                            "failed_tests": failed,
                            "exercised": bool(failed),
                            "detected": bool(failed),
                            "first_failure": failed[0] if failed else None,
                        }
                    faults.append(row)
            ctrl = (
                {
                    "tests": 1,
                    "detected": False,
                    "failure_count": 0,
                    "errors": 0,
                    "skipped": 0,
                    "failed_tests": [],
                    "first_failure": None,
                }
                if module == "validation.audit_mutation_checks"
                else dict(counts, failed_tests=[])
            )
            checks.append(
                dict(
                    completed,
                    command=["python3", "-B", "-m", module],
                    control=ctrl,
                    faults=faults,
                )
            )
    return {
        "schema_version": 2,
        "source_digest": "new",
        "status": "passed",
        "mode": mode,
        "checks": checks,
    }


def _successful_report(mode):
    completed = {"passed": True, "exit_code": 0, "terminal_status": "completed"}
    prefix = ["python3", "-B", "-m", "tools.checks"]
    checks = [dict(completed, command=prefix + ["consistency"], issues=[])]
    for kind, tests_count in (("core", 399), ("safety", 96)):
        checks.append(
            dict(
                completed,
                command=prefix + [kind],
                tests=tests_count,
                failures=0,
                errors=0,
                skipped=0,
                failed_cases=[],
            )
        )
    if mode == "full":
        root = Path(__file__).absolute().parents[1]
        raw_inv = json.loads((root / "tools/mutation_inventory.json").read_text())
        for module, inventory in raw_inv.items():
            faults = []
            if module == "validation.audit_mutation_checks":
                first_spec = next(iter(inventory.values()))
                b_tests = _count_unittest_targets(first_spec["baseline_suite"]["targets"])
                a_tests = _count_unittest_targets(first_spec["added_contract_suite"]["targets"])
                for name, spec in inventory.items():
                    row = {"fault": name, "exercised": True, "combined_detected": True}
                    for key, suite_tests in (
                        ("baseline_suite", b_tests),
                        ("added_contract_suite", a_tests),
                    ):
                        expected = spec[key]
                        failed = expected["allowed_failures"][:1]
                        row[key] = {
                            "tests": suite_tests,
                            "failure_count": len(failed),
                            "errors": 0,
                            "skipped": 0,
                            "target_tests": list(expected["targets"]),
                            "failed_tests": failed,
                            "first_failure": failed[0] if failed else None,
                            "exercised": bool(failed),
                            "detected": bool(failed),
                        }
                    faults.append(row)
                control = {
                    "tests": b_tests + a_tests,
                    "detected": False,
                    "failure_count": 0,
                    "errors": 0,
                    "skipped": 0,
                    "failed_tests": [],
                    "first_failure": None,
                }
            else:
                if module in _WHOLE_CLASS_SUITES:
                    ctrl_tests = _count_unittest_targets([_WHOLE_CLASS_SUITES[module]])
                elif module in _DIRECT_LIST_RUNNERS:
                    ctrl_tests = _count_unittest_targets(
                        [m for spec in inventory.values() for m in spec]
                    )
                else:
                    ctrl_tests = _count_unittest_targets(
                        list(dict.fromkeys(m for spec in inventory.values() for m in spec))
                    )
                for name, spec in inventory.items():
                    faults.append(
                        {
                            "fault": name,
                            "tests": _count_unittest_targets(spec),
                            "failures": 1,
                            "errors": 0,
                            "skipped": 0,
                            "exercised": True,
                            "detected": True,
                            "target_tests": list(spec),
                            "failed_tests": spec[:1],
                        }
                    )
                control = {
                    "tests": ctrl_tests,
                    "failures": 0,
                    "errors": 0,
                    "skipped": 0,
                    "failed_tests": [],
                }
            checks.append(
                dict(
                    completed,
                    command=["python3", "-B", "-m", module],
                    control=control,
                    faults=faults,
                )
            )
    return {
        "schema_version": 2,
        "source_digest": "new",
        "status": "passed",
        "mode": mode,
        "checks": checks,
    }


class QualityTests(unittest.TestCase):
    def test_rejects_contradictory_success_fields(self):
        original = _successful_report("full")
        self.assertTrue(quality.current(original, "new", "full"))
        for key, patch_fields in (
            ("report", {"source_changed": False}),
            ("report", {"platform": {"machine": False}}),
            ("consistency", {"errors": 1}),
            ("consistency", {"failures": 1}),
            ("core", {"reason": "failed"}),
            ("safety", {"reason": "failed"}),
            ("runner", {"reason": "failed"}),
            ("control", {"status": "failed"}),
            ("fault", {"status": "undetected"}),
            ("fault", {"first_failure": "wrong"}),
            ("split", {"status": "undetected"}),
        ):
            with self.subTest(row=key, fields=patch_fields):
                report = deepcopy(original)
                runner = next(
                    c
                    for c in report["checks"]
                    if c["command"][-1] == "validation.audit_preference_checks"
                )
                split = next(
                    c
                    for c in report["checks"]
                    if c["command"][-1] == "validation.audit_mutation_checks"
                )
                rows = {
                    "report": report,
                    **{c["command"][-1]: c for c in report["checks"][:3]},
                    "runner": runner,
                    "control": runner["control"],
                    "fault": runner["faults"][0],
                    "split": split["faults"][0]["baseline_suite"],
                }
                rows[key].update(patch_fields)
                self.assertFalse(quality.current(report, "new", "full"))
                selected = split if key == "split" else runner
                if key in {"control", "fault", "split"}:
                    output = "\n".join(
                        json.dumps(row)
                        for row in [{"control": selected["control"]}, *selected["faults"]]
                    )
                    self.assertFalse(
                        quality.mutation_result(output, len(selected["faults"]))["passed"]
                    )

    def test_malformed_mutation_output_is_a_controlled_failure(self):
        for value in (None, [], {}, 42, True, b"{}", "", " ", "bad-json", "[]", "{}"):
            with self.subTest(kind=type(value)):
                result = quality.mutation_result(value, 1)
                self.assertFalse(result["passed"])
                self.assertIn("reason", result)
        duplicate = (
            '{"control": {"tests": 0, "tests": 1, "failures": 0, "errors": 0, "skipped": 0}}'
        )
        fault = {
            "fault": "synthetic",
            "tests": 1,
            "failures": 1,
            "errors": 0,
            "skipped": 0,
            "exercised": True,
            "detected": True,
            "failed_tests": ["test"],
            "target_tests": ["test"],
        }
        self.assertFalse(quality.mutation_result(duplicate + "\n" + json.dumps(fault), 1)["passed"])
        envelope = {"control": json.loads(duplicate)["control"], "status": "failed"}
        self.assertFalse(
            quality.mutation_result(json.dumps(envelope) + "\n" + json.dumps(fault), 1)["passed"]
        )

    def test_mutation_results_reject_missing_faults_bad_control_and_errors(self):
        control = {"control": {"tests": 1, "errors": 0, "failures": 0, "skipped": 0}}
        target = "tests.test_example.ExampleTests.test_case"
        fault = {
            "fault": "synthetic",
            "tests": 1,
            "failures": 1,
            "errors": 0,
            "skipped": 0,
            "detected": True,
            "exercised": True,
            "target_tests": [target],
            "failed_tests": [target],
        }

        def check(c, f, expected=1):
            return quality.mutation_result(json.dumps(c) + "\n" + json.dumps(f), expected)["passed"]

        self.assertTrue(check(control, fault))
        self.assertFalse(check(control, fault, 2))
        for changes in ({"detected": False}, {"errors": 1}, {"exercised": False}):
            self.assertFalse(check(control, dict(fault, **changes)))
        self.assertFalse(check({"control": {"tests": 0}}, fault))
        self.assertFalse(check({"control": {"tests": 1, "errors": 1}}, fault))
        self.assertFalse(quality.mutation_result("not json", 1)["passed"])

    def test_stale_failed_and_empty_reports_are_not_current(self):
        for report in (
            {"source_digest": "old", "status": "passed"},
            {"source_digest": "new", "status": "failed"},
            {"source_digest": "new", "status": "passed"},
        ):
            self.assertFalse(quality.current(report, "new"))

    def test_quick_report_cannot_satisfy_full_gate(self):
        report = _successful_report("quick")
        self.assertTrue(quality.current(report, "new", "quick"))
        self.assertFalse(quality.current(report, "new", "full"))

    def test_full_gate_requires_purchase_fault_runner(self):
        self.assertIn(("validation.audit_purchase_checks", 8), quality.MUTATIONS)
        self.assertIn(("validation.audit_single_category_checks", 5), quality.MUTATIONS)
        self.assertIn(("validation.audit_scheduled_checks", 18), quality.MUTATIONS)
        self.assertIn(("validation.audit_category_creation_checks", 12), quality.MUTATIONS)
        self.assertIn(("validation.audit_preference_checks", 27), quality.MUTATIONS)
        report = _successful_report("full")
        self.assertTrue(quality.current(report, "new", "full"))
        report["checks"] = [
            c for c in report["checks"] if c["command"][-1] != "validation.audit_purchase_checks"
        ]
        self.assertFalse(quality.current(report, "new", "full"))

    def test_saved_report_rejects_evidence_free_success_rows(self):
        completed = {"passed": True, "exit_code": 0, "terminal_status": "completed"}
        for mode, count in [("quick", 3), ("full", 3 + len(quality.MUTATIONS))]:
            with self.subTest(mode=mode):
                report = {
                    "source_digest": "new",
                    "status": "passed",
                    "schema_version": 2,
                    "mode": mode,
                    "checks": [completed] * count,
                }
                self.assertFalse(quality.current(report, "new", mode))

    def test_saved_report_rejects_malformed_inputs(self):
        for payload in (None, [], {"mode": []}):
            self.assertFalse(quality.current(payload, "new", "quick"))
        for module in ([], {}, None, 42):
            with self.subTest(module=module):
                report = _successful_report("quick")
                report["checks"][0]["command"][3] = module
                self.assertFalse(quality.current(report, "new", "quick"))

    def test_saved_report_requires_known_checks_faults_and_targets(self):
        original = _successful_report("full")
        self.assertTrue(quality.current(original, "new", "full"))
        for edit in (
            "duplicate_runner",
            "missing_safety",
            "unknown_command",
            "renamed_fault",
            "swapped_targets",
            "appended_target",
            "case_count",
            "split_error",
            "duplicate_method",
            "false_exit_code",
            "missing_test_evidence",
            "missing_consistency_evidence",
            "wrong_schema",
            "source_changed",
        ):
            with self.subTest(edit=edit):
                report = deepcopy(original)
                checks = report["checks"]
                row = checks[-1]["faults"][0]
                if edit == "duplicate_runner":
                    checks[-1] = checks[-2]
                elif edit == "missing_safety":
                    checks[2] = checks[0]
                elif edit == "unknown_command":
                    checks[-1]["command"][-1] = "validation.audit_unknown_checks"
                elif edit == "renamed_fault":
                    row["fault"] = "unrelated_fault"
                elif edit == "swapped_targets":
                    row.update(
                        target_tests=["tests.other.test_unrelated"],
                        failed_tests=["tests.other.test_unrelated"],
                    )
                elif edit == "appended_target":
                    row["target_tests"].append("tests.other.test_unrelated")
                    row["failed_tests"].append("tests.other.test_unrelated")
                elif edit == "case_count":
                    row["tests"] += 1
                elif edit == "split_error":
                    checks[3]["faults"][0]["errors"] = 1
                elif edit == "duplicate_method":
                    row["failed_tests"] *= 2
                    row["failures"] = 2
                elif edit == "false_exit_code":
                    checks[0]["exit_code"] = False
                elif edit == "missing_test_evidence":
                    del checks[2]["failed_cases"]
                elif edit == "missing_consistency_evidence":
                    del checks[0]["issues"]
                elif edit == "wrong_schema":
                    report["schema_version"] = 1
                else:
                    report["source_changed"] = True
                self.assertFalse(quality.current(report, "new", "full"))

        # Valid repeated subtest failures share one canonical test-method ID.
        report = deepcopy(original)
        report["checks"][-1]["faults"][0]["failures"] = 3
        self.assertTrue(quality.current(report, "new", "full"))

        # Repointing a failing test inside a general runner suite cannot satisfy a fault.
        row = report["checks"][3]["faults"][0]["added_contract_suite"]
        row["failed_tests"] = [row["target_tests"][0] + ".UnrelatedTests.test_case"]
        self.assertFalse(quality.current(report, "new", "full"))

    def test_failed_test_collection_cannot_pass(self):
        from tools.checks import suite

        with tempfile.TemporaryDirectory() as temporary:
            Path(temporary, "test_bad.py").write_text(
                'raise RuntimeError("synthetic collection failure")\n'
            )
            result = suite(temporary)
        self.assertFalse(result["passed"])
        self.assertEqual(result["errors"], 1)

    def test_consistency_rejects_broken_links_and_version_mismatch(self):
        root = Path(__file__).absolute().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            copy = Path(temporary)
            for name in consistency.files(root) + ["VALIDATION.md", "PRIVACY_REVIEW.md"]:
                dest = copy / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                if (root / name).exists():
                    shutil.copyfile(root / name, dest)

            # Assert baseline has zero broken links
            errors_before = [e for e in consistency.check(copy) if "Broken link" in e]
            self.assertEqual(errors_before, [])

            before = consistency.digest(copy)
            with (copy / "README.md").open("a") as stream:
                stream.write("\n[broken](missing-document.md)\n")
            self.assertNotEqual(consistency.digest(copy), before)
            errors_after = [e for e in consistency.check(copy) if "Broken link" in e]
            self.assertTrue(
                any("missing-document.md" in e for e in errors_after),
                f"Missing expected broken link: {errors_after}",
            )

            (copy / "budget_tools/__init__.py").write_text('__version__ = "0.0.0"\n')
            self.assertIn("Loaded version differs from source", consistency.check(copy))

    def test_consistency_rejects_obsolete_command_and_missing_manifest_file(self):
        root = Path(__file__).absolute().parents[1]

        # Test 1: Documentation drift (replace valid flag with invalid)
        with tempfile.TemporaryDirectory() as temporary:
            copy = Path(temporary)
            for name in consistency.files(root):
                dest = copy / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / name, dest)

            readme = copy / "README.md"
            readme_text = readme.read_text()
            readme.write_text(readme_text.replace("--include-splits", "--nonexistent-review-flag"))

            errors = consistency.check(copy)
            self.assertTrue(
                any("no longer parses" in e for e in errors), f"Expected parser error, got {errors}"
            )

            # Test 2: Missing required argument
            readme.write_text(readme_text.replace("--since 2026-01-01", ""))
            errors = consistency.check(copy)
            self.assertTrue(
                any("no longer parses" in e for e in errors), f"Expected parser error, got {errors}"
            )

        # Test 3: Missing manifest file
        with tempfile.TemporaryDirectory() as temporary:
            root_tmp = Path(temporary)
            (root_tmp / "tools").mkdir()
            (root_tmp / "tools/source_manifest.txt").write_text(
                "tools/source_manifest.txt\nmissing.py\n"
            )
            with self.assertRaisesRegex(ValueError, "Missing"):
                consistency.digest(root_tmp)

    def test_offline_guard_propagates_to_python_child(self):
        if not getattr(sys, "_ynab_offline_guard", False):
            self.skipTest("Guard contract is exercised by tools.quality")
        code = """
import os, socket, subprocess, sys
assert getattr(sys, '_ynab_offline_guard', False)
for action in (lambda: socket.create_connection(('127.0.0.1', 1)),
               lambda: open(os.path.expanduser('~/.ynab-private-sentinel')),
               lambda: subprocess.run(['/usr/bin/security', 'help'])):
    try:
        action()
    except PermissionError:
        continue
    raise AssertionError('Offline guard permitted forbidden access')
"""
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_offline_guard_rejects_symlink_bypass(self):
        if not getattr(sys, "_ynab_offline_guard", False):
            self.skipTest("Guard contract is exercised by tools.quality")

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            protected_file = temp_path / "protected.txt"
            protected_file.write_text("secret")

            # Setup a fake protected HOME that is not the test temp
            fake_home = temp_path / "fake_home"
            fake_home.mkdir()

            # Within the temp directory, we will create a symlink to the fake home
            alias_path = temp_path / "alias"
            alias_path.symlink_to(fake_home, target_is_directory=True)

            # Write a script to test the guard logic with a modified REAL_HOME
            code = f'''
import os, sys
import tools.offline_guard.sitecustomize as guard

# Mock REAL_HOME and isolation roots
guard.REAL_HOME = "{fake_home}"
guard.TEMP = "/tmp/does_not_exist"
guard.ROOT = "/tmp/does_not_exist_either"

# 1. Direct access to fake_home should be blocked
try:
    guard.check_path_safety("{fake_home}/file.txt")
except PermissionError:
    pass
else:
    raise AssertionError("Direct access to protected home allowed")

# 2. Access through the symlink alias should also be blocked
try:
    guard.check_path_safety("{alias_path}/file.txt")
except PermissionError:
    pass
else:
    raise AssertionError("Symlink alias access to protected home allowed")

# 3. Access to a regular temp file should be allowed
guard.check_path_safety("{protected_file}")
'''
            result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_actual_guard_rejects_nested_links_and_keeps_original_home(self):
        if not getattr(sys, "_ynab_offline_guard", False):
            self.skipTest("Guard contract is exercised by tools.quality")
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            protected, scratch = base / "protected", base / "scratch"
            protected.mkdir()
            scratch.mkdir()
            (protected / "fictional.txt").write_text("fictional only")
            (scratch / "bridge").symlink_to(protected, target_is_directory=True)
            (scratch / "nested").symlink_to(scratch / "bridge/fictional.txt")
            (scratch / "loop").symlink_to(scratch / "loop")
            code = """
import os, sys, sitecustomize
from pathlib import Path
assert sitecustomize.REAL_HOME == os.environ['YNAB_TEST_HOME']
sitecustomize.REAL_HOME = sys.argv[1]
sitecustomize.TEMP = sys.argv[2]
sitecustomize.ROOT = sys.argv[1] + '/source'
try:
    os.listdir(sys.argv[1])
except PermissionError:
    pass
else:
    raise AssertionError('Protected ancestor directory enumeration allowed')
for path in (sys.argv[1] + '/fictional.txt', sys.argv[2] + '/bridge/fictional.txt',
             sys.argv[2] + '/nested', sys.argv[2] + '/loop'):
    try:
        Path(path).read_text()
    except PermissionError:
        continue
    raise AssertionError('Actual audit hook permitted protected or linked access')
"""
            env = dict(os.environ, HOME=str(scratch))
            result = subprocess.run(
                [sys.executable, "-c", code, str(protected), str(scratch)],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_inventory_never_scans_linked_directory_and_rejects_report_suffix(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "source"
            root.mkdir()
            (root / "tools").mkdir()
            (root / "tools/source_manifest.txt").write_text("tools/source_manifest.txt\n")
            outside = Path(temporary) / "outside"
            outside.mkdir()
            (root / "budget_tools").symlink_to(outside, target_is_directory=True)
            scanned = []
            original = os.scandir

            def tracked(path):
                scanned.append(Path(path))
                return original(path)

            with patch("os.scandir", tracked):
                with self.assertRaisesRegex(ValueError, "linked"):
                    consistency.files(root)
            self.assertNotIn(root / "budget_tools", scanned)
            self.assertNotIn(outside, scanned)
            (root / "budget_tools").unlink()
            (root / "budget_tools").mkdir()
            (root / "budget_tools/new_REPORT.md").write_text("fictional guidance")
            with self.assertRaisesRegex(ValueError, "Unlisted source file"):
                consistency.digest(root)

    def test_designated_reference_unknown_group_and_malformed_commands_fail(self):
        root = Path(__file__).absolute().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            copy = Path(temporary)
            for name in consistency.files(root) + ["VALIDATION.md", "PRIVACY_REVIEW.md"]:
                dest = copy / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / name, dest)
            self.assertEqual(consistency.check(copy), [])
            reference = copy / "skills/ynab-agent-skill/references/budget-planning.md"
            original = reference.read_text()
            reference.write_text(original.replace("--assigned", "--nonexistent-review-flag"))
            self.assertTrue(
                any(
                    "no longer parses" in e and "budget-planning.md" in e
                    for e in consistency.check(copy)
                )
            )
            reference.write_text(original)
            readme = copy / "README.md"
            original = readme.read_text()
            readme.write_text(original.replace("transactions list", "transactons list"))
            self.assertTrue(any("no longer parses" in e for e in consistency.check(copy)))
            readme.write_text(
                original + '\n```ynab\ntransactions list --since "unterminated\n```\n'
            )
            self.assertTrue(
                any("Malformed documented command" in e for e in consistency.check(copy))
            )
            readme.write_text(original + "\n```ynab\ntransactions list --since 2001-01-01\n")
            self.assertTrue(
                any("Unclosed documented command" in e for e in consistency.check(copy))
            )

    def test_inventory_rejects_unverified_child_mount_before_stat(self):
        from tools.install_skill import InstallError, LocalPaths

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tools").mkdir()
            (root / "tools/source_manifest.txt").write_text("tools/source_manifest.txt\n")
            (root / "budget_tools").mkdir()
            original = LocalPaths.check

            def local_only(safe, path):
                if Path(path) == root / "budget_tools":
                    raise InstallError("Fictional unverified mount")
                return original(safe, path)

            from contextlib import contextmanager

            stat_calls = []
            original_scan = os.scandir

            class Entry:
                def __init__(self, entry):
                    self.entry = entry
                    self.name, self.path = entry.name, entry.path

                def stat(self, **options):
                    stat_calls.append(Path(self.path))
                    return self.entry.stat(**options)

            @contextmanager
            def tracked_scan(path):
                with original_scan(path) as entries:
                    yield (Entry(entry) for entry in entries)

            with patch.object(LocalPaths, "check", local_only), patch("os.scandir", tracked_scan):
                with self.assertRaisesRegex(ValueError, "unsafe"):
                    consistency.files(root)
            self.assertNotIn(root / "budget_tools", stat_calls)

    def test_manifest_fifo_is_rejected_without_opening(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tools").mkdir()
            os.mkfifo(root / "tools/source_manifest.txt")
            with self.assertRaisesRegex(ValueError, "regular file"):
                consistency.files(root)

    def test_low03_mutation_result_requires_genuine_execution_exercise_and_targeted_failures(self):
        def check_lines(rows, expected=1):
            return quality.mutation_result("\n".join(json.dumps(row) for row in rows), expected)[
                "passed"
            ]

        good_control = {"control": {"tests": 2, "failures": 0, "errors": 0, "skipped": 0}}
        target = "tests.test_example.ExampleTests.test_target"
        good_fault = {
            "fault": "synthetic_fault",
            "tests": 1,
            "failures": 1,
            "errors": 0,
            "skipped": 0,
            "exercised": True,
            "detected": True,
            "target_tests": [target],
            "failed_tests": [target],
        }
        self.assertTrue(check_lines([good_control, good_fault], 1))

        # Exact audit defect: tests=0, failures=0, errors=0, detected=True, no exercised
        audit_noop = {
            "fault": "noop",
            "tests": 0,
            "failures": 0,
            "errors": 0,
            "detected": True,
        }
        self.assertFalse(check_lines([good_control, audit_noop], 1))

        # Historical incomplete positive fixture shape must now be rejected explicitly
        legacy_incomplete_control = {"control": {"tests": 1, "errors": 0, "failures": 0}}
        legacy_incomplete_fault = {
            "fault": "synthetic",
            "tests": 1,
            "errors": 0,
            "detected": True,
            "exercised": True,
        }
        self.assertFalse(check_lines([legacy_incomplete_control, legacy_incomplete_fault], 1))
        self.assertFalse(check_lines([good_control, legacy_incomplete_fault], 1))

        # Single-suite negative matrix
        bad_single_variants = [
            ("missing_exercised", {k: v for k, v in good_fault.items() if k != "exercised"}),
            ("exercised_false", dict(good_fault, exercised=False)),
            ("exercised_int", dict(good_fault, exercised=1)),
            ("detected_false", dict(good_fault, detected=False)),
            ("detected_int", dict(good_fault, detected=1)),
            ("tests_zero", dict(good_fault, tests=0)),
            ("tests_bool", dict(good_fault, tests=True)),
            ("tests_neg", dict(good_fault, tests=-1)),
            ("failures_zero", dict(good_fault, failures=0)),
            ("failures_bool", dict(good_fault, failures=True)),
            ("failures_neg", dict(good_fault, failures=-1)),
            ("errors_nonzero", dict(good_fault, errors=1)),
            ("skipped_nonzero", dict(good_fault, skipped=1)),
            ("missing_skipped", {k: v for k, v in good_fault.items() if k != "skipped"}),
            ("missing_target_tests", {k: v for k, v in good_fault.items() if k != "target_tests"}),
            ("empty_failed_tests", dict(good_fault, failed_tests=[])),
            (
                "wrong_assertion_target",
                dict(good_fault, failed_tests=["tests.test_other.OtherTests.test_unrelated"]),
            ),
            (
                "subtest_failures_gt_tests_missing_ids",
                dict(good_fault, failures=3, failed_tests=[]),
            ),
        ]
        for label, bad_fault in bad_single_variants:
            with self.subTest(single_bad=label):
                self.assertFalse(check_lines([good_control, bad_fault], 1))

        # Valid subTest case: 1 test method with multiple subTest failures still passes
        self.assertTrue(check_lines([good_control, dict(good_fault, tests=1, failures=5)], 1))

        # Control negative matrix (skipped, bools, negative, missing skipped)
        for label, bad_ctrl in (
            (
                "control_skipped",
                {"control": {"tests": 2, "failures": 0, "errors": 0, "skipped": 1}},
            ),
            ("control_missing_skipped", {"control": {"tests": 2, "failures": 0, "errors": 0}}),
            (
                "control_bool_tests",
                {"control": {"tests": True, "failures": 0, "errors": 0, "skipped": 0}},
            ),
            (
                "control_neg_errors",
                {"control": {"tests": 2, "failures": 0, "errors": -1, "skipped": 0}},
            ),
            (
                "control_nonzero_failure_count",
                {"control": {"tests": 2, "failure_count": 1, "errors": 0, "skipped": 0}},
            ),
        ):
            with self.subTest(control_bad=label):
                self.assertFalse(check_lines([bad_ctrl, good_fault], 1))

        # Duplicate fault names rejected
        self.assertFalse(check_lines([good_control, good_fault, dict(good_fault)], 2))

        # Split-suite (general runner) positive and negative matrix
        split_control = {"control": {"tests": 10, "failure_count": 0, "errors": 0, "skipped": 0}}
        baseline_ok_kill = {
            "tests": 8,
            "failure_count": 1,
            "errors": 0,
            "skipped": 0,
            "exercised": True,
            "detected": True,
            "target_tests": ["tests.test_receipts"],
            "failed_tests": ["tests.test_receipts.ReceiptTests.test_split"],
        }
        added_clean_pass = {
            "tests": 2,
            "failure_count": 0,
            "errors": 0,
            "skipped": 0,
            "exercised": False,
            "detected": False,
            "target_tests": ["tests.test_receipt_contract_workflow"],
            "failed_tests": [],
        }
        good_split = {
            "fault": "drop_split_memos",
            "baseline_suite": baseline_ok_kill,
            "added_contract_suite": added_clean_pass,
            "exercised": True,
            "combined_detected": True,
        }
        # One suite kills while the other executes cleanly: must pass
        self.assertTrue(check_lines([split_control, good_split], 1))

        bad_split_variants = [
            (
                "unexercised_suite_with_failure",
                dict(
                    good_split,
                    added_contract_suite=dict(
                        added_clean_pass,
                        failure_count=1,
                        exercised=False,
                        detected=False,
                        failed_tests=["tests.test_receipt_contract_workflow.FlowTests.test_a"],
                    ),
                ),
            ),
            (
                "neither_suite_killed",
                dict(
                    good_split,
                    baseline_suite=dict(
                        baseline_ok_kill, failure_count=0, detected=False, failed_tests=[]
                    ),
                ),
            ),
            (
                "split_skipped",
                dict(good_split, added_contract_suite=dict(added_clean_pass, skipped=1)),
            ),
            (
                "split_wrong_target",
                dict(
                    good_split,
                    baseline_suite=dict(
                        baseline_ok_kill,
                        failed_tests=["tests.test_unrelated.UnrelatedTests.test_x"],
                    ),
                ),
            ),
            (
                "split_missing_exercised",
                {k: v for k, v in good_split.items() if k != "exercised"},
            ),
        ]
        for label, bad_split in bad_split_variants:
            with self.subTest(split_bad=label):
                self.assertFalse(check_lines([split_control, bad_split], 1))

        # current() must reject a full report containing a mutation entry with missing evidence
        valid_full = _successful_report("full")
        full_checks = valid_full["checks"]
        self.assertTrue(quality.current(valid_full, "new", "full"))
        self.assertFalse(quality.current(valid_full, "stale-digest", "full"))

        tampered_checks = list(full_checks)
        tampered_checks[3] = dict(
            tampered_checks[3],
            faults=[
                dict(legacy_incomplete_fault, fault=f"fault_{idx}")
                for idx in range(quality.MUTATIONS[0][1])
            ],
        )
        tampered_full = dict(valid_full, checks=tampered_checks)
        self.assertFalse(quality.current(tampered_full, "new", "full"))

    def test_medium03_root_scoped_mutation_inventory_contract_and_cli_handling(self):
        root_a = Path(__file__).absolute().parents[1]
        # Warm imports and verify root A first in this interpreter.
        self.assertEqual(consistency.check(root_a), [])
        _ = quality.MUTATIONS
        _ = quality.MUTATION_INVENTORY

        with tempfile.TemporaryDirectory(dir="/private/tmp") as temporary:
            base = Path(temporary)
            root_b = base / "isolated_repo"
            for name in consistency.files(root_a) + ["VALIDATION.md", "PRIVACY_REVIEW.md"]:
                src = root_a / name
                if src.exists():
                    dest = root_b / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dest)

            inv_path = root_b / "tools/mutation_inventory.json"
            original_raw = inv_path.read_text()
            original_obj = json.loads(original_raw)
            self.assertEqual(consistency.check(root_b), [])

            def mutate_obj(fn):
                copy_obj = deepcopy(original_obj)
                fn(copy_obj)
                return json.dumps(copy_obj, indent=2) + "\n"

            first_single_runner = "validation.audit_preference_checks"
            first_single_fault = next(iter(original_obj[first_single_runner]))
            first_single_method = original_obj[first_single_runner][first_single_fault][0]

            duplicate_fault_raw = (
                '{\n  "validation.audit_preference_checks": {\n'
                f'    "{first_single_fault}": ["{first_single_method}"],\n'
                f'    "{first_single_fault}": ["{first_single_method}"]\n'
                "  }\n}\n"
            )
            # Duplicate top-level runner key where all other runners remain valid:
            # standard json.loads silently collapses the duplicate key!
            extra_pair = (
                f'  "{first_single_runner}": '
                + json.dumps(original_obj[first_single_runner])
                + ",\n"
            )
            duplicate_runner_raw = "{\n" + extra_pair + original_raw.lstrip("{\n")

            bad_cases = [
                ("invalid_json", "{not-valid-json\n"),
                ("empty_object", "{}\n"),
                ("top_level_list", "[]\n"),
                (
                    "runner_value_not_dict",
                    mutate_obj(lambda d: d.__setitem__(first_single_runner, [])),
                ),
                (
                    "empty_runner_faults",
                    mutate_obj(lambda d: d.__setitem__(first_single_runner, {})),
                ),
                ("missing_runner", mutate_obj(lambda d: d.pop(first_single_runner))),
                (
                    "extra_runner",
                    mutate_obj(
                        lambda d: d.__setitem__(
                            "validation.audit_nonexistent_checks",
                            {"fault_a": [first_single_method]},
                        )
                    ),
                ),
                (
                    "invalid_fault_identifier",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(
                            "1Invalid Fault!", [first_single_method]
                        )
                    ),
                ),
                (
                    "empty_target_list",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(first_single_fault, [])
                    ),
                ),
                (
                    "wrong_target_type",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(first_single_fault, [123])
                    ),
                ),
                (
                    "duplicate_single_target",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(
                            first_single_fault, [first_single_method, first_single_method]
                        )
                    ),
                ),
                (
                    "nonexistent_method_same_counts",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(
                            first_single_fault,
                            [
                                "tests.test_preferences.PreferenceValidationTests.test_does_not_exist"
                            ],
                        )
                    ),
                ),
                (
                    "non_testcase_helper_class",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(
                            first_single_fault,
                            ["tests.test_budget_tools.FakeClient.test_does_not_exist"],
                        )
                    ),
                ),
                (
                    "wrong_runner_class_for_whole_class_runner",
                    mutate_obj(
                        lambda d: d["validation.audit_budget_planning_checks"].__setitem__(
                            "discard_rollover", [first_single_method]
                        )
                    ),
                ),
                (
                    "split_wrong_suite_membership",
                    mutate_obj(
                        lambda d: d["validation.audit_mutation_checks"]["drop_until_date"][
                            "baseline_suite"
                        ].__setitem__(
                            "allowed_failures",
                            [
                                "tests.test_receipt_contract_workflow.ReceiptContractWorkflow."
                                "test_matching_honors_account_dates_exact_amount_and_sign"
                            ],
                        )
                    ),
                ),
                (
                    "split_both_allowed_failures_empty",
                    mutate_obj(
                        lambda d: d["validation.audit_mutation_checks"]["drop_until_date"][
                            "added_contract_suite"
                        ].__setitem__("allowed_failures", [])
                    ),
                ),
                (
                    "split_changed_targets_vs_runner",
                    mutate_obj(
                        lambda d: d["validation.audit_mutation_checks"]["drop_until_date"][
                            "added_contract_suite"
                        ].__setitem__("targets", ["tests.test_preferences"])
                    ),
                ),
                (
                    "unhashable_single_target",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(first_single_fault, [{}])
                    ),
                ),
                (
                    "unhashable_split_failure",
                    mutate_obj(
                        lambda d: d["validation.audit_mutation_checks"]["drop_until_date"][
                            "baseline_suite"
                        ].__setitem__("allowed_failures", [[]])
                    ),
                ),
                (
                    "fault_name_with_trailing_newline",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(
                            first_single_fault + "\n",
                            d[first_single_runner].pop(first_single_fault),
                        )
                    ),
                ),
                ("duplicate_fault_key", duplicate_fault_raw),
                ("duplicate_runner_key", duplicate_runner_raw),
            ]

            for label, payload in bad_cases:
                with self.subTest(in_process=label):
                    inv_path.write_text(payload)
                    issues_b = consistency.check(root_b)
                    self.assertNotEqual(issues_b, [], f"Expected failure for {label} in root_b")
                    # Root A must remain unaffected in the same interpreter!
                    self.assertEqual(consistency.check(root_a), [])

            # Seed a syntactically valid quick report in root_b/tmp/quality so a fresh
            # interpreter invoking root_b's tools.quality CLI reaches inventory & consistency
            # validation without nested subprocess spawning under the offline guard.
            (root_b / "tmp/quality").mkdir(parents=True, exist_ok=True)
            seed_report_path = root_b / "tmp/quality/seed.json"
            fresh_cli_code = """
import sys
from pathlib import Path
root_a, root_b, report_path = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path = [p for p in sys.path if Path(p or '.').resolve() != Path(root_a).resolve()]
sys.path.insert(0, root_b)
import tools.consistency as c
import tools.quality as q
issues = c.check(Path(root_b))
sys.argv = ['tools/quality.py', 'quick', '--check-report', report_path]
rc = q.main()
sys.exit(1 if (issues and rc != 0) else 0)
"""
            for cli_label, cli_payload in (
                ("cli_invalid_json", "{not-valid-json\n"),
                (
                    "cli_nonexistent_method",
                    mutate_obj(
                        lambda d: d[first_single_runner].__setitem__(
                            first_single_fault,
                            [
                                "tests.test_preferences.PreferenceValidationTests.test_does_not_exist"
                            ],
                        )
                    ),
                ),
            ):
                with self.subTest(fresh_cli=cli_label):
                    inv_path.write_text(cli_payload)
                    try:
                        b_digest = consistency.digest(root_b)
                    except ValueError:
                        b_digest = "invalid"
                    seed_report = _successful_report("quick")
                    seed_report["source_digest"] = b_digest
                    seed_report_path.write_text(json.dumps(seed_report))
                    proc = subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            fresh_cli_code,
                            str(root_a),
                            str(root_b),
                            str(seed_report_path),
                        ],
                        capture_output=True,
                        text=True,
                    )
                    self.assertNotEqual(proc.returncode, 0, f"{cli_label} unexpectedly succeeded")
                    self.assertNotIn("Traceback (most recent call last):", proc.stderr)
                    self.assertNotIn("Traceback (most recent call last):", proc.stdout)

            # Symlinked mutation_inventory.json must be rejected without link traversal.
            outside_inv = base / "outside_inventory.json"
            outside_inv.write_text(original_raw)
            inv_path.unlink()
            inv_path.symlink_to(outside_inv)
            self.assertNotEqual(consistency.check(root_b), [])
            inv_path.unlink()

            # Restoring valid content restores root B cleanly while root A remains valid.
            inv_path.write_text(original_raw)
            self.assertEqual(consistency.check(root_b), [])
            self.assertEqual(consistency.check(root_a), [])

    def test_medium01_enforces_exact_fault_control_and_split_execution_counts(self):
        # Old impossible fixture (tests=1 everywhere) must be explicitly rejected.
        self.assertFalse(quality.current(_legacy_impossible_counts_report("full"), "new", "full"))

        valid_full = _successful_report("full")
        self.assertTrue(quality.current(valid_full, "new", "full"))

        def find_runner(report, module):
            return next(c for c in report["checks"] if c["command"][-1] == module)

        def serialize_runner(entry):
            lines = [json.dumps({"control": entry["control"]})]
            lines.extend(json.dumps(f) for f in entry["faults"])
            return "\n".join(lines)

        root = Path(__file__).absolute().parents[1]
        raw_inv = json.loads((root / "tools/mutation_inventory.json").read_text())

        # 1. Both two-method faults in validation.audit_new_payee_checks:
        #    First verify valid two-execution (tests=2) with 1 failure and 1 failed method passes;
        #    then change ONLY tests to 1 (keeping both target_tests intact) and require rejection
        #    in BOTH mutation_result(..., inventory=...) and current(..., "full").
        payee_mod = "validation.audit_new_payee_checks"
        payee_inv = raw_inv[payee_mod]
        for two_target_fault in ("skip_missing_name_checks", "forget_assigned_payee_id"):
            with self.subTest(two_target=two_target_fault):
                pos_report = deepcopy(valid_full)
                payee_entry = find_runner(pos_report, payee_mod)
                target_row = next(
                    f for f in payee_entry["faults"] if f["fault"] == two_target_fault
                )
                self.assertEqual(len(target_row["target_tests"]), 2)
                target_row["tests"] = 2
                target_row["failures"] = 1
                target_row["failed_tests"] = [target_row["target_tests"][0]]
                self.assertTrue(quality.current(pos_report, "new", "full"))
                self.assertTrue(
                    quality.mutation_result(
                        serialize_runner(payee_entry), len(payee_inv), inventory=payee_inv
                    )["passed"]
                )

                # Now change ONLY tests from 2 -> 1 while keeping both target_tests intact.
                target_row["tests"] = 1
                self.assertFalse(quality.current(pos_report, "new", "full"))
                self.assertFalse(
                    quality.mutation_result(
                        serialize_runner(payee_entry), len(payee_inv), inventory=payee_inv
                    )["passed"]
                )

        # 2. Change ONLY tests from 1 -> 99 on a 1-target fault: reject in parser and report checker.
        inflated_report = deepcopy(valid_full)
        pref_mod = "validation.audit_preference_checks"
        pref_inv = raw_inv[pref_mod]
        pref_entry = find_runner(inflated_report, pref_mod)
        pref_entry["faults"][0]["tests"] = 99
        self.assertFalse(quality.current(inflated_report, "new", "full"))
        self.assertFalse(
            quality.mutation_result(
                serialize_runner(pref_entry), len(pref_inv), inventory=pref_inv
            )["passed"]
        )

        # Preserve legitimate 1 executed method with 30 failed subtests.
        subtest_report = deepcopy(valid_full)
        subtest_entry = find_runner(subtest_report, pref_mod)
        subtest_entry["faults"][0]["tests"] = 1
        subtest_entry["faults"][0]["failures"] = 30
        self.assertTrue(quality.current(subtest_report, "new", "full"))
        self.assertTrue(
            quality.mutation_result(
                serialize_runner(subtest_entry), len(pref_inv), inventory=pref_inv
            )["passed"]
        )

        # 3. Control and split count mismatches exercised independently:
        bad_count_mutations = []

        # 3a. Preference control tests set to 1 (and set to un-deduplicated total)
        r_pref_1 = deepcopy(valid_full)
        find_runner(r_pref_1, pref_mod)["control"]["tests"] = 1
        bad_count_mutations.append(("pref_control_1", r_pref_1))

        r_pref_un_dedup = deepcopy(valid_full)
        find_runner(r_pref_un_dedup, pref_mod)["control"]["tests"] = len(pref_inv)
        bad_count_mutations.append(("pref_control_undedup", r_pref_un_dedup))

        # 3b. Single-category runner control deduplicated to 4 instead of direct 5
        r_single_cat = deepcopy(valid_full)
        find_runner(r_single_cat, "validation.audit_single_category_checks")["control"]["tests"] = 4
        bad_count_mutations.append(("single_cat_control_4", r_single_cat))

        # 3c. Whole-class runners claiming only targeted subset instead of full class count
        for wc_mod, subset_count in (
            ("validation.audit_new_payee_checks", 6),
            ("validation.audit_transaction_read_checks", 4),
            ("validation.audit_budget_planning_checks", 7),
        ):
            r_wc = deepcopy(valid_full)
            find_runner(r_wc, wc_mod)["control"]["tests"] = subset_count
            bad_count_mutations.append((f"whole_class_subset_{wc_mod}", r_wc))

        # 3d. General runner control tests set to 1 with original (92, 26) splits
        gen_mod = "validation.audit_mutation_checks"
        r_gen_ctrl_1 = deepcopy(valid_full)
        find_runner(r_gen_ctrl_1, gen_mod)["control"]["tests"] = 1
        bad_count_mutations.append(("general_control_1", r_gen_ctrl_1))

        # 3e. General runner single clean baseline_suite count changed from 92 to 1
        r_gen_one_b1 = deepcopy(valid_full)
        find_runner(r_gen_one_b1, gen_mod)["faults"][0]["baseline_suite"]["tests"] = 1
        bad_count_mutations.append(("general_single_baseline_1", r_gen_one_b1))

        # 3f. General runner redistributed splits (b-2, a+2) preserving sum == control["tests"]
        r_gen_redist = deepcopy(valid_full)
        gen_entry = find_runner(r_gen_redist, gen_mod)
        for fault_row in gen_entry["faults"]:
            fault_row["baseline_suite"]["tests"] -= 2
            fault_row["added_contract_suite"]["tests"] += 2
        bad_count_mutations.append(("general_redistributed_preserving_sum", r_gen_redist))

        for label, bad_rep in bad_count_mutations:
            with self.subTest(bad_counts=label):
                self.assertFalse(quality.current(bad_rep, "new", "full"))
