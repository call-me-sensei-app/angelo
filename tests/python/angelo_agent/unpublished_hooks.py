# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extra cases a suite runs when this tree has them: every ``*_hooks.py`` in a folder beside this one that holds a
``.unpublished`` marker (such folders are left out of every public output). Each defines ``HOOKS``, a dict from a
suite's key to callables taking that suite's ``context`` dict, and may define ``VARIANTS``, a literal dict from a
suite's key to ``((name, ((env, value), ...), text), ...)``: extra variants of that suite the manifest runs, read
without running the file. In a tree without such folders nothing runs and no variant is added."""
import ast
import importlib.util
import sys
from pathlib import Path


def _hook_files():
    for folder in sorted(Path(__file__).resolve().parents[1].iterdir()):
        if folder.is_dir() and (folder / ".unpublished").is_file():
            for path in sorted(folder.glob("*_hooks.py")):
                yield folder, path


def variants(suite):
    """The extra variants declared for ``suite`` (``VARIANTS``, a top-level literal, read with ``ast``)."""
    found = []
    for _folder, path in _hook_files():
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            named = isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "VARIANTS" for t in node.targets)
            if named:
                found.extend(tuple(variant) for variant in ast.literal_eval(node.value).get(suite, ()))
    return found


def run(suite, context):
    """Call every hook for ``suite`` with ``context``; the number called."""
    called = 0
    for folder, path in _hook_files():
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))   # Its hooks import their own case modules.
        spec = importlib.util.spec_from_file_location("extra_%s_%s" % (folder.name, path.stem), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for hook in getattr(module, "HOOKS", {}).get(suite, ()):
            hook(context)
            called += 1
    return called
