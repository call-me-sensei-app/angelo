# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The standard library's caches a confined script fills, checked in the running app (test_blender_confinement_escapes;
moved here to keep that suite under 500 lines)."""

import gc
import sys


def cache_matrix(run, check, table):
    """Every standard-library cache and memo pattern a script fills keeps working, for later scripts and for Angelo
    (``table.CACHE_MATRIX``): what installed code made on a script's behalf and keeps in its own state is installed
    code's, so it is never left confined (pipeline-gates: ``importlib.metadata``'s cached bound methods)."""
    confining = ("Deferred", "ConfinedAttr", "ConfinedDataAttr")
    held = []
    for name, source in table.CACHE_MATRIX.items():
        outcomes = [run(source, HELD=held) for _ in range(2)]
        try:
            exec(source, {"__name__": "angelo_matrix", "HELD": held})   # noqa: S102 - Angelo's side, unconfined.
            plain = None
        except Exception as error:   # noqa: BLE001 - the detail says what broke.
            plain = repr(error)
        check("cache_" + name, all(o["refused"] is None and "error" not in o for o in outcomes) and plain is None,
              (outcomes, plain))
    left = []
    for module_name in table.CACHE_MODULES:
        module = sys.modules.get(module_name)
        for key, value in (vars(module).items() if module is not None else ()):
            if type(value).__name__ in confining:
                left.append(module_name + "." + key)
            if isinstance(value, type) and value.__module__ == module_name:
                left += [module_name + "." + key + "." + attribute for attribute, inner in vars(value).items()
                         if type(inner).__name__ in confining]
    left += ["FastPath(%s).%s" % (vars(path).get("root"), key) for path in gc.get_objects()
             if type(path).__name__ == "FastPath" for key, inner in vars(path).items()
             if type(inner).__name__ in confining]
    check("cache_modules_hold_no_confining_wrappers", left == [], left)

