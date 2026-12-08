# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rebuild Scatter's one Undo step on every way a person runs it but the card (doc/angelo/scatter.rst, "Rebuild").

Run in an isolated ``--background --factory-startup`` process with Blender's Undo history started by an explicit
push, as the script rollback suite does. Each case starts from a system whose group Angelo 2.1 built (the 2.1 builder,
kept as a fixture) with the largest seed, then rebuilds it one way and undoes once: the 2.1 group must be back with
its inputs, and a second Undo must take the system itself away (the rebuild was exactly one step).

* ``interface``: the operator invoked with Undo on the active object, as Blender's interface invokes an operator (a
  button, a key, F3 search with Developer Extras: Rebuild Scatter has no menu entry of its own). Operator-level.
* ``agent_script``: an approved agent script calling the operator, through the operator the approval chooses
  (``script_errors.apply_operator``), as ``test_blender_script_rollback`` runs one.

The card's Rebuild button is proven in the GUI suite (``test_blender_scatter_card``). ``measured`` also records
Blender's own rule that an operator a script calls pushes no Undo step (``WM_operator_call_py``): the reason no suite
stands in for the person with a bare ``bpy.ops`` call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import scatter_nodes, scatter_nodes_2_1, scatter_spec, scatter_system  # noqa: E402
from angelo_agent import script_errors  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from qa_person import reviewing  # noqa: E402
BlenderExecutor = reviewing(BlenderExecutor)   # Each script runs as one the person approved (qa_person).

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-rebuild-undo"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"checks": {}, "measured": {}, "success": False}
LAST = {}
SEED = 2 ** 31 - 1
QA_OPERATORS = {script_errors.APPLY: "qa_rebuild_script", script_errors.APPLY_SCRIPT: "qa_rebuild_script_grouped"}


class ANGELO_OT_qa_rebuild_script(bpy.types.Operator):
    """The add-on's apply operator in what matters here: its name, its Undo step and what cancels it."""
    bl_idname = "angelo.qa_rebuild_script"
    bl_label = script_errors.STEP
    bl_options = {"UNDO"}
    code: bpy.props.StringProperty()

    def execute(self, context):
        LAST.update(BlenderExecutor(context.window_manager.windows[0]).execute(
            "angelo_execute_python", {"description": "Rebuild Scatter", "code": self.code}))
        return {"CANCELLED"} if LAST.get("main_data_restored") else {"FINISHED"}


def window():
    return bpy.context.window_manager.windows[0]


def build():
    """Ground, an asset and a 2.1 system, its state one Undo step; the system's name."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    if not hasattr(bpy.types, "ANGELO_OT_scatter_rebuild"):
        from angelo_agent import scatter_ui
        scatter_ui.register()   # The add-on is not enabled in a factory-startup background run.
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=24, y_subdivisions=24, size=12.0)
    ground = bpy.context.active_object
    ground.name = "Ground"
    bpy.ops.mesh.primitive_cone_add(radius1=0.2, depth=0.8, location=(0, 0, -40))
    bush = bpy.context.active_object
    bush.name = "Bush"
    bpy.ops.ed.undo_push(message="Ground and bush")   # The step before the system (a factory reset empties history).
    layers = scatter_spec.check_layers([{"name": "Old", "assets": [{"object": bush.name}], "density": 0.5,
                                         "seed": 4}])
    system, radii = scatter_system.create(bpy.context, ground, layers, [[bush]], name="Old Scatter")
    fresh = scatter_system.modifier(system).node_group
    system.modifiers.remove(scatter_system.modifier(system))   # As 2.1 made it: inputs from 2.1's own group.
    mod = system.modifiers.new(scatter_system.MODIFIER, "NODES")
    mod.node_group = scatter_nodes_2_1.build(layers, [[bush]], radii, name=scatter_nodes.GROUP_NAME)
    bpy.data.node_groups.remove(fresh)
    scatter_system.set_inputs(system, {"Surface": ground, "Seed": SEED})
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj is system)
    bpy.context.view_layer.objects.active = system
    bpy.ops.ed.undo_push(message="A 2.1 scatter")
    return system.name, mod.node_group.name


def read(name):
    """``(group name, outdated, current, seed, surface name)`` of the system, or None when it is gone."""
    system = bpy.data.objects.get(name)
    if system is None:
        return None
    surface = scatter_system.get_input(system, "Surface")
    return (scatter_system.modifier(system).node_group.name, scatter_system.outdated(system),
            scatter_system.current(system), scatter_system.get_input(system, "Seed"), getattr(surface, "name", None))


def interface(name):
    assert bpy.context.view_layer.objects.active.name == name
    return bpy.ops.angelo.scatter_rebuild("EXEC_DEFAULT", True) == {"FINISHED"}   # The active object, as F3 finds it.


def agent_script(name):
    operator = script_errors.apply_operator(bpy, window(), "angelo_execute_python")
    LAST.clear()
    code = "import bpy\nbpy.ops.angelo.scatter_rebuild(system=%r)\n" % name
    getattr(bpy.ops.angelo, QA_OPERATORS[operator])("EXEC_DEFAULT", True, code=code)
    REPORT["measured"]["agent_script_call"] = {"operator": operator, "success": LAST.get("success"),
                                          "error": str(LAST.get("error", ""))[:300]}
    return LAST.get("success") is True


def case(label, rebuild):
    name, legacy = build()
    ran = rebuild(name)
    after = read(name)
    bpy.ops.ed.undo()
    undone = read(name)
    bpy.ops.ed.undo()
    gone = read(name)
    REPORT["measured"][label] = {"legacy": legacy, "after": after, "undone": undone, "second_undo": gone}
    REPORT["checks"][label + ":rebuilds"] = ran and after is not None and after[0] != legacy and \
        after[1:] == (False, True, SEED, "Ground")
    REPORT["checks"][label + ":one_undo_brings_the_2_1_group_back"] = undone == (legacy, True, False, SEED, "Ground")
    REPORT["checks"][label + ":a_second_undo_takes_the_system_away"] = gone is None


def bare_python_call():
    """Blender's rule, measured: a script's ``bpy.ops`` call pushes no step, so one Undo goes past the 2.1 system."""
    name, _legacy = build()
    bpy.ops.angelo.scatter_rebuild("EXEC_DEFAULT", system=name)
    bpy.ops.ed.undo()
    REPORT["measured"]["bare_python_call_then_one_undo"] = read(name)


def main():
    assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background process"
    bpy.utils.register_class(ANGELO_OT_qa_rebuild_script)
    bpy.utils.register_class(script_errors.grouped(ANGELO_OT_qa_rebuild_script,
                                                   QA_OPERATORS[script_errors.APPLY_SCRIPT]))
    try:
        case("interface", interface)
        case("agent_script", agent_script)
        bare_python_call()
        REPORT["failed_checks"] = sorted(name for name, passed in REPORT["checks"].items() if not passed)
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT.update(success=False, error=traceback.format_exc())
    (OUT / "scatter-rebuild-undo.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_SCATTER_REBUILD_UNDO", json.dumps({"success": REPORT["success"],
                                                     "failed": REPORT.get("failed_checks", []),
                                                     "error": REPORT.get("error", "")[-600:]}), flush=True)
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":
    main()
