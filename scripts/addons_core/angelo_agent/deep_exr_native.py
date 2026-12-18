# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native OpenEXR 2.0 DEEP_SCANLINE (.exr) Writer + Localized Spatial Patch Heavy-Mesh Edit Mode."""

import json

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path
from . import mesh_buffers

HEAVY_PATCH_PROP = "angelo_heavy_patch_v1"


def write_native_deep_exr(out_path, depth_layers, obj_layers, sample_counts,
                          zback_layers=None, rgba_layers=None, beauty_rgba=None, default_thickness=0.005):
    """Write a genuine OpenEXR 2.0 `deepscanline` .exr with real shaded R, G, B, A, Z, ZBack, ID channels."""
    try:
        import OpenEXR
    except ImportError:
        return None
    fp = require_write_path(out_path)
    fp.parent.mkdir(parents=True, exist_ok=True)
    _slices, h, w = depth_layers.shape
    has_zback = zback_layers is not None and zback_layers.shape == depth_layers.shape
    has_rgba = rgba_layers is not None and rgba_layers.shape[:3] == depth_layers.shape and rgba_layers.shape[3] >= 4
    has_beauty = beauty_rgba is not None and beauty_rgba.shape[:2] == (h, w) and beauty_rgba.shape[2] >= 3
    thin_t = np.float32(max(1e-5, float(default_thickness)))

    ch_z = np.empty((h, w), dtype=object)
    ch_zback = np.empty((h, w), dtype=object)
    ch_a = np.empty((h, w), dtype=object)
    ch_r = np.empty((h, w), dtype=object)
    ch_g = np.empty((h, w), dtype=object)
    ch_b = np.empty((h, w), dtype=object)
    ch_id = np.empty((h, w), dtype=object)

    for y in range(h):
        for x in range(w):
            cnt = min(int(sample_counts[y, x]), depth_layers.shape[0])
            if cnt <= 0:
                empty = np.zeros(0, dtype=np.float32)
                ch_z[y, x] = ch_zback[y, x] = ch_a[y, x] = ch_r[y, x] = ch_g[y, x] = ch_b[y, x] = ch_id[y, x] = empty
                continue
            zs = depth_layers[:cnt, y, x].astype(np.float32)
            oids = obj_layers[:cnt, y, x].astype(np.float32)
            if has_zback:
                zb_raw = zback_layers[:cnt, y, x].astype(np.float32)
                zbacks = np.where(np.isfinite(zb_raw) & (zb_raw >= zs), zb_raw, zs + thin_t).astype(np.float32)
            else:
                zbacks = (zs + thin_t).astype(np.float32)

            if has_rgba:
                rs = rgba_layers[:cnt, y, x, 0].astype(np.float32)
                gs = rgba_layers[:cnt, y, x, 1].astype(np.float32)
                bs = rgba_layers[:cnt, y, x, 2].astype(np.float32)
                alphas = np.clip(rgba_layers[:cnt, y, x, 3].astype(np.float32), 0.0, 1.0)
            elif has_beauty:
                px_b = beauty_rgba[y, x]
                a_val = float(np.clip(px_b[3], 0.0, 1.0)) if beauty_rgba.shape[2] >= 4 else 1.0
                alphas = np.full(cnt, a_val, dtype=np.float32)
                rs = np.full(cnt, float(px_b[0]) * a_val, dtype=np.float32)
                gs = np.full(cnt, float(px_b[1]) * a_val, dtype=np.float32)
                bs = np.full(cnt, float(px_b[2]) * a_val, dtype=np.float32)
            else:
                alphas = np.ones(cnt, dtype=np.float32)
                rs = np.full(cnt, 0.5, dtype=np.float32)
                gs = np.full(cnt, 0.5, dtype=np.float32)
                bs = np.full(cnt, 0.5, dtype=np.float32)

            ch_z[y, x] = zs
            ch_zback[y, x] = zbacks
            ch_a[y, x] = alphas
            ch_r[y, x] = rs
            ch_g[y, x] = gs
            ch_b[y, x] = bs
            ch_id[y, x] = oids

    header = {
        "compression": OpenEXR.ZIPS_COMPRESSION,
        "type": OpenEXR.deepscanline,
    }
    channels = {"R": ch_r, "G": ch_g, "B": ch_b, "A": ch_a, "Z": ch_z, "ZBack": ch_zback, "ID": ch_id}
    exr = OpenEXR.File(header, channels)
    exr.write(str(fp))
    return {
        "deep_exr_path": str(fp.resolve()),
        "bytes": int(fp.stat().st_size),
        "storage": "deepscanline",
        "channels": sorted(channels.keys()),
    }


def isolate_heavy_edit_patch(scene, target_obj, center, radius, undo_journal=None):
    """Extract a lightweight spatial patch from a dense mesh for 60 FPS Edit Mode while freezing the rest."""
    if target_obj is None or target_obj.type != "MESH":
        raise RefusalError("ISOLATE_EDIT_PATCH requires a MESH target_object", code="VALIDATION")
    n_v = len(target_obj.data.vertices)
    if n_v == 0:
        raise RefusalError("ISOLATE_EDIT_PATCH target mesh has 0 vertices", code="VALIDATION")

    ctr = Vector((float(center[0]), float(center[1]), float(center[2])))
    rad = max(0.01, float(radius))
    inv_mw = target_obj.matrix_world.inverted() if abs(target_obj.matrix_world.determinant()) > 1e-12 else target_obj.matrix_world
    loc_ctr = inv_mw @ ctr

    bm = bmesh.new()
    bm.from_mesh(target_obj.data)
    bm.verts.ensure_lookup_table()
    in_ids = {v.index for v in bm.verts if (v.co - loc_ctr).length <= rad}
    # Include all faces touching selected verts so boundary loops remain coherent
    patch_faces = [f for f in bm.faces if any(v.index in in_ids for v in f.verts)]
    if not patch_faces:
        # Fallback to closest 32 vertices so patch is always valid
        ranked = sorted(bm.verts, key=lambda v: (v.co - loc_ctr).length)[:min(32, n_v)]
        in_ids = {v.index for v in ranked}
        patch_faces = [f for f in bm.faces if any(v.index in in_ids for v in f.verts)]

    orig_to_local = {}
    local_to_orig = []
    patch_verts = []
    p_faces = []
    for f in patch_faces:
        fl = []
        for v in f.verts:
            if v.index not in orig_to_local:
                orig_to_local[v.index] = len(patch_verts)
                local_to_orig.append(v.index)
                patch_verts.append(tuple(v.co))
            fl.append(orig_to_local[v.index])
        p_faces.append(fl)
    bm.free()

    pname = f"{target_obj.name}_EditPatch"
    pme = bpy.data.meshes.new(f"{pname}_Mesh")
    pme.from_pydata(patch_verts, [], p_faces)
    pme.update()
    pobj = bpy.data.objects.new(pname, pme)
    pobj.matrix_world = target_obj.matrix_world.copy()
    pobj[HEAVY_PATCH_PROP] = json.dumps({"source_object": target_obj.name, "vert_map": local_to_orig})
    scene.collection.objects.link(pobj)

    prev_disp = target_obj.display_type
    target_obj.display_type = "BOUNDS"
    if undo_journal is not None:
        tnm, pnm = target_obj.name, pobj.name
        def _rb_iso(t_n=tnm, p_n=pnm, pd=prev_disp):
            to = bpy.data.objects.get(t_n)
            if to is not None:
                to.display_type = pd
            po = bpy.data.objects.get(p_n)
            if po is not None:
                md = po.data
                bpy.data.objects.remove(po, do_unlink=True)
                if md is not None and md.users == 0:
                    bpy.data.meshes.remove(md)
        undo_journal.append(_rb_iso)
    return {
        "patch_object": pobj.name, "source_object": target_obj.name,
        "patch_verts": len(patch_verts), "source_verts": n_v,
        "reduction_ratio": round(len(patch_verts) / float(max(1, n_v)), 4),
    }


def commit_heavy_edit_patch(scene, patch_obj, undo_journal=None):
    """Stitch edited spatial patch vertex coordinates back into the dense source mesh losslessly."""
    if patch_obj is None or patch_obj.type != "MESH":
        raise RefusalError("COMMIT_EDIT_PATCH requires a MESH patch target_object", code="VALIDATION")
    raw = patch_obj.get(HEAVY_PATCH_PROP)
    if not isinstance(raw, str) or not raw.startswith("{"):
        raise RefusalError("COMMIT_EDIT_PATCH: target_object is not an Angelo edit patch", code="VALIDATION")
    meta = json.loads(raw)
    src = scene.objects.get(meta["source_object"]) or bpy.data.objects.get(meta["source_object"])
    if src is None or src.type != "MESH":
        raise RefusalError(f"COMMIT_EDIT_PATCH: source mesh {meta['source_object']!r} not found", code="VALIDATION")
    vmap = meta["vert_map"]
    if len(patch_obj.data.vertices) != len(vmap):
        raise RefusalError("COMMIT_EDIT_PATCH: patch vertex count changed (topology edits unsupported in patch stitch)", code="VALIDATION")

    nv_s = len(src.data.vertices)
    old_co = np.empty(nv_s * 3, dtype=np.float32)
    mesh_buffers.read_positions(src.data, old_co)
    new_co = old_co.reshape((nv_s, 3)).copy()
    p_co = np.empty(len(vmap) * 3, dtype=np.float32)
    mesh_buffers.read_positions(patch_obj.data, p_co)
    p_co = p_co.reshape((len(vmap), 3))
    changed = 0
    for li, oi in enumerate(vmap):
        if 0 <= oi < nv_s:
            if np.linalg.norm(new_co[oi] - p_co[li]) > 1e-6:
                changed += 1
            new_co[oi] = p_co[li]
    prev_disp = src.display_type
    mesh_buffers.write_positions(src.data, new_co.ravel())
    src.data.update()
    src.display_type = "TEXTURED"
    if undo_journal is not None:
        snm = src.name
        def _rb_cm(s_n=snm, oco=old_co, pd=prev_disp):
            o = bpy.data.objects.get(s_n)
            if o is not None and o.data is not None and len(o.data.vertices) * 3 == len(oco):
                mesh_buffers.write_positions(o.data, oco)
                o.data.update()
                o.display_type = pd
        undo_journal.append(_rb_cm)
    return {"stitched_into": src.name, "changed_verts": changed, "patch_verts": len(vmap)}
