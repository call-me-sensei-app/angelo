# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Human snapshot recovery: durable safety link precedes irreversible opening.

The injected UI host owns Blender/main-thread calls. Controller owns authority
revocation and memory rebinding; CheckpointStore owns validated file journals.
After a real scene load, independent failures are partial recovery, not no-ops.
"""

from pathlib import Path

from . import change_clock, checkpoint_images, checkpoint_store_text, display_text, restored_document, save_failure, \
    ui_text, write_roots
from .checkpoint_review_ui import checkpoint_review, mark_scene_history as _mark_scene_history, restore_outcome
from .restore_host import (RestoreResources as _RestoreResources, diagnostic_text as _diagnostic,
                           error_text as _error, note_pixels as _note_pixels, quiesce_jobs as _quiesce_jobs,
                           reason_text as _reason, refresh_views as _refresh_views,
                           restore_bindings as _restore_bindings, save_chat as _save)
from .restore_load_handlers import bundled as _bundled, owners as _handler_owners, resume as _resume_load_handlers, \
    suspend as _suspend_load_handlers
from .transcript_rows import changing


def _safety_notice(controller, selected, safety, unsaved):
    notice = {'role': 'system', **ui_text.notice('Snapshot recovery is starting. Its final outcome is not yet recorded. '
        'Inspect the current scene if recovery is interrupted; Undo restore opens the protected safety snapshot.'),
        'restore_checkpoint': safety['id'], 'restore_source_checkpoint': selected, 'restore_state': 'pending'}
    if unsaved:  # Their pixel edits are not in the safety snapshot: an Undo restore says so (checkpoint_images).
        notice['unsaved_images'] = list(unsaved)
    with controller.lock:
        controller.state['messages'].append(notice)
        controller.version += 1
        try:
            controller.save()  # Strict pre-open gate; never defer to an event queue.
        except Exception as error:
            with changing(controller, notice):
                notice.update(restore_state='not_applied', **ui_text.notice('The recovery scene was not opened because its '
                    'safety link could not be saved. {why} The protected safety snapshot is still available through Undo restore.',
                    why=save_failure.cause(error)))
            raise
    return notice


class _SafetyReloaded(Exception):
    """Native Restore failed after replacing the document, and the exact safety state was reloaded.

    ``suspended``: the add-on modules whose load handlers were suspended for that reload, if any.
    """

    def __init__(self, message, suspended=()):
        super().__init__(message)
        self.suspended = tuple(suspended)


def _reload_safety(ui, controller, native, safety, warnings, kept=None):
    """Reopen the protected pre-Restore document after a Restore failed past replacement.

    Native code admits this only for the safety capture of the Restore that just failed, into
    the failed document it left. Returns True once that exact state is open again, as the document open at the
    Restore (``kept``: why not).
    """
    from .checkpoint_recovery import CheckpointRecovery
    owner = prepared = None
    try:
        record = controller.checkpoints.load(safety['id'])
        with ui.bpy.context.temp_override(window=ui.main_window()):
            if record.get('version') == 4:
                owner = CheckpointRecovery.prepare(controller.checkpoints, safety['id'])
                prepared = native.prepare_restore(owner)
                reloaded = native.reload_failed_restore(prepared) is True
                record = owner.record
            else:  # Nothing was in Sculpt before Restore: its ordinary private copy is the document.
                with change_clock.awaited():   # After a failed install: waited out; its diagnostic stays English.
                    record, recovery = controller.checkpoints.recovery_copy(safety['id'])
                reloaded = 'FINISHED' in ui.bpy.ops.wm.open_mainfile(filepath=str(recovery), load_ui=False,
                                                                     use_scripts=False)
        if reloaded:
            # The document open at the Restore again, never a path the snapshot recorded (restored_document).
            restored_document.adopt_or_say(warnings if kept is None else kept, controller.redact)
        return reloaded
    except Exception as error:
        warnings.append('Reloading the safety snapshot failed: ' + _diagnostic(controller, error))  # i18n: stored diagnostic
        return False
    finally:
        try:
            if prepared is not None:
                native.close_restore(prepared)
        except Exception as error:
            warnings.append('Safety reload resource release failed: ' + _error(controller, error))  # i18n: stored diagnostic
        finally:
            if owner is not None:
                try:
                    owner.close()
                except Exception as error:
                    warnings.append('Safety reload working-copy release failed: ' + _error(controller, error))  # i18n: stored diagnostic


def _finish_chats(ui, controller, checkpoint_id, scopes, record, file_count, warnings, names, *, scene_only=False):
    """Rebind every chat: one holding work to its own scene (``names``, read before the load, and the scene map of
    ``checkpoint_id``, the checkpoint the load read), any other to the window's
    (``controller_recovery.restored_document``)."""
    from .checkpoint_scene_map import read, remember_restored
    from .controller_recovery import restored_document
    shown = ui.document_key()
    captured = read(controller.checkpoints, checkpoint_id)   # None: no map (an earlier build's), rebind by name.
    targets = tuple(ui._controllers.values())
    for target in targets:
        if getattr(target, 'awaited_file', None) is not None:
            continue   # A restored chat waiting for another file (document_identity) is not about this one.
        try:
            document = restored_document(names.get(target.state['id']), shown, ui.bpy.data.scenes,
                                         chat_id=target.state['id'], captured=captured)
            result = target.rebind_after_restore(document, checkpoint_id, project_scope=scopes.get(target.state['id']))
            warnings.extend('Chat ' + target.state['id'] + ': ' + str(value) for value in result.get('warnings', []))
        except Exception as error:
            warnings.append('Chat ' + target.state['id'] + ' recovery lifecycle needs review: ' + _error(target, error))  # i18n: stored diagnostic
        try:
            _mark_scene_history(target, record, file_count, scene_only=scene_only)
        except Exception as error:
            warnings.append('Chat history annotation failed: ' + _error(target, error))  # i18n: stored diagnostic
    try:  # Which captured scene each restored scene continues, for a later Restore of an earlier load's checkpoint.
        remember_restored(captured, shown[0], ui.bpy.data.scenes, [getattr(target, 'document', None) for target in targets])
    except Exception as error:
        warnings.append('Scene links for a later Restore could not be kept: ' + _error(controller, error))  # i18n: stored diagnostic
    # Revoke/rebind EVERY chat before any individual transcript write.
    for target in targets:
        if target is controller:
            continue  # Its final notice is installed before its single save below.
        failure = _save(target)
        if failure:
            warnings.append('Chat ' + target.state['id'] + ' history could not be saved: ' + failure)  # i18n: stored diagnostic


def execute_restore(ui, operator):
    controller = ui.get_controller()
    from .document_offer import refused
    if refused(operator, controller):   # A restored chat waiting for its own file: open that file first.
        return {'CANCELLED'}
    if any(target.busy for target in ui._controllers.values()):
        from .document_scene import busy_message   # A chat waiting for its scene is named (R3-M-1).
        operator.report({'ERROR'}, busy_message(ui._controllers.values(), ui_text.rpt_,
                                                ui_text.rpt_('Stop active requests before restoring')))
        return {'CANCELLED'}
    if restored_document.refused_now(operator, ui_text.rpt_):   # The one gate, before any job is quiesced.
        return {'CANCELLED'}
    from . import edit_tool_hold, worker_routing
    if edit_tool_hold.running():   # Its safety snapshot and the reload: never under the person's operation.
        operator.report({'ERROR'}, ui_text.rpt_("Finish the tool you are using, then restore"))
        return {'CANCELLED'}
    if worker_routing.worker_snapshots(controller):   # Of a worker's part file, never this window's file.
        operator.report({'ERROR'}, ui_text.rpt_("Request snapshot is unavailable: {reason}",
                                                reason="it is a snapshot of a worker's file"))
        return {'CANCELLED'}
    from . import one_file_checkpoint
    terminal = one_file_checkpoint.terminal_checkpoint()
    transaction = getattr(operator, "recovery_transaction", "")
    if reason := one_file_checkpoint.refusal(controller, operator.checkpoint_id, transaction, terminal):
        operator.report({'ERROR'}, ui_text.rpt_(reason))
        return {'CANCELLED'}
    if transaction or hasattr(operator, "_reviewed_recovery"):
        confirmed = getattr(operator, "_reviewed_recovery", None)
        operator._reviewed_recovery = None
        if not transaction or confirmed is None or confirmed != terminal:
            operator.report({'ERROR'}, ui_text.rpt_(one_file_checkpoint.UNAVAILABLE))
            return {'CANCELLED'}
        return one_file_checkpoint.restore(ui, controller, operator, terminal)
    warnings, notice = [], None
    opened, file_count, file_progress, never_held = False, None, None, []
    resources = _RestoreResources()
    native_ran, install_failed, names = False, False, {}
    kept = []   # A safety reload's refused adoption, kept past the reload attempts' own warnings.

    try:
        # All strict preparation completes without replacing the user scene.
        selected = controller.checkpoints.load(operator.checkpoint_id)
        if selected.get('version') == 4:
            import _bpy
            from .checkpoint_recovery import CheckpointRecovery
            resources.native = _bpy._angelo_checkpoint
            resources.recovery_owner = CheckpointRecovery.prepare(controller.checkpoints, operator.checkpoint_id)
            resources.prepared = resources.native.prepare_restore(resources.recovery_owner)
            record, recovery = resources.recovery_owner.record, resources.recovery_owner.path
            plan = controller.checkpoints.restore_plan(operator.checkpoint_id, recovery=resources.recovery_owner)
        else:
            plan = controller.checkpoints.restore_plan(operator.checkpoint_id)
            with checkpoint_store_text.awaited():   # The person waits for it: a coarse step is waited out, not refused.
                record, recovery = controller.checkpoints.recovery_copy(operator.checkpoint_id)
        review = checkpoint_review(record, controller.state['messages'])
        never_held = (checkpoint_images.recorded_unsaved(controller.state['messages'], operator.checkpoint_id)
                      if review['scope'] == 'before_restore' else [])
        scopes, names = _restore_bindings(ui, controller, operator.checkpoint_id, warnings)
        # Before the safety capture: what is unsaved now is what this restore discards.
        unsaved = checkpoint_images.unsaved_images(ui.bpy)
        # The document after this Restore is the one open now, read natively: never a path the snapshot recorded.
        restored_document.begin(getattr(controller.checkpoints, 'root', None))
        _quiesce_jobs()
        if resources.prepared is not None:
            safety, resources.safety_capture = ui.capture_checkpoint(controller, purpose='safety', _retain_native=True)
            if (safety.get('state') != 'READY' or safety.get('protected') is not True
                    or safety.get('purpose') != 'safety'):
                raise RuntimeError('The complete protected safety checkpoint was not acknowledged')
        else:
            safety = ui.capture_checkpoint(controller, purpose='safety')
        with checkpoint_store_text.awaited():   # Each before-image the Restore puts back: waited out, not refused.
            for _, _, item in plan:
                controller.checkpoints.journal(safety['id'], Path(item['root']), item['path'], restore_entry=item)
        ui.remember_draft(controller)
        notice = _safety_notice(controller, operator.checkpoint_id, safety, unsaved)
        ui._restoring_snapshot = True
        try:
            with ui.bpy.context.temp_override(window=ui.main_window()):
                if resources.prepared is not None:
                    native_ran = True
                    opened = resources.native.restore(resources.prepared, resources.safety_capture) is True
                else:
                    result = ui.bpy.ops.wm.open_mainfile(filepath=str(recovery), load_ui=False, use_scripts=False)
                    opened = 'FINISHED' in result
            if not opened:
                raise RuntimeError('Angelo did not finish opening the recovery scene')
        except Exception as error:
            if resources.prepared is not None and resources.native.failed_restore_safety() == safety['id']:
                # Native Restore freed the previous document but could not install the selected
                # state. Reload the exact pre-Restore document from the protected safety capture,
                # whose pin must close before it becomes a recovery source.
                resources.release_safety(controller, warnings)
                reload_failures = len(warnings)
                # Transient install faults are retried before anything else changes.
                for _attempt in range(2):
                    if _reload_safety(ui, controller, resources.native, safety, warnings, kept):
                        del warnings[reload_failures:]
                        warnings.extend(kept)
                        raise _SafetyReloaded(_error(controller, error)) from error
                    if resources.native.failed_restore_safety() != safety['id']:
                        break
                # Still refused: an add-on load handler edits the document on every load. Reload the
                # exact pre-Restore state with add-on load handlers suspended, so nothing is lost.
                if resources.native.failed_restore_safety() == safety['id']:
                    suspended = _suspend_load_handlers(ui)
                    try:
                        if _reload_safety(ui, controller, resources.native, safety, warnings, kept):
                            del warnings[reload_failures:]
                            warnings.extend(kept)
                            raise _SafetyReloaded(_error(controller, error), _handler_owners(suspended)) from error
                    finally:
                        _resume_load_handlers(suspended)
                install_failed = opened = True
            # A handler can fail after native file reading already replaced the
            # document. The unique working-copy path is additional real evidence.
            opened = opened or ui.bpy.data.filepath == str(recovery)
            if not opened:
                raise
            warnings.append('The recovery scene opened, but its load reported: ' + _error(controller, error))  # i18n: stored diagnostic
        # Native consumption has finished. The protected safety record remains,
        # but its capture pin must close before its journal can own file effects.
        resources.release_safety(controller, warnings)
        restored_document.adopt_or_say(warnings, controller.redact)   # The document open at the Restore, never the copy.
        try:
            with change_clock.awaited():   # Each backup put back: waited out; a failure keeps its file progress.
                since = {} if resources.recovery_owner is None else {"recovery": resources.recovery_owner}
                file_count = controller.checkpoints.restore_since(operator.checkpoint_id, plan, **since)
        except Exception as error:
            file_progress = getattr(error, 'restored_files', None)
            if type(file_progress) is not int or not 0 <= file_progress <= len(plan):
                file_progress = None
            warnings.append('File restoration failed: ' + _error(controller, error))  # i18n: stored diagnostic
        resources.release_recovery(controller, warnings)
        _finish_chats(ui, controller, operator.checkpoint_id, scopes, record, file_count, warnings, names)
        _refresh_views(ui, warnings)
        # Files that actually changed: rewriting a file that already holds its restored bytes changes nothing.
        changed = getattr(file_count, 'changed', file_count)
        if warnings:
            progress = ('The completed file count is unknown.' if file_progress is None else  # i18n: stored English outcome
                str(file_progress) + ' file changes were restored before the file error.') if file_count is None else (  # i18n: stored English outcome
                    str(changed) + ' file changes were restored.')  # i18n: stored English outcome
            text = ('The scene was replaced, but the recorded Sculpt state could not be installed and the safety '  # i18n: stored English outcome
                    'snapshot could not be reloaded, so the scene lacks recorded Sculpt work. ' if install_failed else
                    'The scene was replaced by ' + review['restored'] + ', but recovery is incomplete. ') + progress  # i18n: stored English outcome
            text += '\n' + '\n'.join(warnings) + '\nInspect the scene and workspace files. Undo restore opens safety snapshot ' + safety['id'] + '; no automatic rollback or retry was performed.'  # i18n: stored English outcome
        outcome = {'text': text} if warnings else restore_outcome(review, changed)  # The success notice also carries its template.
        with changing(controller, notice):
            notice.pop('i18n', None)
            notice.update(outcome, restore_state='partial' if warnings else 'complete', scene_restored=True)
            notice['recovery_copy_open'] = restored_document.copy_open(warnings)   # Said plainly.
            if file_count is not None or file_progress is not None:
                notice['restored_files'] = changed if file_count is not None else file_progress
        _note_pixels(controller, unsaved, never_held)
        controller.version += 1
        failure = _save(controller)
        if failure:
            warning = 'The current recovery outcome could not be saved: ' + failure  # i18n: stored diagnostic
            warnings.append(warning)
            with changing(controller, notice):
                notice.update(restore_state='partial', text=notice['text'] + '\n' + warning +
                    '\nThe earlier saved safety link remains available. Inspect before retrying; safety snapshot ' + safety['id'] + '.')  # i18n: stored English outcome
            controller.version += 1
        if warnings:
            operator.report({'WARNING'}, ui_text.rpt_('The scene was restored, but recovery is incomplete. Inspect this chat and Undo restore; '
                                                       'safety snapshot {snapshot}', snapshot=safety['id']))
        elif unsaved:
            operator.report({'WARNING'}, ui_text.rpt_(checkpoint_images.DISCARDED, images=checkpoint_images.names(unsaved)))
        return {'FINISHED'}
    except _SafetyReloaded as error:
        resources.release_recovery(controller, warnings)
        # Every chat now addresses the reloaded document, exactly as after Undo restore.
        safety_id = notice['restore_checkpoint']
        reload_scopes = {}
        for target in ui._controllers.values():
            try:
                reload_scopes[target.state['id']] = target.project_scope_for_restore(
                    safety_id, **({} if target is controller else {'source_controller': controller}))
            except (OSError, ValueError, TypeError) as scope_error:
                warnings.append('Chat ' + target.state['id'] + ' public notes remain isolated: ' + _error(target, scope_error))  # i18n: stored diagnostic
        try:
            safety_record = controller.checkpoints.load(safety_id)
        except (OSError, ValueError, KeyError) as load_error:
            safety_record = {'created': float('inf')}
            warnings.append('Chat history annotation needs review: ' + _error(controller, load_error))  # i18n: stored diagnostic
        _finish_chats(ui, controller, safety_id, reload_scopes, safety_record, 0, warnings, names)
        _refresh_views(ui, warnings)
        # The native reason is an English diagnostic: kept as restore_reason, never inside the translated sentence.
        with changing(controller, notice):  # Under the chat's lock, then marked (transcript_rows).
            if error.suspended:  # One suspended add-on edits the document on every load. Which one is unknown: the
                # native check sees the change, not its author, so all are named as candidates, none as the culprit.
                notice.update(restore_state='not_applied', scene_reloaded=True, load_handlers_suspended=list(error.suspended),
                              restore_reason=str(error), **ui_text.notice(
                    'Restore was not applied: the restored scene could not be installed because one of these add-ons changes '
                    'the file when it loads: {addons}. The document was reloaded exactly from the protected safety snapshot '
                    'taken before Restore, with their load handlers suspended for that reload, so nothing was lost. Their '
                    'setup for a newly opened file was skipped for this document and runs again the next time a file is '
                    'opened. Disable the add-on that changes the file, then Restore again. No workspace files were changed. '
                    'Safety snapshot {snapshot} stays available.',
                    addons=', '.join(error.suspended), snapshot=notice['restore_checkpoint']))
            else:
                notice.update(restore_state='not_applied', scene_reloaded=True, restore_reason=str(error), **ui_text.notice(
                    'The recovery scene could not be installed, so the document was reloaded exactly from the protected '
                    'safety snapshot taken before Restore.\nNo workspace files were changed. Safety snapshot {snapshot} '
                    'stays available.', snapshot=notice['restore_checkpoint']))
            if warnings:  # Stored diagnostics are English; the stored text is then the display text.
                notice.pop('i18n', None)
                notice['text'] += '\n' + '\n'.join(warnings)
                notice['recovery_copy_open'] = restored_document.copy_open(warnings)   # Said plainly.
        _note_pixels(controller, notice.get('unsaved_images'), [])
        controller.version += 1
        failure = _save(controller)
        if failure:
            with changing(controller, notice):
                notice.pop('i18n', None)
                notice['text'] += '\nThe outcome could not be saved: ' + failure  # i18n: stored diagnostic
        if error.suspended:
            operator.report({'WARNING'}, ui_text.rpt_('Restore was not applied and nothing was lost: one of these add-ons '
                                                      'changes the file when it loads: {addons}. Disable that add-on, '
                                                      'then Restore again',
                                                      addons=', '.join(error.suspended)))
        else:
            operator.report({'WARNING'}, ui_text.rpt_('Restore failed; the document was reloaded from safety snapshot {snapshot}',
                                                      snapshot=notice['restore_checkpoint']))
        return {'FINISHED'}
    except Exception as error:
        resources.release_recovery(controller, warnings)
        if opened:
            # Unexpected post-open exceptions must not erase the durable safety
            # reference or misrepresent an already-replaced scene as a no-op.
            if notice is not None:
                with changing(controller, notice):
                    notice.update(restore_state='partial', scene_restored=True, **ui_text.notice(
                        'The recovery scene opened, but recovery finalization failed: {error}\nInspect before retrying. '
                        'Undo restore opens safety snapshot {snapshot}.', error=_error(controller, error), snapshot=notice['restore_checkpoint']))
                _note_pixels(controller, notice.get('unsaved_images'), never_held)
                controller.version += 1
                _save(controller)   # Durable now, as every outcome; a failed save leaves it marked for the next one.
            operator.report({'WARNING'}, ui_text.display_notice(notice) if notice else ui_text.rpt_('The scene opened but recovery is incomplete'))
            return {'FINISHED'}
        if notice is not None:
            with changing(controller, notice):
                notice.update(restore_state='not_applied', **ui_text.notice(
                    'The recovery scene was not opened: {error}\nThe protected safety snapshot is still available through Undo restore.',
                    error=_reason(controller, error)))
            controller.version += 1
            _save(controller)  # No scene was opened; the pre-open failure is reported below.
        reason = _reason(controller, error)
        operator.report({'ERROR'}, display_text.shown(reason) if isinstance(reason, display_text.Text) else reason)
        return {'CANCELLED'}
    finally:
        resources.release_recovery(controller, warnings)
        if resources.native is not None:
            resources.native.clear_failed_restore()  # A later document never inherits the reload admission.
        # Like File > Open, an add-on handler that raised is reported, never a Restore failure.
        if native_ran and getattr(resources.native, 'restore_handler_errors', lambda: 0)():
            operator.report({'WARNING'}, ui_text.rpt_("An add-on's file handler raised an error during Restore; "
                                                      "see the system console for details"))
        ui._restoring_snapshot = False
        if opened or native_ran:
            write_roots.on_snapshot_restored(getattr(ui, 'bpy', None))
