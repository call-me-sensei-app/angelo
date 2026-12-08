# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every app handler the add-on registers survives File > Open, the first open and the second: Blender's own rule
decides (``BPY_app_handlers_reset`` drops each function not marked persistent before ``load_post`` runs), so a mark
missing, made only under a condition, moved to another function or made on another object is caught here whatever the
source looks like (test_native_app_handlers reads the source; this runs it).

The add-on is enabled as it ships (``addon_utils.enable``) in a background Blender, every ``bpy.app.handlers`` entry
whose function is the add-on's is recorded (the objects themselves, and how many times each is there), a file is saved
and opened twice, and after each open the same entries must still be there. Scope: what the add-on registers when it
is enabled in the background; a handler registered only in the interface, during an operation or by an open itself is
not in that first record: test_native_app_handlers reads those (its stated limits), and some have fixtures of their
own across an open (the update restart's in test_blender_app_handlers); the Web Preview world watcher and the engine
link's listeners have none yet (2.3.0 follow-up).
Evidence (2026-12-02, gap-decals-220): the 2.2.0 freeze head's add-on drops five (Flow's load reset and scene count,
AI Motion's sweep on load, undo and redo).

No provider, account, network or GPU. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import traceback
from collections import Counter
from pathlib import Path

import bpy

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, passed, **observed):
    report["checks"][name] = bool(passed)
    if observed:
        report["observed"][name] = observed


NAMES = {}   # (list, id) -> module.qualname, for the report


def angelo_handlers():
    """Counter of (list name, id of the entry) for every handler entry whose function is the add-on's: the very
    objects and how many times each is there, so a same-named survivor never hides a dropped one."""
    lists = [name for name in dir(bpy.app.handlers) if not name.startswith("_")
             and isinstance(getattr(bpy.app.handlers, name), list)]
    found = Counter()
    for name in lists:
        for item in getattr(bpy.app.handlers, name):
            function = getattr(item, "__func__", item)
            module = str(getattr(function, "__module__", "") or "")
            if module == "angelo_agent" or module.startswith("angelo_agent."):
                found[(name, id(item))] += 1
                NAMES[(name, id(item))] = "%s.%s" % (module, getattr(function, "__qualname__", repr(function)))
    return found


try:
    import addon_utils
    errors = []
    addon_utils.enable("angelo_agent", default_set=True, handle_error=lambda error: errors.append(repr(error)))
    registered = angelo_handlers()
    check("the_add_on_registers_its_handlers", sum(registered.values()) > 20 and not errors,
          count=sum(registered.values()), errors=errors[:5])
    path = str(OUT / "addon_handlers.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    for which in ("first", "second"):   # A non-persistent load_pre would fire for the first open only.
        opened = bpy.ops.wm.open_mainfile(filepath=path) == {'FINISHED'}
        dropped = sorted("%s: %s" % (key[0], NAMES[key]) for key in (registered - angelo_handlers()).elements())
        check("%s_open_keeps_every_handler_of_the_add_on" % which, opened and not dropped, opened=opened,
              dropped=dropped)
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("ADDON HANDLERS failed checks:", json.dumps(failed))
print("ADDON HANDLERS observed:", json.dumps(report["observed"], default=str)[:4000])
assert report["success"], failed or report.get("error")
