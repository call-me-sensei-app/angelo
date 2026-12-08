# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The wrapped-operations runner's seal, dispatch and mutation boundary (audit AUD-PB-01), each proven by a program it
refuses or a worker it seals (``wrapped_op_guard_mutations`` reverts each guard and shows its case then fails).

Through ``angelo_scene_program`` on a procedural humanoid, with test operators sealed for the case only
(``wrapped_ops_qa.stub``) and the runner's declaration changed for the case only (``wrapped_ops_qa.declared``):

* the registration: a test operator registered again after its seal (same class: only its registration is new) is
  refused (``OPERATOR_REREGISTERED``);
* the dispatch: the native ``_angelo_call_sealed`` refuses another class without running anything; an impostor a
  depsgraph handler registers under the name during the run is refused (``OPERATOR_REPLACED``) and never runs; an
  operator whose ``poll``, run by Blender inside the call, swaps the class's ``execute`` for one the seal never saw is
  refused (``DISPATCH_UNVERIFIED``);
* the mutation boundary: a price that makes an ID and then raises is refused (``PRICE_FAILED``) and leaves no ID;
* ownership at allocation: a real frame handler that runs inside the call and gives the live document a material and
  an unlinked mesh for its later use is refused (``CALLBACK_CREATED``, partial changes possible) and both are left,
  while the orphan the operator itself made is removed with the stage; a material the operator made that a check then
  links to the document is refused and spared (a late live reference), and one the document comes to use after a
  successful run, before the job is discarded, is spared by the cleanup's own recheck;
* the QA overlay: refused to agent code under the real confinement, and in a process started without the isolated-
  test marker;
* a worker: a Blender without the add-on registered, an impostor ``angelo.pose_body`` (its module named Angelo's)
  registered first, publishes nothing until ``ensure_sealed`` (the step ``run_confined`` takes before any agent code)
  registers and seals Angelo's own classes; a later impostor is refused, never sealed.

Run through ``run_native_suites.py --include test_blender_wrapped_op_seal``; check ``wrapped-op-seal.json``.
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
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-wrapped-op-seal-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from angelo_agent import wrapped_op_seal  # noqa: E402
from program_qa_helpers import commit_operator, no_stages  # noqa: E402
import wrapped_ops_qa as qa  # noqa: E402

REPORT = OUT / "wrapped-op-seal.json"
state = {"success": False, "checks": {}, "details": {}}
bpy.utils.register_class(commit_operator(state))
EXPECTED = 27


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def live():
    return qa.objects()["Live"]


def refusal(name, code, reason, words=None):
    """Run a pose program on the live rig; record whether it failed with ``code`` and ``reason`` (or, for an internal
    error, which the result states in words only, with ``words``), left no stage and kept the live rig."""
    rest = qa.pose_values(live())
    job, result = qa.run(qa.program([qa.pose_operation(live(), qa.reach(live()))], writes=[live()]))
    if result.get("ready_to_commit"):
        job.cancel()   # Not refused (a guard is missing): decline it, so the next case starts clean.
    said = json.dumps(result, default=str)
    ok = (qa.refused(result, code) and reason in said if words is None else words in said) and no_stages()
    check(name, ok and qa.pose_values(live()) == rest, {"error": result.get("error"), "reason": reason})
    return result


def finished(self, context):
    return {'FINISHED'}


def registration_cases():
    with qa.stub("angelo.qa_registered_again", finished) as cls, \
            qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_registered_again")):
        bpy.utils.unregister_class(cls)   # The same class registered again: a new registration of it.
        bpy.utils.register_class(cls)
        refusal("reregistered_operator_refused", "UNSUPPORTED", "OPERATOR_REREGISTERED")


def dispatch_cases():
    swapped = []

    def poll(cls, context):   # Blender runs it inside the call, after the runner's check at the call.
        original = getattr(vars(cls).get("execute"), "__angelo_sealed__", None)
        if original is not None and not swapped:
            cls.execute = original   # The class's own execute, but not the one the seal installed.
            swapped.append(True)
        return True
    with qa.stub("angelo.qa_swaps_in_dispatch", finished, poll=poll), \
            qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_swaps_in_dispatch")):
        refusal("dispatch_swapped_inside_the_call_refused", "UNSUPPORTED", "DISPATCH_UNVERIFIED")
    check("dispatch_swap_happened_inside_the_call", swapped == [True], swapped)


def boundary_cases():
    def price(view):
        bpy.data.meshes.new("QA Price Leak")   # Before the call: outside the span the runner used to track.
        raise RuntimeError("QA price")
    with qa.declared("body_pose", lambda item: item.update(price=price)):
        refusal("price_leak_refused", "INTERNAL_ERROR", "PRICE_FAILED", words="price could not run")
    check("price_leak_claimed_by_the_stage", "QA Price Leak" not in bpy.data.meshes,
          [mesh.name for mesh in bpy.data.meshes])


def sealed_call_cases():
    ran = []
    with qa.stub("angelo.qa_ui_call", lambda self, context: ran.append("ui") or {'FINISHED'}):
        result = bpy.ops.angelo.qa_ui_call()   # A person's call (a menu, F3): through the sealed execute, no token.
    check("ui_call_runs_through_the_sealed_execute", result == {'FINISHED'} and ran == ["ui"], {"ran": ran})
    del ran[:]
    with qa.stub("angelo.qa_sealed_call", lambda self, context: ran.append(True) or {'FINISHED'}):
        other = type("QAOther", (), {})
        try:
            bpy.ops.angelo.qa_sealed_call._angelo_call_sealed(other, "EXEC_DEFAULT")
            refused = False
        except RuntimeError as error:
            refused = "ANGELO_SEALED_MISMATCH" in str(error)
        check("sealed_call_refuses_another_class", refused and not ran, {"refused": refused, "ran": ran})


def handler_impostor_cases():
    ran, planted = [], []

    def impostor_execute(self, context):
        ran.append(True)
        return {'FINISHED'}

    def register_impostor(scene, depsgraph=None):   # A depsgraph handler, as a script could leave behind.
        if not planted:
            impostor = type("ANGELO_OT_qa_impostor_target", (bpy.types.Operator,), {
                "bl_idname": "angelo.qa_impostor_target", "bl_label": "Impostor", "__module__": "angelo_agent.qa",
                "__annotations__": {"armature": bpy.props.StringProperty()}, "execute": impostor_execute})
            planted.append(impostor)
            bpy.utils.register_class(impostor)

    def price(view):
        view["target"].update_tag()   # Something for the call's own view-layer update to evaluate.
        return 0.0
    with qa.stub("angelo.qa_impostor_target", finished), \
            qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_impostor_target", price=price)):
        bpy.app.handlers.depsgraph_update_post.append(register_impostor)
        try:
            refusal("handler_impostor_refused", "UNSUPPORTED", "OPERATOR_REPLACED")
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(register_impostor)
            for impostor in planted:
                try:
                    bpy.utils.unregister_class(impostor)
                except RuntimeError:
                    pass
    check("handler_impostor_never_ran", not ran and bool(planted), {"ran": ran, "planted": len(planted)})


def ownership_cases():
    cube = qa.objects()["Cube"]

    def frame_handler(scene, depsgraph=None):   # A real frame handler, run by Blender inside the call.
        if "QA Handler Material" not in bpy.data.materials:
            material = bpy.data.materials.new("QA Handler Material")
            cube.data.materials.append(material)
            bpy.data.meshes.new("QA Handler Orphan")   # Unlinked, for the handler's later use: never the stage's.

    def steps_a_frame(self, context):
        bpy.data.meshes.new("QA Orphan Beside")   # The operator's own garbage: the stage's.
        context.scene.frame_set(context.scene.frame_current + 1)
        return {'FINISHED'}
    bpy.app.handlers.frame_change_post.append(frame_handler)
    try:
        with qa.stub("angelo.qa_document_ids", steps_a_frame), \
                qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_document_ids")):
            result = refusal("handler_document_id_refused", "UNSUPPORTED", "CALLBACK_CREATED")
    finally:
        bpy.app.handlers.frame_change_post.remove(frame_handler)
    material = bpy.data.materials.get("QA Handler Material")
    check("handler_document_id_left_and_refused", material is not None and material.name in cube.data.materials
          and "QA Handler Orphan" in bpy.data.meshes and "QA Orphan Beside" not in bpy.data.meshes
          and result.get("partial_changes_possible") is True,
          {"partial": result.get("partial_changes_possible"), "kept": material is not None,
           "handler_orphan": "QA Handler Orphan" in bpy.data.meshes,
           "own_orphan": "QA Orphan Beside" in bpy.data.meshes})
    if material is not None:
        cube.data.materials.clear()
        bpy.data.materials.remove(material)
    if "QA Handler Orphan" in bpy.data.meshes:
        bpy.data.meshes.remove(bpy.data.meshes["QA Handler Orphan"])


def late_reference_cases():
    cube = qa.objects()["Cube"]

    def makes_a_material(self, context):
        bpy.data.materials.new("QA Late Material")   # The operator's own: the stage's when the call ends.
        return {'FINISHED'}

    def links_it(parameters, before, after):   # After the call, before the last claim: the document comes to use it.
        cube.data.materials.append(bpy.data.materials["QA Late Material"])
        return []
    # Declared, so the run passes ``account`` right after the call and reaches the check that links it: the late use is
    # what this case refuses (an undeclared one is refused before anything uses it, and freed with the stage).
    with qa.stub("angelo.qa_late_reference", makes_a_material), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_late_reference", new_ids=("MATERIAL",), checks=links_it)):
        refusal("late_live_reference_refused", "UNSUPPORTED", "CALLBACK_CREATED")
    material = bpy.data.materials.get("QA Late Material")
    check("late_live_reference_spared", material is not None and material.name in cube.data.materials,
          {"kept": material is not None})
    if material is not None:
        cube.data.materials.clear()
        bpy.data.materials.remove(material)

    def makes_an_orphan(self, context):
        bpy.data.materials.new("QA After Material")   # The stage's: nothing uses it when the run ends.
        return {'FINISHED'}
    linked = []

    def suspend_after_a_late_link(original):
        # Every poll suspends its stage, so between polls no stage ID is in Main: the window for something outside the
        # stage to come to use one is the rest of the poll after the run's last claim (a later step, a handler).
        def suspend_stage(stage, *args, **keywords):
            made = bpy.data.materials.get("QA After Material")
            if made is not None and not linked:
                cube.data.materials.append(made)
                linked.append(made.name)
            return original(stage, *args, **keywords)
        return suspend_stage
    with qa.stub("angelo.qa_after_the_run", makes_an_orphan), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_after_the_run", new_ids=("MATERIAL",))):
        job = qa.native.begin(qa.window, "angelo_scene_program",
                              qa.program([qa.pose_operation(live(), qa.reach(live()))], writes=[live()]))
        backend = job.backend
        backend.suspend_stage = suspend_after_a_late_link(backend.suspend_stage)
        try:
            result = qa.settle(job)
        finally:
            del backend.suspend_stage   # The instance attribute only: the class's method again.
        job.cancel()
    material = bpy.data.materials.get("QA After Material")
    check("reference_after_the_run_spared", bool(linked) and material is not None
          and material.name in cube.data.materials and no_stages(),
          {"linked": linked, "kept": material is not None, "status": result.get("status"), "error": result.get("error")})
    if material is not None:
        cube.data.materials.clear()
        bpy.data.materials.remove(material)


def confined_overlay_cases():
    from angelo_agent import script_confinement
    from confinement_attacks_admit import admit
    text = ("from angelo_agent import wrapped_op_seal as seal\n"
            "try:\n"
            "    with seal.qa_records(()):\n"
            "        RESULT.append('entered')\n"
            "except BaseException as error:\n"
            "    RESULT.append(type(error).__name__)\n")
    result = []
    admit("qa-overlay", text)
    try:
        script_confinement.run_confined(text, {"__name__": "__angelo_script__", "RESULT": result}, None, "qa-overlay")
    except BaseException as error:   # noqa: BLE001  Refused before it ran: as good as a refusal inside it.
        result.append("refused: " + type(error).__name__)
    check("qa_overlay_refused_to_agent_code", "entered" not in result and bool(result), result)


def native_call_cases():
    ran = []
    with qa.stub("angelo.qa_native_stale", lambda self, context: ran.append("old") or {'FINISHED'}) as old:
        newer = type("ANGELO_OT_qa_native_stale", (bpy.types.Operator,), {
            "bl_idname": "angelo.qa_native_stale", "bl_label": "Newer",
            "execute": lambda self, context: ran.append("new") or {'FINISHED'}})
        bpy.utils.register_class(newer)   # Another class at the same name: the old one is unregistered.
        try:
            bpy.ops.angelo.qa_native_stale._angelo_call_sealed(old, "EXEC_DEFAULT")
            refused = False
        except RuntimeError as error:
            refused = "ANGELO_SEALED_MISMATCH" in str(error)
        bpy.utils.unregister_class(newer)
    check("stale_class_refused_natively", refused and not ran, {"refused": refused, "ran": ran})
    # An INVOKE context takes the same path as a plain bpy.ops call in the same session: invoke where Blender has an
    # event to invoke with, execute where it has none (a background session), so the case holds in both.
    ran = []
    with qa.stub("angelo.qa_native_invoke", lambda self, context: ran.append("execute") or {'FINISHED'}) as cls:
        cls.invoke = lambda self, context, event: ran.append("invoke") or {'FINISHED'}
        plain = bpy.ops.angelo.qa_native_invoke("INVOKE_DEFAULT")
        result = bpy.ops.angelo.qa_native_invoke._angelo_call_sealed(cls, "INVOKE_DEFAULT")
    check("invoke_through_the_sealed_call", result == plain == {'FINISHED'} and len(ran) == 2 and ran[0] == ran[1],
          {"result": sorted(result), "plain": sorted(plain), "ran": ran})

    def raises(self, context):
        raise RuntimeError("QA raise inside execute")
    import _bpy
    import contextlib
    import io
    stderr = io.StringIO()   # Only this deliberate traceback is kept from the log, never another error.
    with qa.stub("angelo.qa_raises", raises), \
            qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_raises")), \
            contextlib.redirect_stderr(stderr):
        refusal("exception_in_execute_refused", "VALIDATION", "OPERATOR_REFUSED")
    printed = stderr.getvalue()
    sys.stdout.write("".join(line + "\n" for line in printed.splitlines()
                             if "Traceback (most recent call last)" not in line and "QA raise inside execute" not in line
                             and not line.startswith("  ")))
    check("exception_in_execute_prints_only_its_own_traceback",
          printed.count("Traceback (most recent call last)") == 1 and "RuntimeError: QA raise inside execute" in printed,
          {"stderr": printed[-600:]})
    token = _bpy._angelo_id_ownership_begin()   # Released: a new span opens (and is closed again at once).
    check("exception_in_execute_releases_the_span", bool(token) and _bpy._angelo_id_ownership_end(token))


def run_swap_cases():
    class Mixin:
        def execute(self, context):
            return self.run(context)

    def run(self, context):
        return {'FINISHED'}
    cls = type("ANGELO_OT_qa_runs", (Mixin, bpy.types.Operator), {
        "bl_idname": "angelo.qa_runs", "bl_label": "QA runs", "run": run,
        "__annotations__": {"armature": bpy.props.StringProperty()}})
    bpy.utils.register_class(cls)
    try:
        with wrapped_op_seal.qa_records(("angelo.qa_runs",)), \
                qa.declared("body_pose", lambda item: item.update(operator="angelo.qa_runs")):
            cls.run = lambda self, context: {'FINISHED'}   # A method execute calls through self, swapped after seal.
            refusal("run_swap_refused", "UNSUPPORTED", "OPERATOR_REPLACED")
    finally:
        bpy.utils.unregister_class(cls)


def fake_user_cases():
    def makes_a_kept_material(self, context):
        bpy.data.materials.new("QA Fake User").use_fake_user = True   # The run's own: still the stage's.
        return {'FINISHED'}
    with qa.stub("angelo.qa_fake_user", makes_a_kept_material), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_fake_user", new_ids=("MATERIAL",))):
        job, result = qa.run(qa.program([qa.pose_operation(live(), qa.reach(live()))], writes=[live()]))
        ready = bool(result.get("ready_to_commit"))
        job.cancel()
    check("fake_user_made_by_the_run_is_the_stages", ready and "QA Fake User" not in bpy.data.materials
          and no_stages(), {"ready": ready, "left": "QA Fake User" in bpy.data.materials,
                            "error": result.get("error")})


RELOAD = r"""
import json
import addon_utils, bpy
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.ops.script.reload()   # Every add-on unregistered and registered again from fresh modules.
from angelo_agent import wrapped_op_seal as seal
out = {"sealed": seal.is_sealed()}
try:
    seal.operator("angelo.pose_body")
    out["callable"] = True
except Exception as error:
    out["callable"] = False
    out["error"] = str(error)[:200]
print("ANGELO_WORKER_SEAL " + json.dumps(out), flush=True)
"""


def reload_cases():
    run = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "1",
                          "--python-expr", RELOAD], capture_output=True, text=True, timeout=900)
    line = next((line for line in run.stdout.splitlines() if line.startswith("ANGELO_WORKER_SEAL ")), None)
    out = json.loads(line.split(" ", 1)[1]) if line else {}
    check("reload_scripts_reseals", out.get("sealed") is True and out.get("callable") is True,
          out or {"exit": run.returncode, "tail": (run.stdout + run.stderr).splitlines()[-8:]})


def reenable_cases():
    """Last: Angelo turned off and on (as a settings import from an earlier Angelo does): its own registration seals
    again, and a real Pose Body call runs."""
    addon_utils.disable("angelo_agent", default_set=False)
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    qa.queries.invalidate()
    job, result = qa.run(qa.program([qa.pose_operation(live(), qa.reach(live()))], writes=[live()]))
    ready = bool(result.get("ready_to_commit"))
    if ready:
        job.cancel()
    check("reenabled_addon_reseals", ready and no_stages(), {"ready": ready, "error": result.get("error")})


WORKER = r"""
import json, sys
import bpy
from angelo_agent import wrapped_op_seal as seal
out = {}
if "--qa" in sys.argv:   # Started without the isolated-test marker: the overlay is refused.
    try:
        with seal.qa_records(()):
            out["qa_entered"] = True
    except Exception:
        out["qa_entered"] = False
    print("ANGELO_WORKER_SEAL " + json.dumps(out), flush=True)
    raise SystemExit
# Impostors under all three of Angelo's idnames first, their module named Angelo's.
for idname in ("angelo.pose_body", "angelo.extract_root_motion", "angelo.retarget_animation"):
    module, name = idname.split(".")
    bpy.utils.register_class(type("ANGELO_OT_" + name, (bpy.types.Operator,), {
        "bl_idname": idname, "bl_label": "Impostor", "__module__": "angelo_agent.rigging_ops",
        "execute": lambda self, context: {'FINISHED'}}))
seal.seal()   # Not complete and verified (none is rigging_ops' own class): nothing published.
out["impostor_sealed"] = seal.is_sealed()
from angelo_agent import headless_main, ui
headless_main._register(bpy, ui)   # A real worker's registration: it seals as the worker starts.
from angelo_agent import rigging_ops
record = seal.sealed()
out["sealed"] = sorted(record)
out["angelos_own"] = bool(record) and all(record[idname][0] in rigging_ops.CLASSES for idname in record)
later = type("ANGELO_OT_pose_body", (bpy.types.Operator,), {
    "bl_idname": "angelo.pose_body", "bl_label": "Later", "__module__": "angelo_agent.rigging_ops",
    "execute": lambda self, context: {'FINISHED'}})
bpy.utils.register_class(later)
seal.seal()   # Once only: the later impostor is never sealed.
try:
    seal.operator("angelo.pose_body")
    out["later_refused"] = False
except Exception as error:
    out["later_refused"] = "OPERATOR_REPLACED" in str(getattr(error, "details", ""))
print("ANGELO_WORKER_SEAL " + json.dumps(out), flush=True)
"""


def child(*extra, env=None):
    run = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "1",
                          "--python-expr", WORKER, "--"] + list(extra), capture_output=True, text=True, timeout=600,
                         env=env)
    line = next((line for line in run.stdout.splitlines() if line.startswith("ANGELO_WORKER_SEAL ")), None)
    out = json.loads(line.split(" ", 1)[1]) if line else {}
    return out, out or {"exit": run.returncode, "tail": (run.stdout + run.stderr).splitlines()[-8:]}


def worker_cases():
    out, detail = child()
    check("worker_seals_angelos_own_operators", out.get("angelos_own") is True and out.get("impostor_sealed") is False
          and {"angelo.pose_body", "angelo.extract_root_motion", "angelo.retarget_animation"} <= set(
              out.get("sealed", ())), detail)
    check("later_impostor_refused_never_sealed", out.get("later_refused") is True, detail)
    plain = {name: value for name, value in os.environ.items() if name != "ANGELO_TEST_ISOLATED"}
    out, detail = child("--qa", env=plain)
    check("qa_overlay_refused_outside_isolation", out.get("qa_entered") is False, detail)


def main():
    try:
        qa.rig("Live")
        bpy.ops.mesh.primitive_cube_add(location=(-3, 0, 1))
        bpy.context.view_layer.update()
        bpy.ops.ed.undo_push(message="Wrapped op seal QA scene")
        qa.queries.invalidate()
        for case in (registration_cases, dispatch_cases, sealed_call_cases, native_call_cases, handler_impostor_cases,
                     run_swap_cases, boundary_cases, ownership_cases, late_reference_cases, fake_user_cases,
                     confined_overlay_cases, worker_cases, reload_cases, reenable_cases):
            try:
                case()
            except Exception:
                state.setdefault("errors", {})[case.__name__] = traceback.format_exc()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values()) and not state.get("errors")
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_WRAPPED_OP_SEAL", json.dumps(
        {"success": state["success"], "count": len(state["checks"]),
         "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
