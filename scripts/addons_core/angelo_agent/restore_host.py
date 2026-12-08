# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host, native-gate and lifecycle helpers for human snapshot recovery (``checkpoint_restore_ui``).

Keeps native-module probing, error/diagnostic redaction, chat binding/view refresh and
native recovery resource release separate from the recovery orchestration in ``checkpoint_restore_ui``.
"""

import sys

from . import change_clock, checkpoint_images, display_text, live_windows, restored_document, save_failure
from .document_scene import same_file
from .tool_finalization import PERSISTENCE_ERRORS


def error_text(controller, error):
    return controller.redact(str(error))


def reason_text(controller, error):
    """A pre-open refusal's reason: a sentence for the person (a field-less ``display_text.Text``, as the snapshot
    store's refusals are) stays translatable, in the error report and any chat row; else redacted English."""
    first = error.args[0] if getattr(error, "args", None) else None
    return first if isinstance(first, display_text.Text) and not first.fields else error_text(controller, error)


def diagnostic_text(controller, error):
    """After the scene was replaced, a stored English diagnostic: a sentence for the person (which says the scene is
    unchanged) gives way to the clock's own reason it was raised from."""
    first = error.args[0] if getattr(error, "args", None) else None
    cause = error.__cause__ if isinstance(first, display_text.Text) else None
    return error_text(controller, cause if isinstance(cause, change_clock.Unsettled) else error)


def document_replacement_refusal():
    """Why the open document cannot be replaced right now (the one native gate), or None without it."""
    return restored_document.replacement_refusal()


def quiesce_jobs():
    """Stop window-manager jobs (icon and material previews, renders) GIL-safely before the safety
    capture: a preview written into Main afterwards would make the document differ from its safety
    capture, and reading the file stops every job anyway, as File > Open does. Angelo's own jobs end
    first, as the load would end them (``job_ui.document_changing``): one ending at the read's
    ``load_pre`` would change Main after its capture."""
    job_ui = sys.modules.get(__package__ + '.job_ui')   # Not imported: no job manager, nothing to end.
    if job_ui is not None:
        job_ui.document_changing()
    try:
        import _bpy
    except ImportError:
        return
    quiesce = getattr(getattr(_bpy, '_angelo_checkpoint', None), 'quiesce_jobs', None)
    if callable(quiesce):
        quiesce()


def save_chat(controller):
    """Save the chat with a restore's outcome: why the save failed and what to do (``save_failure.cause``, which
    holds nothing of the error's own text), or None. Only persistence errors are caught (``PERSISTENCE_ERRORS``):
    anything else, such as a test's journal check, still raises."""
    try:
        controller.save()
    except PERSISTENCE_ERRORS as error:
        return str(save_failure.cause(error))
    return None


def note_pixels(controller, discarded, never_held):
    """Say in the chat which unsaved image pixel edits the replaced document took with it (checkpoint_images)."""
    with controller.lock:
        controller.state['messages'].extend(checkpoint_images.restore_notices(discarded, never_held))


def refresh_views(ui, warnings):
    ui.console._versions.clear()
    ui.console._states.clear()
    ui.chat_view._modals.clear()
    for window, area in live_windows.window_areas(ui.bpy.context.window_manager):
        if ui.console.is_chat(area):
            try:
                ui.setup_chat_area(window, area)
            except Exception as error:
                warnings.append('Chat layout refresh failed: ' + str(error))  # i18n: stored diagnostic


def restore_bindings(ui, controller, checkpoint_id, warnings):
    scopes = {controller.state['id']: controller.project_scope_for_restore(checkpoint_id)}
    for target in ui._controllers.values():
        if not callable(getattr(target, 'rebind_after_restore', None)):
            raise RuntimeError('The host recovery lifecycle is unavailable; no scene was opened')
        if target is not controller and not target.document_invalid and same_file(target.document, controller.document):
            try:
                scopes[target.state['id']] = target.project_scope_for_restore(checkpoint_id, source_controller=controller)
            except (OSError, ValueError, TypeError) as error:
                warnings.append('Chat ' + target.state['id'] + ' public notes remain isolated: ' + error_text(target, error))  # i18n: stored diagnostic
    from .controller_recovery import scene_names
    return scopes, scene_names(tuple(ui._controllers.values()), ui.document_key(), ui.bpy.data.scenes)


class RestoreResources:
    """Owned native recovery and safety-capture handles released in strict order on exit or failure."""

    def __init__(self):
        self.native = self.prepared = self.recovery_owner = self.safety_capture = None

    def release_safety(self, controller, warnings):
        safety, self.safety_capture = self.safety_capture, None
        if safety is not None:
            try:
                self.native.capture_release(safety)
            except Exception as error:
                warnings.append('Safety checkpoint resource release failed: ' + error_text(controller, error))  # i18n: stored diagnostic

    def release_recovery(self, controller, warnings):
        pending, self.prepared = self.prepared, None
        owner, self.recovery_owner = self.recovery_owner, None
        try:
            if pending is not None:
                try:
                    self.native.close_restore(pending)
                except Exception as error:
                    warnings.append('Native recovery resource release failed: ' + error_text(controller, error))  # i18n: stored diagnostic
        finally:
            try:
                if owner is not None:
                    try:
                        owner.close()
                    except Exception as error:
                        warnings.append('Recovery working-copy release failed: ' + error_text(controller, error))  # i18n: stored diagnostic
            finally:
                self.release_safety(controller, warnings)
