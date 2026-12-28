# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & kernels for VAT Baking (Soft/Rigid/Fluid), VFX Flipbooks, Live Link v2 & Guided AI Mesh Cleanup."""

import json
import math
from pathlib import Path
import time

import bmesh
import bpy
import numpy as np

from ...action_budget import _update_stage
from ...studio_command_palette import resolve_project_output_dir
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...v300_path_guard import require_write_path, safe_filename
from .shaders import (
    GODOT4_VAT_GDSHADER,
    THREEJS_VAT_GLSL,
    UNREAL_UNITY_VAT_HLSL,
    build_engine_import_descriptors,
)


def _maybe_update_stage(context):
    if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
        _update_stage(context)
    elif hasattr(context, "view_layer") and context.view_layer is not None:
        context.view_layer.update()


def _resolve_mesh(context, name=None):
    scene = context.scene
    if name:
        obj = getattr(context, "objects", {}).get(name) or scene.objects.get(name)
        return obj if (obj is not None and obj.type == "MESH") else None
    act = getattr(bpy.context, "active_object", None)
    if act is not None and act.type == "MESH" and act.name in scene.objects:
        return act
    return next((o for o in scene.objects if o.type == "MESH"), None)


def _save_rgba_image(path, rgba_hw4, *, use_exr=True):
    """Save float32 RGBA (H, W, 4) to disk as OpenEXR (or PNG) via Blender Image API."""
    h, w = int(rgba_hw4.shape[0]), int(rgba_hw4.shape[1])
    img = bpy.data.images.new(f"_AngeloVAT_Tmp_{path.stem}", width=w, height=h, alpha=True, float_buffer=bool(use_exr))
    try:
        img.pixels.foreach_set(np.ascontiguousarray(rgba_hw4, dtype=np.float32).ravel())
        img.filepath_raw = str(path)
        img.file_format = "OPEN_EXR" if (use_exr and path.suffix.lower() == ".exr") else "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)


def bake_vertex_animation_texture(scene, obj, out_dir, *, vat_mode="SOFT_BODY", frame_start=1, frame_end=24, use_exr=True, engine="ALL"):
    """Bake Soft-Body, Rigid-Body, or Changing-Topology Fluid VAT textures + UV2 + MIT shaders."""
    out_p = Path(require_write_path(out_dir))
    out_p.mkdir(parents=True, exist_ok=True)
    f0 = int(frame_start)
    f1 = max(f0 + 1, min(f0 + 239, int(frame_end)))  # Cap at 240 frames to prevent OOM
    n_frames = f1 - f0 + 1
    orig_f = scene.frame_current
    dg = bpy.context.evaluated_depsgraph_get()

    frame_pos = []
    frame_nrm = []
    max_verts = 0
    origin_pivot = None
    islands_f0 = []

    try:
        for fr in range(f0, f1 + 1):
            scene.frame_set(fr)
            dg.update()
            eval_obj = obj.evaluated_get(dg)
            me = bpy.data.meshes.new_from_object(eval_obj)
            try:
                nv = len(me.vertices)
                max_verts = max(max_verts, nv)
                co = np.empty((nv, 3), dtype=np.float32)
                no = np.empty((nv, 3), dtype=np.float32)
                me.vertices.foreach_get("co", co.ravel())
                me.vertices.foreach_get("normal", no.ravel())
                mw = np.array(eval_obj.matrix_world, dtype=np.float64)
                wco = (co.astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]).astype(np.float32)
                if origin_pivot is None:
                    origin_pivot = np.array(eval_obj.matrix_world.translation, dtype=np.float32)
                    if str(vat_mode or "").upper() == "RIGID_BODY" and nv > 0:
                        # Partition frame-0 mesh into connected rigid islands for per-piece pivot metadata.
                        adj = [[] for _ in range(nv)]
                        for edge in me.edges:
                            v0, v1 = int(edge.vertices[0]), int(edge.vertices[1])
                            adj[v0].append(v1)
                            adj[v1].append(v0)
                        visited = [False] * nv
                        for vi in range(nv):
                            if visited[vi]:
                                continue
                            stack = [vi]
                            visited[vi] = True
                            comp = []
                            while stack:
                                cur = stack.pop()
                                comp.append(cur)
                                for nb in adj[cur]:
                                    if not visited[nb]:
                                        visited[nb] = True
                                        stack.append(nb)
                            islands_f0.append(comp)
                # Express world-space positions relative to frame-0 object pivot so object transforms bake cleanly!
                wco_rel = wco - origin_pivot[None, :]
                try:
                    nmat = np.linalg.inv(mw[:3, :3]).T
                except np.linalg.LinAlgError:
                    nmat = np.linalg.pinv(mw[:3, :3]).T
                wnrm = (no.astype(np.float64) @ nmat.T).astype(np.float32)
                wnlen = np.maximum(1e-6, np.linalg.norm(wnrm, axis=1, keepdims=True))
                wnrm /= wnlen
                frame_pos.append(wco_rel)
                frame_nrm.append(wnrm)
            finally:
                bpy.data.meshes.remove(me)
    finally:
        scene.frame_set(orig_f)

    if max_verts == 0:
        return None

    # Normalize topology: pad shorter frames cleanly for FLUID_TOPOLOGY changing-topology meshes
    pos_arr = np.zeros((n_frames, max_verts, 3), dtype=np.float32)
    nrm_arr = np.zeros((n_frames, max_verts, 3), dtype=np.float32)
    nrm_arr[..., 2] = 1.0
    for fi in range(n_frames):
        nv = len(frame_pos[fi])
        pos_arr[fi, :nv] = frame_pos[fi]
        nrm_arr[fi, :nv] = frame_nrm[fi]
        if nv < max_verts and nv > 0:
            # Degenerate padding collapses unused verts to vertex 0 (standard Houdini Fluid VAT trick!)
            pos_arr[fi, nv:] = frame_pos[fi][0]

    mode = str(vat_mode or "SOFT_BODY").upper()
    rigid_pivots = []
    if mode == "SOFT_BODY":
        # Store displacement relative to rest frame 0
        delta = pos_arr - pos_arr[0:1]
        pos_mode = "DELTA"
    elif mode == "RIGID_BODY":
        # Compute real per-island rigid pivots and centroid displacements across frames.
        delta = pos_arr - pos_arr[0:1]
        pos_mode = "DELTA"
        for cid, comp in enumerate(islands_f0[:512]):
            c_idx = np.array(comp, dtype=np.int32)
            p0 = pos_arr[0, c_idx].mean(axis=0)
            p_end = pos_arr[-1, c_idx].mean(axis=0)
            rigid_pivots.append({
                "island": cid,
                "verts": len(comp),
                "pivot_rest": [round(float(v), 5) for v in p0],
                "translation_end": [round(float(v), 5) for v in (p_end - p0)],
            })
    else:  # FLUID_TOPOLOGY
        delta = pos_arr
        pos_mode = "ABSOLUTE"

    bmin = delta.min(axis=(0, 1))
    bmax = delta.max(axis=(0, 1))
    span = np.maximum(1e-5, bmax - bmin)
    enc_pos = np.clip((delta - bmin[None, None, :]) / span[None, None, :], 0.0, 1.0)
    enc_nrm = np.clip(nrm_arr * 0.5 + 0.5, 0.0, 1.0)

    rgba_pos = np.ones((n_frames, max_verts, 4), dtype=np.float32)
    rgba_pos[..., :3] = enc_pos
    rgba_nrm = np.ones((n_frames, max_verts, 4), dtype=np.float32)
    rgba_nrm[..., :3] = enc_nrm

    ext = ".exr" if use_exr else ".png"
    stem = safe_filename(obj.name, fallback="mesh")
    pos_file = Path(require_write_path(out_p / f"{stem}_VAT_Pos{ext}"))
    nrm_file = Path(require_write_path(out_p / f"{stem}_VAT_Nrm{ext}"))
    _save_rgba_image(pos_file, rgba_pos, use_exr=use_exr)
    _save_rgba_image(nrm_file, rgba_nrm, use_exr=use_exr)

    # Write dedicated VAT vertex-index UV2 layer onto obj so Unreal/Unity/Godot/Three.js shaders bind immediately!
    uv2 = obj.data.uv_layers.get("VAT_UV2") or obj.data.uv_layers.new(name="VAT_UV2")
    inv_v = 1.0 / float(max(1, max_verts))
    for poly in obj.data.polygons:
        for li in poly.loop_indices:
            vi = obj.data.loops[li].vertex_index
            uv2.data[li].uv = ((vi + 0.5) * inv_v, 0.5 / float(n_frames))

    # Write MIT engine shaders configured for DELTA vs ABSOLUTE position mode
    is_abs = (pos_mode == "ABSOLUTE")
    shader_files = []
    eng_u = str(engine or "ALL").upper()
    if eng_u in {"UNREAL", "UNITY", "ALL"}:
        sf = out_p / "angelo_vat_decode.hlsl"
        hlsl_src = f"// VAT Position Mode: {pos_mode}\n#define ANGELO_VAT_ABSOLUTE {1 if is_abs else 0}\n" + UNREAL_UNITY_VAT_HLSL
        sf.write_text(hlsl_src, encoding="utf-8")
        shader_files.append(str(sf))
    if eng_u in {"GODOT", "ALL"}:
        sf = out_p / "angelo_vat.gdshader"
        gd_src = GODOT4_VAT_GDSHADER.replace(
            "uniform bool vat_absolute = false;",
            f"uniform bool vat_absolute = {'true' if is_abs else 'false'};",
        )
        sf.write_text(gd_src, encoding="utf-8")
        shader_files.append(str(sf))
    if eng_u in {"THREEJS", "ALL"}:
        sf = out_p / "angelo_vat.glsl"
        glsl_src = f"// VAT Position Mode: {pos_mode}\n" + THREEJS_VAT_GLSL
        sf.write_text(glsl_src, encoding="utf-8")
        shader_files.append(str(sf))

    manifest = {
        "version": 1,
        "object": obj.name,
        "vat_mode": mode,
        "position_mode": pos_mode,
        "vertex_count": int(max_verts),
        "frame_start": f0,
        "frame_end": f1,
        "frame_count": n_frames,
        "fps": float(getattr(scene.render, "fps", 24)),
        "bounds_min": [round(float(v), 6) for v in bmin],
        "bounds_max": [round(float(v), 6) for v in bmax],
        "pos_texture": pos_file.name,
        "nrm_texture": nrm_file.name,
        "uv_channel": "VAT_UV2",
        "shaders": [Path(s).name for s in shader_files],
    }
    if rigid_pivots:
        manifest["island_count"] = len(islands_f0)
        manifest["rigid_pivots"] = rigid_pivots
    mpath = Path(require_write_path(out_p / f"{stem}_vat_manifest.json"))
    mpath.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return {
        "manifest": manifest,
        "artifacts": [str(pos_file), str(nrm_file), str(mpath), *shader_files],
    }


def _extract_base_rgb(obj):
    if obj.data and getattr(obj.data, "materials", None):
        for m in obj.data.materials:
            if m is not None and m.node_tree:
                bsdf = m.node_tree.nodes.get("Principled BSDF")
                if bsdf is not None and "Base Color" in bsdf.inputs:
                    c = bsdf.inputs["Base Color"].default_value
                    return (float(c[0]), float(c[1]), float(c[2]))
    return (0.85, 0.55, 0.28)


def pack_vfx_flipbook(scene, obj, out_dir, *, cols=4, rows=4, tile_px=128, frame_start=1, frame_end=24):
    """Pack a ``cols x rows`` VFX Flipbook sprite sheet PNG rasterized from real evaluated frames of ``obj``."""
    out_p = Path(require_write_path(out_dir))
    out_p.mkdir(parents=True, exist_ok=True)
    c, r, tp = max(2, int(cols)), max(2, int(rows)), max(32, int(tile_px))
    n_tiles = c * r
    sheet = np.zeros((r * tp, c * tp, 4), dtype=np.float32)

    f0 = int(frame_start)
    f1 = max(f0, int(frame_end))
    sample_frames = [
        int(round(f0 + (f1 - f0) * (idx / float(max(1, n_tiles - 1)))))
        for idx in range(n_tiles)
    ]
    orig_f = scene.frame_current
    dg = bpy.context.evaluated_depsgraph_get()
    base_rgb = np.array(_extract_base_rgb(obj), dtype=np.float32)
    light_dir = np.array([0.35, -0.75, 0.56], dtype=np.float32)
    light_dir /= np.linalg.norm(light_dir)

    sampled_meshes = []
    gmin = np.array([1e9, 1e9, 1e9], dtype=np.float32)
    gmax = np.array([-1e9, -1e9, -1e9], dtype=np.float32)
    try:
        for fr in sample_frames:
            scene.frame_set(fr)
            dg.update()
            eval_obj = obj.evaluated_get(dg)
            me = bpy.data.meshes.new_from_object(eval_obj)
            try:
                nv = len(me.vertices)
                if nv > 0:
                    co = np.empty((nv, 3), dtype=np.float32)
                    no = np.empty((nv, 3), dtype=np.float32)
                    me.vertices.foreach_get("co", co.ravel())
                    me.vertices.foreach_get("normal", no.ravel())
                    mw = np.array(eval_obj.matrix_world, dtype=np.float64)
                    wco = (co.astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]).astype(np.float32)
                    try:
                        nmat = np.linalg.inv(mw[:3, :3]).T
                    except np.linalg.LinAlgError:
                        nmat = np.linalg.pinv(mw[:3, :3]).T
                    wnrm = (no.astype(np.float64) @ nmat.T).astype(np.float32)
                    wnrm /= np.maximum(1e-6, np.linalg.norm(wnrm, axis=1, keepdims=True))
                    tris = []
                    me.calc_loop_triangles()
                    for lt in me.loop_triangles:
                        tris.append((int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])))
                    gmin = np.minimum(gmin, wco.min(axis=0))
                    gmax = np.maximum(gmax, wco.max(axis=0))
                    sampled_meshes.append((wco, wnrm, tris))
                else:
                    sampled_meshes.append((None, None, []))
            finally:
                bpy.data.meshes.remove(me)
    finally:
        scene.frame_set(orig_f)

    span = np.maximum(1e-4, gmax - gmin)
    max_dim = float(max(span[0], span[2], 1e-4))
    ctr_xz = np.array([0.5 * (gmin[0] + gmax[0]), 0.5 * (gmin[2] + gmax[2])], dtype=np.float32)
    pad = 0.86

    for idx, (wco, wnrm, tris) in enumerate(sampled_meshes):
        rr = idx // c
        cc = idx % c
        tile = np.zeros((tp, tp, 4), dtype=np.float32)
        if wco is not None and len(wco) > 0:
            zbuf = np.full((tp, tp), 1e9, dtype=np.float32)
            # Project onto front XZ plane centered on animation bounds
            px = ((wco[:, 0] - ctr_xz[0]) / max_dim * pad + 0.5) * (tp - 1)
            pz = ((wco[:, 2] - ctr_xz[1]) / max_dim * pad + 0.5) * (tp - 1)
            depth = wco[:, 1]
            ndotl = np.clip(wnrm @ light_dir, 0.0, 1.0) * 0.78 + 0.22
            if tris:
                # Cap triangle rasterization cleanly on very dense meshes while covering full silhouette
                step = max(1, len(tris) // 4000)
                for a, b, d in tris[::step]:
                    x0, x1, x2 = px[a], px[b], px[d]
                    y0, y1, y2 = pz[a], pz[b], pz[d]
                    bx0 = max(0, int(math.floor(min(x0, x1, x2))))
                    bx1 = min(tp - 1, int(math.ceil(max(x0, x1, x2))))
                    by0 = max(0, int(math.floor(min(y0, y1, y2))))
                    by1 = min(tp - 1, int(math.ceil(max(y0, y1, y2))))
                    if bx1 < bx0 or by1 < by0:
                        continue
                    denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
                    if abs(denom) < 1e-5:
                        continue
                    inv_d = 1.0 / denom
                    gx, gy = np.meshgrid(np.arange(bx0, bx1 + 1, dtype=np.float32), np.arange(by0, by1 + 1, dtype=np.float32))
                    w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) * inv_d
                    w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) * inv_d
                    w2 = 1.0 - w0 - w1
                    inside = (w0 >= -0.01) & (w1 >= -0.01) & (w2 >= -0.01)
                    if not np.any(inside):
                        continue
                    z_tri = w0 * depth[a] + w1 * depth[b] + w2 * depth[d]
                    sub_z = zbuf[by0:by1 + 1, bx0:bx1 + 1]
                    mask = inside & (z_tri < sub_z)
                    if not np.any(mask):
                        continue
                    sub_z[mask] = z_tri[mask]
                    sh = w0 * ndotl[a] + w1 * ndotl[b] + w2 * ndotl[d]
                    sub_t = tile[by0:by1 + 1, bx0:bx1 + 1]
                    sub_t[mask, 0] = np.clip(base_rgb[0] * sh[mask], 0.0, 1.0)
                    sub_t[mask, 1] = np.clip(base_rgb[1] * sh[mask], 0.0, 1.0)
                    sub_t[mask, 2] = np.clip(base_rgb[2] * sh[mask], 0.0, 1.0)
                    sub_t[mask, 3] = 1.0
            else:
                # Point-cloud / particle splatting fallback for vertex-only meshes
                ix = np.clip(np.round(px).astype(np.int32), 0, tp - 1)
                iy = np.clip(np.round(pz).astype(np.int32), 0, tp - 1)
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        nx_i = np.clip(ix + dx, 0, tp - 1)
                        ny_i = np.clip(iy + dy, 0, tp - 1)
                        w_splat = 1.0 if (dx == 0 and dy == 0) else 0.6
                        tile[ny_i, nx_i, 0] = np.maximum(tile[ny_i, nx_i, 0], base_rgb[0] * ndotl * w_splat)
                        tile[ny_i, nx_i, 1] = np.maximum(tile[ny_i, nx_i, 1], base_rgb[1] * ndotl * w_splat)
                        tile[ny_i, nx_i, 2] = np.maximum(tile[ny_i, nx_i, 2], base_rgb[2] * ndotl * w_splat)
                        tile[ny_i, nx_i, 3] = np.maximum(tile[ny_i, nx_i, 3], w_splat)
        y0, x0 = (r - 1 - rr) * tp, cc * tp
        sheet[y0:y0 + tp, x0:x0 + tp] = tile

    stem = safe_filename(obj.name, fallback="fx")
    png_path = Path(require_write_path(out_p / f"{stem}_Flipbook_{c}x{r}.png"))
    _save_rgba_image(png_path, sheet, use_exr=False)
    meta = {
        "object": obj.name,
        "cols": c,
        "rows": r,
        "frame_count": n_tiles,
        "frame_start": f0,
        "frame_end": f1,
        "tile_px": tp,
        "sheet_px": [c * tp, r * tp],
        "fps": float(getattr(scene.render, "fps", 24)),
        "texture": png_path.name,
        "source_mode": "evaluated_geometry_projection",
    }
    jpath = Path(require_write_path(out_p / f"{stem}_flipbook.json"))
    jpath.write_text(json.dumps(meta, indent=2, sort_keys=True), encoding="utf-8")
    return {"manifest": meta, "artifacts": [str(png_path), str(jpath)]}


def run_guided_ai_mesh_cleanup(scene, obj, *, target_faces=2500, merge_distance=0.0005, uv_margin=0.015, run_retopo=True, run_uv_pack=True):
    """1-click Guided AI Mesh Cleanup flow: Repair -> Isolated Decimate/Quad Retopo -> Non-Overlapping UV Pack -> Preflight."""
    stages = []
    before_verts = len(obj.data.vertices)
    before_faces = len(obj.data.polygons)

    # Stage 1: Repair (merge duplicates, delete loose verts/degenerate faces, recalc consistent normals)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=max(1e-6, float(merge_distance)))
    bmesh.ops.dissolve_degenerate(bm, dist=1e-5, edges=list(bm.edges))
    loose_v = [v for v in bm.verts if not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    stages.append({"stage": "REPAIR", "verts": len(obj.data.vertices), "faces": len(obj.data.polygons)})

    # Stage 2: Native C++ Quad Retopo (graceful fallback to decimate+join_triangles) on an isolated modifier-free copy
    if run_retopo and len(obj.data.polygons) > 0:
        cur_f = len(obj.data.polygons)
        retopo_used = False
        if cur_f > int(target_faces) * 1.15:
            work_me = obj.data.copy()
            work_obj = bpy.data.objects.new("_AngeloCleanupWork", work_me)
            scene.collection.objects.link(work_obj)
            try:
                if hasattr(bpy.ops.object, "retopology") and int(target_faces) >= 16:
                    try:
                        vl = scene.view_layers[0] if scene.view_layers else bpy.context.view_layer
                        with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=work_obj, object=work_obj, selected_objects=[work_obj], selected_editable_objects=[work_obj]):
                            rres = bpy.ops.object.retopology(
                                "EXEC_DEFAULT", target_faces=int(target_faces), use_mesh_symmetry=False,
                                sharp_angle=math.radians(32.0), use_marked_edges=True, pure_quads=True,
                                preserve_attributes=True, smooth_normals=False, keep_original=False, as_background_job=False,
                            )
                        if "FINISHED" in (rres or set()) and len(work_obj.data.polygons) > 0:
                            old_me = obj.data
                            obj.data = work_obj.data.copy()
                            if old_me.users == 0:
                                bpy.data.meshes.remove(old_me)
                            retopo_used = True
                    except Exception:
                        retopo_used = False
                if not retopo_used:
                    mod = work_obj.modifiers.new("_AngeloCleanupDecimate", "DECIMATE")
                    mod.ratio = max(0.05, min(0.95, float(target_faces) / float(cur_f)))
                    dg = bpy.context.evaluated_depsgraph_get()
                    dg.update()
                    me_dec = bpy.data.meshes.new_from_object(work_obj.evaluated_get(dg))
                    old_me = obj.data
                    obj.data = me_dec
                    if old_me.users == 0:
                        bpy.data.meshes.remove(old_me)
            finally:
                tmp_d = work_obj.data
                bpy.data.objects.remove(work_obj, do_unlink=True)
                if tmp_d is not None and tmp_d.users == 0:
                    bpy.data.meshes.remove(tmp_d)
        if not retopo_used:
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            bmesh.ops.join_triangles(bm, faces=list(bm.faces), angle_face_threshold=math.radians(40.0), angle_shape_threshold=math.radians(40.0))
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            bm.to_mesh(obj.data)
            bm.free()
            obj.data.update()
        quad_count = sum(1 for p in obj.data.polygons if len(p.vertices) == 4)
        quad_ratio = round(quad_count / max(1, len(obj.data.polygons)), 4)
        stages.append({"stage": "QUAD_RETOPO", "engine": "NATIVE_RETOPOLOGY" if retopo_used else "DECIMATE", "faces": len(obj.data.polygons), "quad_ratio": quad_ratio})

    # Stage 3: Non-overlapping 6-direction Box Atlas UV Pack on dedicated UV layer
    if run_uv_pack:
        uv_lay = obj.data.uv_layers.get("Angelo_Cleaned_UV") or obj.data.uv_layers.new(name="Angelo_Cleaned_UV")
        obj.data.uv_layers.active = uv_lay
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        buv = bm.loops.layers.uv.get("Angelo_Cleaned_UV") or bm.loops.layers.uv.verify()
        pts = [v.co for v in bm.verts]
        if pts:
            mn = np.array([min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)], dtype=np.float32)
            mx = np.array([max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)], dtype=np.float32)
            sp = np.maximum(1e-4, mx - mn)
            mg = max(0.005, min(0.06, float(uv_margin)))
            # Partition 6 cardinal normal directions (+X,-X,+Y,-Y,+Z,-Z) into 3x2 disjoint non-overlapping atlas cells
            cell_w = (1.0 - 4.0 * mg) / 3.0
            cell_h = (1.0 - 3.0 * mg) / 2.0
            for f in bm.faces:
                n = f.normal
                ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
                if az >= ax and az >= ay:
                    col_i, row_i = (0, 0) if n.z >= 0 else (0, 1)
                elif ax >= ay:
                    col_i, row_i = (1, 0) if n.x >= 0 else (1, 1)
                else:
                    col_i, row_i = (2, 0) if n.y >= 0 else (2, 1)
                ox = mg + col_i * (cell_w + mg)
                oy = mg + row_i * (cell_h + mg)
                for lp in f.loops:
                    co = lp.vert.co
                    if col_i == 0:
                        u, v = (co.x - mn[0]) / sp[0], (co.y - mn[1]) / sp[1]
                    elif col_i == 1:
                        u, v = (co.y - mn[1]) / sp[1], (co.z - mn[2]) / sp[2]
                    else:
                        u, v = (co.x - mn[0]) / sp[0], (co.z - mn[2]) / sp[2]
                    lp[buv].uv = (ox + cell_w * float(u), oy + cell_h * float(v))
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        stages.append({"stage": "UV_PACK", "uv_layer": "Angelo_Cleaned_UV", "uv_layers": len(obj.data.uv_layers), "uv_margin": float(uv_margin)})

    # Stage 4: Preflight audit (manifold check + smooth shading)
    for poly in obj.data.polygons:
        poly.use_smooth = True
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
    bm.free()
    quad_ratio_final = round(sum(1 for p in obj.data.polygons if len(p.vertices) == 4) / max(1, len(obj.data.polygons)), 4)
    stages.append({"stage": "PREFLIGHT", "non_manifold_edges": non_manifold, "has_uv": bool(obj.data.uv_layers)})

    return {
        "object": obj.name,
        "before_verts": before_verts,
        "before_faces": before_faces,
        "after_verts": len(obj.data.vertices),
        "after_faces": len(obj.data.polygons),
        "quad_ratio": quad_ratio_final,
        "non_manifold_edges": non_manifold,
        "stages": stages,
    }


def apply_vat_livelink_ops(context, operation):
    """Execute ``vat_livelink_ops`` native action."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    op = str(p.get("operation") or "VAT_BAKE").upper()
    scene = context.scene
    obj = _resolve_mesh(context, p.get("target_object"))
    if obj is None:
        return make_error_receipt("vat_livelink_ops", "MISSING_MESH", "No target mesh object found.", field="target_object")
    if op in {"VAT_BAKE", "FLIPBOOK_PACK", "LIVE_LINK_V2_EXPORT"} and getattr(context, "mode", None) == "PREVIEW":
        return make_error_receipt(
            "vat_livelink_ops", "PREVIEW_NO_DISK_MUTATION",
            f"Operation {op} writes export files to disk and is deferred out of PREVIEW mode.",
            field="operation",
        )
    out_dir = p.get("output_dir") or resolve_project_output_dir("Exports/VAT_LiveLink")

    if op == "VAT_BAKE":
        res = bake_vertex_animation_texture(
            scene, obj, out_dir,
            vat_mode=str(p.get("vat_mode") or "SOFT_BODY"),
            frame_start=int(p.get("frame_start", 1)),
            frame_end=int(p.get("frame_end", 24)),
            use_exr=bool(p.get("use_exr", True)),
            engine=str(p.get("engine") or "ALL"),
        )
        if res is None:
            return make_error_receipt("vat_livelink_ops", "EMPTY_MESH", f"Object '{obj.name}' has 0 vertices.")
        _maybe_update_stage(context)
        return make_success_receipt(
            "vat_livelink_ops", changed=[{"name": obj.name, "type": "OBJECT"}],
            artifacts=res["artifacts"],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res["manifest"],
        )

    if op == "FLIPBOOK_PACK":
        res = pack_vfx_flipbook(
            scene, obj, out_dir,
            cols=int(p.get("flipbook_cols", 4)),
            rows=int(p.get("flipbook_rows", 4)),
            tile_px=int(p.get("flipbook_tile_px", 128)),
            frame_start=int(p.get("frame_start", 1)),
            frame_end=int(p.get("frame_end", 24)),
        )
        return make_success_receipt(
            "vat_livelink_ops", scene_changed=False, undo_steps=0,
            artifacts=res["artifacts"],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res["manifest"],
        )

    if op == "LIVE_LINK_V2_EXPORT":
        vat_res = bake_vertex_animation_texture(
            scene, obj, out_dir,
            vat_mode=str(p.get("vat_mode") or "SOFT_BODY"),
            frame_start=int(p.get("frame_start", 1)),
            frame_end=int(p.get("frame_end", 24)),
            use_exr=bool(p.get("use_exr", True)),
            engine=str(p.get("engine") or "ALL"),
        )
        if vat_res is None:
            return make_error_receipt("vat_livelink_ops", "EMPTY_MESH", f"Object '{obj.name}' has 0 vertices.", field="target_object")
        fb_res = pack_vfx_flipbook(
            scene, obj, out_dir,
            cols=int(p.get("flipbook_cols", 4)),
            rows=int(p.get("flipbook_rows", 4)),
            tile_px=int(p.get("flipbook_tile_px", 128)),
            frame_start=int(p.get("frame_start", 1)),
            frame_end=int(p.get("frame_end", 24)),
        )
        descs = build_engine_import_descriptors(obj.name, vat_res["manifest"], fb_res["manifest"])
        eng_u = str(p.get("engine") or "ALL").upper()
        targets = list(descs.keys()) if eng_u == "ALL" else [eng_u]
        out_p = Path(require_write_path(out_dir))
        stem = safe_filename(obj.name, fallback="mesh")
        written_descs = []
        for eng_k in targets:
            if eng_k in descs:
                fp = Path(require_write_path(out_p / f"{stem}_livelink_v2_{eng_k.lower()}.json"))
                fp.write_text(json.dumps(descs[eng_k], indent=2, sort_keys=True), encoding="utf-8")
                written_descs.append(str(fp))
        _maybe_update_stage(context)
        return make_success_receipt(
            "vat_livelink_ops", changed=[{"name": obj.name, "type": "OBJECT"}],
            artifacts=[*vat_res["artifacts"], *fb_res["artifacts"], *written_descs],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"object": obj.name, "engines": targets, "vat": vat_res["manifest"], "flipbook": fb_res["manifest"]},
        )

    if op == "AI_MESH_CLEANUP":
        res = run_guided_ai_mesh_cleanup(
            scene, obj,
            target_faces=int(p.get("target_faces", 2500)),
            merge_distance=float(p.get("merge_distance", 0.0005)),
            uv_margin=float(p.get("uv_margin", 0.015)),
            run_retopo=bool(p.get("run_retopo", True)),
            run_uv_pack=bool(p.get("run_uv_pack", True)),
        )
        _maybe_update_stage(context)
        return make_success_receipt(
            "vat_livelink_ops", changed=[{"name": obj.name, "type": "OBJECT"}],
            checks=[{"name": "has_uv", "actual": bool(obj.data.uv_layers), "passed": bool(obj.data.uv_layers)}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=res,
        )

    return make_error_receipt("vat_livelink_ops", "UNSUPPORTED_OP", f"Unknown VAT/LiveLink op: {op}", field="operation")
