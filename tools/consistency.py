# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Bounded public-source contracts; prose still needs semantic review."""

import ast
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any

_FAULT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,95}$")
_SPLIT_RUNNER = "validation.audit_mutation_checks"
_SPLIT_SUITE_KEYS = ("baseline_suite", "added_contract_suite")


class InventoryError(ValueError):
    """Sanitized failure when tools/mutation_inventory.json or referenced tests are invalid."""


@dataclass(frozen=True)
class InventoryContract:
    inventory: dict[str, dict[str, Any]]
    mutations: tuple[tuple[str, int], ...]
    runner_expectations: dict[str, dict[str, Any]]
    suite_counts: dict[str, int]


def files(root):
    import os
    import stat
    from tools.install_skill import LocalPaths, InstallError

    try:
        safe = LocalPaths()
        root = safe.check(root)  # No resolve/stat/traversal before local verification.
        names = safe.read(root / "tools/source_manifest.txt").decode().splitlines()
    except InstallError as exc:
        raise ValueError(str(exc)) from exc
    if len(names) != len(set(names)):
        raise ValueError("Duplicate source manifest entry")
    for name in names:
        path = Path(name)
        if path.is_absolute() or ".." in path.parts or not name or name.startswith("private/"):
            raise ValueError("Unsafe source manifest entry")

    public_dirs = {"bin", "budget_tools", "skills", "tests", "tools", "validation"}
    excluded_dirs = {".git", ".venv", "venv", "tmp", "build", "dist", ".ruff_cache", ".mypy_cache"}
    actual_files = set()

    def scan(directory, top=False):
        # Entries are inspected lexically; no DirEntry.is_file default follows links.
        safe.check(directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name
                try:
                    safe.check(Path(entry.path))  # Verify child mount before even lstat.
                except InstallError as exc:
                    raise ValueError("Missing or linked/unsafe source entry: " + name) from exc
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode):
                    raise ValueError("Missing or linked source entry: " + name)
                if name == ".DS_Store" or name == "__pycache__" or name.endswith(".pyc"):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if top and (name in excluded_dirs or name.endswith(".egg-info")):
                        continue
                    if top and name not in public_dirs:
                        raise ValueError("Unlisted source directory found: " + name)
                    scan(Path(entry.path))
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    actual_files.add(Path(entry.path).relative_to(root).as_posix())
                else:
                    raise ValueError("Expected an unlinked regular source file: " + name)

    scan(root, top=True)
    # Only these dated generated root reports are excluded to avoid circular hashes.
    actual_files -= {"VALIDATION.md", "PRIVACY_REVIEW.md"}
    omitted = actual_files - set(names)
    if omitted:
        raise ValueError("Unlisted source file found: " + sorted(omitted)[0])
    missing = set(names) - actual_files
    if missing:
        raise ValueError("Missing manifest file: " + sorted(missing)[0])

    return names


def digest(root):
    value = hashlib.sha256()
    for name in sorted(files(root)):
        value.update(name.encode() + b"\0" + (root / name).read_bytes() + b"\0")
    return value.hexdigest()


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise InventoryError("Duplicate JSON key in tools/mutation_inventory.json")
        result[key] = value
    return result


def _discover_static_testcases(
    root: Path, names: list[str], safe: Any
) -> tuple[dict[str, dict[str, set[str]]], dict[str, int]]:
    py_modules = {
        rel[:-3].replace("/", ".")
        for rel in names
        if rel.startswith(("tests/", "validation/")) and rel.endswith(".py")
    }
    parsed: dict[str, dict[str, Any]] = {}
    for rel in names:
        if not (rel.startswith(("tests/", "validation/")) and rel.endswith(".py")):
            continue
        mod_name = rel[:-3].replace("/", ".")
        try:
            tree = ast.parse(safe.read(root / rel).decode("utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            raise InventoryError("Unable to parse test module: " + rel) from exc
        mod_aliases: dict[str, str] = {}
        imported_symbols: dict[str, tuple[str, str]] = {}
        classes: dict[str, tuple[list[ast.expr], set[str]]] = {}
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    mod_aliases[alias.asname or alias.name] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                for alias in node.names:
                    local_name = alias.asname or alias.name
                    candidate_mod = f"{node.module}.{alias.name}"
                    if candidate_mod in py_modules:
                        mod_aliases[local_name] = candidate_mod
                    else:
                        imported_symbols[local_name] = (node.module, alias.name)
            elif isinstance(node, ast.ClassDef):
                own_methods = {
                    item.name
                    for item in node.body
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and item.name.startswith("test")
                }
                classes[node.name] = (list(node.bases), own_methods)
        parsed[mod_name] = {
            "aliases": mod_aliases,
            "imports": imported_symbols,
            "classes": classes,
        }

    def resolve_class(
        mod_name: str, cls_name: str, visiting: frozenset[tuple[str, str]]
    ) -> tuple[bool, set[str]]:
        if (mod_name, cls_name) in visiting or mod_name not in parsed:
            return (False, set())
        cls_entry = parsed[mod_name]["classes"].get(cls_name)
        if cls_entry is None:
            return (False, set())
        raw_bases, own_methods = cls_entry
        next_visiting = visiting | {(mod_name, cls_name)}
        is_tc = False
        inherited: set[str] = set()
        for base in raw_bases:
            if isinstance(base, ast.Name):
                sym = parsed[mod_name]["imports"].get(base.id)
                if sym in {("unittest", "TestCase"), ("unittest.case", "TestCase")}:
                    is_tc = True
                elif base.id in parsed[mod_name]["classes"]:
                    b_tc, b_methods = resolve_class(mod_name, base.id, next_visiting)
                    is_tc = is_tc or b_tc
                    inherited |= b_methods
                elif sym is not None and sym[0] in parsed:
                    b_tc, b_methods = resolve_class(sym[0], sym[1], next_visiting)
                    is_tc = is_tc or b_tc
                    inherited |= b_methods
            elif isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
                target_mod = parsed[mod_name]["aliases"].get(base.value.id, base.value.id)
                if target_mod in {"unittest", "unittest.case"} and base.attr == "TestCase":
                    is_tc = True
                elif target_mod in parsed:
                    b_tc, b_methods = resolve_class(target_mod, base.attr, next_visiting)
                    is_tc = is_tc or b_tc
                    inherited |= b_methods
        return (is_tc, (own_methods | inherited) if is_tc else set())

    module_testcases: dict[str, dict[str, set[str]]] = {}
    for mod_name, info in parsed.items():
        if not mod_name.startswith(("tests.test_", "validation.test_")):
            continue
        tc_map: dict[str, set[str]] = {}
        for cls_name in info["classes"]:
            is_tc, methods = resolve_class(mod_name, cls_name, frozenset())
            if is_tc:
                tc_map[cls_name] = methods
        module_testcases[mod_name] = tc_map

    suite_counts = {
        "core": sum(
            len(methods)
            for mod, cls_map in module_testcases.items()
            if mod.startswith("tests.test_")
            for methods in cls_map.values()
        ),
        "safety": sum(
            len(methods)
            for mod, cls_map in module_testcases.items()
            if mod.startswith("validation.test_")
            for methods in cls_map.values()
        ),
    }
    return module_testcases, suite_counts


def _parse_runner_selection(root: Path, safe: Any, runner_mod: str) -> tuple[str, Any]:
    rel = runner_mod.replace(".", "/") + ".py"
    try:
        tree = ast.parse(safe.read(root / rel).decode("utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        raise InventoryError("Unable to parse mutation runner: " + runner_mod) from exc
    if runner_mod == _SPLIT_RUNNER:
        lists: dict[str, list[str]] = {}
        for node in tree.body:
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in {"BASELINE", "ADDED"}
            ):
                try:
                    val = ast.literal_eval(node.value)
                except (ValueError, SyntaxError) as exc:
                    raise InventoryError("Invalid suite list in " + runner_mod) from exc
                if not isinstance(val, list) or not val or not all(isinstance(x, str) for x in val):
                    raise InventoryError("Invalid suite list in " + runner_mod)
                lists[node.targets[0].id] = val
        if "BASELINE" not in lists or "ADDED" not in lists:
            raise InventoryError("Missing BASELINE or ADDED suite list in " + runner_mod)
        return ("split", (lists["BASELINE"], lists["ADDED"]))

    str_consts: dict[str, str] = {}
    main_fn: ast.FunctionDef | None = None
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            str_consts[node.targets[0].id] = node.value.value
        elif isinstance(node, ast.FunctionDef) and node.name == "main":
            main_fn = node
    if main_fn is None:
        raise InventoryError("Missing main() in mutation runner: " + runner_mod)
    for stmt in main_fn.body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            target_id = stmt.targets[0].id
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                str_consts[target_id] = stmt.value.value
            elif (
                target_id == "control"
                and isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Name)
                and stmt.value.func.id == "run"
                and len(stmt.value.args) == 1
            ):
                arg = stmt.value.args[0]
                if (
                    isinstance(arg, ast.List)
                    and len(arg.elts) == 1
                    and isinstance(arg.elts[0], ast.Name)
                    and arg.elts[0].id in str_consts
                ):
                    return ("whole_class", str_consts[arg.elts[0].id])
                rendered = ast.unparse(arg)
                if "dict.fromkeys(" in rendered:
                    return ("dedup_targets", None)
                if isinstance(arg, ast.ListComp):
                    return ("all_targets", None)
    raise InventoryError("Unsupported control selection in mutation runner: " + runner_mod)


def _validate_method_ref(
    method_id: Any, module_testcases: dict[str, dict[str, set[str]]], runner_mod: str
) -> tuple[str, str, str]:
    if not isinstance(method_id, str) or " " in method_id or "\n" in method_id or "\r" in method_id:
        raise InventoryError("Invalid target method entry in " + runner_mod)
    parts = method_id.split(".")
    if len(parts) != 4 or parts[0] not in {"tests", "validation"}:
        raise InventoryError("Target must be package.module.Class.test_name in " + runner_mod)
    mod_name = f"{parts[0]}.{parts[1]}"
    cls_name, test_name = parts[2], parts[3]
    cls_map = module_testcases.get(mod_name)
    if cls_map is None or cls_name not in cls_map or test_name not in cls_map[cls_name]:
        raise InventoryError("Unknown or non-TestCase target method in " + runner_mod)
    return mod_name, cls_name, test_name


def load_mutation_inventory(
    root: Path | str, *, names: list[str] | None = None
) -> InventoryContract:
    from tools.install_skill import InstallError, LocalPaths

    try:
        safe = LocalPaths()
        verified_root = safe.check(Path(root))
        manifest_names = files(verified_root) if names is None else names
        if "tools/mutation_inventory.json" not in manifest_names:
            raise InventoryError("tools/mutation_inventory.json absent from source manifest")
        raw_text = safe.read(verified_root / "tools/mutation_inventory.json").decode("utf-8")
        data = json.loads(raw_text, object_pairs_hook=_unique_json_object)
    except InventoryError:
        raise
    except (
        InstallError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        ValueError,
    ) as exc:
        raise InventoryError("Invalid or unreadable tools/mutation_inventory.json") from exc

    if type(data) is not dict or not data:
        raise InventoryError("tools/mutation_inventory.json must be a non-empty JSON object")

    actual_runners = {
        name[:-3].replace("/", ".")
        for name in manifest_names
        if name.startswith("validation/audit_") and name.endswith("_checks.py")
    }
    if set(data.keys()) != actual_runners:
        raise InventoryError(
            "Mutation runner inventory mismatch between source manifest and mutation_inventory.json"
        )

    module_testcases, suite_counts = _discover_static_testcases(verified_root, manifest_names, safe)
    runner_expectations: dict[str, dict[str, Any]] = {}

    for runner_mod, faults in data.items():
        if type(faults) is not dict or not faults:
            raise InventoryError(
                "Mutation runner must map to a non-empty fault object: " + runner_mod
            )
        for fault_name in faults:
            if not isinstance(fault_name, str) or not _FAULT_NAME_RE.fullmatch(fault_name):
                raise InventoryError("Invalid fault identifier in " + runner_mod)

        mode, selection_meta = _parse_runner_selection(verified_root, safe, runner_mod)
        if mode == "split":
            baseline_mods, added_mods = selection_meta
            if (
                len(baseline_mods) != len(set(baseline_mods))
                or len(added_mods) != len(set(added_mods))
                or not set(baseline_mods).isdisjoint(added_mods)
                or any(m not in module_testcases for m in baseline_mods + added_mods)
            ):
                raise InventoryError("Invalid split suite module lists in " + runner_mod)
            for spec in faults.values():
                if type(spec) is not dict or set(spec.keys()) != set(_SPLIT_SUITE_KEYS):
                    raise InventoryError("Malformed split fault specification in " + runner_mod)
                has_any_allowed = False
                for suite_key, expected_mods in (
                    ("baseline_suite", baseline_mods),
                    ("added_contract_suite", added_mods),
                ):
                    suite_spec = spec[suite_key]
                    if type(suite_spec) is not dict or set(suite_spec.keys()) != {
                        "targets",
                        "allowed_failures",
                    }:
                        raise InventoryError("Malformed split suite specification in " + runner_mod)
                    targets = suite_spec["targets"]
                    allowed = suite_spec["allowed_failures"]
                    if type(targets) is not list or targets != expected_mods:
                        raise InventoryError("Split suite targets mismatch runner in " + runner_mod)
                    if (
                        type(allowed) is not list
                        or not all(type(item) is str for item in allowed)
                        or len(allowed) != len(set(allowed))
                    ):
                        raise InventoryError("Invalid split allowed_failures list in " + runner_mod)
                    for method_id in allowed:
                        mod_name, _, _ = _validate_method_ref(
                            method_id, module_testcases, runner_mod
                        )
                        if mod_name not in expected_mods:
                            raise InventoryError(
                                "Allowed failure belongs to wrong split suite in " + runner_mod
                            )
                    has_any_allowed = has_any_allowed or bool(allowed)
                if not has_any_allowed:
                    raise InventoryError(
                        "Split fault must allow at least one detecting test in " + runner_mod
                    )
            baseline_tests = sum(
                sum(len(m) for m in module_testcases[mod].values()) for mod in baseline_mods
            )
            added_tests = sum(
                sum(len(m) for m in module_testcases[mod].values()) for mod in added_mods
            )
            runner_expectations[runner_mod] = {
                "kind": "split",
                "baseline_tests": baseline_tests,
                "added_tests": added_tests,
                "control_tests": baseline_tests + added_tests,
            }
        else:
            whole_mod_cls: tuple[str, str] | None = None
            if mode == "whole_class":
                parts = selection_meta.split(".")
                if (
                    len(parts) != 3
                    or f"{parts[0]}.{parts[1]}" not in module_testcases
                    or parts[2] not in module_testcases[f"{parts[0]}.{parts[1]}"]
                ):
                    raise InventoryError("Invalid whole-class control target in " + runner_mod)
                whole_mod_cls = (f"{parts[0]}.{parts[1]}", parts[2])

            fault_tests: dict[str, int] = {}
            for fault_name, spec in faults.items():
                if (
                    type(spec) is not list
                    or not spec
                    or not all(type(item) is str for item in spec)
                    or len(spec) != len(set(spec))
                ):
                    raise InventoryError("Invalid fault target list in " + runner_mod)
                for method_id in spec:
                    mod_name, cls_name, _ = _validate_method_ref(
                        method_id, module_testcases, runner_mod
                    )
                    if whole_mod_cls is not None and (mod_name, cls_name) != whole_mod_cls:
                        raise InventoryError(
                            "Target method outside whole-class runner suite in " + runner_mod
                        )
                fault_tests[fault_name] = len(spec)

            if mode == "whole_class" and whole_mod_cls is not None:
                control_tests = len(module_testcases[whole_mod_cls[0]][whole_mod_cls[1]])
            elif mode == "dedup_targets":
                control_tests = len(dict.fromkeys(m for spec in faults.values() for m in spec))
            else:
                control_tests = sum(len(spec) for spec in faults.values())
            runner_expectations[runner_mod] = {
                "kind": "single",
                "control_mode": mode,
                "control_tests": control_tests,
                "fault_tests": fault_tests,
            }

    mutations = tuple((module, len(faults)) for module, faults in data.items())
    return InventoryContract(
        inventory=data,
        mutations=mutations,
        runner_expectations=runner_expectations,
        suite_counts=suite_counts,
    )


def check(root):
    from budget_tools.cli import build_parser
    from budget_tools import __version__
    from tools.install_skill import SKILL_FILES

    errors = []
    try:
        names = files(root)
    except ValueError as exc:
        return [str(exc)]
    source = ast.parse((root / "budget_tools/__init__.py").read_text())
    version = next(
        (
            ast.literal_eval(n.value)
            for n in source.body
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "__version__" for t in n.targets)
        ),
        None,
    )
    if version != __version__:
        errors.append("Loaded version differs from source")
    skill = root / "skills/ynab-agent-skill"
    if (skill / "LICENSE.txt").read_bytes() != (root / "LICENSE").read_bytes():
        errors.append("Standalone skill license differs")
    text = (skill / "SKILL.md").read_text()
    if not text.startswith("---\n") or "\nname: ynab-agent-skill\n" not in text:
        errors.append("Skill discovery metadata mismatch")
    if "$ynab-agent-skill" not in (skill / "agents/openai.yaml").read_text():
        errors.append("Codex default prompt missing canonical skill invocation")
    for name in SKILL_FILES:
        if "skills/ynab-agent-skill/" + name not in names:
            errors.append("Installer artifact absent from source manifest: " + name)
    try:
        load_mutation_inventory(root, names=names)
    except InventoryError as exc:
        errors.append(str(exc))
    for name in names:
        if name.endswith(".md") and name not in {"VALIDATION.md", "PRIVACY_REVIEW.md"}:
            for target in re.findall(r"\]\(([^)]+)\)", (root / name).read_text()):
                if "://" in target or target.startswith("#"):
                    continue
                import os

                destination = Path(os.path.abspath((root / name).parent / target.split("#")[0]))
                if not destination.is_relative_to(root) or not destination.is_file():
                    errors.append("Broken link in " + name + ": " + target)
    # Designated CLI blocks are parser-checked everywhere, never executed.
    import contextlib
    import io
    import shlex

    parser = build_parser()
    for doc_name in (name for name in names if name.endswith(".md")):
        text = (root / doc_name).read_text()
        blocks = re.findall(r"```ynab\n(.*?)\n```", text, re.DOTALL)
        if len(blocks) != text.count("```ynab\n"):
            errors.append("Unclosed documented command block in " + doc_name)
        for block in blocks:
            merged = []
            current = ""
            for line in block.splitlines():
                if line.endswith("\\"):
                    current += line[:-1] + " "
                else:
                    merged.append((current + line).strip())
                    current = ""
            if current:
                errors.append("Unfinished documented command in " + doc_name)
            for command in merged:
                if not command or command.startswith("#"):
                    continue
                try:
                    tokens = shlex.split(command)
                except ValueError:
                    errors.append("Malformed documented command in " + doc_name)
                    continue
                if tokens and tokens[0] == "ynab-agent-skill":
                    tokens = tokens[1:]
                # A trailing ellipsis means optional extra flags, not an omitted
                # required argument. Parse the remaining example in full.
                if tokens and tokens[-1] == "...":
                    tokens.pop()
                try:
                    with (
                        contextlib.redirect_stdout(io.StringIO()),
                        contextlib.redirect_stderr(io.StringIO()),
                    ):
                        parser.parse_args(tokens)
                except SystemExit as exc:
                    if exc.code != 0:
                        errors.append(
                            "Documented command in "
                            + doc_name
                            + " no longer parses: "
                            + " ".join(tokens[:2])
                        )
    return errors
