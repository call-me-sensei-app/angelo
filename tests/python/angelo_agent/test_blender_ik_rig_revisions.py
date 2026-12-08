# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A rig with IK constraints has an exact revision, so typed programs bind it (scene_read_fields: IK's fields).

On a procedural humanoid (``qa_humanoid``) with Angelo's IK controls (``ik_controls.add_ik_controls``: two-bone IK on
every limb):

* its object revision is exact (before, ``Exact program revision unavailable: constraint:IK``);
* a typed ``bone_set`` program that poses its hips stages and commits with the rig in its write set, the IK
  constraints are as they were, and one Undo restores the pose;
* a change to any IK field the revision reads (iterations, the pole angle, the chain length) changes the revision,
  so a program bound to the earlier one is stale.

Run through ``run_native_suites.py --include test_blender_ik_rig_revisions``; check ``ik-rig-revisions.json`` for
``success``. Expected to fail on release/v2.2.0 4d1412d0760.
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

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-ik-rig-revisions-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from angelo_agent import ik_controls, native_programs as native, scene_queries as queries  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, no_stages  # noqa: E402
from qa_humanoid import humanoid  # noqa: E402

REPORT = OUT / "ik-rig-revisions.json"
ROLES = ["Root", "Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
state = {"success": False, "checks": {}, "details": {}}
window = bpy.context.window_manager.windows[0]
bpy.utils.register_class(commit_operator(state))


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def revision(obj):
    """After an edit a person makes (``invalidate(window)``: same document, so handles keep their epoch)."""
    queries.invalidate(window)
    return queries.object_revision(window, obj)


def constraints(obj):
    return [[bone.name, item.type, item.iterations if item.type == "IK" else None]
            for bone in obj.pose.bones for item in bone.constraints]


def main():
    try:
        rig = humanoid("Rig", {role: "Rig_" + role for role in ROLES}, 1.8, 0, clavicles=True, root=True)
        ik_controls.add_ik_controls(rig)
        bpy.context.view_layer.update()
        bpy.ops.ed.undo_push(message="IK rig revisions QA")
        try:
            first = revision(rig)
            check("ik_rig_revision_is_exact", bool(first))
        except Exception as error:   # noqa: BLE001  The failure this suite exists for.
            check("ik_rig_revision_is_exact", False, str(error))
            raise
        before = constraints(rig)
        handle = queries.object_handle(rig)
        arguments = validate_call("angelo_scene_program", {
            "mode": "APPLY", "read_set": [], "write_set": [{"handle": handle, "revision": first}],
            "operations": [{"kind": "bone_set", "target": handle,
                            "parameters": {"bone": "Rig_Hips", "location": [0.0, 0.05, -0.02]}}]})
        job = native.begin(window, "angelo_scene_program", arguments)
        for _ in range(400):
            result = job.poll()
            if result.get("final") or result.get("ready_to_commit"):
                break
        done = bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
        rig = window.scene.objects["Rig"]
        check("typed_pose_commits_on_the_ik_rig", "FINISHED" in done and job.result.get("status") == "committed"
              and no_stages() and abs(rig.pose.bones["Rig_Hips"].location.y - 0.05) < 1e-6, job.result.get("error"))
        check("ik_constraints_kept", constraints(rig) == before)
        bpy.ops.ed.undo()
        queries.invalidate()   # Undo replaces the document: a new handle epoch, as the add-on's undo handler does.
        rig = window.scene.objects["Rig"]
        check("one_undo", abs(rig.pose.bones["Rig_Hips"].location.y) < 1e-9)
        base = revision(rig)
        check("revision_is_stable", revision(rig) == base)
        ik = next(item for bone in rig.pose.bones for item in bone.constraints if item.type == "IK")
        for name, value in (("iterations", 300), ("pole_angle", 0.5), ("chain_count", 3)):
            saved = getattr(ik, name)
            setattr(ik, name, value)
            changed = revision(rig) != base
            setattr(ik, name, saved)
            check("revision_reads_ik_%s" % name, changed and revision(rig) == base)
        state["success"] = len(state["checks"]) == 8 and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_IK_RIG_REVISIONS", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
