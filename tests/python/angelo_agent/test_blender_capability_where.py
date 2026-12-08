# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A capability lookup's pointers come from the running build's operator registry, in a background Blender.

``capability_where.registry`` reads ``bpy.ops.angelo`` (Python and C operators alike) in Blender, and the add-on's
declared idnames only without it (Codex review of 3b7d37f637c, SHOULD-1 and SHOULD-3):

* the registry is exactly ``dir(bpy.ops.angelo)``: Pose Body and Quick Helpers' Distribute are in it;
* a lookup of ``angelo_distribute`` points at ``FEATURES helpers (bpy.ops.angelo.distribute)``;
* with Distribute unregistered, the registry lacks it, the same lookup no longer points at it, and Quick Helpers is
  still offered for its other operators; registered again, the pointer is back.

Run through ``run_native_suites.py --include test_blender_capability_where``; check ``capability-where.json``.
Expected to fail on 3b7d37f637c (the registry was read from ``bpy.types`` class names).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-capability-where-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from angelo_agent import capability_where as W  # noqa: E402

REPORT = OUT / "capability-where.json"
POINTER = "FEATURES helpers (bpy.ops.angelo.distribute)"
state = {"success": False, "checks": {}, "details": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def pointers():
    """The capabilities tool's own answer (capabilities_host, with this build's features), not ``where`` alone."""
    from angelo_agent import capabilities_host
    answer = capabilities_host.agent_capabilities("TOOLS", ["angelo_distribute"])
    return answer.get("see", {}).get("angelo_distribute", [])


def offered(feature):
    from angelo_agent import capabilities_host
    return feature not in (capabilities_host.agent_capabilities("FEATURES", [feature]).get("unknown_names") or [])


def main():
    live = set(W.registry())
    check("registry_is_the_operator_registry", isinstance(bpy.app, tuple) and live == set(dir(bpy.ops.angelo))
          and {"pose_body", "distribute"} <= live, sorted(live)[:12])
    check("lookup_points_at_the_operator", POINTER in pointers(), pointers())
    cls = getattr(bpy.types, bpy.ops.angelo.distribute.idname(), None)
    check("distribute_class_found", cls is not None)
    bpy.utils.unregister_class(cls)
    try:
        check("unregistered_leaves_the_registry", "distribute" not in W.registry())
        check("unregistered_is_never_pointed_at", POINTER not in pointers(), pointers())
        helpers = [entry for entry in W.catalogue() if entry[:2] == ("FEATURES", "helpers")]
        check("helpers_still_offered_for_the_rest", offered("helpers") and bool(helpers) and "set_down" in helpers[0][4]
              and "distribute" not in helpers[0][4], helpers[0][4] if helpers else None)
    finally:
        bpy.utils.register_class(cls)
    check("registered_again_points_again", POINTER in pointers(), pointers())
    state["success"] = all(state["checks"].values())


try:
    main()
except Exception:   # noqa: BLE001 - the report says what failed.
    state["error"] = traceback.format_exc()
REPORT.write_text(json.dumps(state, indent=2))
print("ANGELO_CAPABILITY_WHERE", json.dumps(state), flush=True)
if not state["success"]:
    raise SystemExit(1)
