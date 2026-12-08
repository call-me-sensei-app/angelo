# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A commit's proofs are taken after the last evaluation that can run scene callbacks (AUD-W4-12 r3/r4).

* ``depsgraph_evaluated`` (the settle shortcut) reports work a forced view-layer update would do, also a pending ID-type
  notification with nothing tagged (an unlinked mesh created), so a settle never skips handlers that would run.
* A depsgraph handler that moves a bound object while the commit settles the live window: the commit refuses as
  stale through its binding verification, and the object keeps the handler's value (nothing the program wrote).
* A live handler that changes the stage and evaluates it during that settle: the stage is proved again (a new
  evaluation generation) before any live write, or the commit refuses as stale.
* A callback-capable step during the rollback journal's reads (after the final checks): the commit refuses with
  INTERNAL_ERROR before its first write.

Run the existing native binary --background --factory-startup --python FILE. No provider, network or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import bpy

assert "--factory-startup" in sys.argv, "Never run fixture mutations in a user project"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-commit-settle"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import _bpy  # noqa: E402
from angelo_agent import exact_fence, native_programs, program_commit, tool_specs  # noqa: E402
from angelo_agent import scene_queries as queries  # noqa: E402

report = {"checks": {}, "details": {}, "paid_requests": 0, "user_projects_opened": 0}
window = bpy.context.window_manager.windows[0]


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if detail is not None:
        report["details"][name] = detail
    assert condition, (name, detail)


def evaluated():
    return _bpy._angelo_live.depsgraph_evaluated(window.scene, window.view_layer)


def notification_only():
    window.view_layer.update()
    check("an_idle_evaluated_scene_reads_evaluated", evaluated())
    bpy.data.meshes.new("Unlinked")   # An ID-type notification, no graph entry tagged.
    check("a_pending_notification_reads_not_evaluated", not evaluated())
    window.view_layer.update()
    check("after_the_update_it_reads_evaluated", evaluated())
    # Review r6 M2: two independent approval reads (standalone settles) with a notification between them: the
    # second still runs the update, never relaxed by the first.
    from angelo_agent import program_context
    program_context.settle(window)
    bpy.data.meshes.new("Between approvals")
    check("a_standalone_settle_after_another_honours_a_new_notification", program_context.settle(window))
    check("and_leaves_it_evaluated", evaluated())
    check("the_stage_generation_reads", isinstance(
        _bpy._angelo_live.depsgraph_update_count(window.scene, window.view_layer), int))
    other = bpy.data.scenes.new("Other scene")
    try:
        _bpy._angelo_live.depsgraph_evaluated(window.scene, other.view_layers[0])
        check("a_view_layer_of_another_scene_is_refused", False)
    except ValueError:
        check("a_view_layer_of_another_scene_is_refused", True)
    bpy.data.scenes.remove(other)


def cube(name):
    data = bpy.data.meshes.new(name)
    data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, data)
    window.scene.collection.objects.link(obj)
    window.view_layer.update()
    return obj


def move_program(obj, z):
    handle = queries.object_handle(obj)
    args = {"mode": "APPLY", "write_set": [{"handle": handle, "revision": queries.object_revision(window, obj)}],
            "operations": [{"kind": "transform", "target": handle, "parameters": {"location": [0.0, 0.0, z]}}]}
    canonical = tool_specs.validate_call("angelo_scene_program", args)
    approved = native_programs.precondition(window, "angelo_scene_program", canonical)
    job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
    for _ in range(512):
        staged = job.poll()
        if staged.get("final") or staged.get("ready_to_commit"):
            break
    return job


def code(result):
    """The structured refusal code of a commit's result (the job's result, or the raised error's)."""
    return result.get("error_code") or result.get("code")


def commit(job):
    try:
        native_programs.commit_job(job.id)
    except Exception as error:   # noqa: BLE001 - the refusal is the evidence.
        return {"error": str(error), "code": getattr(error, "code", None)}
    return job.result or {}


def handler_moves_during_settle():
    obj = cube("Settle moved")
    job = move_program(obj, 1.0)
    moved, settling = [], []
    from angelo_agent import program_context
    original = program_context.settle

    def settle(target):
        settling.append(True)
        try:
            return original(target)
        finally:
            settling.pop()

    def handler(scene, *_args):
        # Review r6 S2: only the live scene's update, and only inside the commit's own settle of it.
        if not moved and scene == window.scene and settling:
            moved.append(True)
            obj.location.x = 5.0   # A third-party handler edits the bound object during the live settle.
    bpy.app.handlers.depsgraph_update_post.append(handler)
    program_context.settle = settle
    try:
        bpy.data.meshes.new("Tag the live scene")   # The commit's settle has work to do: the handler runs.
        result = commit(job)
    finally:
        program_context.settle = original
        bpy.app.handlers.depsgraph_update_post.remove(handler)
    window.view_layer.update()
    report["details"]["settle_result"] = result
    check("the_live_handler_ran_inside_the_commits_settle", bool(moved))
    text = json.dumps(result, default=str)
    check("the_commit_refuses_as_stale", result.get("status") != "committed" and code(result) == "STALE_REVISION",
          result)
    check("nothing_the_program_wrote_reached_the_object", abs(obj.location.z) < 1e-6 and obj.location.x == 5.0,
          list(obj.location))


def handler_evaluates_the_stage():
    """Review r6 M1 / r7-r8 S2: a live handler, inside the commit's settle, changes the stage and evaluates it there: no
    work is left pending on the stage, only a new generation; the final checks evaluate and prove the stage again
    before the first live write, or refuse as stale with the live object untouched."""
    from angelo_agent import program_context
    obj = cube("Stage evaluated")
    job = move_program(obj, 3.0)
    handle = queries.object_handle(obj)
    events, settling, done = [], [], []
    backend = job.backend
    original_settle, original_update = program_context.settle, backend._update_stage

    def settle(target):
        settling.append(True)
        try:
            return original_settle(target)
        finally:
            settling.pop()

    def update_stage(stage):
        result = original_update(stage)
        events.append(("update_stage", bool(done), bool(getattr(backend, "mutation_started", False))))
        return result

    def handler(scene, *_args):
        stage = job.stage   # The commit hydrated it (a ready job's stage waits suspended until then).
        objects = getattr(stage, "objects", None)
        if not done and scene == window.scene and settling and objects and handle in objects:
            done.append(True)
            objects[handle].scale.x = 2.0   # A third party changes the staged object,
            stage.view_layer.update()       # and evaluates the stage: nothing pending, a new generation.
            events.append(("handler_update_done", _bpy._angelo_live.depsgraph_evaluated(
                stage.scene, stage.view_layer, False)))
    original_resume = backend.resume_stage

    def resume_stage(stage):
        # Live work the final checks' settle meets: tagged once the stage is hydrated, after the commit's first
        # settle and verification (which read the scene as it was).
        resumed = original_resume(stage)
        bpy.data.meshes.new("Tag the live scene again")
        return resumed
    bpy.app.handlers.depsgraph_update_post.append(handler)
    program_context.settle, backend._update_stage, backend.resume_stage = settle, update_stage, resume_stage
    try:
        result = commit(job)
    finally:
        program_context.settle = original_settle
        for name in ("_update_stage", "resume_stage"):
            backend.__dict__.pop(name, None)
        bpy.app.handlers.depsgraph_update_post.remove(handler)
    window.view_layer.update()
    report["details"]["stage_evaluated_result"] = result
    report["details"]["stage_events"] = events
    check("the_live_handler_evaluated_the_stage_inside_the_commits_settle", bool(done))
    check("its_nested_update_completed_and_left_the_stage_idle", ("handler_update_done", True) in events, events)
    after = [event for event in events if event[0] == "update_stage" and event[1]]
    if result.get("status") == "committed":
        check("the_stage_was_evaluated_again_after_the_handler_before_any_live_write",
              bool(after) and not after[0][2], events)
    else:
        text = json.dumps(result, default=str)
        check("a_refusal_is_stale_and_writes_nothing", code(result) == "STALE_REVISION" and abs(obj.location.z) < 1e-6
              and obj.scale.x == 1.0, [result, list(obj.location)])


def callback_during_journal_capture():
    obj = cube("Journal callback")
    obj.modifiers.new("Read", "BEVEL")   # A modifier for the journal to read, there before the program binds.
    window.view_layer.update()
    job = move_program(obj, 2.0)
    original = program_commit._settings
    fired = []

    def settings(item):
        if not fired:
            fired.append(True)
            exact_fence.end()   # What an RNA getter that settles would do, after the final checks.
        return original(item)
    program_commit._settings = settings
    try:
        result = commit(job)
    finally:
        program_commit._settings = original
    report["details"]["journal_result"] = result
    text = json.dumps(result, default=str)
    check("the_journal_read_ran", bool(fired))
    check("the_commit_refuses_before_writing", result.get("status") != "committed" and "INTERNAL_ERROR" in text, result)
    check("the_object_did_not_move", abs(obj.location.z) < 1e-6, list(obj.location))


def main():
    try:
        notification_only()
        handler_moves_during_settle()
        handler_evaluates_the_stage()
        callback_during_journal_capture()
        report["completed"] = True
    except Exception:
        report.update(completed=False, error=traceback.format_exc())
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
    print("ANGELO_COMMIT_SETTLE", json.dumps(report, default=str), flush=True)
    assert report["completed"], report.get("error")


if __name__ == "__main__":
    main()
