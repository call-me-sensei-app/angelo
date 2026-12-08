# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Judge the bench's CLIs exactly as Angelo judges a CLI it finds on Windows, before anything billed runs.

    python -I -B bench_cli_trust.py --addons <addons_core folder> [--on-path <name>=<path> ...] <program> [<program> ...]

Angelo (``angelo_agent.cli_windows``) runs a CLI only where ``windows_private.program_place`` accepts it: no account
outside SYSTEM, Administrators, TrustedInstaller or the running user may change the program, its folder or anything
above it. This loads that exact module from the given ``addons_core`` (the candidate's own copy, so the two cannot
disagree) without importing the rest of the add-on, and judges every program given (a missing one is never accepted).

``--on-path claude=<path>`` also checks that the copy Angelo's PATH search would start is that one: the first
``claude`` along this process's PATH that the rule accepts (``cli_windows.which_trusted``'s order), so the copy
judged and named in the receipt is the copy the run starts.

Prints one JSON object: ``{"ok", "programs": {path: approved path or null}, "refused": [...], "missing": [...],
"on_path": {name: found or null}, "expected": {name: path}}``. Exit 0 when ``ok``, 3 when a program is refused or
missing or PATH finds another copy, 2 for bad arguments; anything else is the check itself failing.
"""

import importlib.util
import json
import ntpath
import os
import shutil
import sys
import types


def load_placer(addons):
    """``windows_private.program_place`` from ``<addons>/angelo_agent`` under a stub package (no add-on import)."""
    folder = os.path.join(addons, "angelo_agent")
    package = types.ModuleType("angelo_agent")
    package.__path__ = [folder]
    sys.modules["angelo_agent"] = package
    for name in ("file_owner", "windows_private"):
        spec = importlib.util.spec_from_file_location(f"angelo_agent.{name}", os.path.join(folder, f"{name}.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        setattr(package, name, module)
    return package.windows_private.program_place


def on_disk_name(found):
    """``cli_windows.on_disk_name``: on Windows the file name as the folder spells it (shutil.which adds the extension as
    PATHEXT spells it); unchanged elsewhere, when the exact name is there, or when the folder can't be listed."""
    if os.name != "nt":
        return found
    folder, wanted = os.path.split(found)
    try:
        with os.scandir(folder or ".") as entries:
            names = [entry.name for entry in entries if ntpath.normcase(entry.name) == ntpath.normcase(wanted)]
    except OSError:
        return found
    return found if wanted in names or not names else os.path.join(folder, names[0])


def first_on_path(name, place, path=None):
    """What ``cli_windows.which_trusted`` returns for ``name`` along PATH: the process's absolute entries as they are
    (``cli_runtime._process_path``), each folder searched by itself with ``shutil.which`` (PATHEXT decides between
    claude.exe and an earlier claude.cmd), the first copy ``place`` accepts, as the path ``place`` approved; else None."""
    for folder in (os.environ.get("PATH", "") if path is None else path).split(os.pathsep):
        if not folder or not ntpath.isabs(folder) and not os.path.isabs(folder):
            continue
        found = shutil.which(os.path.join(folder, name))
        judged = place(on_disk_name(found)) if found else None
        if judged is not None:
            return str(judged)
    return None


def same_file(left, right):
    return bool(left) and bool(right) and os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def judge(programs, place, expected=None, path=None):
    missing = [program for program in programs if not os.path.isfile(program)]
    verdicts = {program: (None if program in missing else place(program)) for program in programs}
    verdicts = {program: (None if placed is None else str(placed)) for program, placed in verdicts.items()}
    # Accepted means accepted as itself: a link program_place resolves elsewhere names another file than the receipt.
    refused = [program for program, placed in verdicts.items()
               if program not in missing and not same_file(placed, program)]
    on_path = {name: first_on_path(name, place, path) for name in (expected or {})}
    ok = bool(programs) and not missing and not refused and all(
        same_file(on_path[name], wanted) for name, wanted in (expected or {}).items())
    return {"ok": ok, "programs": verdicts, "refused": refused, "missing": missing, "on_path": on_path,
            "expected": dict(expected or {})}


def parse(argv):
    """``(addons, expected, programs)``, or None for arguments this does not take."""
    if len(argv) < 3 or argv[0] != "--addons" or not os.path.isdir(os.path.join(argv[1], "angelo_agent")):
        return None
    addons, rest, expected = argv[1], argv[2:], {}
    while len(rest) >= 2 and rest[0] == "--on-path":
        name, separator, wanted = rest[1].partition("=")
        if not separator or not name or not wanted or os.sep in name or "/" in name:
            return None
        expected[name] = wanted
        rest = rest[2:]
    if not rest or any(program.startswith("--") for program in rest):
        return None
    return addons, expected, rest


def main(argv):
    parsed = parse(argv)
    if parsed is None:
        print("usage: bench_cli_trust.py --addons <addons_core folder> [--on-path <name>=<path> ...] <program> ...",
              file=sys.stderr)
        return 2
    addons, expected, programs = parsed
    result = judge(programs, load_placer(addons), expected)
    print(json.dumps(result))
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
