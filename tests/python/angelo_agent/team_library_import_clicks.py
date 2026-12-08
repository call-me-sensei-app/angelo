# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Team Library Ask and Stop in the live chat, with an in-process download."""

import json
import os
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy


def _wait(qa, condition):
    while not qa.wait(condition):
        yield


def _activity_drawn(qa, session_id, call_id, status):
    from angelo_agent import chat_view

    area, region = qa.chat()
    view = chat_view._views.get(area.session_uid, {})
    row = view.get("progress_drawn", {}).get(call_id)
    # The progress record can outlive its draw. The clipped expand hit identifies the visible activity row.
    return (view.get("session") == session_id and view.get("hit_region") == (region.width, region.height)
            and row is not None and row[0] == "activity" and row[2] == status
            and any(action == "expand" and key == call_id for _, action, key in view.get("hits", ())))


def _cancel_at_handoff(qa, controller, call, job, order):
    """Drive the worker's real cancel path either before start or inside its ready/mark gap."""
    from angelo_agent import one_file_target

    started = one_file_target.started
    lock = controller.lock
    attempted = threading.Event()
    failures = []

    def cancel():
        try:
            controller.cancel_tools("Fixture voice teardown")
        except Exception as error:
            failures.append(str(error))
        finally:
            attempted.set()

    worker = threading.Thread(target=cancel, daemon=True)

    class ObservedLock:
        def __enter__(self):
            if threading.current_thread() is worker:
                attempted.set()
            return lock.__enter__()

        def __exit__(self, *args):
            return lock.__exit__(*args)

    def start(host, pending, *, ready, **marks):
        assert host is controller and pending is call

        def observed_ready():
            permitted = ready()
            assert permitted and not call.mutation_started
            worker.start()
            assert attempted.wait(5), "The worker never attempted cancellation"
            qa.check("team_cancel_in_ready_gap_keeps_the_payload", not job.cancel.is_set()
                     and job.value["path"].is_file())
            return permitted

        if order == "cancel_first":
            worker.start()
            worker.join(5)
            won = started(host, pending, ready=ready, **marks)
        else:
            with patch.object(controller, "lock", ObservedLock()):
                won = started(host, pending, ready=observed_ready, **marks)
                worker.join(5)
        assert not worker.is_alive() and not failures, failures
        qa.check("team_write_claim_" + order, won == (order == "start_first")
                 and call.mutation_started == won and job.value["path"].is_file())
        return won

    return patch.object(one_file_target, "started", side_effect=start)


def exercise(qa, controller, *, windows_attachment=False, run_faults=True):
    from _bpy import _angelo_undo as undo
    from angelo_agent import team_library_host as host, team_library_access, team_library_results
    from angelo_agent.one_file_feedback import TARGET, REASONS
    from angelo_agent.team_library_import import ITEM_PROPERTY
    from angelo_agent.ui import main_window
    from angelo_agent.ui_text import iface_

    fault = None
    if run_faults:
        fault = getattr(undo, "_test_fail_next_one_file_after", None)
        qa.state["team_encode_fault_available"] = fault is not None
        if os.environ.get("ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE") == "1":
            assert fault is not None, "Compile WITH_GTESTS for Team Library rollback acceptance"
    source = qa.cases.write_file(qa.cases.case("attach_reference_picture"), qa.OUT).read_bytes()
    org = SimpleNamespace(org_id="local-fixture", org_name="Fixture Team", signed_in=True, scopes=["api"])
    account = SimpleNamespace(view=lambda: org)

    def item(identity):
        return items[identity]

    client = SimpleNamespace(org_id=org.org_id, item=item, download_link=lambda identity: identity)
    items, gates = {}, {}

    def download(identity, target, **_options):
        gate, fail = gates[identity]
        # Model an already-started transfer that returns after cancellation.
        if not gate.wait(30) or fail:
            raise host.TransferError("Fixture transfer did not complete.", "EXPIRED")
        Path(target).write_bytes(source)

    def imported(identity):
        return [obj.name for obj in main_window().scene.objects if obj.get(ITEM_PROPERTY) == identity]

    window = main_window()
    scene = window.scene
    workspace_name, layer_name, scene_uid = window.workspace.name, window.view_layer.name, scene.session_uid
    other_workspace = next(ws.name for ws in bpy.data.workspaces if ws != window.workspace and not ws.use_pin_scene)
    other_layer = scene.view_layers.new("Fixture alternate layer").name
    collection = bpy.data.collections.new("Fixture member collection")
    edited = bpy.data.collections.new("Fixture edited collection")
    scene.collection.children.link(collection)
    scene.collection.children.link(edited)
    member = bpy.data.objects.new("Fixture member", None)
    marker = bpy.data.objects.new("Fixture ordinary edit", None)
    collection.objects.link(member)
    scene.collection.objects.link(marker)
    collection_name, edited_name, member_name, marker_name = collection.name, edited.name, member.name, marker.name

    def member_is_linked():
        return member_name in bpy.data.collections[collection_name].objects

    def marker_is_linked():
        return marker_name in bpy.data.collections[edited_name].objects

    with bpy.context.temp_override(window=window):
        assert bpy.ops.ed.undo_push(message="Fixture structural baseline") == {'FINISHED'}
        edited.objects.link(marker)
        assert bpy.ops.ed.undo_push(message="Fixture ordinary Redo") == {'FINISHED'}
    assert qa.undo_action("undo") == {'FINISHED'}
    qa.check("team_ordinary_redo_is_available", not marker_is_linked() and member_is_linked())
    qa.check("team_ordinary_redo_has_expected_step",
             any(step[2] == "Fixture ordinary Redo" for step in qa.history()[1]))
    controller.set_options(approval="ASK")
    cases = [] if windows_attachment else ["failed_download", "decline", "layer", "workspace", "replacement"]
    if fault is not None:
        cases.append("rollback")
    cases.extend(("cleanup_retry", "start_first", "stop") if windows_attachment else
                 ("cancel_first", "cleanup_retry", "start_first", "read_only", "stop"))
    with patch.object(host.TeamLibraryService, "_client", return_value=client), \
         patch.object(host, "download", side_effect=download), \
         patch.object(team_library_access, "account", return_value=account):
        try:
            for case in cases:
                identity = str(uuid.uuid4())
                items[identity] = {"id": identity, "kind": "image", "title": "Fixture Team import " + case,
                                   "mimeType": "image/png", "fileName": "reference.png", "sizeBytes": len(source)}
                team_library_results.remember(org.org_id, items[identity])
                gate = threading.Event()
                gates[identity] = (gate, case == "failed_download")
                before = qa.history()
                call_id = qa.ask_for(controller, "team-" + case, "angelo_team_library_import", {"item_id": identity})
                yield from _wait(qa, lambda: ("approve", call_id) in qa.actions())
                if case == cases[0]:
                    shown = qa.capture("att-team-ask.png")
                    qa.check("team_ask_names_the_item", items[identity]["title"] in shown, shown)
                if case == "decline":
                    yield from _wait(qa, lambda: ("decline", call_id) in qa.actions())
                    qa.click("decline", call_id)
                    yield from _wait(qa, lambda: qa.reply() is not None)
                    result = qa.reply()
                    qa.check("team_decline_callback", result.get("error_code") == "DECLINED", result)
                    after = qa.history()
                    qa.check("team_visible_decline_preserves_redo", after == before, {"before": before, "after": after})
                    objects = imported(identity)
                    qa.check("team_decline_leaves_no_imported_item", not objects, objects)
                    qa.check("team_decline_leaves_no_worker", call_id not in controller.media_jobs, call_id)
                    session_id = controller.state["id"]
                    qa.chat()[0].tag_redraw()
                    yield from _wait(qa, lambda: _activity_drawn(qa, session_id, call_id, "declined"))
                    shown = qa.capture("att-team-decline.png")
                    qa.check("team_decline_draws_terminal_activity",
                             _activity_drawn(qa, session_id, call_id, "declined"), call_id)
                    qa.check("team_decline_draws_translated_label", qa.compact(iface_("Declined")) in qa.compact(shown),
                             shown)
                    continue
                qa.click("approve", call_id)
                yield from _wait(qa, lambda: call_id in controller.media_jobs)
                job = controller.media_jobs[call_id].job
                call = controller.pending[call_id]
                original_layer = main_window().view_layer.angelo_lifetime
                qa.check("team_ask_pending_" + case, qa.history() == before and qa.reply() is None
                         and not job.done.is_set() and not call.mutation_started and not imported(identity))
                if case == "layer":
                    main_window().view_layer = main_window().scene.view_layers[other_layer]
                elif case == "workspace":
                    main_window().workspace = bpy.data.workspaces[other_workspace]
                    yield from _wait(qa, lambda: main_window().workspace.name == other_workspace)
                    if main_window().view_layer.angelo_lifetime != original_layer:
                        main_window().view_layer = main_window().scene.view_layers[layer_name]
                    qa.check("team_workspace_changed_with_same_layer_and_scene",
                             main_window().view_layer.angelo_lifetime == original_layer
                             and main_window().scene.session_uid == scene_uid)
                elif case == "replacement":
                    live = main_window()
                    approved = live.view_layer
                    live.view_layer = live.scene.view_layers[other_layer]
                    live.scene.view_layers.remove(approved)
                    live.view_layer = live.scene.view_layers.new(layer_name)
                    qa.check("team_same_name_layer_has_a_new_lifetime",
                             live.view_layer.name == layer_name and live.view_layer.angelo_lifetime != original_layer
                             and live.scene.session_uid == scene_uid and live.workspace.name == workspace_name)
                elif case == "rollback":
                    bpy.data.objects.remove(bpy.data.objects[member_name], do_unlink=True)
                    assert not member_is_linked() and qa.history() == before
                    fault()
                elif case == "stop":
                    yield from _wait(qa, lambda: any(action == "stop" for action, _ in qa.actions()))
                    if windows_attachment:
                        qa.capture("att-team-stop-before-write.png")
                        stops = getattr(controller, "stops", 0)
                    qa.click("stop")
                    yield from _wait(qa, lambda: qa.reply() is not None)
                    qa.check("team_stop_cancels_pending_download", job.cancel.is_set()
                             and not call.mutation_started and qa.reply().get("error_code") == "CANCELLED")
                    if windows_attachment:
                        qa.check("team_visible_stop_precedes_handoff", getattr(controller, "stops", 0) == stops + 1
                                 and not gate.is_set() and not job.done.is_set() and not call.mutation_started
                                 and job.folder.is_dir())
                elif case == "read_only":
                    yield from _wait(qa, lambda: ("approval", None) in qa.actions())
                    qa.click("approval")
                    yield from _wait(qa, lambda: ("popup_approval", "READ_ONLY") in qa.actions())
                    qa.capture("att-team-read-only-menu.png")
                    qa.click("popup_approval", "READ_ONLY")
                    yield from _wait(qa, lambda: qa.reply() is not None)
                    qa.check("team_visible_read_only_revokes_before_late_completion", job.cancel.is_set()
                             and not call.mutation_started and qa.reply().get("error_code") == "READ_ONLY"
                             and controller.state["options"]["approval"] == "READ_ONLY")
                if case == "start_first" and windows_attachment:
                    yield from _stop_after_write(qa, controller, gate, call, job)
                elif case in {"cancel_first", "start_first"}:
                    with _cancel_at_handoff(qa, controller, call, job, case):
                        gate.set()
                        yield from _wait(qa, lambda: qa.reply() is not None)
                elif case == "cleanup_retry":
                    if windows_attachment:
                        from team_library_windows_fixture import retry_team_cleanup
                        yield from retry_team_cleanup(qa, controller, gate, call_id, job)
                    else:
                        yield from _retry_team_cleanup(qa, gate, job)
                else:
                    gate.set()
                yield from _wait(qa, lambda: qa.reply() is not None and job.done.is_set() and not job.folder.exists())
                result = qa.reply()
                if case == "layer":
                    qa.check("team_view_layer_switched_in_same_scene", main_window().scene.session_uid == scene_uid
                             and main_window().view_layer.name == other_layer)
                    main_window().view_layer = main_window().scene.view_layers[layer_name]
                if case == "workspace":
                    qa.check("team_workspace_refusal_keeps_the_layer",
                             main_window().scene.session_uid == scene_uid
                             and main_window().view_layer.angelo_lifetime == original_layer)
                    main_window().workspace = bpy.data.workspaces[workspace_name]
                    yield from _wait(qa, lambda: main_window().workspace.name == workspace_name
                                     and main_window().view_layer.name == layer_name)
                if case in {"layer", "workspace", "replacement"}:
                    shown = qa.capture("att-team-refusal-" + case + ".png")
                    qa.check("team_target_refusal_" + case, result.get("error_code") == "STALE_CONTEXT"
                             and result.get("refusal_details", {}).get("reason") == TARGET
                             and qa.compact(iface_(REASONS[TARGET])) in qa.compact(shown), result)
                if case in {"cleanup_retry", "start_first"}:
                    names = imported(identity)
                    qa.check("team_native_success_" + case, result.get("success") is True and result.get("blender_undoable")
                             and call.mutation_started and bool(names), result)
                    if windows_attachment:
                        qa.check("team_packed_image_" + case, any(
                            obj.type == 'EMPTY' and obj.empty_display_type == 'IMAGE' and obj.data.packed_file
                            and obj.data.packed_file.data == source for obj in main_window().scene.objects
                            if obj.get(ITEM_PROPERTY) == identity))
                    qa.check("team_one_undo_removes_" + case, qa.undo_action("undo") == {'FINISHED'}
                             and not imported(identity))
                    # Leave that import on Redo for the late completion after Stop.
                else:
                    qa.check("team_unchanged_history_" + case, qa.history() == before and not imported(identity)
                             and result.get("scene_changed") is False, result)
                if case == "failed_download":
                    qa.check("team_failed_download_never_starts_mutation", not call.mutation_started
                             and result.get("error_code") == "EXPIRED", result)
                if case == "rollback":
                    qa.check("team_rollback_preserves_dirty_predecessor", call.mutation_started and not member_is_linked()
                             and member_name not in bpy.data.objects and "prior state was restored" in result["error"]
                             and result.get("native_import") == {"published": False, "recoverable": False}, result)
                    qa.check("team_ordinary_redo_restores_collection_member", qa.undo_action("redo") == {'FINISHED'}
                             and marker_is_linked() and member_is_linked())
                    assert qa.undo_action("undo") == {'FINISHED'}
                if case == "stop":
                    qa.check("team_earlier_success_survives_late_stopped_download", qa.undo_action("redo") == {'FINISHED'}
                             and all(name in main_window().scene.objects for name in names)
                             and not imported(identity))
                if case == "read_only":
                    qa.check("team_late_read_only_completion_stays_cancelled",
                             job.value is not None and job.cancel.is_set() and not call.mutation_started
                             and result.get("error_code") == "READ_ONLY" and call_id not in controller.media_jobs,
                             result)
                    controller.set_options(approval="ASK")
                if case == "cancel_first":
                    qa.check("team_worker_cancellation_reports_cancelled", result.get("error_code") == "CANCELLED"
                             and job.cancel.is_set() and not call.mutation_started, result)
            if run_faults:
                from attachment_recovery_fixture import exercise as exercise_recovery
                # The Windows sharing fixture exercises its fault mode without starting a provider.
                yield from exercise_recovery(qa, undo, items, gates, org.org_id, source,
                                             scripted_followups=not windows_attachment)
        finally:
            for gate, _ in gates.values():
                gate.set()
    if not windows_attachment:
        _layer_undo_lifetimes(qa)


def _stop_after_write(qa, controller, gate, call, job):
    """Leave an event-loop turn for a visible Stop after the synchronous writer returns."""
    from angelo_agent import owned_paths
    from angelo_agent.sessions import read_transcript

    pending = controller.media_jobs[call.id]
    poll = pending.poll
    results = []
    stops = getattr(controller, "stops", 0)
    settle = False

    def hold_result():
        if not results and (result := poll()) is not None:
            results.append(result)
        return results[0] if settle else None

    with patch.object(pending, "poll", hold_result), _cancel_at_handoff(qa, controller, call, job, "start_first"):
        gate.set()
        yield from _wait(qa, lambda: bool(results))
        native = json.loads(json.dumps(results[0]))
        qa.check("team_visible_stop_follows_native_write", call.mutation_started and native.get("success") is True
                 and qa.reply() is None and controller.pending.get(call.id) is call
                 and controller.media_jobs.get(call.id) is pending and owned_paths.owned(job.folder)
                 and job.value["path"].is_file(), native)
        yield from _wait(qa, lambda: any(action == "stop" for action, _ in qa.actions()))
        qa.capture("att-team-stop-after-write.png")
        qa.click("stop")
        yield from _wait(qa, lambda: getattr(controller, "stops", 0) > stops)
        qa.check("team_visible_late_stop_leaves_job_for_settlement", controller.stops == stops + 1
                 and controller.cancelled and not call.revoked and qa.reply() is None
                 and controller.pending.get(call.id) is call and controller.media_jobs.get(call.id) is pending
                 and owned_paths.owned(job.folder) and job.value["path"].is_file())
        settle = True
        yield from _wait(qa, lambda: qa.reply() is not None)
        result = qa.reply()
        qa.check("team_visible_late_stop_preserves_native_result", not result.get("error")
                 and all(result.get(key) == value for key, value in native.items()), result)
        saved = read_transcript(controller.store.path).get("results", {}).get(call.id, {})
        qa.check("team_visible_late_stop_persists_native_result", saved.get("phase") == "completed"
                 and saved.get("result") == result and result.get("journal_durable") is not False)


def _retry_team_cleanup(qa, gate, job):
    from angelo_agent import owned_paths

    rmtree = owned_paths.shutil.rmtree
    attempts = []

    def sharing_violation(path, *args, **kwargs):
        if Path(path) == job.folder:
            attempts.append(path)
            raise PermissionError("Fixture download is still shared")
        return rmtree(path, *args, **kwargs)

    with patch.object(owned_paths.shutil, "rmtree", side_effect=sharing_violation):
        gate.set()
        yield from _wait(qa, lambda: qa.reply() is not None and len(attempts) >= 2)
        qa.check("team_cleanup_retains_native_ownership_after_job_retired",
                 job.folder.exists() and owned_paths.owned(job.folder))
    yield from _wait(qa, lambda: not job.folder.exists())
    qa.check("team_cleanup_timer_retires_the_exact_folder", not owned_paths.owned(job.folder))




def _layer_undo_lifetimes(qa):
    from angelo_agent.live_target import view_layer_ref
    from angelo_agent.ui import main_window

    window = main_window()
    original = window.view_layer.angelo_lifetime
    with bpy.context.temp_override(window=window):
        assert bpy.ops.scene.view_layer_add(type='COPY') == {'FINISHED'}
        layer = window.view_layer
        duplicate_name, duplicate_lifetime = layer.name, layer.angelo_lifetime
        held = view_layer_ref(layer)
        assert bpy.ops.ed.undo_push(message="Fixture copied layer") == {'FINISHED'}
        window.scene.view_layers.remove(layer)
        assert bpy.ops.ed.undo_push(message="Fixture removed copied layer") == {'FINISHED'}
    qa.check("view_layer_duplicate_owns_a_distinct_lifetime", duplicate_lifetime != original)
    assert qa.undo_action("undo") == {'FINISHED'}
    restored = main_window().scene.view_layers.get(duplicate_name)
    qa.check("undo_restores_layer_with_new_lifetime",
             restored is not None and restored.angelo_lifetime != duplicate_lifetime and held() is None)
