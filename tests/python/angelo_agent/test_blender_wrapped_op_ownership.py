# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Who owns what a wrapped call allocates (audit AUD-PB-01, break-it r2 S1, S3, S4, S6, N1), each proven by a program
the runner refuses or a stage it tears down (``wrapped_op_guard_mutations`` reverts each Python guard and shows its
case then fails):

* the span is owned: agent code reaches none of ``_bpy._angelo_id_ownership_begin/read/end`` (nor the sealed call);
  other code without the run's token can neither close nor read the span, so the run still claims what it made; a
  span no longer open is refused (``SPAN_LOST``), never read as "nothing happened";
* the callback scope's default: an ID a property's update callback allocates during the call, or another registered
  class's method (an operator the sealed one calls), is the document's: left in place and the call refused
  (``CALLBACK_CREATED``), never removed with the stage;
* the teardown recheck is transitive: a material the run made, which the document comes to use after the run, is
  spared, and so is the image it uses;
* a seal that fails (a worker: its declarations raise) never stops the worker's start: the wrapped operations alone
  are refused (``NOT_SEALED``); an operator module that registers part of itself and fails (after a real menu row is
  in) leaves nothing registered, from a worker's fallback and from a window's deferred stage, and the next
  registration cycle seals;
* a handler inside the call can neither open a file nor step undo (the call holds the document), and a tracked ID
  deleted after the run never stops the stage's discard.

Run through ``run_native_suites.py --include test_blender_wrapped_op_ownership``; check ``wrapped-op-ownership.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-wrapped-op-ownership-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from program_qa_helpers import commit_operator, no_stages  # noqa: E402
import wrapped_op_registration_fixture as registration  # noqa: E402
import wrapped_ops_qa as qa  # noqa: E402

REPORT = OUT / "wrapped-op-ownership.json"
state = {"success": False, "checks": {}, "details": {}}
bpy.utils.register_class(commit_operator(state))
EXPECTED = 13


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def live():
    return qa.objects()["Live"]


def pose_program():
    return qa.program([qa.pose_operation(live(), qa.reach(live()))], writes=[live()])


def document_refusal(result):
    """Refused because a new ID is the document's (``CALLBACK_CREATED``, partial changes possible)."""
    return qa.refused(result, "UNSUPPORTED") and "CALLBACK_CREATED" in json.dumps(result, default=str)


def confined(text, **names):
    """What ``text`` appends to ``RESULT`` under the real confinement, with ``names`` in its namespace (a refusal
    before it ran is recorded as such, so a case can tell it from the gate it tests)."""
    from angelo_agent import script_confinement
    from confinement_attacks_admit import admit
    result = []
    admit("qa-ownership", text)
    try:
        script_confinement.run_confined(text, {"__name__": "__angelo_script__", "RESULT": result, **names}, None,
                                        "qa-ownership")
    except BaseException as error:   # noqa: BLE001
        result.append("refused: " + type(error).__name__)
    return result


def agent_code_cases():
    """The native gates alone: each call is otherwise valid (the open span's real token, the sealed class itself), so
    only the gate refuses it; the script is admitted and runs (its first row says so)."""
    import _bpy
    from angelo_agent import wrapped_op_seal
    token = _bpy._angelo_id_ownership_begin()   # A span this suite holds, its token handed to agent code.
    names = ("_angelo_id_ownership_begin()", "_angelo_id_ownership_read(TOKEN)", "_angelo_id_ownership_end(TOKEN)")
    text = "import _bpy\nRESULT.append('ran')\n" + "".join(
        "try:\n    RESULT.append(('%s', repr(_bpy.%s)))\nexcept BaseException as error:\n"
        "    RESULT.append(('%s', type(error).__name__))\n" % (name, name, name) for name in names)
    try:
        result = confined(text, TOKEN=token)
        still_open = _bpy._angelo_id_ownership_read(token) is not None
    finally:
        closed = bool(token) and _bpy._angelo_id_ownership_end(token)
    check("span_refused_to_agent_code", bool(token) and result[:1] == ["ran"] and len(result) == 4
          and all(isinstance(row, tuple) and row[1] == "ScriptConfined" for row in result[1:]) and still_open
          and closed, {"result": result, "still_open": still_open})
    sealed = wrapped_op_seal.sealed().get("angelo.pose_body", (None,))[0]
    text = ("import bpy\nRESULT.append('ran')\ntry:\n"
            "    bpy.ops.angelo.pose_body._angelo_call_sealed(CLS, 'EXEC_DEFAULT')\n"
            "    RESULT.append('called')\nexcept BaseException as error:\n    RESULT.append(type(error).__name__)\n")
    result = confined(text, CLS=sealed)
    check("sealed_call_refused_to_agent_code", sealed is not None and result == ["ran", "ScriptConfined"],
          {"result": result, "sealed": sealed is not None})


def foreign_close_cases():
    import _bpy
    tried = []

    def closes(scene, depsgraph=None):   # Code without the run's token, inside the call (a handler).
        if tried:
            return
        for attempt in (lambda: _bpy._angelo_id_ownership_end(), lambda: _bpy._angelo_id_ownership_end(0),
                        lambda: _bpy._angelo_id_ownership_end(1), lambda: _bpy._angelo_id_ownership_read(0),
                        lambda: _bpy._angelo_id_ownership_read(1)):
            try:
                tried.append(repr(attempt()))
            except BaseException as error:   # noqa: BLE001
                tried.append(type(error).__name__)

    def makes_an_orphan(self, context):
        bpy.data.meshes.new("QA Span Orphan")   # The run's own: removed with the stage if the span held.
        context.scene.frame_set(context.scene.frame_current + 1)
        return {'FINISHED'}
    bpy.app.handlers.frame_change_post.append(closes)
    try:
        with qa.stub("angelo.qa_span_orphan", makes_an_orphan), qa.declared("body_pose", lambda item: item.update(
                operator="angelo.qa_span_orphan", new_ids=("MESH",))):
            job, result = qa.run(pose_program())
            ready = bool(result.get("ready_to_commit"))
            if ready:
                job.cancel()
    finally:
        bpy.app.handlers.frame_change_post.remove(closes)
    # No owner, or anything but the span's owner (an int, a guess): refused; the run still claims its own.
    check("foreign_code_cannot_close_the_span", ready and tried == ["TypeError"] * 5
          and "QA Span Orphan" not in bpy.data.meshes and no_stages(),
          {"tried": tried, "ready": ready, "left": "QA Span Orphan" in bpy.data.meshes, "error": result.get("error")})
    import _bpy as module
    with qa.patch_attr(module, "_angelo_id_ownership_read", lambda token: None):   # As if something closed it.
        job, result = qa.run(pose_program())
        if result.get("ready_to_commit"):
            job.cancel()
    # An internal error, which the result states in words only.
    check("lost_span_refuses_the_call", qa.refused(result, "", "closed before the call ended")
          and no_stages(), {"error": result.get("error")})
    real_end = module._angelo_id_ownership_end

    def closes_then_says_false(token):   # As if something closed it just before the runner's own end.
        real_end(token)
        return False
    with qa.patch_attr(module, "_angelo_id_ownership_end", closes_then_says_false):
        job, result = qa.run(pose_program())
        if result.get("ready_to_commit"):
            job.cancel()
    token = module._angelo_id_ownership_begin()   # The span was released all the same.
    released = bool(token) and module._angelo_id_ownership_end(token)
    check("lost_span_at_end_refuses_the_call", qa.refused(result, "", "closed before the call ended")
          and no_stages() and released, {"error": result.get("error"), "released": released})
    owner = module._angelo_id_ownership_begin()
    opened = owner is not None and module._angelo_id_ownership_begin() is None   # Held while its owner lives.
    del owner   # Dropped without an end (an exception before the runner's try): the span closes with it.
    again = module._angelo_id_ownership_begin()
    check("a_dropped_owner_closes_its_span", opened and again is not None and module._angelo_id_ownership_end(again),
          {"opened": opened, "again": again is not None})


def callback_default_cases():
    cube = qa.objects()["Cube"]

    def caches_a_mesh(self, context):   # A property callback keeping an ID in Python only: never the stage's.
        if "QA Update Cache" not in bpy.data.meshes:
            bpy.data.meshes.new("QA Update Cache")
    bpy.types.Scene.qa_ownership_update = bpy.props.IntProperty(update=caches_a_mesh)

    def sets_the_property(self, context):
        context.scene.qa_ownership_update += 1
        return {'FINISHED'}
    try:
        with qa.stub("angelo.qa_update_callback", sets_the_property), qa.declared("body_pose", lambda item: item.update(
                operator="angelo.qa_update_callback", new_ids=("MESH",))):
            job, result = qa.run(pose_program())
            if result.get("ready_to_commit"):
                job.cancel()
    finally:
        del bpy.types.Scene.qa_ownership_update
    check("property_callback_ids_are_the_documents", document_refusal(result)
          and "QA Update Cache" in bpy.data.meshes and no_stages(),
          {"error": result.get("error"), "left": "QA Update Cache" in bpy.data.meshes})
    if "QA Update Cache" in bpy.data.meshes:
        bpy.data.meshes.remove(bpy.data.meshes["QA Update Cache"])

    helper = type("ANGELO_OT_qa_ownership_helper", (bpy.types.Operator,), {
        "bl_idname": "angelo.qa_ownership_helper", "bl_label": "QA helper",
        "execute": lambda self, context: bpy.data.meshes.new("QA Helper Mesh") and {'FINISHED'}})
    bpy.utils.register_class(helper)

    def calls_the_helper(self, context):
        return bpy.ops.angelo.qa_ownership_helper()
    try:
        with qa.stub("angelo.qa_calls_helper", calls_the_helper), qa.declared("body_pose", lambda item: item.update(
                operator="angelo.qa_calls_helper", new_ids=("MESH",))):
            job, result = qa.run(pose_program())
            if result.get("ready_to_commit"):
                job.cancel()
    finally:
        bpy.utils.unregister_class(helper)
    check("other_class_ids_are_the_documents", document_refusal(result)
          and "QA Helper Mesh" in bpy.data.meshes and no_stages() and cube.name in bpy.data.objects,
          {"error": result.get("error"), "left": "QA Helper Mesh" in bpy.data.meshes})
    if "QA Helper Mesh" in bpy.data.meshes:
        bpy.data.meshes.remove(bpy.data.meshes["QA Helper Mesh"])


def transitive_spare_cases():
    cube = qa.objects()["Cube"]
    linked = []

    def makes_a_textured_material(self, context):   # Two IDs, the material using the image: the stage's both.
        material = bpy.data.materials.new("QA Spared Material")
        material.use_nodes = True
        node = material.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = bpy.data.images.new("QA Spared Image", 4, 4)
        return {'FINISHED'}

    def suspend_after_a_late_link(original):
        def suspend_stage(stage, *args, **keywords):   # After the run's last claim: the document comes to use it.
            made = bpy.data.materials.get("QA Spared Material")
            if made is not None and not linked:
                cube.data.materials.append(made)
                linked.append(made.name)
            return original(stage, *args, **keywords)
        return suspend_stage
    with qa.stub("angelo.qa_textured", makes_a_textured_material), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_textured", new_ids=("MATERIAL", "IMAGE"))):
        job = qa.native.begin(qa.window, "angelo_scene_program", pose_program())
        backend = job.backend
        backend.suspend_stage = suspend_after_a_late_link(backend.suspend_stage)
        try:
            result = qa.settle(job)
        finally:
            del backend.suspend_stage   # The instance attribute only: the class's method again.
        job.cancel()
    material = bpy.data.materials.get("QA Spared Material")
    image = bpy.data.images.get("QA Spared Image")
    node_image = None
    if material is not None and material.node_tree is not None:
        node_image = next((node.image for node in material.node_tree.nodes if node.type == "TEX_IMAGE"), None)
    check("spared_material_keeps_its_image", bool(linked) and material is not None and image is not None
          and node_image == image and no_stages(),
          {"linked": linked, "material": material is not None, "image": image is not None,
           "node_image": getattr(node_image, "name", None), "status": result.get("status"), "error": result.get("error")})
    if material is not None:
        cube.data.materials.clear()
        bpy.data.materials.remove(material)
    if image is not None:
        bpy.data.images.remove(image)


def document_kept_cases():
    """A handler that runs inside the call (a stepped frame) and tries to open a file: refused while the call holds the
    document; the run goes on and its own ID is still claimed. (Undo from a handler cannot run in a background session
    at all, its poll fails; the undo refusal itself is the GTest AngeloIDOwnershipTest.undo_is_refused_in_a_span.)"""
    other = str(OUT / "qa-other.blend")
    bpy.data.libraries.write(other, set())   # Another file to open, the current one left as it is.
    tried = []

    def replaces(scene, depsgraph=None):
        if tried:
            return
        for name, call in (("open", lambda: bpy.ops.wm.open_mainfile(filepath=other)),
                           ("undo", lambda: bpy.ops.ed.undo())):
            try:
                tried.append((name, sorted(call())))
            except RuntimeError as error:
                tried.append((name, "refused" if "replace the open file" in str(error) else str(error)[:120]))

    def steps(self, context):
        bpy.data.meshes.new("QA Kept Orphan")
        context.scene.frame_set(context.scene.frame_current + 1)
        return {'FINISHED'}
    sentinel = qa.objects()["Cube"]
    bpy.app.handlers.frame_change_post.append(replaces)
    try:
        with qa.stub("angelo.qa_kept", steps), qa.declared("body_pose", lambda item: item.update(
                operator="angelo.qa_kept", new_ids=("MESH",))):
            job, result = qa.run(pose_program())
            ready = bool(result.get("ready_to_commit"))
            if ready:
                job.cancel()
    finally:
        bpy.app.handlers.frame_change_post.remove(replaces)
    opened = dict(tried).get("open")
    undone = dict(tried).get("undo")
    check("document_kept_while_a_call_runs", ready and opened == "refused"
          and undone is not None and undone != ["FINISHED"] and sentinel.name in bpy.data.objects
          and "QA Kept Orphan" not in bpy.data.meshes and no_stages(),
          {"tried": tried, "ready": ready, "error": result.get("error")})


def deleted_tracked_id_cases():
    """A tracked ID something deletes after the run (here, as the poll suspends the stage): the discard still
    finishes and removes the stage's other IDs."""
    deleted = []

    def makes_two(self, context):
        bpy.data.actions.new("QA Deleted Action")
        bpy.data.meshes.new("QA Survivor")
        return {'FINISHED'}

    def suspend_after_a_delete(original):
        def suspend_stage(stage, *args, **keywords):
            made = bpy.data.actions.get("QA Deleted Action")
            if made is not None and not deleted:
                bpy.data.actions.remove(made)
                deleted.append(True)
            return original(stage, *args, **keywords)
        return suspend_stage
    error = None
    with qa.stub("angelo.qa_two", makes_two), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_two", new_ids=("ACTION", "MESH"))):
        job = qa.native.begin(qa.window, "angelo_scene_program", pose_program())
        backend = job.backend
        backend.suspend_stage = suspend_after_a_delete(backend.suspend_stage)
        try:
            result = qa.settle(job)
        finally:
            del backend.suspend_stage
        try:
            job.cancel()
        except Exception as failure:   # noqa: BLE001  The discard must not fail on the deleted ID.
            error = "%s: %s" % (type(failure).__name__, failure)
    check("discard_after_a_tracked_id_was_deleted", bool(deleted) and error is None
          and "QA Survivor" not in bpy.data.meshes and no_stages(),
          {"deleted": deleted, "error": error, "left": "QA Survivor" in bpy.data.meshes,
           "status": result.get("status")})


SEAL_FAILS = r"""
import json
import bpy
from angelo_agent import wrapped_op_seal as seal
out = {}
def raises():
    raise RuntimeError("QA declarations unavailable")
seal._declarations = raises   # Read by ensure_sealed at call time.
from angelo_agent import headless_main, ui
try:
    headless_main._register(bpy, ui)   # A real worker's registration: it seals last.
    out["started"] = True
except BaseException as error:
    out["started"] = False
    out["error"] = "%s: %s" % (type(error).__name__, error)
out["sealed"] = seal.is_sealed()
try:
    seal.operator("angelo.pose_body")
    out["refused"] = None
except Exception as error:
    out["refused"] = getattr(error, "details", {}).get("reason")
print("ANGELO_OWNERSHIP_SEAL " + json.dumps(out), flush=True)
"""


def child_out(script):
    run = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "1",
                          "--python-expr", script], capture_output=True, text=True, timeout=600)
    line = next((line for line in run.stdout.splitlines() if line.startswith("ANGELO_OWNERSHIP_SEAL ")), None)
    out = json.loads(line.split(" ", 1)[1]) if line else {}
    return out, out or {"exit": run.returncode, "tail": (run.stdout + run.stderr).splitlines()[-8:]}


def seal_failure_cases():
    out, detail = child_out(SEAL_FAILS)
    check("seal_failure_refuses_only_wrapped_calls", out.get("started") is True and out.get("sealed") is False
          and out.get("refused") == "NOT_SEALED", detail)
    out, detail = child_out(registration.PARTIAL)   # The cases are in wrapped_op_registration_fixture.
    routes = ("fallback", "deferred")
    # Each rigging attempt leaves exactly what was registered before it (the first twist class, or nothing for the
    # late failure) and no menu row; each synthetic one leaves the state it found (nested: plus the inner success).
    rigging = all(out.get("%s_%s" % (route, name), {}).get("left") == (
        [] if name == "late" else ["ANGELO_OT_set_twist_limits"]) and out["%s_%s" % (route, name)]["menu"] == []
        for route in routes for name in ("late", "early", "none"))
    synthetic = all(out.get(route + "_synthetic") == registration.SYNTHETIC
                    and out.get(route + "_nested") == registration.NESTED
                    and out.get(route + "_inner_rollback") == registration.SYNTHETIC for route in routes)
    check("partial_registration_rolled_back", rigging and synthetic and out.get("install_failed") is True
          and out.get("sealed_failed") is False and out.get("sealed_after_fresh") is True, detail)


def main():
    try:
        qa.rig("Live")
        bpy.ops.mesh.primitive_cube_add(location=(-3, 0, 1))
        bpy.context.view_layer.update()
        bpy.ops.ed.undo_push(message="Wrapped op ownership QA scene")
        qa.queries.invalidate()
        for case in (agent_code_cases, foreign_close_cases, callback_default_cases, transitive_spare_cases,
                     document_kept_cases, deleted_tracked_id_cases, seal_failure_cases):
            try:
                case()
            except Exception:
                state.setdefault("errors", {})[case.__name__] = traceback.format_exc()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values()) and not state.get("errors")
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_WRAPPED_OP_OWNERSHIP", json.dumps(
        {"success": state["success"], "count": len(state["checks"]),
         "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
