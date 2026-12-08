# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ownership span's owner, its read and the stage's teardown, in the cases Codex r7 of AUD-PB-01 named
(``wrapped_op_guard_mutations`` reverts each Python guard and shows its case then fails):

* the read refuses (``ANGELO_JOURNAL_CHANGED``) when a data-block leaves the document while its wrappers are made,
  between two wrappers and after the last one (a ``probe`` stands for the Python a wrapper can run);
* an owner whose last reference dies on another thread still closes its span (the main thread ends it the next time
  the gate asks or a span opens), and a stale owner never closes a newer span;
* a created object the document comes to use keeps the staged data it shares (spared with it), and a teardown whose
  recheck cannot run keeps every stage ID and finishes;
* a call that runs past its margin but inside the deadline's slack is not refused;
* (Codex r8) a teardown whose recheck or inventory fails keeps every stage ID and the job says so; a driver in the
  document that targets a staged shape-key block keeps the block's owner mesh; a call that gives the Action it made
  to a document object and does not finish is refused with partial changes possible.

Run through ``run_native_suites.py --include test_blender_wrapped_op_span``; check ``wrapped-op-span.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-wrapped-op-span-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
import _bpy  # noqa: E402
from angelo_agent import program_cleanup, wrapped_op_budget, wrapped_op_cost, wrapped_op_guards, wrapped_op_runner  # noqa: E402
from program_qa_helpers import commit_operator, no_stages  # noqa: E402
import wrapped_ops_qa as qa  # noqa: E402

REPORT = OUT / "wrapped-op-span.json"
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


def read_changed(remove_after, allocate=False):
    """Read a span whose two new meshes make two wrappers; the probe removes a pre-existing mesh (or, ``allocate``,
    makes one) after wrapper ``remove_after`` (1: before the second is made; 2: after the last). The words the read
    raised, or None."""
    before = bpy.data.meshes.new("QA Before")
    owner = _bpy._angelo_id_ownership_begin()
    made = [bpy.data.meshes.new("QA Made %d" % index) for index in range(2)]
    calls = []

    def probe():
        calls.append(True)
        if len(calls) == remove_after and allocate:
            made.append(bpy.data.meshes.new("QA During"))
        elif len(calls) == remove_after and "QA Before" in bpy.data.meshes:
            bpy.data.meshes.remove(bpy.data.meshes["QA Before"])
    try:
        _bpy._angelo_id_ownership_read(owner, probe)
        words = None
    except RuntimeError as error:
        words = str(error)
    finally:
        _bpy._angelo_id_ownership_end(owner)
        for mesh in made:
            bpy.data.meshes.remove(mesh)
        if "QA Before" in bpy.data.meshes:   # ``before`` is gone once the probe removed it.
            bpy.data.meshes.remove(bpy.data.meshes["QA Before"])
    return words


def journal_cases():
    between, last = read_changed(1), read_changed(2)
    check("journal_changed_between_wrappers", between is not None and "ANGELO_JOURNAL_CHANGED" in between, between)
    check("journal_changed_after_the_last_wrapper", last is not None and "ANGELO_JOURNAL_CHANGED" in last, last)
    allocated = read_changed(1, allocate=True)   # A wrapper's Python makes an ID: what was read would omit it.
    check("journal_changed_when_a_wrapper_allocates", allocated is not None and "ANGELO_JOURNAL_CHANGED" in allocated,
          allocated)


def owner_cases():
    held = [_bpy._angelo_id_ownership_begin()]
    worker = threading.Thread(target=lambda: (time.sleep(0.05), held.clear()))
    worker.start()   # The worker holds the last reference once this frame lets go of nothing but the list.
    worker.join()
    released = _bpy._angelo_document_replacement_refusal() is None   # The gate asks, the main thread ends the span.
    again = _bpy._angelo_id_ownership_begin()
    check("owner_dropped_on_another_thread_closes_its_span", released and again is not None
          and _bpy._angelo_id_ownership_end(again), {"released": released})
    old = _bpy._angelo_id_ownership_begin()
    _bpy._angelo_id_ownership_end(old)
    new = _bpy._angelo_id_ownership_begin()
    del old   # A stale owner's destructor: its token is not the open span's.
    still = _bpy._angelo_id_ownership_read(new) is not None
    check("stale_owner_never_closes_a_newer_span", still and _bpy._angelo_id_ownership_end(new), {"still": still})


def spare_cases():
    """Both ways a poll suspends a stage (native detach, and the bundle with its Python recheck when memory staging is
    off) keep a created object the document came to use after the run's last claim, with the staged data it uses."""
    document_scene = qa.window.scene
    rows = {}

    def makes_a_sharer(self, context):   # A new object over the staged rig's data: the stage's own copy.
        obj = bpy.data.objects.new("QA Sharer", context.scene.objects[self.armature].data)
        context.scene.collection.objects.link(obj)
        return {'FINISHED'}

    def suspend_after_a_late_link(original, linked):
        def suspend_stage(stage, *args, **keywords):   # After the run's last claim: the document comes to use it.
            made = bpy.data.objects.get("QA Sharer")
            if made is not None and not linked:
                document_scene.collection.objects.link(made)
                linked.append(made.name)
            return original(stage, *args, **keywords)
        return suspend_stage
    for memory in (True, False):
        linked = []
        with qa.stub("angelo.qa_sharer", makes_a_sharer), qa.declared("body_pose", lambda item: item.update(
                operator="angelo.qa_sharer", creates=frozenset({"object"}), checks=lambda *args: [])):
            job = qa.native.begin(qa.window, "angelo_scene_program", pose_program())
            backend = job.backend
            backend.suspend_stage = suspend_after_a_late_link(backend.suspend_stage, linked)
            try:
                with qa.patch_attr(backend, "memory_staging", memory):
                    result = qa.settle(job)
            finally:
                del backend.suspend_stage
            job.cancel()
        sharer = bpy.data.objects.get("QA Sharer")
        data = getattr(sharer, "data", None)
        rows["memory" if memory else "bundle"] = {
            "ok": bool(linked) and sharer is not None and data is not None and no_stages(), "linked": linked,
            "data": getattr(data, "name", None), "error": result.get("error")}
        if sharer is not None:
            bpy.data.objects.remove(sharer)
        if data is not None and data.users == 0:
            bpy.data.armatures.remove(data)
    check("spared_object_keeps_its_staged_data", all(row["ok"] for row in rows.values()), rows)


def failing_teardown(patched):
    """A run (bundle suspension: memory staging off) whose teardown cannot recheck, ``patched`` failing it for the
    job's whole life: ``(passed, detail)``, passed when EVERY stage ID stays and the job reports the residue."""
    real_identities = program_cleanup.cleanup_identities
    captured = {}

    def makes_a_mesh(self, context):
        bpy.data.meshes.new("QA Unproven")
        return {'FINISHED'}
    error = None
    with qa.stub("angelo.qa_unproven", makes_a_mesh), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_unproven", new_ids=("MESH",))), patched:
        job = qa.native.begin(qa.window, "angelo_scene_program", pose_program())
        real_remove = job.backend._remove_stage_ids

        def observe_remove(stage, keep):
            if not captured and "QA Unproven" in bpy.data.meshes:
                ids = list(stage.owned_ids) + (list(stage.context.created_ids) if stage.context else [])
                captured.update(real_identities(ids))
            return real_remove(stage, keep)
        job.backend._remove_stage_ids = observe_remove
        try:
            with qa.patch_attr(job.backend, "memory_staging", False):
                result = qa.settle(job)
            settled = sorted(mesh.name for mesh in bpy.data.meshes if mesh.name.startswith("QA"))
            job.cancel()
            result = job.result or result
        except Exception as failure:   # noqa: BLE001  The teardown must finish.
            result, error = {}, "%s: %s" % (type(failure).__name__, failure)
        finally:
            del job.backend._remove_stage_ids
    live_after = program_cleanup._owned_cleanup_ids(captured) if captured else {}
    all_kept = bool(captured) and set(live_after) == set(captured)
    made = [mesh for mesh in bpy.data.meshes if mesh.name.startswith("QA Unproven")]
    names, kept = [mesh.name for mesh in made], bool(made)
    words = " ".join(str(result.get(key) or "") for key in ("error", "cleanup_error", "message"))
    for mesh in made:
        bpy.data.meshes.remove(mesh)
    scenes = [scene.name for scene in bpy.data.scenes]
    for scene in [scene for scene in bpy.data.scenes if scene.name.startswith("__angelo_stage")]:
        bpy.data.scenes.remove(scene)   # What the unproven teardown kept (stated limit): the next case starts clean.
    bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=False, do_recursive=True)
    held = any(name.startswith("__angelo_stage") for name in scenes)   # Everything kept: the stage's scene too.
    return (error is None and kept and held and all_kept and "scene_changed" not in result
            and result.get("error_code") == "CLEANUP_FAILED" and bool(result.get("cleanup_error"))
            and result.get("partial_changes_possible") is True and "left in the file" in words,
            {"error": error, "kept": names, "captured_count": len(captured), "live_after_count": len(live_after),
             "all_kept": all_kept, "code": result.get("error_code"), "words": words[:300],
             "partial": result.get("partial_changes_possible"), "scene_changed": result.get("scene_changed"),
             "scenes": scenes, "settled": settled})


def unproven_cases():
    """Last (a kept stage leaves its IDs in Main): Blender's answer fails, then the stage's inventory fails."""
    real_side = wrapped_op_guards.document_side

    def side_fails_at_teardown(candidates, inside, document=()):   # The claim passes a function, the teardown a set.
        if not callable(inside):
            raise RuntimeError("QA recheck unavailable")
        return real_side(candidates, inside, document)
    check("unproven_recheck_keeps_every_stage_id",
          *failing_teardown(qa.patch_attr(wrapped_op_guards, "document_side", side_fails_at_teardown)))
    real_identities = program_cleanup.cleanup_identities

    def inventory_fails(ids, *previous):   # The teardown's inventory passes the earlier capture; a removal does not.
        if previous and "QA Unproven" in bpy.data.meshes:   # Once the call made its mesh (earlier polls unharmed).
            raise RuntimeError("QA inventory unavailable")
        return real_identities(ids)
    check("unproven_inventory_keeps_and_reports",
          *failing_teardown(qa.patch_attr(program_cleanup, "cleanup_identities", inventory_fails)))


def shape_key_cases():
    """A driver in the document targets a staged shape-key block after the run's last claim: the teardown keeps the
    block's owner mesh too (deleting the mesh would delete it), and the cancel names what was kept (Codex r8)."""
    document_scene = qa.window.scene
    holder = next(obj for obj in document_scene.objects if obj.type == "MESH")
    linked = []

    def makes_a_keyed_mesh(self, context):
        mesh = bpy.data.meshes.new("QA Keyed")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])   # Shape keys need vertices.
        obj = bpy.data.objects.new("QA Keyed", mesh)
        context.scene.collection.objects.link(obj)
        obj.shape_key_add(name="Basis")
        obj.shape_key_add(name="Smile")
        return {'FINISHED'}

    def drive_after_the_last_claim(original):
        def suspend_stage(stage, *args, **keywords):
            mesh = bpy.data.meshes.get("QA Keyed")
            if mesh is not None and mesh.shape_keys is not None and not linked:
                curve = holder.driver_add("location", 2)
                variable = curve.driver.variables.new()
                variable.targets[0].id_type = 'KEY'
                variable.targets[0].id = mesh.shape_keys
                variable.targets[0].data_path = 'key_blocks["Smile"].value'
                linked.append(mesh.shape_keys.name)
            return original(stage, *args, **keywords)
        return suspend_stage
    with qa.stub("angelo.qa_keyed", makes_a_keyed_mesh), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_keyed", creates=frozenset({"object"}), new_ids=("MESH", "KEY"),
            checks=lambda *args: [])):
        job = qa.native.begin(qa.window, "angelo_scene_program", pose_program())
        backend = job.backend
        backend.suspend_stage = drive_after_the_last_claim(backend.suspend_stage)
        try:
            with qa.patch_attr(backend, "memory_staging", False):
                settled = qa.settle(job)
        finally:
            del backend.suspend_stage
        result = job.cancel()
    curve = holder.animation_data.drivers.find("location", index=2) if holder.animation_data else None
    target = curve.driver.variables[0].targets[0].id if curve and curve.driver.variables else None
    mesh = bpy.data.meshes.get("QA Keyed")
    check("shape_key_target_keeps_its_owner", bool(linked) and target is not None and mesh is not None
          and mesh.shape_keys == target and result.get("partial_changes_possible") is True
          and "MESH QA Keyed" in (result.get("document_kept") or ()),
          {"linked": linked, "target": getattr(target, "name", None), "mesh": getattr(mesh, "name", None),
           "kept": result.get("document_kept"), "partial": result.get("partial_changes_possible"),
           "run": settled.get("error"), "meshes": sorted(m.name for m in bpy.data.meshes if m.name.startswith("QA"))})
    if holder.animation_data:
        holder.animation_data_clear()
    if mesh is not None:
        bpy.data.meshes.remove(mesh)


def adoption_cases():
    """The call gives the Action it makes to a document object, then does not finish: the refusal says partial changes
    are possible, the refusal's claim untracks the Action BEFORE teardown runs, and the Action stays (Codex r8/r10)."""
    holder = next(obj for obj in qa.window.scene.objects if obj.type == "MESH")
    tracked_at_teardown = []

    def adopts_then_cancels(self, context):
        action = bpy.data.actions.new("QA Adopted")
        holder.animation_data_create().action = action
        return {'CANCELLED'}
    with qa.stub("angelo.qa_adopts", adopts_then_cancels), qa.declared("body_pose", lambda item: item.update(
            operator="angelo.qa_adopts", new_ids=("ACTION",))):
        job = qa.native.begin(qa.window, "angelo_scene_program", pose_program())
        real_discard = job.backend.discard

        def observe_discard(stage):
            action_now = bpy.data.actions.get("QA Adopted")
            context = getattr(stage, "context", None)
            ids = (list(getattr(stage, "owned_ids", ()))
                   + (list(context.owned_ids) + list(context.created_ids) if context is not None else []))
            tracked_at_teardown.append(action_now in ids if action_now is not None else None)
            return real_discard(stage)
        job.backend.discard = observe_discard
        try:
            result = qa.settle(job)
        finally:
            del job.backend.discard
        job.cancel()
    action = bpy.data.actions.get("QA Adopted")
    # The refusal itself names it (its claim asked who uses what the run made), and untracked it before teardown.
    named = (result.get("refusal_details") or {}).get("document_created") or ()
    check("refusal_reports_document_adoption", result.get("success") is False and action is not None
          and result.get("partial_changes_possible") is True and "scene_changed" not in result
          and "ACTION QA Adopted" in named and tracked_at_teardown == [False] and not result.get("document_kept"),
          {"error": result.get("error"), "partial": result.get("partial_changes_possible"), "named": list(named),
           "tracked_at_teardown": tracked_at_teardown, "document_kept": result.get("document_kept"),
           "action": getattr(action, "name", None)})
    if holder.animation_data:
        holder.animation_data_clear()
    if action is not None:
        bpy.data.actions.remove(action)


def deadline_cases():
    """The deadline at its two boundaries (r9/r10), with a controlled clock and allowance: nothing of the turn left
    refuses before dispatch; a call that fits dispatch but whose verification (its declared checks) advances the clock
    past the allowance refuses after verification. Both with LIMIT_EXCEEDED / TURN_BUDGET and the stage discarded."""
    ran, verified, now = [], [], [100.0]

    def counts(self, context):
        ran.append(True)
        return {'FINISHED'}

    def slow_checks(parameters, before, after):
        verified.append(True)
        now[0] += 11.0
        return []
    clock = SimpleNamespace(perf_counter=lambda: now[0])
    rows = {}
    for name, allowance, checks in (("before", 0.0, None), ("after", 10.0, slow_checks)):
        ran.clear()
        verified.clear()
        now[0] = 100.0
        change = (lambda item: item.update(operator="angelo.qa_counted")) if checks is None else (
            lambda item: item.update(operator="angelo.qa_counted", checks=checks))
        with qa.stub("angelo.qa_counted", counts), qa.declared("body_pose", change), \
                qa.patch_attr(wrapped_op_runner, "time", clock), \
                qa.patch_attr(wrapped_op_cost, "deadline_seconds", lambda timing, spent, _a=allowance: _a):
            job, result = qa.run(pose_program())
            job.cancel()
        details = result.get("refusal_details") or {}
        rows[name] = {"code": result.get("error_code"), "reason": details.get("reason"),
                      "ran_s": details.get("ran_s"), "dispatched": len(ran), "verified": len(verified),
                      "error": (result.get("error") or "")[:200], "stages": no_stages()}
    refused = {name: row["code"] == "LIMIT_EXCEEDED" and row["reason"] == "TURN_BUDGET" and row["stages"]
               for name, row in rows.items()}
    check("deadline_refuses_before_dispatch", refused["before"] and rows["before"]["dispatched"] == 0
          and rows["before"]["verified"] == 0, rows["before"])
    check("deadline_refuses_after_verification", refused["after"] and rows["after"]["dispatched"] == 1
          and rows["after"]["verified"] == 1 and rows["after"]["ran_s"] == 11.0, rows["after"])


def slack_cases():
    """Pinned to a tiny prediction, a call that takes a quarter of the slack once runs past its margin but inside the
    deadline (r6 S3): it is not refused."""
    slack = wrapped_op_cost.SLACK_SHARE * wrapped_op_budget.TURN_BUDGET_S
    taken = []

    def slows(*_args):
        if not taken:
            taken.append(True)
            time.sleep(slack / 4)
    real = wrapped_op_cost.predict
    wrapped_op_cost.predict = lambda *args: 1e-6
    try:
        with qa.handler("depsgraph_update_post", slows):
            job, result = qa.run(pose_program())
            if result.get("ready_to_commit"):
                job.cancel()
    finally:
        wrapped_op_cost.predict = real
    check("call_inside_the_slack_runs", bool(result.get("ready_to_commit")) and bool(taken) and no_stages(),
          {"error": result.get("error"), "slowed": bool(taken)})


def main():
    try:
        qa.rig("Live")
        bpy.ops.mesh.primitive_cube_add(location=(-3, 0, 1))
        bpy.context.view_layer.update()
        bpy.ops.ed.undo_push(message="Wrapped op span QA scene")
        qa.queries.invalidate()
        for case in (journal_cases, owner_cases, spare_cases, slack_cases, deadline_cases, adoption_cases,
                     shape_key_cases, unproven_cases):
            try:
                case()
            except Exception:
                state.setdefault("errors", {})[case.__name__] = traceback.format_exc()
        state["success"] = (len(state["checks"]) == EXPECTED and all(state["checks"].values())
                            and not state.get("errors"))
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_WRAPPED_OP_SPAN", json.dumps(
        {"success": state["success"], "count": len(state["checks"]),
         "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
