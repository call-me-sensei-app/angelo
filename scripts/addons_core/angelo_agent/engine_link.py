# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine live link: edit a game-engine asset in Angelo and update it live in the engine. Main thread; every
engine through its adapter (``engine_link_assets.adapter``).

* Off until ``start()``; listens on loopback (``engine_link_server``), writes the record (``engine_link_protocol``).
* Requests (``open``) wait as ``pending`` for the card (``engine_link_ui``); ``accept`` opens .blend or working .blend.
* While linked, changes stream via ``engine_link_cadence``; saving writes back non-.blend assets and tells editors.

doc/angelo/engine_link.rst is the contract; doc/angelo/godot_link.rst is Godot's."""

import os, secrets, sys, time  # noqa: E401

import bpy

from . import app_launch  # noqa: E402  Engine's Blender binary (launcher on Linux, started outside Angelo).
from . import (engine_link_assets as assets, engine_link_cadence as cadence, engine_link_facts as facts,
               engine_link_protocol as protocol, engine_link_reads as reads, live_windows,
               engine_link_import, engine_link_saves, owned_paths, private_roots, scene_changes, web_link_live,
               edit_tool_hold, engine_link_announce as announce)
# Following the scene: which one, and when it changed (re-exported: the link's other modules and tests use these names).
from . import engine_link_follow as follow, grant_gestures
from .engine_link_follow import _followed, _on_depsgraph, _on_edit, _window, scene_key  # noqa: F401

POLL_SECONDS = 0.1         # engine_link_cadence.MIN_GAP_SECONDS is this tick.
REQUEST_SECONDS = 600.0    # A request nobody answered expires.

_MODULE = sys.modules[__name__]   # This module, whose state the live frames read (engine_link_live.publish).
follow.link = _MODULE             # And the scene-following functions (engine_link_follow).
hooks = {"request": None, "withdraw": None, "changed": None}   # engine_link_ui's card and redraws.
_state = {"server": None, "token": None, "record": None, "pending": None, "session": None, "opening": None,
          "dirty_at": None, "exporting": False, "last_ms": 0.0, "exported_at": None, "awaiting": frozenset(),
          "scene": None, "folder": None, "window": None,
          "version": 0, "reports": [], "error": None, "writing": False, "edit_notice": False,
          "writeback": None, "facts": facts.new(), "saves": 0, "links": 0, "announce": []}
# facts: pushes/saves/acks; saves, links: per-process counters; dirty_at, exported_at, awaiting: cadence.


class LinkBusy(RuntimeError):
    """Another running Angelo already has the engine link."""


def running():
    return _state["server"] is not None


def session():
    """The linked asset (``engine_link_assets.Asset``) or None."""
    found = _state["session"]
    return found["asset"] if found else None


def pending():
    """The request waiting for the person: {"asset", "client" (None: the agent's), "id", "project_name"...} or None."""
    return _state["pending"]


def clients():
    server = _state["server"]
    return server.clients() if server is not None else {}


def editors(live=False):
    """Connected editors of the linked asset's engine and project (0 if unlinked); ``live``: live-scene editors."""
    found = _state["session"]
    if found is None:
        return 0
    return len([info for info in clients().values() if assets.serves(found["asset"], info, live)])


def _notify(name, *args):
    hook = hooks.get(name)
    if hook is not None:
        try:
            hook(*args)
        except Exception as error:  # A drawing problem never breaks the link.
            print("Angelo: engine link UI:", type(error).__name__, error)


# Turning it on and off -------------------------------------------------------------------------------------------

def start():
    """Listen for the engines' plugins; raises LinkBusy when another Angelo has the link, OSError when it can't."""
    if running():
        return
    from . import app_version, engine_link_server
    token = secrets.token_bytes(32)
    folder = private_roots.mkdtemp("angelo-engine-link-")   # The live exports.
    server = None
    record = protocol.record_path()
    try:   # The record last: a failure before it leaves nothing behind.
        server = engine_link_server.LinkServer(token, {"name": "Angelo",
                                                      "version": app_version.display(app_version.current())})
        app = "" if bpy.app.background else protocol.app_bundle(bpy.app.binary_path)   # None for a background session.
        protocol.write_record(record, {"protocol": protocol.PROTOCOL, "port": server.port, "pid": os.getpid(),
                                       "token": token.hex(), "app": app,
                                       "binary": app_launch.launcher(bpy.app.binary_path),
                                       "platform": sys.platform})
    except BaseException as error:
        if server is not None:
            server.close()
        owned_paths.remove_tree(folder)   # The folder made above (private_roots records it).
        if isinstance(error, FileExistsError):
            raise LinkBusy(error.args[0] if error.args else 0) from None
        raise
    from .engine_link_writeback import WriteBack
    from .engine_link_agent import agent_acting   # Only the person's own switch lifts held requests, never an agent's.
    held = _state.get("agent_policy") if agent_acting() else None
    _state.update(server=server, token=token, record=str(record), error=None, folder=folder,
                  agent_policy=held or facts.new_policy(),
                  writeback=_state["writeback"] or WriteBack())   # One writer per process: file order kept.
    _listen()
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=POLL_SECONDS, persistent=True)
    _notify("changed")


def stop():
    """Stop listening: tell the editors, drop the session and the request, remove the record. True when it was on."""
    server = _state["server"]
    if server is None:
        return False
    _end("stopped")
    if _state["pending"] is not None:
        _withdraw()
    _written()   # Ends already reported reach the editors first; then the link is off: "ended" now, even of a
    announce.flush(_state, force=True)   # write-back still running, whose save witness goes with the link.
    _state["saved_identities"] = {}
    _state["server"] = None
    server.close()
    protocol.remove_record(_state["record"])
    _unlisten()
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    if _state["folder"]:
        owned_paths.remove_tree(_state["folder"])   # Only the folder Angelo made (owned_paths).
    _state.update(token=None, record=None, folder=None, dirty_at=None, opening=None, window=None)
    _notify("changed")
    return True


# Requests from the editors --------------------------------------------------------------------------------------------

def _reply(client, header):   # After any message still waiting (engine_link_announce): never overtaking one.
    _send(lambda: _reply_now(client, header))
def _reply_now(client, header):
    if _state["server"] is not None and client is not None:
        _state["server"].send(client, header)
def _handle(client, header, info=None, lookup=None, seq=None):   # engine_link_reads.Inbox: info, resolve, order.
    kind = header["type"]
    if kind == "connected":   # The indicators say whether an editor is there to see the asset.
        _notify("changed"); return
    if kind == "disconnected":
        facts.forget(_state["facts"], client); web_link_live.forget(client)
        from . import engine_link_bidirectional as _bidir
        _bidir.clear_sync_state(client)
        try:
            from .studios.rig_anim_studio.live_cage_stream import invalidate_client_topology
            invalidate_client_topology(client)
        except Exception:
            pass
        found = _state["pending"]
        if found is not None and found["client"] == client:
            _withdraw()
        _notify("changed"); return
    if kind in {"sync_delta", "transform_sync", "camera_sync", "material_sync", "material_params", "param_update", "material_status", "blob_have", "blob_need"}:
        linked, srv = _state["session"], _state["server"]
        cinfo = info if info is not None else (srv.info_of(client) if srv is not None else {})
        if linked is not None and assets.serves(linked["asset"], cinfo) and "bidirectional" in assets.capabilities(cinfo):
            from . import engine_link_bidirectional as _bidir
            _bidir.handle_inbound(bpy, srv, client, cinfo, header, scene=_followed(_window())[0])
        return
    if kind == "status":
        code = header.get("code")
        if code == "resync":   # A web page's delta didn't fit what it shows: a full frame now.
            web_link_live.resync(client)
            _state["dirty_at"] = cadence.FORCED
            return
        if code in {"cage_failed", "cage_topo_failed", "reimported", "previewed"}:
            try:
                from .studios.rig_anim_studio.live_cage_stream import invalidate_client_topology
                invalidate_client_topology(client)
            except Exception:
                pass
        _state["reports"] = (_state["reports"] + [dict(header, client=client)])[-20:]
        if _state["session"] is not None and _state["server"] is not None:
            facts.from_editor(_state["facts"], _state["session"]["asset"], client, _state["server"].info_of(client),
                              header)
        return
    grant_gestures.landed()   # Another app's request (its card, a file it opens): a dialog's OK was not for it.
    request_id = str(header.get("id", ""))[:64]
    server = _state["server"]
    info = info if info is not None else server.info_of(client) if server is not None else {}   # Also one that left.
    engine = info.get("engine", "godot")
    adapter = assets.adapter(engine)
    if adapter is None:   # One listener serves every engine; each has an adapter, or its requests are refused.
        _reply(client, {"type": "refused", "id": request_id, "code": "engine",
                        "message": "This Angelo can't link with %s yet" % engine[:40]})
        return
    linked = _state["session"]
    if kind == "close":   # By the engine's name: file needn't resolve now (moved, deleted, or name-only).
        ident = str(header.get("asset", ""))[:1024]
        if linked is not None and linked["asset"].ident == ident and assets.serves(linked["asset"], info):
            _end("engine")
        _reply(client, {"type": "closed", "id": request_id, "asset": ident})
        return
    try:
        asset = adapter.resolve(header) if lookup is None else lookup.value(header.get("asset", ""))   # Off thread.
    except assets.AssetError as error:
        _reply(client, {"type": "refused", "id": request_id, "code": error.code, "message": error.english()})
        return
    if linked is not None and linked["asset"] == asset:   # Already open: this editor joins and gets it now.
        _reply(client, {"type": "opened", "id": request_id, "asset": asset.ident})
        _state["dirty_at"] = cadence.FORCED
        return
    old = _state["pending"]
    if seq is not None and seq < _state.get("card_seq", 0):   # Sent before one that had a card, read later (10-N2b).
        return _reply(client, {"type": "refused", "id": request_id, "code": "superseded", "message": "Superseded"})
    if old is not None:   # Its card goes first: no answer on it may reach this newer request.
        _reply(old["client"], {"type": "refused", "id": old["id"], "code": "superseded",
                               "message": "A newer request replaced this one"})
        _withdraw()
    _state["pending"] = {"asset": asset, "client": client, "id": request_id, "at": time.monotonic(),
                         "project_name": str(header.get("project_name") or os.path.basename(asset.project))[:200],
                         "node": str(header.get("node") or "")[:200], "live": "live" in assets.capabilities(info)}
    _state["card_seq"] = max(seq or 0, _state.get("card_seq", 0))   # Answered or not, later ones only from now.
    _reply(client, {"type": "pending", "id": request_id, "asset": asset.ident})
    _notify("request", _state["pending"])
    _attention()


def _attention():
    from . import desktop_os
    desktop_os.flash_taskbar()
def _withdraw(outcome="declined"):
    found, _state["pending"] = _state["pending"], None
    if found is not None:
        facts.request_ended(_state.setdefault("agent_policy", facts.new_policy()), found, outcome)
    _notify("withdraw")


def decline(code="declined", message="Not opened in Angelo", request=None):
    """Refuse the pending request (with ``request``, only while still pending); nothing opens."""
    found = _state["pending"]
    if found is None or request is not None and found is not request:
        return
    _reply(found["client"], {"type": "refused", "id": found["id"], "code": code, "message": message})
    _withdraw("failed" if code == "failed" else "declined")


def accept(window, request=None):
    """Open the pending asset in ``window`` (with ``request``, only while still pending): .blend directly, others via
    a working .blend imported when missing or changed. Returns the asset; raises OSError or RuntimeError."""
    _state.update(kept_previous=False, load_refused=False)   # This Open's, never an earlier one's.
    found = _state["pending"]
    if found is None or request is not None and found is not request:
        return None
    asset = found["asset"]
    try:   # Checked again as when it was named: an alias retargeted while the card waited is never read.
        source, checked = engine_link_import.recheck(asset)
    except assets.AssetError as error:
        decline("failed", error.english())
        raise RuntimeError(error.english()) from error
    if asset.kind != ".blend":
        try:
            assets.ensure_working_folder(asset)   # Refuses a working folder or file that is a link.
        except OSError:
            decline("failed", "Angelo couldn't use its working folder in the project")
            raise
    _withdraw("opened")
    # The session ends when a load replaces its document (_load_post, or below): a refused read keeps both.
    editable = asset.editable
    _state["opening"] = {"asset": asset, "client": found["client"], "id": found["id"], "checked": checked}
    result = None
    from . import file_trust   # The project's file trusted as Blender would open it, never as the session is.
    try:   # A raised open (a working file kept or stamped refused, shared_replace) is answered too: nothing waits.
        if asset.kind == ".blend":   # Blender's read is armed: any other file than the one checked fails it.
            result = _in(window, lambda: engine_link_import.open_blend(editable, checked,
                                                                       file_trust.default(editable)))
        elif engine_link_import.current(asset, source, checked):
            result = _in(window, lambda: bpy.ops.wm.open_mainfile(filepath=editable,
                                                                 use_scripts=file_trust.default(editable)))
        else:   # An existing working file no longer current is kept beside it as <name>.previous.blend.
            result = _in(window, lambda: engine_link_import.working_file(   # The link ends as it replaces the document.
                asset, _writing, source, checked, moved=lambda: _state.update(kept_previous=True),
                replacing=lambda: _end("replaced")))
    finally:
        if result is None or "FINISHED" not in result:
            _state["opening"] = None
            _reply(found["client"], {"type": "refused", "id": found["id"], "code": "failed",
                                     "message": "Angelo couldn't open the asset"})
    # The load handler didn't run (a background session): its check of the file read, here.
    if _state["opening"] is not None and not engine_link_import.read_checked(asset, checked, editable):
        _state["opening"], _state["load_refused"] = None, True
        _reply(found["client"], {"type": "refused", "id": found["id"], "code": "failed",
                                 "message": "The asset changed while Angelo opened it"})
    if "FINISHED" not in result or _state.pop("load_refused", False):
        raise RuntimeError("Angelo couldn't open " + asset.ident)
    if _state["opening"] is not None:   # The load handler didn't run: link now.
        _end("replaced")
        _begin(live_windows.first(bpy.context.window_manager, temporary=False) or window)
    return asset


def kept_previous():
    """Whether the last Open set its working .blend aside (``<name>.previous.blend``) because the asset changed."""
    return bool(_state.get("kept_previous"))


def _writing(on):
    """While on, a save is the link's own (the working file's import), not a person's edit to write back."""
    _state["writing"] = on


def _in(window, function):
    """``function()`` in ``window``'s context (a session without windows: the plain context)."""
    if window is None:
        return function()
    with bpy.context.temp_override(window=window):
        return function()


def _begin(window):
    opening, _state["opening"] = _state["opening"], None
    asset = opening["asset"]
    params = assets.adapter(asset.engine).import_params(asset)
    _state["links"] = _state.get("links", 0) + 1   # Each link's number: an approval binds one (engine_link_tool_host).
    _state.update(session={"asset": asset, "params": params, "number": _state["links"]}, dirty_at=cadence.FORCED,
                  facts=facts.new(), scene=None, window=window.session_uid if window else None, last_ms=0.0,
                  exported_at=None, awaiting=frozenset())
    if opening["client"] is None:   # The agent's request: every editor of the project links, as one that asked would.
        _broadcast(asset, {"type": "opened", "asset": asset.ident})
    else:
        _reply(opening["client"], {"type": "opened", "id": opening["id"], "asset": asset.ident})
    _notify("changed")


def _end(reason):   # Ends here at once; editors hear "ended" once its write-backs ended (engine_link_announce).
    found, _state["session"] = _state["session"], None
    if found is None:
        return
    _state["dirty_at"] = None
    from . import engine_link_bidirectional as _bidir; _bidir.clear_sync_state()
    asset, header = found["asset"], {"type": "ended", "asset": found["asset"].ident, "reason": reason}
    _send(lambda: _broadcast_now(asset, header), wait=found.get("number", 0), asset=asset)
    _notify("changed")


def end():
    """Unlink from the engine (the person's Stop Editing); Angelo keeps the file open."""
    _end("angelo")
def _send(send, wait=None, asset=None):   # engine_link_announce.send: now, or after a waiting "ended".
    announce.send(_state, send, wait, asset)


def _broadcast(asset, header, payload=b"", live=False):
    """``_broadcast_now`` (how many it reached), or after the announcements still waiting (``_send``: 0 now)."""
    if not _state["announce"]:
        return _broadcast_now(asset, header, payload, live)
    _send(lambda: _broadcast_now(asset, header, payload, live))
    return 0


def _broadcast_now(asset, header, payload=b"", live=False):
    """Send to every editor of the asset's engine and project; ``live``: only those that show live scenes."""
    server = _state["server"]
    if server is None:
        return 0
    return server.broadcast(header, payload, only=lambda info: assets.serves(asset, info, live))


@edit_tool_hold.guarded(waiting=lambda: reads.waiting(_state))   # Editors' requests, an earlier export.
def _tick():
    server = _state["server"]
    if server is None:
        return None
    for client, header, info, lookup, seq in reads.inbox.ready(server, reads.resolver):
        try:
            _handle(client, header, info, lookup, seq)
        except Exception as error:  # One bad request never stops the link.
            _state["error"] = facts.plain(error, 300)   # Never cut before its paths are removed.
    _written()
    if _state["session"] is not None and _followed(_window())[0] is not None:
        from . import engine_link_bidirectional as _bidir
        _bidir.push_bidirectional_deltas(server, _followed(_window())[0], only=lambda ci: assets.serves(_state["session"]["asset"], ci))
    found = _state["pending"]
    if found is not None and time.monotonic() - found["at"] > REQUEST_SECONDS:
        decline()
    if _state["announce"]:   # A link's end waits for its write-back: the next link's scene follows its "opened".
        return POLL_SECONDS
    linked = _state["session"]
    if linked is not None and linked["asset"].engine == "web" and _state["dirty_at"] is None and editors(live=True):
        _state["dirty_at"] = web_link_live.due(_followed(_window())[0])   # Pixels with no update, or a due check.
    dirty_at = _state["dirty_at"]
    if _state["session"] is not None and dirty_at is not None:
        if cadence.due(time.monotonic(), dirty_at, _state["exported_at"], _state["last_ms"],
                       cadence.waiting_since(_state, clients())):
            window = _window()
            if window is not None and window.screen is None:
                return live_windows.RETRY_S   # Between screens: the export waits for it (the scene stays dirty).
            if window is not None and not scene_changes.busy(window) or window is None and bpy.app.background:
                _state["edit_notice"] = False
                publish(window)
            elif window is not None and scene_changes.editing(window) and not _state.get("edit_notice"):
                _state["edit_notice"] = True   # Once per stay in Edit Mode: the editor says why nothing arrives yet.
                asset = _state["session"]["asset"]
                _broadcast(asset, {"type": "status", "asset": asset.ident, "code": "edit_mode",
                                   "message": "Angelo is in Edit Mode; %s updates when you leave it"
                                   % assets.display_name(asset.engine)}, live=True)
    return POLL_SECONDS


def publish(window):
    """Export the linked scene via ``engine_link_live`` (0 while an announcement waits; ``engine_link_announce``)."""
    from . import engine_link_live
    return 0 if _state["announce"] else engine_link_live.publish(window, _MODULE)


# Files -----------------------------------------------------------------------------------------------------------

@bpy.app.handlers.persistent
def _load_post(*_args):
    opening = _state["opening"]
    path = bpy.data.filepath
    if opening is not None and path and assets.same_file(path, opening["asset"].editable):
        if not engine_link_import.read_checked(opening["asset"], opening.get("checked"), path):   # Another file.
            _state["opening"], _state["load_refused"] = None, True
            _end("other_file")   # Its document was replaced all the same.
            _reply(opening["client"], {"type": "refused", "id": opening["id"], "code": "failed",
                                       "message": "The asset changed while Angelo opened it"})
            return
        _end("replaced")
        _begin(live_windows.first(bpy.context.window_manager, temporary=False))
        return
    found = _state["session"]
    if found is not None and not (path and assets.same_file(path, found["asset"].editable)):
        _end("other_file")
    if _state["pending"] is not None:   # A load drops cards: the person still has the request to answer.
        _notify("request", _state["pending"])


@bpy.app.handlers.persistent
def _save_pre(filepath, *_args):
    found = _state["session"]
    if found is not None and not _state.get("writing") and filepath and assets.same_file(filepath, found["asset"].editable):
        engine_link_saves.pre_save(_state, _broadcast, found, filepath)


@bpy.app.handlers.persistent
def _save_post(filepath, *_args):
    found = _state["session"]
    if found is None or _state.get("writing") or not filepath:
        return
    asset = found["asset"]
    if not assets.same_file(filepath, asset.editable):
        if bpy.data.filepath and not assets.same_file(bpy.data.filepath, asset.editable):
            _end("saved_elsewhere")   # Save As to another file: that file isn't the asset.
        return   # A copy (a checkpoint, Save Copy) is not the asset's save.
    engine_link_saves.post(_state, _broadcast, bpy.app.binary_path, found, filepath)


def _written():   # Ended write-backs, the whole batch staged first: the stamp and the editors' re-import.
    announce.stage(_state, lambda: engine_link_saves.written(
        _state, _broadcast, bpy.app.binary_path, ended=lambda link: announce.ended_link(_state, _broadcast_now, link)))


@bpy.app.handlers.persistent
def _exit_pre(*_args):
    stop()

def _atexit():   # Sockets and files only: Blender's data is already freed at atexit.
    server = _state["server"]
    if server is not None:
        server.close()
        protocol.remove_record(_state["record"])

@bpy.app.handlers.persistent
def _unsure(*_args):   # Undo, redo and a file read can give objects new session uids: the web's next frame is whole.
    web_link_live.unsure()

_HANDLERS = tuple(pair for pair in (
    (bpy.app.handlers.load_post, _load_post), (getattr(bpy.app.handlers, "save_pre", None), _save_pre),
    (bpy.app.handlers.save_post, _save_post), (bpy.app.handlers.undo_post, _unsure),
    (bpy.app.handlers.redo_post, _unsure), (bpy.app.handlers.load_post, _unsure)) if pair[0] is not None)

def _listen():
    for handlers, function in _HANDLERS:
        if function not in handlers:
            handlers.append(function)
    follow.listen()

def _unlisten():
    for handlers, function in _HANDLERS:
        if function in handlers:
            handlers.remove(function)
    follow.unlisten()

def register():
    import atexit
    if _exit_pre not in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.append(_exit_pre)
    atexit.register(_atexit)

def unregister():
    import atexit
    stop()
    if _exit_pre in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.remove(_exit_pre)
    atexit.unregister(_atexit)
