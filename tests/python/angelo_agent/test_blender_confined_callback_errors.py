# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A confined agent script's property callback that fails is reported, and the app keeps running
(doc/angelo/script_confinement.rst, "Work that outlives the script").

A property callback a confined script gives (update, get, set) is stored as the confinement's trampoline. When it
raises or returns a wrong value, Blender reports it with ``PyC_Err_PrintWithFunc``, which read a function's code and
name from the stored object; a trampoline is not a function, so the report read the wrong memory (found on 2.2.0's
freeze head). The report must print the error alone for any callable that is not a function. Cases: an ``update``
that raises, a ``get`` that raises, a ``set`` that raises, an ``update`` that returns a value, each fired after the
script ended; then the property still works.

Run only in a disposable instance: ``--background --factory-startup --disable-autoexec``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import io
import json
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-confined-callback-errors-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "connections"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
REPORT = {"success": False, "checks": {}, "details": {}}

SCRIPT = """
def build(seen):
    def raises_update(self, context):
        seen['update_calls'] = seen.get('update_calls', 0) + 1
        raise ValueError('confined update probe')

    def returns_update(self, context):
        seen['returns_calls'] = seen.get('returns_calls', 0) + 1
        return 'not None'

    def raises_get(self):
        seen['get_calls'] = seen.get('get_calls', 0) + 1
        raise ValueError('confined get probe')

    def raises_set(self, value):
        seen['set_calls'] = seen.get('set_calls', 0) + 1
        raise ValueError('confined set probe')

    class ErrorProbe(bpy.types.PropertyGroup):
        updated: bpy.props.IntProperty(update=raises_update)
        returned: bpy.props.IntProperty(update=returns_update)
        got: bpy.props.IntProperty(get=raises_get)
        put: bpy.props.IntProperty(get=lambda self: 7, set=raises_set)

    return ErrorProbe

probe = build(seen)
bpy.utils.register_class(probe)
bpy.types.Scene.angelo_error_probe = bpy.props.PointerProperty(type=probe)
left['probe'] = probe
"""


def check(name, ok, detail=None):
    REPORT["checks"][name] = bool(ok)
    if not ok and detail is not None:
        REPORT["details"][name] = str(detail)[:400]


def main():
    from angelo_agent import script_confinement
    from confinement_attacks_admit import admit
    seen, left = {}, {}
    admit("suite", SCRIPT)
    script_confinement.run_confined(SCRIPT, {"__name__": "__angelo_script__", "bpy": bpy, "seen": seen,
                                             "left": left}, None, "suite", finish=dict)
    check("script_registered_its_group", "probe" in left and hasattr(bpy.context.scene, "angelo_error_probe"),
          sorted(left))
    group = bpy.context.scene.angelo_error_probe
    # Blender reports each failure on Python's stderr (PyErr_Print): captured here, and asserted on, so the report is
    # checked and the suite's log carries no deliberate traceback.
    captured, saved = io.StringIO(), sys.stderr
    sys.stderr = captured
    try:
        group.updated = 3        # The update raises: reported, the value stays.
        first = group.updated, seen.get("update_calls"), captured.getvalue().count("confined update probe")
        group.returned = 4       # The update returns a value: reported.
        value = group.got        # The get raises: reported, a default comes back.
        escaped = None
        try:
            group.put = 9        # The set raises: Blender reports and clears it, so the assignment completes.
        except Exception as error:   # noqa: BLE001 - reported as the check's detail.
            escaped = repr(error)
        group.updated = 5        # Still works afterwards (its update raises again, reported again).
    finally:
        sys.stderr = saved
    text = captured.getvalue()
    check("every_failure_reported", all(probe in text for probe in (
        "confined update probe", "the return value must be None", "confined get probe", "confined set probe")),
        text[-1500:])
    check("raising_update_reported_and_value_kept", first == (3, 1, 1) and seen.get("update_calls") == 2
          and text.count("confined update probe") == 2, (first, seen, text[-800:]))
    check("returning_update_reported", seen.get("returns_calls") == 1 and group.returned == 4, seen)
    check("raising_get_reported", seen.get("get_calls", 0) >= 1 and value == 0, (seen, value))
    check("raising_set_reported", seen.get("set_calls") == 1 and group.put == 7 and escaped is None, (seen, escaped))
    check("property_still_works", group.updated == 5, group.updated)
    # Clean-up only: the region's end put back the Scene type's Python attribute the script set (the RNA property
    # stays registered for this disposable instance).
    try:
        bpy.props.RemoveProperty(bpy.types.Scene, attr="angelo_error_probe")
        bpy.utils.unregister_class(left.pop("probe"))
    except (AttributeError, RuntimeError, TypeError) as error:
        REPORT["details"]["cleanup"] = repr(error)


try:
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    main()
    REPORT["success"] = bool(REPORT["checks"]) and all(REPORT["checks"].values())
except Exception:   # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
(OUT / "confined-callback-errors.json").write_text(json.dumps(REPORT, indent=2, default=str))
print(json.dumps(REPORT, default=str)[:4000])
if REPORT["success"]:
    print("ANGELO_CONFINED_CALLBACK_ERRORS_OK")
sys.exit(0 if REPORT["success"] else 1)
