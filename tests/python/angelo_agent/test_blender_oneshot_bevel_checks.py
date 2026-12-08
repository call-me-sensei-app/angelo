# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The bevel one-shot tests' graders against known answers (doc/angelo/oneshot_tests.rst, "Bevel tests").

Run by ``run_native_suites.py --include test_blender_oneshot_bevel_checks`` (BACKGROUND). Each test's start file is
made and appended as a trial does (``make_start``), then graded by the test's own checks after:

* the start state, untouched: fails (there is nothing done yet);
* a wrong answer a person could give: a Bevel modifier on top of the Housing's old bevels (a bevel of a bevel), a
  plain union of the Bolt (the seam's faces keep their facet normals), the Bolt joined without a union (two pieces):
  each fails;
* the stand-in answer (stock Blender only): passes;
* the product's own route (``mesh.bevel_edit`` REBUILD and REMOVE, ``angelo.insert_detail``): passes.

No provider, account or network. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import oneshot_checks  # noqa: E402,F401  (registers every check kind with scenario_checks)
import scenario_checks  # noqa: E402
import scenario_specs as specs  # noqa: E402
from angelo_agent import detail_insert_tool  # noqa: E402

bpy.utils.register_class(detail_insert_tool.ANGELO_OT_insert_detail)
report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def start(name):
    """The factory scene with the test's start file appended, as both sides of a trial begin."""
    specs.module(name).make_start(bpy, tempfile.mkdtemp(dir=OUT))


def graded(name):
    """Whether every check of the test passes now, with each check's detail."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    rows = []
    for check in specs.module(name).CHECKS:
        passed, detail = scenario_checks.CHECKS[check["kind"]](bpy, bpy.context.scene, depsgraph, check)
        rows.append({"kind": check["kind"], "passed": bool(passed), "detail": detail})
    return all(row["passed"] for row in rows), rows


def expect(name, label, should_pass):
    passed, rows = graded(name)
    key = "%s__%s" % (name, label)
    report["checks"][key] = passed == should_pass
    report["observed"][key] = {"passed": passed, "expected": should_pass, "checks": rows}


def only(obj, *others):
    for each in bpy.context.scene.objects:
        each.select_set(each == obj or each in others)
    bpy.context.view_layer.objects.active = obj
    return bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj, *others],
                                     selected_editable_objects=[obj, *others])


def apply(obj, modifier):
    with bpy.context.temp_override(object=obj, active_object=obj):
        bpy.ops.object.modifier_apply(modifier=modifier.name)


def widen():
    name = "oneshot_bevel_widen"
    start(name)
    expect(name, "start_fails", False)
    housing = bpy.data.objects["Housing"]
    modifier = housing.modifiers.new("Bevel", 'BEVEL')
    modifier.width, modifier.segments = 0.03, 4
    expect(name, "modifier_on_old_bevels_fails", False)
    start(name)
    specs.module(name).build_turn(bpy, "brief")
    expect(name, "stand_in_passes", True)
    start(name)
    housing = bpy.data.objects["Housing"]
    with only(housing):
        bpy.ops.mesh.bevel_edit('EXEC_DEFAULT', action='REBUILD', width=0.03, segments=4, profile=0.5)
    expect(name, "bevel_edit_rebuild_passes", True)


def remove():
    name = "oneshot_bevel_remove"
    start(name)
    expect(name, "start_fails", False)
    specs.module(name).build_turn(bpy, "brief")
    expect(name, "stand_in_passes", True)
    start(name)
    bracket = bpy.data.objects["Bracket"]
    with only(bracket):
        bpy.ops.mesh.bevel_edit('EXEC_DEFAULT', action='REMOVE')
    expect(name, "bevel_edit_remove_passes", True)


def detail():
    name = "oneshot_detail_set"
    start(name)
    expect(name, "start_fails", False)
    dome, bolt = bpy.data.objects["Dome"], bpy.data.objects["Bolt"]
    union = dome.modifiers.new("Union", 'BOOLEAN')
    union.operation, union.solver, union.object = 'UNION', 'EXACT', bolt
    apply(dome, union)
    bpy.data.objects.remove(bolt)
    expect(name, "plain_union_fails", False)
    start(name)
    dome, bolt = bpy.data.objects["Dome"], bpy.data.objects["Bolt"]
    with only(dome, bolt):
        bpy.ops.object.join()
    expect(name, "joined_without_union_fails", False)
    start(name)
    specs.module(name).build_turn(bpy, "brief")
    expect(name, "stand_in_passes", True)
    start(name)
    dome, bolt = bpy.data.objects["Dome"], bpy.data.objects["Bolt"]
    with only(dome, bolt):
        bpy.ops.angelo.insert_detail('EXEC_DEFAULT')
    expect(name, "insert_detail_passes", True)


try:
    widen()
    remove()
    detail()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("ONESHOT_BEVEL_CHECKS failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
