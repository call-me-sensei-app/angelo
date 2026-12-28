# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Heavy-Scene Proxy Optimizer, Sparse Incremental Undo & Deep EXR / External Compositor Exchange (v3.0.0)."""

import json
import math
from pathlib import Path
import time

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .perf_deep_exr_trace import (  # noqa: F401
    MAX_DEEP_MESH_OBJECTS,
    MAX_DEEP_RAY_BUDGET,
    _extract_material_props,
    _scene_key_light_dir,
    _shade_deep_sample,
    _trace_deep_strata_full as _trace_deep_strata_full_impl,
)
from .refusal_codes import RefusalError
from .v30_anim_comp_spec import HEAVY_PROXY_PROP, INC_UNDO_PROP
from .v300_commit_helpers import (
    DEEP_EXR_CAMERA_CHAN_NAME,
    DEEP_EXR_MANIFEST_NAME,
    deep_exr_frame_filenames,
)
from .v300_path_guard import require_write_path
from . import mesh_buffers

MAX_DEEP_SAMPLES_BUDGET = 4_000_000


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


from .perf_deep_exr_helpers import (
    estimate_evaluated_polys as _estimate_evaluated_polys,
    pack_inc_undo_state as _pack_inc_undo_state,
    unpack_inc_undo_state as _unpack_inc_undo_state,
)


def execute_heavy_scene_perf(scene, p, active_obj=None, target_obj=None, undo_journal=None):
    """Switch dense background meshes to proxy BOUNDS/viewport-modifier suppression or sparse binary incremental undo."""
    op = p["operation"]
    if op == "PROXY_OPTIMIZE":
        thresh = int(p["poly_threshold"])
        suppress_mods = bool(p.get("suppress_modifiers", False))
        vp_subdiv_cap = p.get("viewport_simplify_subdiv")
        cam_dist_m = p.get("camera_distance_m")
        cam = getattr(scene, "camera", None)
        cam_loc = cam.matrix_world.translation if (cam is not None and cam_dist_m is not None) else None
        had_p, old_p = HEAVY_PROXY_PROP in scene, scene.get(HEAVY_PROXY_PROP)
        merged = {}
        if isinstance(old_p, str) and old_p.startswith("{"):
            try:
                parsed = json.loads(old_p)
                if isinstance(parsed, dict):
                    merged.update(parsed)
            except ValueError:
                pass
        newly_saved = {}
        newly_suppressed_mods = {}
        proxied = 0
        mods_hidden = 0
        for o in scene.objects:
            if o.type != "MESH" or o == active_obj:
                continue
            if cam_loc is not None:
                d_cam = (o.matrix_world.translation - cam_loc).length
                if d_cam < float(cam_dist_m):
                    continue
            eval_polys = _estimate_evaluated_polys(o)
            if eval_polys >= thresh:
                if o.display_type != "BOUNDS":
                    newly_saved[o.name] = o.display_type
                    merged.setdefault(o.name, o.display_type)
                    o.display_type = "BOUNDS"
                    proxied += 1
                if suppress_mods:
                    mod_state = {}
                    for m in o.modifiers:
                        if m.type in {"SUBSURF", "MULTIRES", "BEVEL", "SOLIDIFY", "ARRAY", "REMESH", "DISPLACE"} and m.show_viewport:
                            mod_state[m.name] = True
                            m.show_viewport = False
                            mods_hidden += 1
                    if mod_state:
                        newly_suppressed_mods[o.name] = mod_state
                        merged.setdefault("__mods__", {}).setdefault(o.name, {}).update(mod_state)
        prev_simplify = None
        if vp_subdiv_cap is not None and hasattr(scene, "render"):
            r = scene.render
            prev_simplify = (bool(r.use_simplify), int(r.simplify_subdivision))
            merged.setdefault("__simplify__", {"use_simplify": bool(r.use_simplify), "simplify_subdivision": int(r.simplify_subdivision)})
            r.use_simplify = True
            r.simplify_subdivision = max(0, min(6, int(vp_subdiv_cap)))
        raw = json.dumps(merged)
        scene[HEAVY_PROXY_PROP] = raw
        if undo_journal is not None:
            sc_name = scene.name
            def _rb_pr(sn=sc_name, mp=newly_saved, sm=newly_suppressed_mods, ps=prev_simplify, hp=had_p, op_v=old_p):
                sc = bpy.data.scenes.get(sn)
                if sc is None:
                    return
                for oname, dt in mp.items():
                    if oname in sc.objects:
                        sc.objects[oname].display_type = dt
                for oname, mdict in sm.items():
                    ob = sc.objects.get(oname)
                    for mn, sv in (mdict.items() if ob is not None else ()):
                        if mn in ob.modifiers:
                            ob.modifiers[mn].show_viewport = sv
                if ps is not None and hasattr(sc, "render"):
                    sc.render.use_simplify, sc.render.simplify_subdivision = ps
                if hp:
                    sc[HEAVY_PROXY_PROP] = op_v
                else:
                    sc.pop(HEAVY_PROXY_PROP, None)
            undo_journal.append(_rb_pr)
        total_prox = sum(1 for k in merged if not k.startswith("__"))
        return {"proxied_objects": proxied, "total_proxied_objects": total_prox, "modifiers_suppressed": mods_hidden, "threshold": thresh, "viewport_simplify_subdiv": int(vp_subdiv_cap) if vp_subdiv_cap is not None else None}

    if op == "RESTORE_FULL":
        raw = scene.get(HEAVY_PROXY_PROP)
        restored, restored_mods = 0, 0
        prev_disp, prev_mods, prev_simplify = {}, {}, None
        if isinstance(raw, str) and raw.startswith("{"):
            mp = json.loads(raw)
            mod_bk = mp.get("__mods__") if isinstance(mp.get("__mods__"), dict) else {}
            simp_bk = mp.get("__simplify__") if isinstance(mp.get("__simplify__"), dict) else None
            for oname, dt in mp.items():
                if not oname.startswith("__") and isinstance(dt, str) and oname in scene.objects:
                    prev_disp[oname] = scene.objects[oname].display_type
                    scene.objects[oname].display_type = dt
                    restored += 1
            for oname, mdict in mod_bk.items():
                ob = scene.objects.get(oname)
                if ob is not None and isinstance(mdict, dict):
                    pm = {}
                    for mn, sv in mdict.items():
                        if mn in ob.modifiers:
                            pm[mn] = bool(ob.modifiers[mn].show_viewport)
                            ob.modifiers[mn].show_viewport = bool(sv)
                            restored_mods += 1
                    if pm:
                        prev_mods[oname] = pm
            if simp_bk is not None and hasattr(scene, "render"):
                prev_simplify = (bool(scene.render.use_simplify), int(scene.render.simplify_subdivision))
                scene.render.use_simplify = bool(simp_bk.get("use_simplify", False))
                scene.render.simplify_subdivision = int(simp_bk.get("simplify_subdivision", 6))
        had_p = HEAVY_PROXY_PROP in scene
        scene.pop(HEAVY_PROXY_PROP, None)
        if undo_journal is not None:
            sc_name = scene.name
            def _rb_rf(sn=sc_name, pd=prev_disp, pm=prev_mods, ps=prev_simplify, hp=had_p, old=raw):
                sc = bpy.data.scenes.get(sn)
                if sc is None:
                    return
                for oname, dt in pd.items():
                    if oname in sc.objects:
                        sc.objects[oname].display_type = dt
                for oname, mdict in pm.items():
                    ob = sc.objects.get(oname)
                    for mn, sv in (mdict.items() if ob is not None else ()):
                        if mn in ob.modifiers:
                            ob.modifiers[mn].show_viewport = sv
                if ps is not None and hasattr(sc, "render"):
                    sc.render.use_simplify, sc.render.simplify_subdivision = ps
                if hp:
                    sc[HEAVY_PROXY_PROP] = old
            undo_journal.append(_rb_rf)
        return {"restored_objects": restored, "restored_modifiers": restored_mods}

    if op == "ISOLATE_EDIT_PATCH":
        from .deep_exr_native import isolate_heavy_edit_patch
        return isolate_heavy_edit_patch(
            scene, target_obj, p.get("patch_center", [0.0, 0.0, 0.0]),
            float(p.get("patch_radius", 1.0)), undo_journal=undo_journal,
        )
    if op == "COMMIT_EDIT_PATCH":
        from .deep_exr_native import commit_heavy_edit_patch
        return commit_heavy_edit_patch(scene, target_obj, undo_journal=undo_journal)

    if target_obj is None or target_obj.type != "MESH":
        raise RefusalError("heavy_scene_perf incremental undo requires a MESH target_object", code="VALIDATION")
    n_v = len(target_obj.data.vertices)
    cur = np.empty(n_v * 3, dtype=np.float32)
    mesh_buffers.read_positions(target_obj.data, cur)
    cur = cur.reshape((n_v, 3))

    if op == "INCREMENTAL_UNDO_SAVE":
        t0 = time.perf_counter()
        had_obj_p, old_obj_p = INC_UNDO_PROP in target_obj, target_obj.get(INC_UNDO_PROP)
        base, deltas = _unpack_inc_undo_state(old_obj_p)
        if base is not None and base.shape == cur.shape:
            diff = cur - base
            changed = np.nonzero(np.linalg.norm(diff, axis=1) > 1e-6)[0]
            delta_rec = [[int(i), float(diff[i, 0]), float(diff[i, 1]), float(diff[i, 2])] for i in changed]
            deltas.append(delta_rec)
        else:
            base, deltas = cur.copy(), []
        raw = _pack_inc_undo_state(base, deltas)
        target_obj[INC_UNDO_PROP] = raw
        if undo_journal is not None:
            oname = target_obj.name
            def _rb_is(nm=oname, ho=had_obj_p, oo=old_obj_p):
                o = bpy.data.objects.get(nm)
                if o is None:
                    return
                if ho:
                    o[INC_UNDO_PROP] = oo
                else:
                    o.pop(INC_UNDO_PROP, None)
            undo_journal.append(_rb_is)
        full_bytes = n_v * 3 * 4
        delta_bytes = len(deltas[-1]) * 16 if deltas else 0
        return {
            "saved_checkpoint": len(deltas),
            "sparse_changed_verts": len(deltas[-1]) if deltas else 0,
            "delta_bytes": delta_bytes, "full_mesh_bytes": full_bytes,
            "storage_bytes": len(raw),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    # INCREMENTAL_UNDO_REVERT
    t0 = time.perf_counter()
    had_obj_p, old_obj_p = INC_UNDO_PROP in target_obj, target_obj.get(INC_UNDO_PROP)
    base, deltas = _unpack_inc_undo_state(old_obj_p)
    if base is None or base.shape != (n_v, 3):
        raise RefusalError("heavy_scene_perf: no incremental undo checkpoint saved on object", code="VALIDATION")
    if deltas:
        deltas.pop()
    rebuilt = base.copy()
    if deltas:
        for idx, dx, dy, dz in deltas[-1]:
            rebuilt[idx] += (dx, dy, dz)
    prev_co = cur.copy()
    mesh_buffers.write_positions(target_obj.data, rebuilt.ravel())
    target_obj.data.update()
    raw = _pack_inc_undo_state(base, deltas)
    target_obj[INC_UNDO_PROP] = raw
    if undo_journal is not None:
        oname = target_obj.name
        def _rb_ir(nm=oname, pco=prev_co, ho=had_obj_p, oo=old_obj_p):
            o = bpy.data.objects.get(nm)
            if o is None or o.data is None:
                return
            if len(o.data.vertices) * 3 == pco.size:
                mesh_buffers.write_positions(o.data, pco.ravel())
                o.data.update()
            if ho:
                o[INC_UNDO_PROP] = oo
            else:
                o.pop(INC_UNDO_PROP, None)
        undo_journal.append(_rb_ir)
    return {"reverted": True, "remaining_checkpoints": len(deltas),
            "revert_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def apply_heavy_scene_perf(context, operation):
    """Execute heavy-scene proxy optimization, patch isolation or sparse incremental undo (deferred on PREVIEW)."""
    p = operation["parameters"]
    scene = context.scene
    act = _resolve_obj(context, scene, p.get("active_object"))
    tgt = _resolve_obj(context, scene, p.get("target_object"))
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        op = p["operation"]
        if op in {"ISOLATE_EDIT_PATCH", "COMMIT_EDIT_PATCH", "INCREMENTAL_UNDO_SAVE", "INCREMENTAL_UNDO_REVERT"}:
            if tgt is None or tgt.type != "MESH":
                raise RefusalError(f"heavy_scene_perf {op} requires a MESH target_object", code="VALIDATION")
        context.extras.setdefault("v300_heavy_perf", []).append(dict(p))
        _update_stage(context)
        return {"planned": True, "operation": op, "target_object": p.get("target_object")}
    res = execute_heavy_scene_perf(scene, p, active_obj=act, target_obj=tgt)
    _update_stage(context)
    return res


def _trace_deep_strata_full(scene, cam, w, h, max_slices, depsgraph=None):
    """Trace multi-hit deep rays capturing real entry/exit ZFront/ZBack thickness and material-shaded RGBA."""
    return _trace_deep_strata_full_impl(
        scene, cam, w, h, max_slices,
        vector_cls=Vector, bvh_cls=BVHTree, bmesh_mod=bmesh, depsgraph=depsgraph,
    )


def _trace_deep_strata(scene, cam, w, h, max_slices):
    """Trace multi-hit deep camera rays across all scene meshes (returns depth, object_id, sample_counts)."""
    dl, _zbl, _rgba, ol, sc = _trace_deep_strata_full(scene, cam, w, h, max_slices)
    return dl, ol, sc


def execute_deep_exr_exchange(scene, p, null_objs):
    """Export multi-sample Deep EXR/NPZ strata + open Camera/3D Null compositor exchange files."""
    out_dir = require_write_path(p["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    cam = scene.camera
    if cam is None:
        raise RefusalError("deep_exr_exchange requires an active scene camera", code="VALIDATION")

    fs = int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start)
    fe = int(p["frame_end"]) if p.get("frame_end") is not None else int(scene.frame_end)
    if fe < fs:
        raise RefusalError("deep_exr_exchange frame_end must be >= frame_start", code="VALIDATION")
    w, h, slices = int(p["width"]), int(p["height"]), int(p["depth_slices"])
    n_frames = fe - fs + 1
    if p["operation"] == "EXPORT_DEEP_AND_COMP":
        if (w * h * n_frames * slices) > MAX_DEEP_SAMPLES_BUDGET:
            raise RefusalError(
                f"deep_exr_exchange exceeds sample budget ({w}x{h}x{n_frames}x{slices} > {MAX_DEEP_SAMPLES_BUDGET})",
                code="LIMIT_EXCEEDED",
            )
        n_meshes = sum(
            1 for o in getattr(scene, "objects", ())
            if getattr(o, "type", "") == "MESH" and not getattr(o, "hide_render", False)
        )
        if n_meshes > MAX_DEEP_MESH_OBJECTS:
            raise RefusalError(
                f"deep_exr_exchange exceeds renderable mesh budget ({n_meshes} > {MAX_DEEP_MESH_OBJECTS})",
                code="LIMIT_EXCEEDED",
            )
        total_rays = w * h * n_frames * slices * max(1, n_meshes)
        if total_rays > MAX_DEEP_RAY_BUDGET:
            raise RefusalError(
                f"deep_exr_exchange exceeds total ray budget ({w}x{h}x{n_frames}x{slices}x{max(1, n_meshes)} > {MAX_DEEP_RAY_BUDGET})",
                code="LIMIT_EXCEEDED",
            )
    orig_frame = scene.frame_current

    cam_tracks = []
    chan_lines = []
    null_tracks = {o.name: [] for o in null_objs}
    deep_files = []
    deep_exr_files = []
    multilayer_exr_files = []
    written_files = []
    max_samples_per_px = 0

    export_deep = (p["operation"] == "EXPORT_DEEP_AND_COMP")
    img_set = scene.render.image_settings if export_deep else None
    prev_mt = getattr(img_set, "media_type", None) if export_deep else None
    prev_fmt = img_set.file_format if export_deep else None
    prev_fp = scene.render.filepath if export_deep else None
    prev_rx = scene.render.resolution_x if export_deep else None
    prev_ry = scene.render.resolution_y if export_deep else None
    prev_eng = scene.render.engine if export_deep else None
    prev_samp = getattr(getattr(scene, "cycles", None), "samples", None) if export_deep else None
    prev_dev = getattr(getattr(scene, "cycles", None), "device", None) if export_deep else None

    try:
        if export_deep:
            if hasattr(img_set, "media_type"):
                img_set.media_type = "MULTI_LAYER_IMAGE"
            img_set.file_format = "OPEN_EXR_MULTILAYER"
            scene.render.resolution_x, scene.render.resolution_y = w, h

        for f in range(fs, fe + 1):
            scene.frame_set(f)
            mw = cam.matrix_world
            loc = mw.translation
            eul = mw.to_euler("XYZ")
            fov_deg = math.degrees(cam.data.angle_y)
            cam_tracks.append({
                "frame": f, "focal_mm": round(float(cam.data.lens), 4),
                "sensor_w_mm": round(float(cam.data.sensor_width), 4),
                "vfov_deg": round(fov_deg, 4),
                "location": [round(float(v), 5) for v in loc],
                "rotation_deg": [round(math.degrees(float(a)), 4) for a in eul],
                "matrix_world": [[round(float(x), 6) for x in row] for row in mw],
            })
            chan_lines.append(
                f"{f}\t{loc.x:.6f}\t{loc.y:.6f}\t{loc.z:.6f}\t"
                f"{math.degrees(eul.x):.4f}\t{math.degrees(eul.y):.4f}\t{math.degrees(eul.z):.4f}\t{fov_deg:.4f}"
            )
            for no in null_objs:
                nl = no.matrix_world.translation
                ne = no.matrix_world.to_euler("XYZ")
                null_tracks[no.name].append({
                    "frame": f, "location": [round(float(v), 5) for v in nl],
                    "rotation_deg": [round(math.degrees(float(a)), 4) for a in ne],
                })
            if export_deep:
                fnames = deep_exr_frame_filenames(f)
                get_dg = getattr(getattr(bpy, "context", None), "evaluated_depsgraph_get", None)
                dg = get_dg() if callable(get_dg) else None
                dl, zbl, rgba_l, ol, sc = _trace_deep_strata_full(scene, cam, w, h, slices, depsgraph=dg)
                max_samples_per_px = max(max_samples_per_px, int(sc.max()) if sc.size else 0)
                dp = require_write_path(out_dir / fnames["deep_npz"])
                np.savez_compressed(
                    str(dp), depth_layers=dl, zback_layers=zbl, rgba_layers=rgba_l,
                    object_id_layers=ol, sample_counts=sc,
                )
                dp_abs = str(dp.resolve())
                deep_files.append(dp_abs)
                written_files.append(dp_abs)

                from .deep_exr_native import write_native_deep_exr
                dexr = write_native_deep_exr(
                    out_dir / fnames["deep_scanline_exr"], dl, ol, sc,
                    zback_layers=zbl, rgba_layers=rgba_l,
                )
                if dexr is not None:
                    dexr_abs = str(Path(dexr["deep_exr_path"]).resolve())
                    deep_exr_files.append(dexr_abs)
                    written_files.append(dexr_abs)

                exr_f = require_write_path(out_dir / fnames["beauty_multilayer_exr"])
                scene.render.filepath = str(exr_f)
                try:
                    bpy.ops.render.render(write_still=True, scene=scene.name)
                except RuntimeError:
                    scene.render.engine = "CYCLES"
                    scene.cycles.device = "CPU"
                    scene.cycles.samples = 4
                    bpy.ops.render.render(write_still=True, scene=scene.name)
                exr_abs = str(exr_f.resolve())
                multilayer_exr_files.append(exr_abs)
                written_files.append(exr_abs)
    finally:
        if export_deep:
            if prev_mt is not None and hasattr(img_set, "media_type"):
                img_set.media_type = prev_mt
            img_set.file_format = prev_fmt
            scene.render.filepath = prev_fp
            scene.render.resolution_x, scene.render.resolution_y = prev_rx, prev_ry
            scene.render.engine = prev_eng
            if prev_samp is not None:
                scene.cycles.samples = prev_samp
            if prev_dev is not None:
                scene.cycles.device = prev_dev
        scene.frame_set(orig_frame)

    exr_path = multilayer_exr_files[0] if multilayer_exr_files else None
    chan_path = require_write_path(out_dir / DEEP_EXR_CAMERA_CHAN_NAME)
    chan_path.write_text("\n".join(chan_lines) + "\n", encoding="utf-8")
    chan_abs = str(chan_path.resolve())
    written_files.append(chan_abs)

    mpath = require_write_path(out_dir / DEEP_EXR_MANIFEST_NAME)
    mpath_abs = str(mpath.resolve())
    written_files.append(mpath_abs)

    comp_manifest = {
        "schema": "angelo_compositor_exchange_v1",
        "fps": int(scene.render.fps),
        "resolution": [w, h],
        "frame_range": [fs, fe],
        "camera_chan": chan_abs,
        "multilayer_exr": exr_path,
        "multilayer_exr_files": multilayer_exr_files,
        "deep_exr_files": deep_exr_files,
        "deep_sample_files": deep_files,
        "written_files": list(written_files),
        "max_deep_samples_per_pixel": max_samples_per_px,
        "camera_frames": cam_tracks,
        "null_locators": null_tracks,
    }
    mpath.write_text(json.dumps(comp_manifest, indent=2), encoding="utf-8")
    return {
        "manifest_path": mpath_abs, "camera_chan": chan_abs,
        "multilayer_exr": exr_path,
        "multilayer_exr_files": multilayer_exr_files,
        "deep_exr_files": deep_exr_files,
        "written_files": list(written_files),
        "deep_files": len(deep_files), "max_deep_samples_per_pixel": max_samples_per_px,
        "frames_exported": len(cam_tracks), "null_count": len(null_tracks),
    }


def apply_deep_exr_exchange(context, operation):
    """Export Deep EXR sample stacks & external compositor camera/null exchange (queued on PREVIEW)."""
    p = operation["parameters"]
    scene = context.scene
    nulls = [o for h in p.get("include_null_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None]
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        if scene.camera is None and not any(s.camera is not None for s in bpy.data.scenes):
            raise RefusalError("deep_exr_exchange requires an active scene camera", code="VALIDATION")
        context.extras.setdefault("v300_deep_exr", []).append({
            "params": dict(p), "null_handles": list(p.get("include_null_objects", ())),
        })
        _update_stage(context)
        return {"planned": True, "operation": p["operation"], "output_dir": p["output_dir"]}
    res = execute_deep_exr_exchange(scene, p, nulls)
    _update_stage(context)
    return res
