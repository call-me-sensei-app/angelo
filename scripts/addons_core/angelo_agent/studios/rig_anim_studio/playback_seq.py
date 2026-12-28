# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-Mutation GPU-Overlay Playback Cache & Multi-Shot Editorial Sequence Viewer."""

from __future__ import annotations

import hashlib
import json
import time

import bpy
import numpy as np

from ... import anim_channels
from .live_cage_stream import suppress_cage_stream

SEQUENCE_SHOTS_PROP = "angelo_sequence_shots_v1"

# Zero-mutation playback cache: NEVER modifies mesh.vertices or disables modifiers.
# Shares triangle topology buffers once per object & caches GPUBatch per (frame, obj) to avoid per-redraw uploads.
_ZM_CACHE = {
    "scene_name": "",
    "object_names": (),
    "revision_hash": "",
    "dirty": False,
    "building": False,
    "in_frame_change": False,
    "shared_tris": {},       # obj_name -> int32(M, 3)
    "frames": {},            # int(frame) -> {obj_name: float32(N, 3)}
    "gpu_batches": {},       # (int(frame), obj_name) -> GPUBatch
    "requested_frames": 0,
    "truncated": False,
    "max_bytes": 256 * 1024 * 1024,
    "overlay_handle": None,
    "overlay_enabled": False,
    "hooks_installed": False,
    "hits": 0,
    "misses": 0,
    "build_ms": 0.0,
}


def _hash_fcurves(h, owner) -> set[str]:
    """Hash all Blender 5.3 Action/ChannelBag F-Curves on ``owner`` and return animated data_paths."""
    animated_paths: set[str] = set()
    ad = getattr(owner, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    h.update(f"act:{act.name if act else ''}".encode("utf-8"))
    if ad is None or act is None:
        return animated_paths
    bag = anim_channels.channelbag(owner, ensure=False)
    fcs = bag.fcurves if bag is not None else getattr(act, "fcurves", None)
    if fcs is None:
        return animated_paths
    rows = []
    for fc in fcs:
        animated_paths.add(fc.data_path)
        pts = tuple((round(float(kp.co.x), 3), round(float(kp.co.y), 4)) for kp in fc.keyframe_points)
        rows.append((fc.data_path, int(fc.array_index), int(bool(fc.mute)), pts))
    rows.sort()
    h.update(repr(rows).encode("utf-8"))
    return animated_paths


def _scene_anim_fingerprint(scene, obj_names) -> str:
    """Compute a frame-invariant revision hash over F-Curves, modifiers, shape keys & un-animated static transforms."""
    h = hashlib.sha256()
    for nm in sorted(obj_names):
        o = scene.objects.get(nm)
        if o is None:
            continue
        h.update(nm.encode("utf-8"))
        obj_anim = _hash_fcurves(h, o)
        # Only hash evaluated transform channels that are NOT animated by F-Curves (so scrubbing never falsely invalidates).
        if "location" not in obj_anim:
            h.update(f"loc:{tuple(round(v, 4) for v in o.location)}".encode("ascii"))
        if not ({"rotation_euler", "rotation_quaternion", "rotation_axis_angle"} & obj_anim):
            h.update(f"rot:{tuple(round(v, 4) for v in o.rotation_euler)}".encode("ascii"))
        if "scale" not in obj_anim:
            h.update(f"scl:{tuple(round(v, 4) for v in o.scale)}".encode("ascii"))
        for m in o.modifiers:
            h.update(f"{m.name}:{m.type}:{int(m.show_viewport)}".encode("utf-8"))
            if m.type == "ARMATURE" and m.object is not None:
                arm = m.object
                h.update(f"arm:{arm.name}".encode("utf-8"))
                arm_anim = _hash_fcurves(h, arm)
                if not arm_anim and arm.pose is not None:
                    # Static un-animated pose: hash pose bone basis transforms so manual posing invalidates cache.
                    pose_rows = [
                        (pb.name, tuple(round(v, 4) for v in pb.location), tuple(round(v, 4) for v in pb.rotation_quaternion))
                        for pb in arm.pose.bones
                    ]
                    h.update(repr(pose_rows).encode("utf-8"))
        sk = getattr(o.data, "shape_keys", None) if o.type == "MESH" else None
        if sk is not None:
            sk_anim = _hash_fcurves(h, sk)
            kb_rows = []
            for kb in sk.key_blocks:
                esc_nm = kb.name.replace("\\", "\\\\").replace('"', '\\"')
                dpath = f'key_blocks["{esc_nm}"].value'
                val = None if dpath in sk_anim else round(float(kb.value), 4)
                kb_rows.append((kb.name, int(bool(kb.mute)), val))
            h.update(f"sk:{repr(kb_rows)}".encode("utf-8"))
    return h.hexdigest()[:16]


def _cache_bytes() -> int:
    total = sum(arr.nbytes for arr in _ZM_CACHE["shared_tris"].values())
    for snap in _ZM_CACHE["frames"].values():
        for verts in snap.values():
            total += verts.nbytes
    return total


@bpy.app.handlers.persistent
def _on_frame_change_pre_zm(scene, depsgraph=None):
    if _ZM_CACHE["frames"] and scene is not None and scene.name == _ZM_CACHE["scene_name"]:
        _ZM_CACHE["in_frame_change"] = True


@bpy.app.handlers.persistent
def _on_frame_change_post_zm(scene, depsgraph=None):
    _ZM_CACHE["in_frame_change"] = False


@bpy.app.handlers.persistent
def _on_depsgraph_update_zm(scene, depsgraph):
    if _ZM_CACHE.get("building") or _ZM_CACHE.get("in_frame_change") or not _ZM_CACHE["frames"] or scene is None or scene.name != _ZM_CACHE["scene_name"]:
        return
    tracked = set(_ZM_CACHE["object_names"])
    for upd in getattr(depsgraph, "updates", ()):
        id_nm = getattr(upd.id, "name", "")
        rna_id = getattr(getattr(upd.id, "bl_rna", None), "identifier", "")
        if id_nm in tracked or rna_id in ("Action", "Armature", "Key"):
            if getattr(upd, "is_updated_geometry", False) or getattr(upd, "is_updated_transform", False) or rna_id in ("Action", "Key"):
                _ZM_CACHE["dirty"] = True
                break


@bpy.app.handlers.persistent
def _on_load_pre_zm(_dummy=None):
    clear_zm_playback_cache()


def _ensure_hooks():
    if not _ZM_CACHE["hooks_installed"]:
        for hlist, fn in (
            (bpy.app.handlers.load_pre, _on_load_pre_zm),
            (bpy.app.handlers.frame_change_pre, _on_frame_change_pre_zm),
            (bpy.app.handlers.frame_change_post, _on_frame_change_post_zm),
            (bpy.app.handlers.depsgraph_update_post, _on_depsgraph_update_zm),
        ):
            if fn not in hlist:
                hlist.append(fn)
        _ZM_CACHE["hooks_installed"] = True


def _draw_zm_cache_overlay():
    """Draw cached frame using pre-built cached GPUBatch instances (zero per-redraw vertex uploads)."""
    if not _ZM_CACHE["overlay_enabled"] or bpy.app.background:
        return
    scene = getattr(bpy.context, "scene", None)
    if scene is None or scene.name != _ZM_CACHE["scene_name"]:
        return
    f = int(scene.frame_current)
    frame_snap = _ZM_CACHE["frames"].get(f)
    if not frame_snap:
        return
    try:
        import gpu
        from gpu_extras.batch import batch_for_shader
    except Exception:
        return
    prev_blend = gpu.state.blend_get()
    prev_depth = gpu.state.depth_test_get()
    try:
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("LESS_EQUAL")
        sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        sh.bind()
        sh.uniform_float("color", (0.28, 0.78, 0.92, 0.24))
        for nm, verts in frame_snap.items():
            tris = _ZM_CACHE["shared_tris"].get(nm)
            if verts is None or tris is None or len(verts) == 0 or len(tris) == 0:
                continue
            bkey = (f, nm)
            batch = _ZM_CACHE["gpu_batches"].get(bkey)
            if batch is None:
                batch = batch_for_shader(sh, "TRIS", {"pos": verts}, indices=tris)
                _ZM_CACHE["gpu_batches"][bkey] = batch
            batch.draw(sh)
    finally:
        gpu.state.blend_set(prev_blend)
        gpu.state.depth_test_set(prev_depth)


def _install_overlay(enable: bool):
    if bpy.app.background:
        _ZM_CACHE["overlay_enabled"] = bool(enable)
        return
    if enable and _ZM_CACHE["overlay_handle"] is None:
        _ZM_CACHE["overlay_handle"] = bpy.types.SpaceView3D.draw_handler_add(
            _draw_zm_cache_overlay, (), "WINDOW", "POST_VIEW",
        )
    elif not enable and _ZM_CACHE["overlay_handle"] is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_ZM_CACHE["overlay_handle"], "WINDOW")
        except Exception:
            pass
        _ZM_CACHE["overlay_handle"] = None
    _ZM_CACHE["overlay_enabled"] = bool(enable)


def clear_zm_playback_cache() -> dict:
    _install_overlay(False)
    count = len(_ZM_CACHE["frames"])
    _ZM_CACHE["frames"].clear()
    _ZM_CACHE["shared_tris"].clear()
    _ZM_CACHE["gpu_batches"].clear()
    _ZM_CACHE["scene_name"] = ""
    _ZM_CACHE["object_names"] = ()
    _ZM_CACHE["revision_hash"] = ""
    _ZM_CACHE["dirty"] = False
    _ZM_CACHE["building"] = False
    _ZM_CACHE["in_frame_change"] = False
    _ZM_CACHE["requested_frames"] = 0
    _ZM_CACHE["truncated"] = False
    _ZM_CACHE["hits"] = 0
    _ZM_CACHE["misses"] = 0
    return {"cleared_frames": count, "memory_mb": 0.0, "zero_mutation": True}


def cleanup_playback_cache() -> None:
    """Uninstall draw/load/depsgraph/frame handlers and free cache memory on addon unregister."""
    clear_zm_playback_cache()
    for hlist, fn in (
        (bpy.app.handlers.load_pre, _on_load_pre_zm),
        (bpy.app.handlers.frame_change_pre, _on_frame_change_pre_zm),
        (bpy.app.handlers.frame_change_post, _on_frame_change_post_zm),
        (bpy.app.handlers.depsgraph_update_post, _on_depsgraph_update_zm),
    ):
        while fn in hlist:
            hlist.remove(fn)
    _ZM_CACHE["hooks_installed"] = False


def playback_cache_status(scene) -> dict:
    same_scene = scene is not None and _ZM_CACHE["scene_name"] == scene.name
    cur_hash = _scene_anim_fingerprint(scene, _ZM_CACHE["object_names"]) if (same_scene and _ZM_CACHE["object_names"]) else ""
    stale = bool(_ZM_CACHE["frames"] and (not same_scene or _ZM_CACHE["dirty"] or cur_hash != _ZM_CACHE["revision_hash"]))
    hits, misses = _ZM_CACHE["hits"], _ZM_CACHE["misses"]
    req = max(1, int(_ZM_CACHE["requested_frames"])) if _ZM_CACHE["frames"] else 0
    return {
        "scene": _ZM_CACHE["scene_name"] or (scene.name if scene else ""),
        "objects": list(_ZM_CACHE["object_names"]),
        "cached_frames": sorted(_ZM_CACHE["frames"].keys()),
        "frame_count": len(_ZM_CACHE["frames"]),
        "requested_frames": int(_ZM_CACHE["requested_frames"]),
        "coverage_ratio": round(len(_ZM_CACHE["frames"]) / req, 4) if req else 0.0,
        "truncated": bool(_ZM_CACHE["truncated"]),
        "memory_mb": round(_cache_bytes() / (1024.0 * 1024.0), 3),
        "stale": stale,
        "overlay_enabled": bool(_ZM_CACHE["overlay_enabled"]),
        "hits": hits,
        "misses": misses,
        "hit_rate": round(hits / max(1, hits + misses), 4),
        "build_ms": round(_ZM_CACHE["build_ms"], 2),
        "zero_mutation": True,
    }


def build_zm_playback_cache(scene, view_layer, params: dict, *, target_mesh=None) -> dict:
    """Build a zero-mutation evaluated-vertex playback cache with shared triangle buffers and strict RAM cap."""
    fs = int(params["frame_start"]) if params.get("frame_start") is not None else int(scene.frame_start)
    fe = int(params["frame_end"]) if params.get("frame_end") is not None else int(scene.frame_end)
    if fe < fs:
        raise ValueError("PLAYBACK_CACHE_OP BUILD requires frame_end >= frame_start")
    step = max(1, int(params.get("step", 1)))
    max_bytes = max(16, int(params.get("max_cache_mb", 256))) * 1024 * 1024
    _ZM_CACHE["max_bytes"] = max_bytes

    if target_mesh is not None and target_mesh.type == "MESH":
        targets = [target_mesh]
    else:
        targets = [
            o for o in scene.objects
            if o.type == "MESH" and not o.hide_viewport and (
                bool(o.modifiers) or (o.parent and o.parent.type == "ARMATURE") or (o.data.shape_keys is not None)
            )
        ]
        if not targets:
            targets = [o for o in scene.objects if o.type == "MESH" and not o.hide_viewport][:8]
    if not targets:
        raise ValueError("No eligible mesh objects found to cache")

    _ensure_hooks()
    t0 = time.perf_counter()
    orig_frame = int(scene.frame_current)
    frame_list = list(range(fs, fe + 1, step))
    _ZM_CACHE["frames"].clear()
    _ZM_CACHE["shared_tris"].clear()
    _ZM_CACHE["gpu_batches"].clear()
    _ZM_CACHE["scene_name"] = scene.name
    _ZM_CACHE["object_names"] = tuple(o.name for o in targets)
    _ZM_CACHE["requested_frames"] = len(frame_list)
    _ZM_CACHE["truncated"] = False
    _ZM_CACHE["dirty"] = False
    _ZM_CACHE["building"] = True
    _ZM_CACHE["hits"] = 0
    _ZM_CACHE["misses"] = 0
    warnings: list[str] = []

    with suppress_cage_stream():
        try:
            for f in frame_list:
                if int(scene.frame_current) != f:
                    scene.frame_set(f)
                view_layer.update()
                deps = view_layer.depsgraph
                snap: dict[str, np.ndarray] = {}
                for mo in targets:
                    ev = mo.evaluated_get(deps)
                    em = ev.to_mesh()
                    try:
                        n = len(em.vertices)
                        if n == 0:
                            continue
                        verts = np.empty((n, 3), dtype=np.float32)
                        em.vertices.foreach_get("co", verts.ravel())
                        mw = np.array(mo.matrix_world, dtype=np.float32)
                        verts_w = (verts @ mw[:3, :3].T) + mw[:3, 3]
                        if mo.name not in _ZM_CACHE["shared_tris"]:
                            em.calc_loop_triangles()
                            nt = len(em.loop_triangles)
                            tbuf = np.empty(nt * 3, dtype=np.int32)
                            em.loop_triangles.foreach_get("vertices", tbuf)
                            _ZM_CACHE["shared_tris"][mo.name] = tbuf.reshape((nt, 3))
                        snap[mo.name] = verts_w
                    finally:
                        ev.to_mesh_clear()
                _ZM_CACHE["frames"][int(f)] = snap
                if len(_ZM_CACHE["frames"]) > 1 and _cache_bytes() > max_bytes:
                    # Stop cleanly at the budget (M13: never evict early frames!).
                    _ZM_CACHE["frames"].pop(int(f), None)
                    _ZM_CACHE["truncated"] = True
                    warnings.append(f"Cache hit max_cache_mb={max_bytes // (1024 * 1024)} MB at frame {f}; cached {len(_ZM_CACHE['frames'])}/{len(frame_list)} frames.")
                    break
        finally:
            if int(scene.frame_current) != orig_frame:
                scene.frame_set(orig_frame)
            view_layer.update()
            _ZM_CACHE["building"] = False
            _ZM_CACHE["in_frame_change"] = False
            _ZM_CACHE["dirty"] = False

    _ZM_CACHE["build_ms"] = (time.perf_counter() - t0) * 1000.0
    _ZM_CACHE["revision_hash"] = _scene_anim_fingerprint(scene, _ZM_CACHE["object_names"])
    _install_overlay(bool(params.get("enable_overlay", True)))
    st = playback_cache_status(scene)
    st["warnings"] = warnings
    return st


def scrub_zm_playback_cache(scene, frame: int) -> dict:
    """Jump to a cached frame (verifying scene identity) with zero source mesh mutation."""
    f = int(frame)
    frame_changed = int(scene.frame_current) != f
    if frame_changed:
        prev_building = bool(_ZM_CACHE.get("building"))
        _ZM_CACHE["building"] = True
        try:
            scene.frame_set(f)
        finally:
            _ZM_CACHE["building"] = prev_building
            _ZM_CACHE["in_frame_change"] = False
    hit = _ZM_CACHE["scene_name"] == scene.name and f in _ZM_CACHE["frames"]
    if hit:
        _ZM_CACHE["hits"] += 1
    else:
        _ZM_CACHE["misses"] += 1
    st = playback_cache_status(scene)
    st["frame"] = f
    st["frame_changed"] = frame_changed
    st["cache_hit"] = hit
    if hit:
        st["cached_objects_at_frame"] = {nm: int(len(verts)) for nm, verts in _ZM_CACHE["frames"][f].items()}
    return st


# Multi-Shot Editorial Sequence Viewer ------------------------------------------------------------------------------

def read_sequence_shots(scene) -> list[dict]:
    if scene is None:
        return []
    raw = scene.get(SEQUENCE_SHOTS_PROP)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def write_sequence_shots(scene, shots: list[dict]) -> list[dict]:
    shots_sorted = sorted(shots, key=lambda s: (int(s["frame_start"]), str(s["name"])))
    scene[SEQUENCE_SHOTS_PROP] = json.dumps(shots_sorted, separators=(",", ":"))
    return shots_sorted


def _sync_timeline_camera_markers(scene, shots: list[dict]) -> int:
    """Sync studio-owned Timeline Camera Markers cleanly (preserving user markers outside ``AngeloShot:``)."""
    for mk in [m for m in scene.timeline_markers if m.name.startswith("AngeloShot:")]:
        scene.timeline_markers.remove(mk)
    synced = 0
    for sh in shots:
        mk = scene.timeline_markers.new(f"AngeloShot:{sh['name']}", frame=int(sh["frame_start"]))
        cam = scene.objects.get(sh.get("camera", ""))
        if cam is not None and cam.type == "CAMERA":
            mk.camera = cam
        synced += 1
    return synced


def _sync_vse_strips(scene, shots: list[dict]) -> int:
    """Synchronize muted editorial shot reference strips on a free VSE channel so F12 renders are NEVER clobbered (C6 fix)."""
    if scene.sequence_editor is None:
        scene.sequence_editor_create()
    seq = scene.sequence_editor
    strips_coll = getattr(seq, "strips", None)
    if strips_coll is None:
        strips_coll = getattr(seq, "sequences", None)
    if strips_coll is None:
        return 0
    for st in [s for s in strips_coll if s.name.startswith("AngeloShot_")]:
        strips_coll.remove(st)
    # Pick a dedicated non-overlapping channel above any existing artist strips.
    used_ch = [int(getattr(s, "channel", 1)) for s in strips_coll]
    target_ch = min(32, (max(used_ch) + 1) if used_ch else 1)
    added = 0
    for sh in shots:
        fs, fe = int(sh["frame_start"]), int(sh["frame_end"])
        length = max(1, fe - fs + 1)
        sname = f"AngeloShot_{sh['name']}"
        if hasattr(strips_coll, "new_effect"):
            try:
                st = strips_coll.new_effect(name=sname, type="COLOR", channel=target_ch, frame_start=fs, length=length)
            except TypeError:
                st = strips_coll.new_effect(name=sname, type="COLOR", channel=target_ch, frame_start=fs, frame_end=fs + length)
            st.color = (0.14, 0.42, 0.62)
            # CRITICAL (C6): mute editorial reference strips so R_DOSEQ never replaces 3D renders with flat color!
            st.mute = True
            added += 1
    return added


def handle_sequence_shot_op(scene, view_layer, params: dict, *, camera_obj=None) -> dict:
    """Manage multi-shot editorial sequence context (ADD/UPDATE/SWITCH/SYNC_VSE/REMOVE/LIST)."""
    subop = str(params.get("sequence_op", "LIST")).upper()
    shots = read_sequence_shots(scene)
    warnings: list[str] = []

    if subop == "LIST":
        return {"scene": scene.name, "shot_count": len(shots), "shots": shots, "current_frame": int(scene.frame_current)}

    sname = str(params.get("shot_name") or "").strip()
    if subop == "ADD":
        if not sname:
            sname = f"SH{len(shots) + 1:02d}"
        fs = int(params["frame_start"]) if params.get("frame_start") is not None else int(scene.frame_start)
        fe = int(params["frame_end"]) if params.get("frame_end") is not None else int(scene.frame_end)
        if fe < fs:
            raise ValueError("SEQUENCE_SHOT_OP ADD requires frame_end >= frame_start")
        cam = camera_obj or scene.camera
        entry = {
            "name": sname,
            "camera": cam.name if (cam is not None and cam.type == "CAMERA") else "",
            "frame_start": fs,
            "frame_end": fe,
            "take_name": str(params.get("take_name") or ""),
            "notes": str(params.get("notes") or ""),
        }
        shots = [s for s in shots if s["name"] != sname]
        shots.append(entry)
        shots = write_sequence_shots(scene, shots)
        markers = _sync_timeline_camera_markers(scene, shots) if bool(params.get("sync_markers", True)) else 0
        return {"scene": scene.name, "shot": entry, "shot_count": len(shots), "markers_synced": markers}

    if subop == "UPDATE":
        if not sname:
            raise ValueError("SEQUENCE_SHOT_OP UPDATE requires shot_name")
        existing = next((s for s in shots if s["name"] == sname), None)
        if existing is None:
            raise ValueError(f"Sequence shot {sname!r} not found")
        entry = dict(existing)
        if "frame_start" in params and params["frame_start"] is not None:
            entry["frame_start"] = int(params["frame_start"])
        if "frame_end" in params and params["frame_end"] is not None:
            entry["frame_end"] = int(params["frame_end"])
        if int(entry["frame_end"]) < int(entry["frame_start"]):
            raise ValueError("SEQUENCE_SHOT_OP UPDATE requires frame_end >= frame_start")
        if camera_obj is not None and camera_obj.type == "CAMERA":
            entry["camera"] = camera_obj.name
        if "take_name" in params and params["take_name"] is not None:
            entry["take_name"] = str(params["take_name"])
        if "notes" in params and params["notes"] is not None:
            entry["notes"] = str(params["notes"])
        shots = [entry if s["name"] == sname else s for s in shots]
        shots = write_sequence_shots(scene, shots)
        markers = _sync_timeline_camera_markers(scene, shots) if bool(params.get("sync_markers", True)) else 0
        return {"scene": scene.name, "shot": entry, "shot_count": len(shots), "markers_synced": markers}

    if subop == "SWITCH":
        target = next((s for s in shots if s["name"] == sname), None) if sname else (shots[0] if shots else None)
        if target is None:
            raise ValueError(f"Sequence shot {sname!r} not found")
        # Apply Take FIRST so shot-level camera and editorial frame range always take precedence over Take defaults.
        take_applied = ""
        if target.get("take_name"):
            try:
                from ... import takes_engine
                takes_engine.apply_take(scene, target["take_name"])
                take_applied = target["take_name"]
            except Exception as exc:
                warnings.append(f"Could not activate Take {target['take_name']!r}: {exc}")
        cam = scene.objects.get(target.get("camera", ""))
        if cam is not None and cam.type == "CAMERA":
            scene.camera = cam
        elif target.get("camera"):
            warnings.append(f"Shot camera {target['camera']!r} not found in scene")
        scene.frame_start = int(target["frame_start"])
        scene.frame_end = int(target["frame_end"])
        if int(scene.frame_current) != int(target["frame_start"]):
            scene.frame_set(int(target["frame_start"]))
        if view_layer is not None:
            view_layer.update()
        return {
            "scene": scene.name,
            "active_shot": target["name"],
            "camera": scene.camera.name if scene.camera else "",
            "frame_start": scene.frame_start,
            "frame_end": scene.frame_end,
            "take_applied": take_applied,
            "warnings": warnings,
        }

    if subop == "SYNC_VSE":
        markers = _sync_timeline_camera_markers(scene, shots)
        strips = _sync_vse_strips(scene, shots)
        return {"scene": scene.name, "shot_count": len(shots), "markers_synced": markers, "vse_strips_synced": strips, "strips_muted": True}

    if subop == "REMOVE":
        kept = [s for s in shots if s["name"] != sname]
        if len(kept) == len(shots):
            raise ValueError(f"Sequence shot {sname!r} not found")
        kept = write_sequence_shots(scene, kept)
        markers = _sync_timeline_camera_markers(scene, kept) if bool(params.get("sync_markers", True)) else 0
        # Also clean up any editorial reference VSE strip belonging to the removed shot.
        seq = getattr(scene, "sequence_editor", None)
        if seq is not None:
            strips_coll = getattr(seq, "strips", None)
            if strips_coll is None:
                strips_coll = getattr(seq, "sequences", None)
            if strips_coll is not None:
                strip_name = f"AngeloShot_{sname}"
                for st in [s for s in strips_coll if s.name == strip_name]:
                    strips_coll.remove(st)
        return {"scene": scene.name, "removed_shot": sname, "shot_count": len(kept), "markers_synced": markers}

    raise ValueError(f"Unsupported sequence_op: {subop!r}")
