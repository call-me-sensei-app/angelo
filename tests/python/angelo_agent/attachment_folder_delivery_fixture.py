# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the real folder call with a held private copy and no provider."""

import suite_isolation  # noqa: F401

import threading
from unittest.mock import patch

import bpy

from angelo_agent import document_scene, edit_tool_hold, pending_delivery, tool_deadlines, ui
from angelo_agent.request_fences import DeliveryOwner, RequestFence


def operations():
    """The operations in progress the edit hold reads (``input_policy.operations``), read only: no nudge."""
    from angelo_agent.input_policy import operations as found
    try:
        return [str(name) for _window, name, _own in found(bpy.context.window_manager)]
    except Exception as error:   # noqa: BLE001 - a diagnostic never fails the wait it describes.
        return ["unreadable: %r" % error]


def own_ready_event(controller, call_id):
    """Whether the chat holds this call's own ready copy (``edit_tool_hold.defers``): its ``delegate_finished``
    event carrying the copy its job holds as ready, matched as ``attachment_folder`` matches them; never another
    queued event (review of f4a849770ff, SHOULD)."""
    job = getattr(controller, "delegate_jobs", {}).get(call_id)
    ready = getattr(job, "_ready_copy", None)
    return ready is not None and any(
        kind == "delegate_finished" and getattr(data.get("_call"), "id", None) == call_id
        and data.get("result", {}).get("_copy") == ready for kind, data in vars(controller).get("_tool_events") or ())


def exercise(qa, controller, relative):
    for case in ("cancel_first", "start_first", "closed", "expired", "prewrite_error"):
        owner = DeliveryOwner(RequestFence.capture(controller))
        call_id = qa.ask_for(controller, "folder-" + case, "angelo_attachment_file", {"path": relative},
                             delivery_owner=owner)
        qa.hold_folder_delivery(controller, call_id)
        try:
            def held():   # Each part kept, so a timeout here says which never came.
                parts = {"case": case, "own_ready_event": own_ready_event(controller, call_id),
                         "tool_held": getattr(controller, "_tool_held", None) is not None,
                         "folder_calls_held_at": getattr(controller, "_folder_calls_held_at", None) is not None,
                         "pending": call_id in controller.pending,
                         "delegate_job": call_id in getattr(controller, "delegate_jobs", {}),
                         # Why a call is held before admission (the reviews' SHOULD; recheck 3 and 4 timed out here):
                         # its chat's scene away from the one shown, or an edit hold, and which edit.
                         "bound": str(getattr(controller, "document", None)), "shown": str(ui.document_key()),
                         "scenes": {scene.session_uid: scene.name for scene in bpy.data.scenes},
                         "away": bool(document_scene.away(controller, ui.document_key())),
                         "edit_hold": edit_tool_hold._seen.get("tool"), "operations": operations(),
                         "admissions": len(getattr(controller, "_folder_admissions", {}) or {})}
                qa.state["folder_wait"] = parts
                return parts["own_ready_event"] and parts["tool_held"] and parts["folder_calls_held_at"]
            while not qa.wait(held):
                yield
            call, job = controller.pending[call_id], controller.delegate_jobs[call_id]
            copy = job._ready_copy
            assert copy.path.is_file() and qa.reply() is None
            qa.check("folder_modal_pauses_the_delivery_clock_" + case,
                     controller._tool_held is not None and controller._folder_calls_held_at is not None)
            before = qa.history()
            names_before = set(qa.window().scene.objects.keys())
        finally:
            qa.release_folder_hold()
        _deliver(qa, controller, call, copy, owner, case)
        result = qa.reply()
        assert result is not None, case
        qa.check("folder_delivery_releases_exact_copy_" + case,
                 not copy.path.parent.exists() and call_id not in controller.delegate_jobs)
        if case == "start_first":
            names = result.get("objects", ())
            qa.check("folder_start_winner_reports_native_result", call.mutation_started
                     and names and all(name in qa.window().scene.objects for name in names), result)
            qa.check("folder_start_winner_publishes_undo", qa.undo_action("undo") == {'FINISHED'}
                     and all(name not in bpy.data.objects for name in names))
        else:
            expected = "EXPIRED" if case == "expired" else "CANCELLED"
            qa.check("folder_no_write_" + case, not call.mutation_started and qa.history() == before
                     and set(qa.window().scene.objects.keys()) == names_before
                     and result.get("error_code") == expected and result.get("scene_changed") is False, result)


def _deliver(qa, controller, call, copy, owner, case):
    started = tool_deadlines.started
    journal = controller._journal_tool
    attempted = threading.Event()
    lock = controller.lock

    def stop():
        controller.cancel_tools("Fixture stopped the folder delivery")

    worker = threading.Thread(target=stop, daemon=True)

    class ObservedLock:
        def __enter__(self):
            if threading.current_thread() is worker:
                attempted.set()
            return lock.__enter__()

        def __exit__(self, *args):
            return lock.__exit__(*args)

    def stop_first():
        worker.start()
        worker.join(5)
        assert not worker.is_alive() and call.revoked and copy.path.is_file()

    def start(host, pending, *, ready, **marks):
        assert host is controller and pending is call

        def observed_ready():
            assert ready() and not call.mutation_started
            worker.start()
            assert attempted.wait(5), "The folder Stop never attempted to take the lock"
            return copy.path.is_file()

        if case == "start_first":
            with patch.object(controller, "lock", ObservedLock()):
                won = started(host, pending, ready=observed_ready, **marks)
                worker.join(5)
            assert not worker.is_alive() and not call.revoked
            return won
        if case == "cancel_first":
            stop_first()
        elif case == "closed":
            owner.close()
        elif case == "expired":
            call.expires = 0
        return started(host, pending, ready=ready, **marks)

    def fail_before_write(pending, phase, *args, **kwargs):
        if case == "prewrite_error" and pending is call and phase == "execution_started":
            stop_first()
            raise OSError("Fixture journal failure after Stop")
        return journal(pending, phase, *args, **kwargs)

    with (edit_tool_hold.tick(), patch.object(tool_deadlines, "started", side_effect=start),
          patch.object(controller, "_journal_tool", side_effect=fail_before_write)):
        pending_delivery.before_folder_events(controller, ui.document_key())
        controller._pump_events()
