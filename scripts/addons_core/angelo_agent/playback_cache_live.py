# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Background timer-driven Cached Playback, live frame-swap hook, depsgraph invalidation & Timeline cache bar."""

import json
import time

import bpy
import numpy as np

from . import edit_tool_hold, mesh_buffers
from .playback_cache_rest import (  # noqa: F401
    _DEFORM_MODIFIER_TYPES,
    _MESH_REST_STATE,
    _OBJ_MOD_STATE,
    _REST_STATE,
    _disable_deform_modifiers,
    _snapshot_rest_state,
    _stable_uid,
    last_restore_failures,
    restore_rest_state_for_cache,
)

_CACHE_STATE = {
    "active": False,
    "scene_name": "",
    "frame_start": 1,
    "frame_end": 120,
    "step": 1,
    "pending_frames": [],
    "cached_frames": set(),
    "dirty_frames": set(),
    "hooks_installed": False,
    "bar_handles": [],
    "in_playback_swap": False,
    "hits": 0,
    "misses": 0,
}


def _get_cache_store():
    from .skin_voxel_ops import PLAYBACK_FRAME_CACHE, _MAX_CACHE_FRAMES
    return PLAYBACK_FRAME_CACHE, _MAX_CACHE_FRAMES


def restore_rest_state(scene=None, obj_names=None):
    """Restore snapshotted rest-pose vertices and original deforming modifier viewport flags."""
    return restore_rest_state_for_cache(_CACHE_STATE, scene=scene, obj_names=obj_names)


_MAX_CACHE_BYTES = 512 * 1024 * 1024


def _store_bytes(store):
    return sum(arr.nbytes for snap in store.values() for arr in snap.values() if hasattr(arr, "nbytes"))


def _evaluate_single_frame(scene, frame):
    store, max_frames = _get_cache_store()
    orig = scene.frame_current
    restore_rest_state(scene)
    _CACHE_STATE["in_playback_swap"] = True
    try:
        scene.frame_set(int(frame))
        deps = bpy.context.evaluated_depsgraph_get()
        deps.update()
        snap = {}
        for mo in scene.objects:
            if mo.type != "MESH":
                continue
            has_rig_or_mod = bool(mo.modifiers) or (mo.parent and mo.parent.type == "ARMATURE")
            # v3.1.0: Fixed `and` -> `or` bug so static meshes are NEVER cached on every frame!
            if not has_rig_or_mod or len(mo.data.vertices) == 0:
                continue
            ev = mo.evaluated_get(deps)
            em = ev.to_mesh()
            if em is not None:
                arr = np.empty(len(em.vertices) * 3, dtype=np.float32)
                mesh_buffers.read_positions(em, arr)
                snap[mo.name] = arr
                if "angelo_cached_playback_swap" not in mo:
                    mo["angelo_cached_playback_swap"] = True
                ev.to_mesh_clear()
        store[(scene.name, int(frame))] = snap
        while len(store) > max_frames or (len(store) > 1 and _store_bytes(store) > _MAX_CACHE_BYTES):
            old_k = next(iter(store))
            store.pop(old_k, None)
            _CACHE_STATE["cached_frames"].discard(old_k[1])
        _CACHE_STATE["cached_frames"].add(int(frame))
        _CACHE_STATE["dirty_frames"].discard(int(frame))
    finally:
        scene.frame_set(orig)
        _CACHE_STATE["in_playback_swap"] = False


@edit_tool_hold.guarded
def _bg_cache_timer_tick():
    if not _CACHE_STATE["active"]:
        return None
    scene = bpy.data.scenes.get(_CACHE_STATE["scene_name"])
    if scene is None or not _CACHE_STATE["pending_frames"]:
        _CACHE_STATE["active"] = False
        return None
    # Evaluate up to 2 frames per timer tick so UI stays responsive
    for _ in range(2):
        if not _CACHE_STATE["pending_frames"]:
            break
        f = _CACHE_STATE["pending_frames"].pop(0)
        try:
            _evaluate_single_frame(scene, f)
        except Exception:
            pass
    if not _CACHE_STATE["pending_frames"]:
        _CACHE_STATE["active"] = False
        return None
    return 0.02


def _on_frame_change_cached(scene, _depsgraph=None):
    if not bpy.app.background and edit_tool_hold.running():
        return
    if _CACHE_STATE["in_playback_swap"] or scene.name != _CACHE_STATE["scene_name"]:
        return
    store, _ = _get_cache_store()
    f = int(scene.frame_current)
    snap = store.get((scene.name, f))
    if snap is None or f in _CACHE_STATE["dirty_frames"]:
        _CACHE_STATE["misses"] += 1
        restore_rest_state(scene)
        return
    _CACHE_STATE["hits"] += 1
    _CACHE_STATE["in_playback_swap"] = True
    written_meshes = set()
    try:
        for oname, arr in snap.items():
            mo = scene.objects.get(oname)
            if mo is not None and mo.type == "MESH" and mo.data is not None and len(mo.data.vertices) * 3 == len(arr):
                if mo.get("angelo_cached_playback_swap"):
                    _snapshot_rest_state(mo, scene.name, scene=scene)
                    _disable_deform_modifiers(mo)
                    muid = _stable_uid(mo.data)
                    if muid not in written_meshes:
                        mesh_buffers.write_positions(mo.data, arr)
                        mo.data.update()
                        written_meshes.add(muid)
    finally:
        _CACHE_STATE["in_playback_swap"] = False


def _on_save_pre(_dummy=None):
    """Ensure cached evaluated vertices and temporarily disabled deformers are never saved to disk."""
    restore_rest_state()


def _on_load_pre(_dummy=None):
    """Restore geometry and clear playback cache before loading another .blend file."""
    restore_rest_state()
    _CACHE_STATE["active"] = False
    _CACHE_STATE["pending_frames"] = []
    _CACHE_STATE["cached_frames"].clear()
    _CACHE_STATE["dirty_frames"].clear()
    _CACHE_STATE["scene_name"] = ""
    try:
        store, _ = _get_cache_store()
        store.clear()
    except Exception:
        pass


_persistent = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "persistent", None)
if callable(_persistent):
    _on_save_pre = _persistent(_on_save_pre)
    _on_load_pre = _persistent(_on_load_pre)


def _on_depsgraph_invalidate(scene, depsgraph):
    if _CACHE_STATE["in_playback_swap"] or scene.name != _CACHE_STATE["scene_name"]:
        return
    if not _CACHE_STATE["cached_frames"]:
        return
    for upd in getattr(depsgraph, "updates", ()):
        bid = getattr(upd, "id", None)
        if bid is not None and getattr(bid, "type", None) == "ARMATURE":
            _CACHE_STATE["dirty_frames"].update(_CACHE_STATE["cached_frames"])
            break


def _draw_timeline_cache_bar():
    if bpy.app.background or not _CACHE_STATE["scene_name"]:
        return
    try:
        import gpu
        from gpu_extras.batch import batch_for_shader
    except Exception:
        return
    region = getattr(bpy.context, "region", None)
    if region is None or region.width < 40:
        return
    fs, fe = _CACHE_STATE["frame_start"], max(_CACHE_STATE["frame_start"] + 1, _CACHE_STATE["frame_end"])
    span = float(fe - fs)
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    y0, y1 = 2.0, 7.0
    # Background strip
    bg = batch_for_shader(shader, "TRI_FAN", {"pos": [(4, y0), (region.width - 4, y0), (region.width - 4, y1), (4, y1)]})
    shader.bind()
    shader.uniform_float("color", (0.20, 0.22, 0.26, 0.70))
    bg.draw(shader)
    w_tot = float(region.width - 8)
    fw = max(2.0, w_tot / max(1.0, span))
    # v3.1.0: Batch all cached frame ticks into at most 2 GPU TRIS draw calls (clean + dirty)
    # instead of creating 256+ GPU VBO batches per redraw!
    clean_verts, dirty_verts = [], []
    dirty_set = _CACHE_STATE["dirty_frames"]
    for f in _CACHE_STATE["cached_frames"]:
        if fs <= f <= fe:
            x0 = 4.0 + ((f - fs) / span) * w_tot
            x1 = min(region.width - 4.0, x0 + fw)
            target = dirty_verts if f in dirty_set else clean_verts
            target.extend(((x0, y0), (x1, y0), (x1, y1), (x0, y0), (x1, y1), (x0, y1)))
    if clean_verts:
        bc = batch_for_shader(shader, "TRIS", {"pos": clean_verts})
        shader.bind()
        shader.uniform_float("color", (0.22, 0.85, 0.48, 0.90))
        bc.draw(shader)
    if dirty_verts:
        bd = batch_for_shader(shader, "TRIS", {"pos": dirty_verts})
        shader.bind()
        shader.uniform_float("color", (0.95, 0.68, 0.18, 0.90))
        bd.draw(shader)
    gpu.state.blend_set("NONE")


def ensure_playback_hooks():
    if not _CACHE_STATE["hooks_installed"]:
        if _on_frame_change_cached not in bpy.app.handlers.frame_change_pre:
            bpy.app.handlers.frame_change_pre.append(_on_frame_change_cached)
        if _on_depsgraph_invalidate not in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_invalidate)
        handlers = getattr(getattr(bpy, "app", None), "handlers", None)
        if handlers is not None:
            for attr, fn in (("load_pre", _on_load_pre), ("save_pre", _on_save_pre)):
                hlist = getattr(handlers, attr, None)
                if hlist is not None and fn not in hlist:
                    hlist.append(fn)
        _CACHE_STATE["hooks_installed"] = True
    if not bpy.app.background and not _CACHE_STATE["bar_handles"]:
        for space_cls in (bpy.types.SpaceDopeSheetEditor, bpy.types.SpaceView3D):
            try:
                h = space_cls.draw_handler_add(_draw_timeline_cache_bar, (), "WINDOW", "POST_PIXEL")
                _CACHE_STATE["bar_handles"].append((space_cls, h))
            except Exception:
                pass


def start_background_cache(scene, frame_start, frame_end, step=1):
    """Queue non-blocking timer-driven background frame caching across [frame_start, frame_end]."""
    ensure_playback_hooks()
    fs, fe = int(frame_start), int(frame_end)
    st = max(1, int(step))
    _CACHE_STATE.update({
        "active": True,
        "scene_name": scene.name,
        "frame_start": fs,
        "frame_end": fe,
        "step": st,
        "pending_frames": list(range(fs, fe + 1, st)),
        "dirty_frames": set(),
    })
    # Immediately warm the first 2 frames synchronously so status/scrubbing is instant
    for _ in range(min(2, len(_CACHE_STATE["pending_frames"]))):
        _evaluate_single_frame(scene, _CACHE_STATE["pending_frames"].pop(0))
    if not bpy.app.background and _CACHE_STATE["pending_frames"]:
        if not bpy.app.timers.is_registered(_bg_cache_timer_tick):
            bpy.app.timers.register(_bg_cache_timer_tick, first_interval=0.02)
    return playback_cache_status()


def stop_background_cache(scene=None):
    _CACHE_STATE["active"] = False
    _CACHE_STATE["pending_frames"] = []
    timers = getattr(getattr(bpy, "app", None), "timers", None)
    if timers is not None and timers.is_registered(_bg_cache_timer_tick):
        timers.unregister(_bg_cache_timer_tick)
    restore_rest_state(scene)
    return playback_cache_status()


def reset_playback_cache_state():
    """Full multi-tenant reset of playback cache, hooks flag, timers, rest state, and counters."""
    stop_background_cache()
    restore_rest_state()
    store, _ = _get_cache_store()
    store.clear()
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    if handlers is not None:
        for attr, fn in (
            ("frame_change_pre", _on_frame_change_cached),
            ("depsgraph_update_post", _on_depsgraph_invalidate),
            ("load_pre", _on_load_pre),
            ("save_pre", _on_save_pre),
        ):
            hlist = getattr(handlers, attr, None)
            if hlist is not None and fn in hlist:
                hlist.remove(fn)
    for space_cls, handle in list(_CACHE_STATE.get("bar_handles", ())):
        try:
            space_cls.draw_handler_remove(handle, "WINDOW")
        except Exception:
            pass
    _CACHE_STATE["bar_handles"].clear()
    _CACHE_STATE.update({
        "active": False, "scene_name": "", "frame_start": 1, "frame_end": 1, "step": 1,
        "pending_frames": [], "cached_frames": set(), "dirty_frames": set(),
        "hits": 0, "misses": 0, "hooks_installed": False, "in_playback_swap": False,
    })


def execute_playback_cache_op(scene, op, fs, fe, step=1, undo_journal=None):
    """Execute live Cached Playback mutation (CLEAR_CACHE / ENABLE_BACKGROUND / STOP_BACKGROUND / WARM_CACHE)."""
    from .skin_voxel_spec import PLAYBACK_CACHE_PROP
    store, max_frames = _get_cache_store()
    if op == "CLEAR_CACHE":
        stop_background_cache(scene)
        had, prev, sn = PLAYBACK_CACHE_PROP in scene, scene.get(PLAYBACK_CACHE_PROP), scene.name
        scene.pop(PLAYBACK_CACHE_PROP, None)
        for k in [k for k in store if k[0] == scene.name]:
            store.pop(k, None)
        _CACHE_STATE["cached_frames"].clear()
        _CACHE_STATE["dirty_frames"].clear()
        if undo_journal is not None:
            def _rb_clr(snm=sn, h=had, old=prev):
                sc = bpy.data.scenes.get(snm)
                if sc is not None and h:
                    sc[PLAYBACK_CACHE_PROP] = old
            undo_journal.append(_rb_clr)
        return {"cleared": True}
    if op in {"ENABLE_BACKGROUND", "STOP_BACKGROUND"}:
        prev_st = {
            k: (set(v) if isinstance(v, set) else list(v) if isinstance(v, list) else v)
            for k, v in _CACHE_STATE.items()
        }
        prev_keys = set(store.keys())
        prev_swaps = [(o.name, "angelo_cached_playback_swap" in o, o.get("angelo_cached_playback_swap"))
                      for o in scene.objects if o.type == "MESH"]
        res = start_background_cache(scene, fs, fe, step=step) if op == "ENABLE_BACKGROUND" else stop_background_cache(scene)
        if undo_journal is not None:
            def _rb_bg(pst=prev_st, pkeys=prev_keys, psw=prev_swaps):
                stop_background_cache()
                for k in list(store.keys()):
                    if k not in pkeys:
                        store.pop(k, None)
                _CACHE_STATE.update(pst)
                for onm, had_s, old_s in psw:
                    ob = bpy.data.objects.get(onm)
                    if ob is not None:
                        if had_s:
                            ob["angelo_cached_playback_swap"] = old_s
                        else:
                            ob.pop("angelo_cached_playback_swap", None)
            undo_journal.append(_rb_bg)
        return res

    ensure_playback_hooks()
    restore_rest_state(scene)
    _CACHE_STATE.update({"scene_name": scene.name, "frame_start": fs, "frame_end": fe, "step": step, "dirty_frames": set()})
    orig = scene.frame_current
    all_meshes = [o for o in scene.objects if o.type == "MESH" and len(o.data.vertices) > 0]
    mesh_objs = [o for o in all_meshes if bool(o.modifiers) or (o.parent and o.parent.type == "ARMATURE")] or all_meshes
    cache_bytes, _CACHE_STATE["in_playback_swap"] = _store_bytes(store), True
    try:
        t0, cnt = time.perf_counter(), 0
        for f in range(fs, fe + 1, step):
            scene.frame_set(f); deps = bpy.context.evaluated_depsgraph_get(); deps.update()
            snap, frame_bytes = {}, 0
            for mo in mesh_objs:
                ev = mo.evaluated_get(deps); em = ev.to_mesh()
                if em is not None:
                    arr = np.empty(len(em.vertices) * 3, dtype=np.float32); mesh_buffers.read_positions(em, arr)
                    snap[mo.name] = arr; frame_bytes += arr.nbytes
                    if "angelo_cached_playback_swap" not in mo: mo["angelo_cached_playback_swap"] = True
                    ev.to_mesh_clear()
            old_snap = store.pop((scene.name, f), None)
            if old_snap is not None: cache_bytes -= sum(a.nbytes for a in old_snap.values())
            store[(scene.name, f)] = snap; cache_bytes += frame_bytes; _CACHE_STATE["cached_frames"].add(int(f))
            while len(store) > max_frames or (len(store) > 1 and cache_bytes > _MAX_CACHE_BYTES):
                old_k = next(iter(store)); evicted = store.pop(old_k, None)
                if evicted is not None: cache_bytes -= sum(a.nbytes for a in evicted.values())
                _CACHE_STATE["cached_frames"].discard(old_k[1])
            cnt += 1
        cold_ms = (time.perf_counter() - t0) * 1000.0
        t1 = time.perf_counter()
        for f in range(fs, fe + 1, step):
            _ = store.get((scene.name, f))
        warm_ms = (time.perf_counter() - t1) * 1000.0
    finally:
        scene.frame_set(orig)
        _CACHE_STATE["in_playback_swap"] = False

    summary = {
        "cached": True, "frame_start": fs, "frame_end": fe, "frames_evaluated": cnt,
        "cached_meshes": len(mesh_objs), "cache_bytes": int(cache_bytes),
        "cold_ms": round(cold_ms, 2), "warm_ms": round(warm_ms, 3),
    }
    raw = json.dumps(summary)
    had, prev, sn = PLAYBACK_CACHE_PROP in scene, scene.get(PLAYBACK_CACHE_PROP), scene.name
    scene[PLAYBACK_CACHE_PROP] = raw
    if undo_journal is not None:
        def _rb_warm(snm=sn, h=had, old=prev):
            sc = bpy.data.scenes.get(snm)
            restore_rest_state(sc)
            if sc is not None:
                if h:
                    sc[PLAYBACK_CACHE_PROP] = old
                else:
                    sc.pop(PLAYBACK_CACHE_PROP, None)
            st, _ = _get_cache_store()
            for k in [k for k in st if k[0] == snm]:
                st.pop(k, None)
            _CACHE_STATE["cached_frames"].clear()
        undo_journal.append(_rb_warm)
    return summary


def commit_v260_skin_voxel_effects(stage, live_scene, undo_journal=None):
    """Apply live Armature modifier bindings, skin layer JSON metadata & playback cache metadata."""
    from .skin_voxel_spec import PLAYBACK_CACHE_PROP
    originals, aliases = getattr(stage, "originals", {}), getattr(stage.context, "aliases", {})
    for target_h, arm_h, add_mod in stage.extras.get("v260_skin_binds") or ():
        live = originals.get(target_h) or aliases.get(target_h)
        arm = originals.get(arm_h) or aliases.get(arm_h) or live_scene.objects.get(arm_h)
        if live is not None and arm is not None and add_mod:
            mod = next((m for m in live.modifiers if m.type == "ARMATURE"), None)
            had_m = mod is not None
            mod = mod or live.modifiers.new("Armature", "ARMATURE")
            prev_arm_nm, mod_nm, oname = (mod.object.name if mod.object is not None else None), mod.name, live.name
            mod.object = arm
            if undo_journal is not None:
                def _rb_arm(nm=oname, hm=had_m, pan=prev_arm_nm, mn=mod_nm):
                    o = bpy.data.objects.get(nm)
                    m = o.modifiers.get(mn) if o is not None else None
                    if m is not None:
                        if not hm:
                            o.modifiers.remove(m)
                        else:
                            m.object = bpy.data.objects.get(pan) if pan else None
                undo_journal.append(_rb_arm)

    for handle, pname, raw_val in stage.extras.get("v260_skin_layer_targets") or ():
        live = originals.get(handle) or aliases.get(handle)
        if live is not None:
            had, prev, oname = pname in live, live.get(pname), live.name
            live[pname] = raw_val
            if undo_journal is not None:
                def _rb_sl(nm=oname, pn=pname, h=had, old=prev):
                    o = bpy.data.objects.get(nm)
                    if o is not None:
                        if h:
                            o[pn] = old
                        else:
                            o.pop(pn, None)
                undo_journal.append(_rb_sl)

    for pc_op in stage.extras.get("v260_playback_cache_ops") or ():
        execute_playback_cache_op(
            live_scene, pc_op["op"], pc_op["frame_start"], pc_op["frame_end"],
            step=pc_op.get("step", 1), undo_journal=undo_journal,
        )

    for raw in stage.extras.get("v260_playback_cache_props") or ():
        had, prev, sc_nm = PLAYBACK_CACHE_PROP in live_scene, live_scene.get(PLAYBACK_CACHE_PROP), live_scene.name
        live_scene[PLAYBACK_CACHE_PROP] = raw
        if undo_journal is not None:
            def _rb_pc(sn=sc_nm, h=had, old=prev):
                sc = bpy.data.scenes.get(sn)
                if sc is not None:
                    if h:
                        sc[PLAYBACK_CACHE_PROP] = old
                    else:
                        sc.pop(PLAYBACK_CACHE_PROP, None)
            undo_journal.append(_rb_pc)


def playback_cache_status():
    return {
        "active": bool(_CACHE_STATE["active"]), "scene": _CACHE_STATE["scene_name"],
        "frame_start": _CACHE_STATE["frame_start"], "frame_end": _CACHE_STATE["frame_end"],
        "cached_count": len(_CACHE_STATE["cached_frames"]), "dirty_count": len(_CACHE_STATE["dirty_frames"]),
        "pending_count": len(_CACHE_STATE["pending_frames"]), "hits": _CACHE_STATE["hits"],
        "misses": _CACHE_STATE["misses"], "hooks_installed": _CACHE_STATE["hooks_installed"],
        "rest_state_count": len(_REST_STATE),
    }
