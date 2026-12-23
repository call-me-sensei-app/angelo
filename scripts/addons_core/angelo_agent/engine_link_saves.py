# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An engine link save after the file reached the disk: its write-back's start (``engine_link_writeback`` runs it in a
background Angelo) and end, with the asset's stamp and every editor of its project told to re-import it, or why it
wasn't written, and the engine preflight (``engine_preflight_link``). Main thread: ``engine_link``'s save handler and
its timer (``engine_link._tick``). No ``bpy``.
"""

from . import change_clock, engine_link_assets as assets, engine_link_facts as facts, engine_preflight_link
from .engine_link_writeback import REPLACED, SUPERSEDED

UNIDENTIFIED = "the save could not identify the file it wrote"


def _baked(state, broadcast, asset, durable):
    """The current baked materials a write-back assigns first (export_baked); the editor hears which keep their own."""
    if durable[0] != "gltf":
        return ()
    try:
        return assets.baked_for_save(lambda code, text: broadcast(
            asset, {"type": "status", "asset": asset.ident, "code": code, "message": text}))
    except Exception as error:   # Still written, with every object's own materials.
        state["error"] = "baked materials: %s" % type(error).__name__
        return ()


def pre_save(state, broadcast, found, blend):
    """Refit stale multi-convex collision hulls BEFORE Blender serializes the ``.blend`` to disk."""
    if found is None:
        return
    asset = found["asset"]
    try:
        import bpy as _bpy
        from . import collision_fit_auto
        sc = getattr(getattr(_bpy, "context", None), "scene", None)
        if sc is not None:
            collision_fit_auto.auto_refit_stale_hulls(
                sc,
                say=lambda code, msg: broadcast(
                    asset, {"type": "status", "asset": asset.ident, "code": code, "message": msg}),
            )
    except Exception:
        pass


def post(state, broadcast, binary, found, blend):
    """The save-post hook's bookkeeping, still inside the native save handler that identifies the file written."""
    from . import document_file_identity
    asset = found["asset"]
    saved_stat = document_file_identity.saved(blend)   # The native writer's, never a later path stat.
    durable = assets.adapter(asset.engine).durable(asset, found["params"])
    state["saves"] = number = state.get("saves", 0) + 1
    facts.save_started(state["facts"], number, state["version"], durable is not None)
    saved(state, broadcast, binary, found, blend, durable, number, saved_stat)


def saved(state, broadcast, binary, found, blend, durable, number, saved_stat=None):
    """Save ``number`` of the session ``found`` reached ``blend``. With ``durable`` (exporter, options) the asset is
    written in a background Angelo and the editors hear when it ends (``written``); a .blend is the asset: they hear now.
    ``state``, ``broadcast``, ``binary``: as ``written``. ``saved_stat``: the saved .blend's stat, taken by the save
    handler as the save ended: the write-back child checks it reads that file (``WriteBack.request``'s ``saved``) and
    the preflight names it as the save, never a file written there later."""
    asset = found["asset"]
    try:
        import bpy as _bpy
        from . import engine_link_materials
        sc = getattr(getattr(_bpy, "context", None), "scene", None)
        if sc is not None and asset.engine == "unreal" and asset.kind == ".glb":
            engine_link_materials.write_unreal_mtlx_sidecars(sc, asset.path)
    except Exception:
        pass
    if durable is not None and saved_stat is None:
        # The save named no file it wrote (``document_file_identity.saved``): no child could tell it reads this save,
        # so none runs, and the editors hear why, never that the file changed.
        facts.save_finished(state["facts"], number, UNIDENTIFIED)
        state["error"] = "write-back: " + UNIDENTIFIED
        broadcast(asset, {"type": "status", "asset": asset.ident, "code": "write_failed",
                          "message": "Angelo couldn't tell that the saved file is the one its save wrote, so it didn't "
                                     "write the %s; save again to write it" % asset.kind})
        return
    if durable is not None:
        # Its identity rides with it and comes back with its end (``written``): the asset, this save, this link and
        # the live scene the file holds; a newer save replaces a queued one (WriteBack.request).
        baked = _baked(state, broadcast, asset, durable)
        key = (asset.path, number, found.get("number", 0), state["version"], baked)
        state.setdefault("saved_identities", {})[number] = saved_stat   # Its preflight's, when it ends.
        state["writeback"].request(key, blend, asset.path, *durable, baked=baked,
                                   stamp={"path": assets.stamp_path(asset), "asset": asset.ident, "save": number,
                                          "link": found.get("number", 0), "writer": assets.WRITER},
                                   saved=saved_stat, engine=asset.engine, link=found.get("number", 0))
        return
    if state.get("announce"):   # Its "saved" waits behind an earlier link's end: no acknowledgement answers it yet.
        facts.save_held(state["facts"], number)
    try:
        from . import export_baked_channels
        notice = export_baked_channels.blend_save_parity_notice(asset.kind, assets.baked_plan(None))
        if notice is not None:
            broadcast(asset, {"type": "status", "asset": asset.ident, "code": notice[0], "message": notice[1]})
    except Exception:
        pass
    broadcast(asset, {"type": "saved", "asset": asset.ident, "files": [asset.ident],
                      "scene_version": state["version"], "save": number})
    engine_preflight_link.after_blend_save(state, binary, asset, blend, found["params"],
                                           save_key=facts.save_key(state["facts"], number),
                                           blend_witness=saved_stat,
                                           blend_identity=None if saved_stat is not None else list(change_clock.unique()))


def written(state, broadcast, binary, ended=None):
    """Finish the write-backs that ended: the stamp, the editors' re-import and the engine preflight, or why the asset
    wasn't written. ``state``: the link's (``engine_link._state``); ``broadcast``: its ``_broadcast``; ``binary``: this
    Angelo, for the preflight. ``ended(link)``: ``(asset, broadcast)`` while that ended link's "ended" waits for this
    write-back (``engine_link_announce.ended_link``): its editors hear of it as the link's own save, just before its
    end; the link's facts and preflight are gone with it. A link is matched by its number and its asset's path as the
    key holds it, never by a file system call (a stalled mount would hold Angelo's main thread)."""
    batch = state["writeback"].finished()
    newest = {}   # Per file, the newest save ending in this batch: an older one's preflight would read its bytes.
    for (target, number, _link, _covers, _baked), _error in batch:
        newest[target] = max(newest.get(target, number), number)
    for (target, number, link, covers, baked), error in batch:
        identities = state.setdefault("saved_identities", {})
        # Keep the original save witness: a coarse step is settled on the preflight's runner, never this UI timer.
        saved_stat = identities.pop(number, None)
        if error == REPLACED:   # A newer save of the same file took its place: that one's end reports.
            continue
        found = state["session"]   # Only the link that saved it: never a later link, even of the same asset.
        current = found is not None and found.get("number", 0) == link and found["asset"].path == target
        late = None if current or ended is None else ended(link)
        if not current and late is None:
            continue
        asset, send = (found["asset"], broadcast) if current else late
        if current:
            facts.save_finished(state["facts"], number, error)
        later = state["writeback"].pending() + [key for key, ended_as in batch if ended_as != REPLACED]
        if error is not None and SUPERSEDED in error and any(key[0] == target and key[2] == link and key[1] > number
                                                              for key in later):
            continue   # This link saved the file again before this child read it: that save's write-back says.
        if error is not None:
            message = ("The working file changed after Angelo saved it; save again to write the %s" % asset.kind
                       if SUPERSEDED in error else "Angelo saved its file but couldn't write the %s" % asset.kind)
            if current:
                state["error"] = "write-back: " + (SUPERSEDED if SUPERSEDED in error else error)
            send(asset, {"type": "status", "asset": asset.ident, "code": "write_failed", "message": message})
            continue
        if not current:
            send(asset, {"type": "saved", "asset": asset.ident, "files": [asset.ident], "scene_version": covers,
                         "save": number})
            continue
        # The written bytes' digest names this save to the preflight's report (its target_sha256): the child's own,
        # taken before its replace. The asset is never digested again here: a write to it since (the engine, another
        # program) would be stamped as Angelo's, and the next link would open the working .blend as current for it.
        # None when a newer write-back's stamp is there already (its own end names it), or when this child could not
        # record it: the earlier stamp then no longer matches the asset, so the next link imports it.
        facts.save_written_as(state["facts"], number, assets.written_stamp(asset, number, link))
        if state.get("announce"):   # Staged behind an earlier link's end: no acknowledgement answers it yet.
            facts.save_held(state["facts"], number)
        broadcast(asset, {"type": "saved", "asset": asset.ident, "files": [asset.ident],
                          "scene_version": covers, "save": number})
        if newest[target] > number:
            continue   # A newer save of the file ended in this batch: its preflight covers this one.
        engine_preflight_link.after_writeback(state, binary, asset, found["params"], covers,
                                              save_key=facts.save_key(state["facts"], number), baked=baked,
                                              blend_witness=saved_stat,
                                              blend_identity=None if saved_stat is not None else list(change_clock.unique()))
