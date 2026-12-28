# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native commit Undo capability, including older binaries with a newer add-on."""

from .display_text import shown
from .ui_text import n_

_HISTORY_REFUSALS = {
    "global_undo_off": n_("Enable Global Undo before applying an agent scene change"),
    "zero_undo_steps": n_("Undo Steps is 0 in Preferences > System. Set it above 0 first"),
    "no_undo_history": n_("This document has no Undo history. Open it in Angelo with Global Undo enabled "
                          "before applying changes."),
}


def native_bridge():
    """Do not register unknown operator flags when an old binary loads a newer add-on."""
    try:
        from _bpy import _angelo_undo
    except ImportError:
        return None
    return _angelo_undo if all(callable(getattr(_angelo_undo, name, None)) for name in ("begin_synchronized", "finish_synchronized", "publication", "close",
                                                                                "seal_approved_objects", "stage_owned", "stage_residue", "delete_stage",
                                                                                "delete_approved_objects", "new_collection",
                                                                                "delete_created_collections", "engine_prepare", "engine_apply")) else None


def keep_background_document():
    """Keep this background process's document as a window does; True when the open document has an Undo step.

    Background Blender skips a window's bookkeeping. It builds no Undo history (every load frees it; only a window's
    load starts it again), so a native commit refuses there for want of an active step; and only a window's event
    loop marks a loaded or saved file as saved, so once modified it read as unsaved ever after. With this, every
    later load starts the loaded document's own history, first step "Original", and marks it saved, and every save
    of the open file itself (not a copy) marks it saved, as in a window (``ed.undo_push`` instead would add a step
    and mark the file modified). A copy its owner places as the document's saved state is marked with
    ``background_document_saved``. An older binary without it keeps refusing native commits with that reason;
    nothing else changes.
    """
    try:
        from _bpy import _angelo_undo
    except ImportError:
        return False
    keep = getattr(_angelo_undo, "keep_background_document", None)
    return bool(keep()) if callable(keep) else False


def background_document_saved():
    """The kept background document's state was just saved through a copy (the headless child's output): it reads as
    saved, as after a save of the open file. False, changing nothing, in any other process or an older binary."""
    try:
        from _bpy import _angelo_undo
    except ImportError:
        return False
    saved = getattr(_angelo_undo, "background_document_saved", None)
    return bool(saved()) if callable(saved) else False


def operator_flags(bridge):
    """The native scope publishes its own Undo; never add an automatic duplicate step."""
    return {"INTERNAL"} if bridge is not None else {"UNDO", "INTERNAL"}


def unavailable(mode, bridge):
    """A missing native capability is a refusal before mutation, never a false Undo promise."""
    if mode == "SCULPT" and bridge is None:
        return {"error": "This binary lacks Sculpt-compatible native commit Undo. Use a rebuilt Angelo binary "
                         "or leave Sculpt Mode before applying this staged change.",
                "error_code": "RECOVERY_REQUIRED", "scene_changed": False, "partial_changes_possible": False}
    return None


def undo_disabled(bridge, undo_steps):
    """Check the actual native history before any preparation callback runs."""
    if bridge is None:
        return None
    if undo_steps is not None and undo_steps <= 0:
        reason = "zero_undo_steps"
    else:
        read = getattr(bridge, "history_refusal", None)
        reason = read() if callable(read) else None
    if reason is None:
        return None
    return {"error": _HISTORY_REFUSALS[reason], "error_code": "UNSUPPORTED",
            "refusal_details": {"reason": reason}, "scene_changed": False, "partial_changes_possible": False}


def settings_undo_refusal():
    return n_("This binary lacks the required native commit rights")


def _writes_settings(controller, call):
    if getattr(call, "native_preparation", None) is not None or getattr(call, "committing", False):
        return False  # The existing owner adjudicates a nested call.
    job = getattr(controller, "native_jobs", {}).get(getattr(call, "id", None))
    program = getattr(job, "program", None)
    from .program_preimages import written_settings
    return isinstance(program, dict) and bool(written_settings(program))


def _settings_failure(bridge):
    from .program_preimages import settings_mode_refusal
    from .program_dependencies import _bpy
    reason = settings_mode_refusal(_bpy().data)
    if reason is None and callable(getattr(bridge, "begin_settings", None)):
        return None
    reason = reason or settings_undo_refusal()
    return {"error": reason, "error_code": "UNSUPPORTED", "scene_changed": False, "partial_changes_possible": False}


def finish_settings(bridge, scope, result, keep):
    """Settle settings using the same native owner after it releases all stage RNA.

    A verified commit is published, even when cleanup left a warning: restoring Before would undo a
    correct, checked change. Before is restored only once a write may have happened; a refusal
    before any write (a final check, for example) discards it instead of rereading the file.
    """
    result = result if isinstance(result, dict) else {}
    committed = result.get("status") == "committed" and result.get("success") is True
    written = bool(result.get("mutation_started") or result.get("partial_changes_possible")
                   or result.get("scene_changed")) or not result
    return bridge.finish_synchronized(scope, committed and keep, keep and not committed and written)


def restored_settings_result(result, outcome):
    """The checked decoder installed Before and completed editor delivery."""
    result = dict(result) if isinstance(result, dict) else {}
    for key in ("changes", "verified", "live_revisions", "mesh_summary", "cleanup_error", "cleanup_warning", "cleanup_pending",
                "temporary_ids_remaining", "partial_changes_possible", "recovery", "request_checkpoint"):
        result.pop(key, None)
    result.update(success=False, final=True, status="failed", scene_changed=False, partial_changes_possible=False,
                  mutation_started=False, undoable=False, undo_published=False, rollback_verified=True)
    if not result.get("error"):
        result.update(error_code="INTERNAL_ERROR", error=outcome.get("settings_publication_error")
                      or "Settings commit failed and the pre-commit state was restored")
    return result


def verify_settings_restore(result, outcome, binding, *, document=None, main_pointer=None):
    from .program_preimages import verify_restore

    result = restored_settings_result(result, outcome)
    try:
        verify_restore(binding)
    except Exception:
        result.pop("rollback_verified", None)
        result.pop("scene_changed", None)
        result.update(partial_changes_possible=True, error_code="RECOVERY_REQUIRED",
                      error=n_("Undo restored the scene, but its settings could not be verified against the state "
                               "before the change; inspect the scene and use the pre-request checkpoint if needed."),
                      rollback_error="The restored settings could not be verified against the original binding")
    else:
        if document is not None and main_pointer is not None:
            from .program_cleanup import retire_native_residue_after_settings_restore
            retire_native_residue_after_settings_restore(document, main_pointer)
    return result


def _settle_after_settings_restore():
    """Invalidate cached scene revisions and evaluate each window's depsgraph after native settings restore."""
    from . import live_windows, program_context, scene_queries
    scene_queries.invalidate()
    try:
        import bpy
    except ImportError:
        return
    wm = getattr(getattr(bpy, "context", None), "window_manager", None)
    for window in live_windows.windows(wm):
        program_context.settle(window)


def commit(controller, call, executor, document, mode, bridge, undo_steps=None):
    """Release every native owner in this dispatch before delivering its actual outcome.

    Native publication and final obligation certification are distinct. The
    terminal verifier integration consumes the retained job/transfer evidence;
    this mechanical owner never manufactures that proof from earlier revisions.
    """
    settings = _writes_settings(controller, call)
    failure = (unavailable(mode, bridge) or undo_disabled(bridge, undo_steps)
               or (settings and _settings_failure(bridge)))
    if failure:
        controller.finish_tool(call, failure)
        return dict(failure, error=shown(failure["error"]))  # The operator's report is for the person.
    if bridge is None:
        return controller.commit_native_job(call, executor, document)
    # Reentrant entry raises before creating a new owner. It must not finish or
    # release the already-running outer invocation.
    preparation = controller.enter_native_preparation(call, executor, document)
    result, scope, error, main_pointer = preparation.result, None, None, None
    outcome = {"undo_published": False}
    try:
        if result is None:
            controller.native_preparation_callbacks_started(call, preparation)
            from . import exact_fence
            exact_fence.end()   # Callback-capable: the Undo scope may synchronize Sculpt grids and evaluate.
            scope = bridge.begin_settings() if settings else bridge.begin_synchronized()
            from .program_commit_scope import bind
            with bind(controller, call, preparation, bridge, scope, **({"settings_undo": True} if settings else {})) as bound:
                main_pointer = getattr(bound, "main_pointer", None)
                result = controller.commit_native_job(call, executor, document, defer_finish=True)
    except Exception as failure:
        error = failure
    finally:
        try:
            if scope is not None:
                if isinstance(call.commit_result, dict):
                    result = call.commit_result  # Scoped cleanup may have added actual retained effects.
                keep = bool(call.mutation_started or isinstance(result, dict) and (
                    result.get("scene_changed") or result.get("partial_changes_possible") or
                    result.get("mutation_started") or result.get("status") == "committed"))
                try:
                    outcome = (finish_settings(bridge, scope, result, keep) if settings else
                               bridge.finish_synchronized(scope, keep))
                except Exception as failure:
                    if error is None:
                        error = failure
                    # Query this exact scope, never infer a result from Undo names or availability.
                    try:
                        outcome = bridge.publication(scope)
                    except Exception:
                        outcome = {"undo_published": None}
                    if not isinstance(outcome, dict):
                        outcome = {"undo_published": None}
                    # Exception formatting can itself execute Python. Keep this cleanup path
                    # independent of custom __str__/__bool__ methods while the owner is held.
                    outcome["finalization_transport_error"] = "Native finalization did not return its result"
                finally:
                    # A later integration reads immutable obligations here, after synchronous editor
                    # delivery and before close. No old revision is promoted to terminal evidence.
                    try:
                        bridge.close(scope)
                    except Exception as failure:
                        if error is None:
                            error = failure
                        if not isinstance(outcome, dict):
                            outcome = {"undo_published": None}
                        outcome["native_scope_close_error"] = "Native finalization scope did not close cleanly"
        finally:
            controller.leave_native_preparation(call, preparation, error=error)
    if outcome.get("settings_restored") is True:
        call.commit_result = verify_settings_restore(
            call.commit_result or result, outcome, preparation.binding,
            document=getattr(preparation, "document", document), main_pointer=main_pointer)
        preparation.result = call.commit_result
        _settle_after_settings_restore()
    return controller.finish_native_commit(call, outcome)
