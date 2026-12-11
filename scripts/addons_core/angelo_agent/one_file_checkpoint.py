# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Explicit scene recovery from a terminal one-file import's bound request checkpoint."""

from . import checkpoint_images, restored_document, ui_text, write_roots

ONLY_CHECKPOINT = ui_text.n_("Restore the request checkpoint for the pending import to recover this scene.")
UNAVAILABLE = ui_text.n_("The request checkpoint is unavailable for this import.")
SCOPE = ui_text.n_("Restore replaces the scene and its Undo history. Workspace files and chat history are kept. "
                   "The current scene has no Undo restore snapshot.")
COMPLETE = ui_text.n_("The request checkpoint restored the scene. Workspace files were kept.")
PARTIAL = ui_text.n_("The scene was replaced, but request checkpoint recovery is incomplete. "
                     "Inspect the scene before continuing.")


def terminal_checkpoint():
    """The owning chat, checkpoint and native transaction, or None outside recovery."""
    try:
        import _bpy
    except ImportError:
        return None
    bound = getattr(getattr(_bpy, "_angelo_undo", None), "asset_checkpoint", None)
    return bound() if bound is not None else None


def refusal(controller, selected, transaction, bound):
    if transaction:
        if bound != (controller.checkpoints.session_id, selected, transaction):
            return UNAVAILABLE
    elif bound is not None:
        return ONLY_CHECKPOINT if bound[1] else UNAVAILABLE
    return None


def activity_recovery(controller, receipt):
    """A historical receipt is actionable only while its exact native owner is live."""
    checkpoint, transaction = receipt.get("request_checkpoint"), receipt.get("transaction")
    if (controller is not None and isinstance(checkpoint, str) and checkpoint
            and isinstance(transaction, str) and transaction
            and refusal(controller, checkpoint, transaction, terminal_checkpoint()) is None):
        return checkpoint, transaction
    return None


def restore(ui, controller, operator, bound):
    from _bpy import _angelo_checkpoint as native
    from .checkpoint_recovery import CheckpointRecovery
    from .checkpoint_restore_ui import _error, _finish_chats, _note_pixels, _quiesce_jobs, _refresh_views, \
        _restore_bindings, _save

    owner = prepared = None
    replaced = False
    _, checkpoint, transaction = bound
    warnings = []
    try:
        owner = CheckpointRecovery.prepare(controller.checkpoints, checkpoint, one_file=True)
        record = owner.record
        if record.get("purpose") != "request":
            operator.report({'ERROR'}, ui_text.rpt_(UNAVAILABLE))
            return {'CANCELLED'}
        prepared = native.prepare_one_file_restore(owner)
        scopes, names = _restore_bindings(ui, controller, checkpoint, warnings)
        unsaved = checkpoint_images.unsaved_images(ui.bpy)
        restored_document.begin(controller.checkpoints.root)
        _quiesce_jobs()
        ui.remember_draft(controller)
        ui._restoring_snapshot = True
        with ui.bpy.context.temp_override(window=ui.main_window()):
            native.restore_one_file(prepared, transaction)
            replaced = True
    except Exception as error:
        if prepared is None or not native.one_file_restore_replaced(prepared):
            operator.report({'ERROR'}, _error(controller, error))
            return {'CANCELLED'}
        replaced = True
        warnings.append(_error(controller, error))
    finally:
        try:
            if prepared is not None:
                native.close_restore(prepared)
        except Exception as error:
            warnings.append(_error(controller, error))
        try:
            if owner is not None:
                owner.close()
        except Exception as error:
            warnings.append(_error(controller, error))
        ui._restoring_snapshot = False
        if replaced:
            write_roots.on_snapshot_restored(getattr(ui, "bpy", None))
    restored_document.adopt_or_say(warnings, controller.redact)
    _finish_chats(ui, controller, checkpoint, scopes, record, None, warnings, names, scene_only=True)
    _refresh_views(ui, warnings)
    with controller.lock:
        message = {"role": "system", **ui_text.notice(PARTIAL if warnings else COMPLETE)}
        controller.state["messages"].append(message)
        _note_pixels(controller, unsaved, [])
        controller.version += 1
    if failure := _save(controller):
        warnings.append(failure)
    if warnings:
        operator.report({'WARNING'}, ui_text.rpt_(PARTIAL))
        for warning in warnings:
            operator.report({'WARNING'}, warning)
    elif unsaved:
        operator.report({'WARNING'}, ui_text.rpt_(checkpoint_images.DISCARDED, images=checkpoint_images.names(unsaved)))
    return {'FINISHED'}
