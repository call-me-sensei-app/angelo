# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Visible terminal checkpoint recovery over private Team Library fixture data."""

import suite_isolation  # noqa: F401

import os
import threading
import time
import uuid
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import fake_provider_cli

from angelo_agent import blender_asset_commit, team_library_results, ui
from angelo_agent.checkpoint_policy import checkpoint_ref
from angelo_agent.checkpoint_recovery import CheckpointRecovery
from angelo_agent.checkpoint_restore_ui import execute_restore
from angelo_agent.checkpoint_settings_ui import protected_snapshot_refs
from angelo_agent.files import folder_identity
from angelo_agent.one_file_checkpoint import COMPLETE
from angelo_agent.one_file_feedback import PUBLISHED, PUBLICATION_UNKNOWN, RECOVERY
from angelo_agent.request_fences import RequestFence
from angelo_agent.sessions import read_transcript
from angelo_agent.task_memory import read_memory, update_memory
from angelo_agent.team_library_import import ITEM_PROPERTY
from angelo_agent.ui_text import iface_

from attachment_recovery_requests import probe_old_request, scripted_requests, submit_import, wait_for_approval


def _wait(qa, condition):
    while not qa.wait(condition):
        yield


def _pointer(value):
    return value.as_pointer() if value is not None else None


def _observe_undo(undo):
    """Take one observation from the live window, keeping only values across Main replacement."""
    window = ui.main_window()
    with bpy.context.temp_override(window=window):
        context = bpy.context
        wm = context.window_manager
        stack = wm.undo_stack if wm is not None else None
        active = _pointer(stack.active) if stack is not None else None
        index = stack.active_index if stack is not None else -1
        steps = tuple((step.as_pointer(), step.type, step.name, step.is_substep)
                      for step in stack.steps) if stack is not None else ()
        predecessor = steps[index - 1] if 0 < index < len(steps) else None
        successor = steps[index + 1] if 0 <= index < len(steps) - 1 else None
        polls = {name: getattr(bpy.ops.ed, name).poll() if wm is not None else None
                 for name in ("undo_history", "undo", "redo")}
        restore_phase = getattr(undo, "_test_restore_phase", None)
        return {"window": _pointer(context.window), "screen": _pointer(context.screen),
                "expected_window": _pointer(window),
                "expected_screen": _pointer(window.screen) if window is not None else None,
                "wm": _pointer(wm), "main": _pointer(context.blend_data), "stack": _pointer(stack),
                "restore_phase": restore_phase() if restore_phase else None, "polls": polls,
                "history": {"active": active, "index": index, "steps": steps,
                            "predecessor": predecessor, "successor": successor}}


def _live_context(observation):
    return (all(observation[key] for key in ("window", "screen", "wm", "main", "stack"))
            and observation["window"] == observation["expected_window"]
            and observation["screen"] == observation["expected_screen"])


def _active_at(history, index):
    return (0 <= index < len(history["steps"]) and history["index"] == index
            and history["active"] == history["steps"][index][0])


def _ready_undo(observation):
    history, polls = observation["history"], observation["polls"]
    return (_live_context(observation) and _active_at(history, history["index"])
            and polls == {"undo_history": True, "undo": history["predecessor"] is not None,
                          "redo": history["successor"] is not None})


def _require(qa, name, condition, **observations):
    qa.check(name, condition, observations)
    assert condition, name


def _check_fault_history(qa, case, published, before, after, label, *, expect_installed_decode):
    old, new = before["history"], after["history"]
    steps = new["steps"]
    ready_end = old["index"] + 1
    if published is None:
        # The refusal precedes the publisher, so it must also preserve any Redo tail.
        matches = new == old
    elif published is True:
        old_pointers = {step[0] for step in old["steps"]}
        kept = steps[:-2]
        applied = old["steps"][:ready_end]
        matches = (len(steps) >= 2 and _active_at(new, len(steps) - 1)
                   and steps[-1][1:] == ("GLOBAL_UNDO", label, False)
                   and new["predecessor"][1:] == ("GLOBAL_UNDO", "Before Asset Import", False)
                   and all(step[0] not in old_pointers for step in steps[-2:])
                   and (not kept or kept == applied[-len(kept):]))
    else:
        # Failed rollback leaves its Before at the attempted decode boundary and retains old Redo.
        active_index = ready_end if expect_installed_decode else old["index"]
        matches = (ready_end < len(steps) and _active_at(new, active_index)
                   and steps[ready_end][1:] == ("GLOBAL_UNDO", "Before Asset Import", False)
                   and all(step[0] != steps[ready_end][0] for step in old["steps"])
                   and steps[:ready_end] + steps[ready_end + 1:] == old["steps"])
    qa.check("team_fault_history_" + case, matches, {"before": before, "after": after})


def _journal_workspace(controller, checkpoint, case, *, synthetic_request):
    folder = Path(os.environ["ANGELO_STATE_DIR"]).resolve(strict=True) / "workspace"
    files = controller.files
    assert files.own and files.root == folder == controller.workspace.resolve(strict=True), (
        "Terminal recovery requires the live chat's default QA workspace")
    assert files.identity == folder_identity(folder.stat()), "The live QA workspace root was replaced"
    name = "terminal-%s-%s.txt" % (case, uuid.uuid4().hex)
    target = files.path(name)
    with target.open("xb") as fixture:
        fixture.write(("before " + case).encode("utf-8"))
    call_id = "fixture-workspace-" + case
    content = "after " + case
    result = files.execute("angelo_write_file", {"path": name, "content": content}, controller.checkpoints, checkpoint)
    written = content.encode("utf-8")
    assert result["success"] and result["journaled"] and result["file_changes"]["written"] == [name]
    assert target.read_bytes() == written
    entries = controller.checkpoints.load(checkpoint)["files"]
    assert any(entry["root"] == str(folder) and entry["path"] == name and entry["existed"]
               and entry["phase"] == "ready" for entry in entries)
    if synthetic_request:
        controller.state["messages"].append({"role": "user", "text": "Recovery fixture " + case,
                                             "checkpoint": checkpoint})
    controller.state["messages"].append({"role": "activity", "tool": "angelo_write_file",
        "call_id": call_id, "text": "Wrote a fixture file", "status": "completed", "result": result})
    return target, written, call_id


def _refuse_native(controller, checkpoint, transaction):
    from _bpy import _angelo_checkpoint as native

    owner = CheckpointRecovery.prepare(controller.checkpoints, checkpoint, one_file=True)
    prepared = None
    try:
        prepared = native.prepare_one_file_restore(owner)
        try:
            native.restore_one_file(prepared, transaction)
        except ValueError:
            assert native.one_file_restore_replaced(prepared) is False
        else:
            raise AssertionError("A mismatched recovery was admitted")
    finally:
        if prepared is not None:
            native.close_restore(prepared)
        owner.close()


def _key(key):
    for value in ('PRESS', 'RELEASE'):
        ui.main_window().event_simulate(type=key, value=value)


def _dialog(qa, action, reviews):
    operator_type = ui.ANGELO_OT_restore_checkpoint
    invoke = operator_type.invoke

    def capture(operator, context, event):
        result = invoke(operator, context, event)
        if 'RUNNING_MODAL' in result:
            reviews.append(SimpleNamespace(checkpoint_id=operator.checkpoint_id,
                recovery_transaction=operator.recovery_transaction, _reviewed_recovery=operator._reviewed_recovery,
                _snapshot_review=dict(operator._snapshot_review), report=lambda *_: None))
        return result

    with patch.object(operator_type, "invoke", capture):
        qa.click(*action)
        yield from _wait(qa, lambda: bool(reviews))


def _confirm_and_admit(qa, undo, scope, received):
    operator_type = ui.ANGELO_OT_restore_checkpoint
    execute = operator_type.execute
    admitted = []

    def confirm(operator, context):
        result = execute(operator, context)
        if result == {'FINISHED'}:
            # Use the regular constructors before a timer or redraw can poll Asset Recovery.
            for payload_format in ('blend', 'glb'):
                row = {"kind": "model", "file": {"size": 64}}
                asset = blender_asset_commit.AssetCommit(row, deadline=time.monotonic() + 30,
                                                         payload_format=payload_format)
                asset.close()
                admitted.append(payload_format)
            assert undo.asset_status(scope) == dict(received, closed=True)
        return result

    with patch.object(operator_type, "execute", confirm):
        _key('RET')
        yield from _wait(qa, lambda: admitted == ['blend', 'glb'] and undo.asset_pending() is None)


def exercise(qa, undo, items, gates, org, source, *, scripted_followups):
    with ExitStack() as cleanup:
        yield from _exercise(qa, undo, items, gates, org, source, cleanup, scripted_followups=scripted_followups)


def _exercise(qa, undo, items, gates, org, source, cleanup, *, scripted_followups):
    publication = getattr(undo, "_test_fail_next_one_file_publication", None)
    rollback = getattr(undo, "_test_fail_next_one_file_rollback_delivery", None)
    decode = getattr(undo, "_test_fail_next_one_file_rollback_decode", None)
    preview_cancellations = getattr(undo, "_test_one_file_rollback_preview_cancellations", None)
    qa.state["team_publication_fault_available"] = publication is not None
    qa.state["team_rollback_delivery_fault_available"] = rollback is not None
    qa.state["team_rollback_decode_fault_available"] = bool(decode and preview_cancellations)
    if os.environ.get("ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE") == "1":
        assert publication and rollback and decode and preview_cancellations, (
            "Compile WITH_GTESTS for terminal recovery acceptance")
    if not (publication and rollback):
        return
    cases = [("publication_refused", None, PUBLICATION_UNKNOWN),
             ("after_publication", True, PUBLISHED), ("rollback_delivery", False, RECOVERY)]
    decode_faults = {"rollback_before_main": "BEFORE_MAIN", "rollback_after_main": "AFTER_MAIN",
                     "rollback_throw": "THROW"}
    if decode and preview_cancellations:
        cases.extend((case, False, RECOVERY) for case in decode_faults)
    recovered = None
    start_request = None
    session_id = ui.get_controller().state["id"]
    used_checkpoints = set()
    for index, (case, published, expected) in enumerate(cases):
        decode_fault = decode_faults.get(case)
        expect_installed_decode = decode_fault == "AFTER_MAIN"
        controller = ui.get_controller()
        assert controller.state["id"] == session_id == controller.checkpoints.session_id
        scripted = scripted_followups and index > 0
        if scripted:
            if start_request is None:
                start_request = scripted_requests(qa, cleanup)
            bound, fence, owner, response_gate, row_index, answer = yield from start_request(
                controller, case, index - 1, used_checkpoints)
        else:
            controller.busy = False
        goal = "Keep this public project note through recovery " + case
        controller.state = update_memory(controller.state, {"expected_revision": controller.state["task_memory"]["revision"],
            "patch": {"objective": goal}}, controller.document, provenance={"kind": "approved_update", "id": "ui:fixture"})
        if not scripted:
            bound = controller.request_checkpoint = ui.capture_checkpoint(controller)["id"]
        used_checkpoints.add(bound)
        baseline = sorted(obj.name for obj in ui.main_window().scene.objects)
        workspace_file, written, file_call = _journal_workspace(controller, bound, case, synthetic_request=not scripted)
        marker = bpy.data.objects.new("Fixture live predecessor " + case, None)
        marker_name = marker.name
        ui.main_window().scene.collection.objects.link(marker)
        ui.main_window().view_layer.update()
        main_before = bpy.data.as_pointer()
        identity = str(uuid.uuid4())
        items[identity] = {"id": identity, "kind": "image", "title": "Fixture " + case,
                           "mimeType": "image/png", "fileName": "reference.png", "sizeBytes": len(source)}
        import_label = 'Import “%s” from team library' % items[identity]["title"]
        team_library_results.remember(org, items[identity])
        gate = threading.Event()
        gates[identity] = (gate, False)
        ready = _observe_undo(undo)
        _require(qa, "team_live_undo_before_" + case, _ready_undo(ready)
                 and (recovered is None or ready["history"] == recovered["history"]),
                 before=recovered, after=ready)
        label = "team-" + case
        if scripted:
            # The stand-in keeps the request open while the fixture submits its one owned tool call.
            controller.save()
            assert controller.request_checkpoint == bound and fake_provider_cli.held(response_gate)
            assert read_memory(controller.state, controller.document)["brief"]["objective"] == goal
            call_id = submit_import(qa, controller, label, identity, fence, owner=owner)
            qa.state["team_fresh_requests"][case]["call_id"] = call_id
        else:
            call_id = qa.ask_for(controller, label, "angelo_team_library_import", {"item_id": identity})
            fence = RequestFence.capture(controller)
            owner = None
        yield from wait_for_approval(qa, case, call_id, fence, bound)
        call = controller.pending[call_id]
        _require(qa, "team_ask_owns_request_" + case, call.approval and not call.automatic
                 and (call.epoch, call.generation) == (fence.epoch, fence.generation)
                 and fence.matches(controller) and call.delivery_owner is owner
                 and call_id not in controller.media_jobs,
                 call_id=call_id, generation=fence.generation, checkpoint=bound)
        qa.click("approve", call_id)
        yield from _wait(qa, lambda: call_id in controller.media_jobs)
        job = controller.media_jobs[call_id].job
        assert controller.pending[call_id].attachment_target.checkpoint == (controller.checkpoints.session_id, bound)
        other = controller.request_checkpoint = ui.capture_checkpoint(controller)["id"]
        assert bound != other and not gate.is_set()
        used_checkpoints.add(other)
        ref = checkpoint_ref(controller.checkpoints.session_id, bound)
        qa.check("team_held_delivery_checkpoint_is_protected_" + case,
                 ref in protected_snapshot_refs([controller]))
        before = _observe_undo(undo)
        _require(qa, "team_held_delivery_keeps_history_" + case,
                 _ready_undo(before) and before["history"] == ready["history"], before=ready, after=before)
        if published is False:
            undo._test_fail_next_one_file_after()
            if case == "rollback_delivery":
                rollback()
            else:
                decode(decode_fault)
        else:
            publication(published is True)
        cancelled_previews = preview_cancellations() if preview_cancellations else None
        preview_counts = []
        asset_finish = undo.asset_finish

        def observe_finish(scope, **kwargs):
            receipt = asset_finish(scope, **kwargs)
            if preview_cancellations:
                preview_counts.append(preview_cancellations())
            return receipt

        with patch.object(undo, "asset_finish", observe_finish):
            gate.set()
            yield from _wait(qa, lambda: qa.reply() is not None and job.done.is_set() and not job.folder.exists())
        if published is False and preview_cancellations:
            # The delivery fault queues its preview only after the first editor delivery ran.
            qa.check("team_rollback_cancels_preview_before_handoff_" + case,
                     preview_counts == [cancelled_previews + 1])
        after = _observe_undo(undo)
        _check_fault_history(qa, case, published, before, after, import_label,
                             expect_installed_decode=expect_installed_decode)
        result, scope = qa.reply(), undo.asset_pending()
        binding = undo.asset_checkpoint()
        _require(qa, "team_terminal_owner_" + case, scope is not None and binding is not None,
                 before=before, after=after)
        received = undo.asset_status(scope)
        transaction = binding[2]
        action = "recover_one_file", (bound, transaction)
        qa.drawn_now.clear()
        qa.chat()[0].tag_redraw()
        yield from _wait(qa, lambda: bool(qa.drawn_now) and action in qa.actions())
        shown = qa.capture("att-team-" + case + ".png", redraw=False)
        qa.check("team_terminal_receipt_" + case, received["state"] == "RECOVERY_REQUIRED"
                 and received["published"] is published and received["recoverable"] is False
                 and received["restored"] is False and received["closed"] is False
                 and result.get("partial_changes_possible") is True and result.get("request_checkpoint") == bound
                 and result["native_import"] == dict(received, request_checkpoint=bound, transaction=transaction)
                 and binding == (controller.checkpoints.session_id, bound, transaction)
                 and qa.compact(iface_(expected)) in qa.compact(shown),
                 {"before": before, "after": after, "receipt": received, "result": result})
        if case == "rollback_delivery":
            qa.check("team_failed_rollback_witnesses_installed_before", bpy.data.as_pointer() != main_before
                     and marker_name in ui.main_window().scene.objects
                     and not any(obj.get(ITEM_PROPERTY) == identity for obj in bpy.data.objects))
        elif decode_fault is not None:
            qa.check("team_failed_rollback_main_" + case,
                     (bpy.data.as_pointer() != main_before) == expect_installed_decode
                     and marker_name in ui.main_window().scene.objects
                     and any(obj.get(ITEM_PROPERTY) == identity for obj in bpy.data.objects) != expect_installed_decode)
        with bpy.context.temp_override(window=ui.main_window()):
            close_receipt = undo.asset_close(scope)
        guarded = _observe_undo(undo)
        qa.check("team_terminal_guard_" + case, close_receipt == received and close_receipt["closed"] is False
                 and _live_context(guarded) and all(value is False for value in guarded["polls"].values())
                 and guarded["history"] == after["history"],
                 {"before": after, "after": guarded, "close_receipt": close_receipt})
        _refuse_native(controller, other, transaction)
        qa.check("team_wrong_checkpoint_recovery_keeps_workspace_" + case, workspace_file.read_bytes() == written)
        _refuse_native(controller, bound, str(uuid.uuid4()))
        qa.check("team_wrong_transaction_recovery_keeps_workspace_" + case, workspace_file.read_bytes() == written)
        qa.check("team_refused_recovery_retains_receipt_" + case,
                 undo.asset_status(scope) == received and undo.asset_checkpoint() == binding
                 and ref in protected_snapshot_refs([controller]))

        if scripted:
            fake_provider_cli.release(response_gate)
            yield from _wait(qa, lambda: not controller.busy and not controller._worker.is_alive())
            _require(qa, "team_scripted_request_completes_" + case,
                     controller.turn_outcome[0] == "completed" and fence.matches(controller)
                     and any(row.get("role") == "assistant" and row.get("text") == answer
                             for row in controller.state["messages"][row_index + 1:]),
                     call_id=call_id, generation=fence.generation, outcome=controller.turn_outcome)
            qa.drawn_now.clear()
            qa.chat()[0].tag_redraw()
            yield from _wait(qa, lambda: bool(qa.drawn_now) and action in qa.actions())
        else:
            controller.busy = False
        dismissed, canceled = [], []
        operator_type = ui.ANGELO_OT_restore_checkpoint
        cancel = operator_type.cancel

        def dismiss(operator, context):
            cancel(operator, context)
            dismissed[0]._reviewed_recovery = operator._reviewed_recovery
            canceled.append(True)

        yield from _dialog(qa, action, dismissed)
        with patch.object(operator_type, "cancel", dismiss):
            _key('ESC')
            yield from _wait(qa, lambda: bool(canceled))
        qa.check("team_dismissed_recovery_cannot_restore_" + case, execute_restore(ui, dismissed[0]) == {'CANCELLED'}
                 and undo.asset_checkpoint() == binding and workspace_file.read_bytes() == written)

        reviewed = []
        yield from _dialog(qa, action, reviewed)
        qa.check("team_checkpoint_dialog_reviews_recovery_scope_" + case,
                 reviewed[0]._snapshot_review.get("one_file_recovery") is True)
        yield from _confirm_and_admit(qa, undo, scope, received)
        restored = _observe_undo(undo)
        controller = ui.get_controller()
        assert controller.state["id"] == session_id and not fence.matches(controller)
        reopened = ui.main_window().scene
        messages = read_transcript(controller.store.path)["messages"]
        activity_index = next(index for index, row in enumerate(messages)
                              if row.get("call_id") == call_id and row.get("role") == "activity")
        activity = messages[activity_index]
        file_row = next(row for row in messages if row.get("call_id") == file_call)
        qa.check("team_request_checkpoint_restores_scene_" + case,
                 any(row.get("text") == COMPLETE for row in messages[activity_index + 1:])
                 and sorted(obj.name for obj in reopened.objects) == baseline and marker_name not in reopened.objects)
        qa.check("team_recovery_keeps_files_history_and_notes_" + case,
                 workspace_file.read_bytes() == written
                 and "reverted" not in file_row and "restore_incomplete" not in file_row
                 and read_memory(controller.state, controller.document)["brief"]["objective"] == goal
                 and activity["result"]["native_import"] == result["native_import"])
        qa.check("team_stale_recovery_cannot_restore_workspace_" + case,
                 execute_restore(ui, reviewed[0]) == {'CANCELLED'}
                 and workspace_file.read_bytes() == written
                 and undo.asset_status(scope) == dict(received, closed=True))
        qa.drawn_now.clear()
        qa.chat()[0].tag_redraw()
        yield from _wait(qa, lambda: bool(qa.drawn_now))
        qa.check("team_settled_recovery_retires_action_" + case, action not in qa.actions()
                 and undo.asset_checkpoint() is None and ref not in protected_snapshot_refs([controller]))
        recovered = _check_undo(qa, undo, case, baseline, restored)
        if scripted_followups and index == 0:
            probe_old_request(qa, ui.get_controller(), identity, fence)


def _traverse(qa, undo, check, action, before, index, scene_names):
    with bpy.context.temp_override(window=ui.main_window()):
        operator = getattr(bpy.ops.ed, action)
        result = operator() if operator.poll() else None
    after = _observe_undo(undo)
    history = after["history"]
    scene_matches = sorted(obj.name for obj in ui.main_window().scene.objects) == scene_names
    _require(qa, check, result == {'FINISHED'} and scene_matches and _ready_undo(after)
             and _active_at(history, index) and history["steps"] == before["history"]["steps"],
             before=before, after=after, result=result, scene_matches=scene_matches)
    return after


def _check_undo(qa, undo, case, baseline, restored):
    history = restored["history"]
    steps = history["steps"]
    _require(qa, "team_recovered_initial_history_" + case, _ready_undo(restored)
             and len(steps) == 1 and _active_at(history, 0)
             and steps[0][1:] == ("GLOBAL_UNDO", "Snapshot Restored", False), after=restored)
    window = ui.main_window()
    label = "Fixture edit after recovery"
    marker = bpy.data.objects.new(label, None)
    name = marker.name
    window.scene.collection.objects.link(marker)
    window.view_layer.update()
    with bpy.context.temp_override(window=window):
        result = bpy.ops.ed.undo_push(message=label)
    pushed = _observe_undo(undo)
    pushed_history = pushed["history"]
    pushed_steps = pushed_history["steps"]
    _require(qa, "team_first_push_after_recovery_" + case, result == {'FINISHED'} and _ready_undo(pushed)
             and len(pushed_steps) == 2 and _active_at(pushed_history, 1) and pushed_steps[:1] == steps
             and pushed_steps[1][1:] == ("GLOBAL_UNDO", label, False), before=restored, after=pushed, result=result)
    undone = _traverse(qa, undo, "team_first_undo_after_recovery_" + case, "undo", pushed, 0, baseline)
    redone = _traverse(qa, undo, "team_first_redo_after_recovery_" + case, "redo", undone, 1, sorted(baseline + [name]))
    return _traverse(qa, undo, "team_return_to_recovered_baseline_" + case, "undo", redone, 0, baseline)
