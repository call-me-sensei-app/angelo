# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The open document's identity across save, quit, crash and reopen, so a chat keeps working on its own file.

A chat binds to ``ui.document_key()``: ``(load_serial, scene_uid)``. ``document_continuity`` enforces
fail-closed matching across stamped files, untouched unstamped files, Angelo save chains, and private
Auto Save / Last Session recovery receipts. Main thread. No bpy at import.
"""

import os
import re
import uuid

from . import document_continuity as continuity, document_file_identity
from .ui_text import n_

PROPERTY = "_angelo_document_id"
AWAITING = n_("This chat works on {file}. Open that file to continue, or continue in a new chat.")
UNSAVED = n_("This chat's file was never saved. Recover Auto Save or continue in a new chat.")
SAVE_FAILED = n_("Angelo couldn't save this chat. {why} The chat keeps working, but what happens in it now may be "
                 "lost if Angelo quits.")
LEFT_STAGES = "The Blender file was opened again; previews and staged jobs of the earlier load were discarded"  # i18n: tool-result error returned to the model
LEFT_CALLS = "The Blender file was opened again; observe the scene again before editing"  # i18n: tool-result error returned to the model
_ID = re.compile(r"[0-9a-f]{32}")
MAX_PATH = 32767

_open = (None, None, "", None)   # (load serial, open document id, path, file_identity)
_previous = None   # At load_pre: (id, path, file) of outgoing document.
_leaving = None    # Between load_pre and load_post: ((id, path, file, stamped, gen), [(chat, key, names)]).
_saving = []       # Stack of save_pre targets so nested/failed saves never drop an outer document save.


def _local(scene):
    return getattr(scene, "library", None) is None and getattr(scene, "override_library", None) is None


def stored_state(scenes):
    """(id_or_None, state) across local scenes: ``"stamped"``, ``"unstamped"``, or ``"conflicting"``."""
    return document_file_identity.stored_state(scenes, PROPERTY, _ID, _local)


def stored(scenes):
    return stored_state(scenes)[0]


def file_identity(path):
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        document_file_identity.note_gen(None, None)
        return None
    document_file_identity.note_gen(path, info)
    return _identity_of(info)


_identity_of = document_file_identity.identity_of


def loaded_file_identity(path):
    return document_file_identity.at_load(path, file_identity, same_file)


def saved_file_identity(path):
    return document_file_identity.at_save(path)


def same_file(recorded, file):
    if recorded is None or file is None or len(recorded) != 3 or len(file) != 3:
        return False
    return list(recorded[1:]) == list(file[1:]) if (recorded[2] or file[2]) else list(recorded[:2]) == list(file[:2])


def current(ui):
    """The open document's id; derived on first use after a load (``after_load`` sets it at every load)."""
    global _open
    if _open[0] != ui._document_serial or _open[1] is None:
        path = ui.bpy.data.filepath or ""
        found, state = stored_state(ui.bpy.data.scenes) if path else (None, "unstamped")
        ident = file_identity(path) if path else None
        gen = document_file_identity.last_gen(path) if (path and ident is not None) else None
        _open = (ui._document_serial, found or uuid.uuid4().hex, path, ident)
        continuity.note_open(ui._document_serial, stamped=(state == "stamped"), state_dir=continuity.state_dir_of(ui),
                             file_gen=gen, conflicting=(state == "conflicting"))
        continuity.sync_native_id(_open[1], stamped=(state == "stamped"), file_id=ident, file_gen=gen)
    return _open[1]


def is_stamped(ui):
    """Whether the open document's id came from disk or verified recovery (not an ephemeral random UUID)."""
    current(ui)
    return continuity.is_stamped(ui._document_serial)


def _open_context(ui=None, chat=None):
    stamped, rec_unsaved, saved_dir, gen, conflict = continuity.open_meta(getattr(ui, "_document_serial", None))
    state_dir = (continuity.state_dir_of(ui, chat) if ui is not None
                 else (saved_dir or continuity.state_dir_of(None, chat)))
    return dict(stamped=stamped, recovered_unsaved=rec_unsaved,
                state_dir=state_dir, incoming_gen=gen, conflicting=conflict)


def document_path(ui):
    current(ui)
    return _open[2]


def open_document(ui):
    current(ui)
    return _open[1:]


def _canonical(path):
    return continuity.canonical(path)


def same_document(recorded_id, recorded_path, identity, path, recorded_file=None, file=None, *,
                  stamped=True, recovered_unsaved=False, state_dir=None, recorded_stamped=None,
                  recorded_gen=None, incoming_gen=None, conflicting=False):
    return continuity.same_document_match(
        recorded_id, recorded_path, identity, path, recorded_file, file, same_file=same_file, stamped=stamped,
        recovered_unsaved=recovered_unsaved, state_dir=state_dir, recorded_stamped=recorded_stamped,
        recorded_gen=recorded_gen, incoming_gen=incoming_gen, conflicting=conflicting)


def same_place(recorded_id, recorded_path, identity, path, *, stamped=True, state_dir=None,
               recorded_stamped=None, conflicting=False):
    return continuity.same_place_match(
        recorded_id, recorded_path, identity, path, stamped=stamped, state_dir=state_dir,
        recorded_stamped=recorded_stamped, conflicting=conflicting)


def elsewhere(record, identity, path, file, *, stamped=True, recovered_unsaved=False, state_dir=None,
              incoming_gen=None, conflicting=False):
    return continuity.elsewhere_match(
        record, identity, path, file, same_file=same_file, stamped=stamped, recovered_unsaved=recovered_unsaved,
        state_dir=state_dir, incoming_gen=incoming_gen, conflicting=conflicting)


def _text(value, limit):
    return document_file_identity.valid_text(value, limit)


def clean_record(value):
    return document_file_identity.clean_record(value, _ID, MAX_PATH)


def _display(path):
    return document_file_identity.display_name(path)


def unattended():
    from .document_scene import unattended as background
    return background()


def _chat_of_window(chat):
    return (getattr(chat, "remote_executor", None) is None and not getattr(chat, "hosted_in_worker", False)
            and getattr(chat, "chat_host", None) is None)


def _bound_here(chat, ui):
    document = getattr(chat, "document", None)
    return (_chat_of_window(chat) and document is not None and document[0] == ui._document_serial
            and not chat.document_invalid and getattr(chat, "awaited_file", None) is None)


def _scene_name(ui, uid):
    return next((scene.name_full for scene in ui.bpy.data.scenes if scene.session_uid == uid), None)


def _scene_uid(ui, names):
    scenes = list(ui.bpy.data.scenes)
    for name in names:
        found = next((scene.session_uid for scene in scenes if name and scene.name_full == name), None)
        if found is not None:
            return found
    return scenes[0].session_uid if len(scenes) == 1 else 0


def _each(chats, action):
    """``action`` for every chat; one chat's failure never stops another's nor the handler."""
    for chat in list(chats):
        try:
            action(chat)
        except Exception as error:
            print("Angelo: chat %s's document binding failed (%s)" % (
                getattr(chat, "state", {}).get("id", "?"), type(error).__name__), flush=True)


def remember(chat, ui, *, saved=False, persist=False):
    """Record the file ``chat`` works on, for a relaunch. True when the record changed."""
    if unattended() or not _bound_here(chat, ui):
        return False
    identity, path, file = open_document(ui)
    doc_stamped, _rec_unsaved, _sdir, doc_gen, _conflict = continuity.open_meta(ui._document_serial)
    if not _text(path, MAX_PATH):
        path = ""
    old = clean_record(chat.state.get("document_file"))
    live = _scene_name(ui, chat.document[1])
    same = old is not None and old["id"] == identity and old["path"] == path
    kept = old["scene"] if same and old["scene"] else None
    scene = (kept if kept and (not saved or live is None) else live) or kept or ""
    record = {"id": identity, "path": path, "scene": scene, "file": file, "stamped": bool(doc_stamped)}
    if doc_gen is not None:
        record["gen"] = doc_gen
    record = clean_record(record) or dict(record, scene="")
    if record == old:
        return False
    with chat.lock:
        chat.state["document_file"] = record
    if getattr(ui, "_sessions", None) is not None and chat.state.get("id") in ui._sessions.records:
        ui._sessions.note(chat.state)
    if persist:
        from .document_work import save_quietly
        save_quietly(chat)
    return True


def restore(chat, ui):
    """Bind a restored chat to the open document when continuity is proven, else wait and offer."""
    from .document_work import holds_document_work
    record = clean_record(chat.state.get("document_file"))
    continuity.refresh_ledger(continuity.state_dir_of(ui, chat))
    if record is None or unattended() or not _chat_of_window(chat) or not holds_document_work(chat):
        chat.set_document(ui.document_key())
    elif same_document(record["id"], record["path"], *open_document(ui)[:2], record["file"], open_document(ui)[2],
                       **_open_context(ui, chat), recorded_stamped=record.get("stamped"),
                       recorded_gen=record.get("gen")):
        _bind(chat, ui, [record["scene"]])
    else:
        chat.awaited_file = record
        chat.version += 1
        from .document_offer import post
        post(chat, ui)


def _leave(chat):
    chat._script_consent = None
    chat.invalidate_native_stages(LEFT_STAGES)
    chat.cancel_tools(LEFT_CALLS)
    if chat.busy or getattr(chat, "voice", None) is not None:
        chat.stop(LEFT_CALLS)


def _bind(chat, ui, names, before=None, *, replaced=True):
    """Rebind ``chat`` to the open document and mark scene evidence stale."""
    from .document_work import stale_memory
    key = (ui._document_serial, _scene_uid(ui, names))
    chat.awaited_file, chat.document_leaving, chat.document_invalid = None, False, False
    chat.offered_file = None
    chat.document = key
    if replaced:
        stale_memory(chat, "restart", rescope=False)
    try:
        if before is not None:
            from .checkpoint_scene_map import continues
            continues(key, before)
    finally:
        remember(chat, ui, saved=True, persist=True)
        chat.version += 1


def _await(chat, ui, outgoing, names):
    scene = next((name for name in names if name), "")
    raw = {"id": outgoing[0], "path": outgoing[1], "scene": scene, "file": outgoing[2]}
    if type(outgoing[3]) is bool:
        raw["stamped"] = outgoing[3]
    if outgoing[4] is not None:
        raw["gen"] = outgoing[4]
    record = clean_record(raw)
    chat.document_leaving, chat.document_invalid, chat.document = False, False, None
    fallback = {"id": outgoing[0], "path": "", "scene": "", "file": None}
    if type(outgoing[3]) is bool:
        fallback["stamped"] = outgoing[3]
    chat.awaited_file = record or fallback
    chat.version += 1
    from .document_offer import post
    post(chat, ui)


def _completes(ui):
    handlers = getattr(getattr(getattr(ui, "bpy", None), "app", None), "handlers", None)
    return bool(handlers) and getattr(ui, "document_load_post", 0) in handlers.load_post and _load_failed in handlers.load_post_fail


def leaving(ui, filepath=None):
    """``ui.document_load_pre``, before the load serial is renewed."""
    global _leaving, _previous
    document_file_identity.reading(filepath, file_identity)
    from .document_work import holds_document_work
    _leaving = None
    identity, path, file = open_document(ui)
    out_stamped, _rec, _sdir, out_gen, _conflict = continuity.open_meta(ui._document_serial)
    _previous = (identity, path, file)
    chats = list(ui._controllers.values())
    for chat in chats:
        chat.document_leaving = False
    if ui._restoring_snapshot or unattended() or not _completes(ui):
        return ()
    left = []

    def leave(chat):
        if not _bound_here(chat, ui) or not holds_document_work(chat):
            return
        record = clean_record(chat.state.get("document_file"))
        same = record is not None and record["id"] == identity and record["path"] == path
        names = [record["scene"] if same else None, _scene_name(ui, chat.document[1])]
        chat.document_leaving = True
        left.append((chat, chat.document, names))
        _leave(chat)
    _each(chats, leave)
    _leaving = ((identity, path, file, out_stamped, out_gen), left)
    return tuple(chat for chat, _key, _names in left)


def follow(ui, left):
    _each([chat for chat in ui._controllers.values() if chat not in left and getattr(ui, "_controller", None)],
          lambda chat: chat.set_document(ui.document_key()))


def after_load(ui, *, failed=False):
    """``ui.document_load_post`` / ``load_post_fail``: resolve open document identity and rebind/offer/invalidate."""
    global _open, _leaving, _previous
    from .chat_workspace_retention import reset_document_protection
    reset_document_protection()
    left, _leaving = _leaving, None
    previous, _previous = _previous or _open[1:], None
    state_dir = continuity.state_dir_of(ui)
    continuity.refresh_ledger(state_dir)
    identity, path, file, gen, stamped, rec_unsaved, conflicting = continuity.resolve_load(
        ui, previous, failed=failed, stored_state_fn=stored_state, loaded_file_fn=loaded_file_identity,
        prev_serial=_open[0])
    _open = (ui._document_serial, identity or uuid.uuid4().hex, path or "", file)
    continuity.note_open(ui._document_serial, stamped=stamped, recovered_unsaved=rec_unsaved,
                         state_dir=state_dir, file_gen=gen, conflicting=conflicting)
    continuity.sync_native_id(_open[1], stamped=stamped, file_id=file, file_gen=gen)
    if ui._restoring_snapshot or unattended():
        return
    incoming = _open[1:]
    ctx = _open_context(ui)
    left_set = {entry[0] for entry in (left[1] if left is not None else ())}

    def arrive(entry):
        chat, before, names = entry
        if failed:
            _bind(chat, ui, [_scene_name(ui, before[1])] + names, before, replaced=False)
            return
        out_id, out_path, out_file, out_stamped, out_gen = left[0]
        same = same_document(out_id, out_path, incoming[0], incoming[1], out_file, incoming[2], **ctx,
                             recorded_stamped=out_stamped, recorded_gen=out_gen)
        place = not same and same_place(out_id, out_path, incoming[0], incoming[1], stamped=ctx["stamped"],
                                        state_dir=ctx["state_dir"], recorded_stamped=out_stamped,
                                        conflicting=ctx["conflicting"])
        from .worker_ending import REPLACED, end_after_change
        end_after_change(chat, None if same or place else REPLACED)
        if same:
            _bind(chat, ui, names, before)
        elif place:
            _await(chat, ui, left[0], names)
        else:
            chat.document_leaving = False
            chat.set_document(ui.document_key())

    def waiting(chat):
        record = getattr(chat, "awaited_file", None)
        if record is not None:
            if same_document(record["id"], record["path"], incoming[0], incoming[1], record["file"], incoming[2],
                             **_open_context(ui, chat), recorded_stamped=record.get("stamped"),
                             recorded_gen=record.get("gen")):
                _bind(chat, ui, [record["scene"]])
            else:
                from .document_offer import post
                post(chat, ui)
        elif (chat not in left_set and getattr(chat, "document_invalid", False) and _chat_of_window(chat)
              and (saved := clean_record(chat.state.get("document_file"))) is not None and saved["path"]):
            # File A -> File New / B -> File A in the same process: rebind exact A, or offer CHANGED if A was edited.
            cctx = _open_context(ui, chat)
            if same_document(saved["id"], saved["path"], incoming[0], incoming[1], saved["file"], incoming[2],
                             **cctx, recorded_stamped=saved.get("stamped"), recorded_gen=saved.get("gen")):
                _bind(chat, ui, [saved["scene"]])
            elif same_place(saved["id"], saved["path"], incoming[0], incoming[1], stamped=cctx["stamped"],
                            state_dir=cctx["state_dir"], recorded_stamped=saved.get("stamped"),
                            conflicting=cctx["conflicting"]):
                _await(chat, ui, (saved["id"], saved["path"], saved["file"], saved.get("stamped"), saved.get("gen")),
                       [saved["scene"]])
    _each(left[1] if left is not None else (), arrive)
    if not failed:
        _each(ui._controllers.values(), waiting)


def _restore_stamps(prior):
    document_file_identity.restore_stamps(prior, PROPERTY)


def after_save(ui):
    """``ui.document_save_post``: advance continuity chain, update bound chats, and re-evaluate waiting offers."""
    global _open
    entry = _saving.pop() if _saving else None
    target, prior = entry if isinstance(entry, tuple) else (entry, ())
    from . import chat_workspace
    if not chat_workspace.saved_document(ui, target):
        _restore_stamps(prior)
        return
    path = ui.bpy.data.filepath
    prev_path, prev_file = _open[2], _open[3]
    was_stamped, _rec, _sdir, prev_gen, _conflict = continuity.open_meta(ui._document_serial)
    same_target = bool(prev_path and path and _canonical(prev_path) == _canonical(path))
    file = saved_file_identity(path)
    gen = document_file_identity.last_gen(path) if file is not None else None
    _open = (ui._document_serial, current(ui), path, file)
    _found, state = stored_state(ui.bpy.data.scenes)
    now_stamped, state_dir = (state == "stamped"), continuity.state_dir_of(ui)
    continuity.note_open(ui._document_serial, stamped=now_stamped, state_dir=state_dir,
                         file_gen=gen, conflicting=(state == "conflicting"))
    continuity.sync_native_id(_open[1], stamped=now_stamped, file_id=file, file_gen=gen)
    active_files = [rec["file"] for chat in ui._controllers.values()
                    if (rec := clean_record(chat.state.get("document_file"))) and rec.get("file")]
    continuity.record_save(state_dir, _open[1], path, prev_file if same_target else None, file,
                           same_file=same_file, stamped=now_stamped,
                           was_previously_stamped=(was_stamped if same_target else True),
                           previous_gen=(prev_gen if same_target else None), active_files=active_files)
    _each(ui._controllers.values(), lambda chat: remember(chat, ui, saved=True, persist=True))
    from .document_offer import post
    for chat in list(ui._controllers.values()):
        if same_target and getattr(chat, "awaited_file", None) is not None:
            post(chat, ui)
        elif getattr(chat, "offered_file", None) is not None:
            chat.version += 1


def stamp(ui, filepath):
    if ui._capturing_checkpoint or getattr(ui, "_restoring_snapshot", False) or unattended():
        return
    prior = []
    if filepath:
        identity = current(ui)
        for scene in ui.bpy.data.scenes:
            if _local(scene) and scene.get(PROPERTY) != identity:
                had, prev = (PROPERTY in scene), scene.get(PROPERTY)
                try:
                    scene[PROPERTY] = identity
                    prior.append((scene, had, prev))
                except (TypeError, AttributeError, RuntimeError):
                    pass
    _saving.append((filepath or "", prior))


def _before_save(filepath=""):
    from . import ui
    stamp(ui, filepath)


def _save_failed(filepath=""):
    try:
        from . import ui
        if ui._capturing_checkpoint or getattr(ui, "_restoring_snapshot", False) or unattended():
            return
    except ImportError:
        pass
    if _saving:
        entry = _saving.pop()
        if isinstance(entry, tuple):
            _restore_stamps(entry[1])


def _load_failed(filepath=""):
    from . import ui
    after_load(ui, failed=True)


HANDLERS = (("save_pre", _before_save), ("save_post_fail", _save_failed), ("load_post_fail", _load_failed))


def register():
    import bpy
    for name, cb in HANDLERS:
        bpy.app.handlers.persistent(cb)
        handlers = getattr(bpy.app.handlers, name)
        if cb not in handlers:
            handlers.append(cb)


def unregister():
    import bpy
    for name, cb in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        while cb in handlers:
            handlers.remove(cb)
