# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Photo Peel Studio Blender surface segmentation & non-destructive 3D FACE-attribute painting."""

import json

import bpy
import numpy as np

from ...pbr_bake_maps import ensure_uv_map
from ...refusal_codes import RefusalError
from . import ops_atlas, surfaces as surf_mod

PAINT_META_PROP = "angelo_photo_peel_paint_v1"
PEEL_UV_NAME = ops_atlas.PEEL_UV_NAME
_ATTR_SWATCH_ID = "angelo_peel_swatch_id"
_ATTR_ORIG_SLOT = "angelo_peel_orig_slot"
_SWATCH_TABLE_PROP = "angelo_peel_swatch_table"
_MAX_REPORTED_SURFACES = 256


def _load_swatch_table(mesh):
    raw = mesh.get(_SWATCH_TABLE_PROP) if mesh is not None else None
    if isinstance(raw, str) and raw.startswith("["):
        try:
            tbl = json.loads(raw)
            if isinstance(tbl, list):
                return [str(x) for x in tbl]
        except ValueError:
            pass
    return []


def _save_swatch_table(mesh, table):
    if mesh is not None:
        mesh[_SWATCH_TABLE_PROP] = json.dumps(list(table))


def _ensure_paint_attributes(mesh):
    """Ensure topology-resilient FACE attributes exist for swatch IDs (0=unpainted) and original material slots."""
    a_sw = mesh.attributes.get(_ATTR_SWATCH_ID)
    if a_sw is None or a_sw.domain != "FACE" or a_sw.data_type != "INT":
        if a_sw is not None:
            mesh.attributes.remove(a_sw)
        a_sw = mesh.attributes.new(name=_ATTR_SWATCH_ID, type="INT", domain="FACE")
    a_orig = mesh.attributes.get(_ATTR_ORIG_SLOT)
    if a_orig is None or a_orig.domain != "FACE" or a_orig.data_type != "INT":
        if a_orig is not None:
            mesh.attributes.remove(a_orig)
        a_orig = mesh.attributes.new(name=_ATTR_ORIG_SLOT, type="INT", domain="FACE")
        n_poly = len(mesh.polygons)
        if n_poly:
            a_orig.data.foreach_set("value", [-1] * n_poly)
    return a_sw, a_orig


def read_face_swatches(obj):
    """Return ``{face_index: swatch_name}`` from topology-safe FACE attributes (with JSON fallback)."""
    mesh = getattr(obj, "data", None)
    if mesh is None:
        return {}
    n_poly = len(mesh.polygons)
    a_sw = mesh.attributes.get(_ATTR_SWATCH_ID)
    tbl = _load_swatch_table(mesh)
    if a_sw is not None and a_sw.domain == "FACE" and len(a_sw.data) == n_poly and tbl:
        vals = np.empty(n_poly, dtype=np.int32)
        a_sw.data.foreach_get("value", vals)
        out = {}
        for fi in np.flatnonzero(vals > 0):
            sid = int(vals[fi])
            if 1 <= sid <= len(tbl):
                out[int(fi)] = tbl[sid - 1]
        return out
    raw = obj.get(PAINT_META_PROP) if obj is not None else None
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            d = json.loads(raw)
            if isinstance(d, dict):
                return {int(k): str(v) for k, v in d.items() if str(k).isdigit() and 0 <= int(k) < n_poly}
        except ValueError:
            pass
    return {}


def _sync_paint_summary_prop(obj, face_swatches):
    if obj is not None:
        obj[PAINT_META_PROP] = json.dumps({str(k): v for k, v in face_swatches.items()})


def extract_world_mesh_data(obj):
    mesh = obj.data
    n_verts = len(mesh.vertices)
    coords = np.empty(n_verts * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)
    verts_local = coords.reshape((n_verts, 3)).astype(np.float64)
    mat = np.array(obj.matrix_world, dtype=np.float64)
    verts_world = (verts_local @ mat[:3, :3].T) + mat[:3, 3]
    faces = [list(poly.vertices) for poly in mesh.polygons]
    return verts_world, faces


def op_segment_surfaces(context, params, *, resolve_target_fn):
    obj = resolve_target_fn(context, params.get("target_object"))
    if obj.type != "MESH" or obj.data is None:
        raise RefusalError("SEGMENT_SURFACES requires a mesh object", code="VALIDATION")
    crease = float(params.get("crease_degrees", 25.0))
    verts_w, faces = extract_world_mesh_data(obj)
    seg = surf_mod.segment_mesh_surfaces(verts_w, faces, crease_degrees=crease)
    face_sw = read_face_swatches(obj)

    brief_surfaces = []
    for s in seg["surfaces"][:_MAX_REPORTED_SURFACES]:
        sw_counts = {}
        for fi in s["face_indices"]:
            sn = face_sw.get(fi)
            if sn:
                sw_counts[sn] = sw_counts.get(sn, 0) + 1
        top_sw = max(sw_counts.items(), key=lambda kv: kv[1])[0] if sw_counts else ""
        brief_surfaces.append({
            "surface_id": s["surface_id"],
            "part_id": s["part_id"],
            "face_count": s["face_count"],
            "first_face": s["face_indices"][0] if s["face_indices"] else -1,
            "area": s["area"],
            "normal": s["normal"],
            "centroid": s["centroid"],
            "is_flat": s["is_flat"],
            "painted_swatch": top_sw,
        })
    brief_parts = [
        {"part_id": pt["part_id"], "face_count": pt["face_count"], "area": pt["area"]}
        for pt in seg["parts"][:_MAX_REPORTED_SURFACES]
    ]
    painted_n = len(face_sw)
    total_n = len(faces)
    return {
        "ok": True,
        "operation": "SEGMENT_SURFACES",
        "target_object": obj.name,
        "crease_degrees": crease,
        "face_count": total_n,
        "painted_faces": painted_n,
        "unpainted_faces": max(0, total_n - painted_n),
        "surface_count": len(seg["surfaces"]),
        "part_count": len(seg["parts"]),
        "truncated": len(seg["surfaces"]) > _MAX_REPORTED_SURFACES,
        "surfaces": brief_surfaces,
        "parts": brief_parts,
    }


def op_paint_surface(
    context,
    params,
    *,
    load_palette_fn,
    resolve_target_fn,
    require_editable_mesh_fn,
    precomputed_seg=None,
    precomputed_verts_faces=None,
):
    scene = getattr(context, "scene", None) or bpy.context.scene
    obj = resolve_target_fn(
        context, params.get("target_object"), require_explicit=not getattr(context, "is_live_card", False),
    )
    require_editable_mesh_fn(obj)

    mesh = obj.data
    n_faces = len(mesh.polygons)
    if n_faces == 0:
        raise RefusalError(f"Mesh '{obj.name}' has no faces to paint", code="VALIDATION")

    clear_all = bool(params.get("clear_all", False))
    clear = bool(params.get("clear", False)) or clear_all

    if clear_all:
        face_sw = read_face_swatches(obj)
        target_faces = sorted(face_sw.keys())
        sel_surface_id, sel_part_id, is_flat = -1, -1, True
        verts_w, faces = (None, None)
    else:
        has_sel = (
            params.get("face_indices") is not None
            or params.get("surface_id") is not None
            or params.get("face_index") is not None
        )
        if not has_sel:
            raise RefusalError(
                "PAINT_SURFACE requires surface_id, face_index, or non-empty face_indices (or clear_all=True)",
                code="VALIDATION",
            )
        crease = float(params.get("crease_degrees", 25.0))
        verts_w, faces = precomputed_verts_faces if precomputed_verts_faces is not None else extract_world_mesh_data(obj)
        seg = precomputed_seg if precomputed_seg is not None else surf_mod.segment_mesh_surfaces(verts_w, faces, crease_degrees=crease)
        scope = str(params.get("paint_scope") or "ONE_SURFACE").upper()

        sel_surface_id, sel_part_id = -1, -1
        if params.get("face_indices") is not None:
            target_faces = sorted({int(fi) for fi in params["face_indices"] if 0 <= int(fi) < n_faces})
            if not target_faces:
                raise RefusalError("face_indices must contain at least one valid polygon index", code="VALIDATION")
            sel_surface_id = seg["face_to_surface"][target_faces[0]]
            sel_part_id = seg["face_to_part"][target_faces[0]]
            is_flat = seg["surfaces"][sel_surface_id]["is_flat"] if 0 <= sel_surface_id < len(seg["surfaces"]) else True
        elif params.get("surface_id") is not None:
            sid = int(params["surface_id"])
            if sid < 0 or sid >= len(seg["surfaces"]):
                raise RefusalError(f"surface_id {sid} out of range (0..{len(seg['surfaces']) - 1})", code="VALIDATION")
            s_rec = seg["surfaces"][sid]
            sel_surface_id, sel_part_id = sid, s_rec["part_id"]
            if scope == "WHOLE_PART":
                target_faces = list(seg["parts"][sel_part_id]["face_indices"])
                part_surfs = [s for s in seg["surfaces"] if s["part_id"] == sel_part_id]
                is_flat = len(part_surfs) == 1 and part_surfs[0]["is_flat"]
            else:
                target_faces = list(s_rec["face_indices"])
                is_flat = s_rec["is_flat"]
        else:
            fi = int(params["face_index"])
            if fi < 0 or fi >= n_faces:
                raise RefusalError(f"face_index {fi} out of range (0..{n_faces - 1})", code="VALIDATION")
            sel_surface_id = seg["face_to_surface"][fi]
            sel_part_id = seg["face_to_part"][fi]
            if scope == "WHOLE_PART":
                target_faces = list(seg["parts"][sel_part_id]["face_indices"])
                part_surfs = [s for s in seg["surfaces"] if s["part_id"] == sel_part_id]
                is_flat = len(part_surfs) == 1 and part_surfs[0]["is_flat"]
            else:
                s_rec = seg["surfaces"][sel_surface_id]
                target_faces = list(s_rec["face_indices"])
                is_flat = s_rec["is_flat"]

    a_sw, a_orig = _ensure_paint_attributes(mesh)
    face_sw = read_face_swatches(obj)

    if clear:
        src_uv = next((u for u in mesh.uv_layers if u.name not in (PEEL_UV_NAME, ops_atlas.ATLAS_UV_NAME)), None)
        peel_uv = mesh.uv_layers.get(PEEL_UV_NAME)
        for fi in target_faces:
            orig_slot = int(a_orig.data[fi].value)
            if 0 <= orig_slot < len(obj.material_slots):
                mesh.polygons[fi].material_index = orig_slot
            elif len(obj.material_slots) > 0:
                mesh.polygons[fi].material_index = 0
            a_sw.data[fi].value = 0
            a_orig.data[fi].value = -1
            face_sw.pop(fi, None)
            if peel_uv is not None and src_uv is not None:
                for li in mesh.polygons[fi].loop_indices:
                    peel_uv.data[li].uv = tuple(src_uv.data[li].uv)
        _sync_paint_summary_prop(obj, face_sw)
        mesh.update()
        return {
            "ok": True,
            "operation": "PAINT_SURFACE",
            "cleared": True,
            "clear_all": clear_all,
            "target_object": obj.name,
            "faces_updated": len(target_faces),
            "painted_faces_remaining": len(face_sw),
        }

    palette = load_palette_fn(scene)
    sw_name = str(params.get("swatch_name") or palette.get("active_swatch") or "").strip()
    sw_entry = palette["swatches"].get(sw_name)
    mat = bpy.data.materials.get(sw_entry["material"]) if sw_entry else bpy.data.materials.get(sw_name)
    if mat is None:
        raise RefusalError(
            f"Swatch or material '{sw_name or '(none)'}' not found. Extract a swatch first with EXTRACT_SWATCH.",
            code="STALE_DEPENDENCY",
        )

    # Always ensure slot 0 holds a non-swatch base material before appending the first swatch so Clear always restores!
    if len(obj.data.materials) == 0:
        base_mat = bpy.data.materials.get("PhotoPeel_Base") or bpy.data.materials.new("PhotoPeel_Base")
        obj.data.materials.append(base_mat)

    slot_idx = -1
    for idx, slot in enumerate(obj.material_slots):
        if slot.material == mat:
            slot_idx = idx
            break
    if slot_idx < 0:
        obj.data.materials.append(mat)
        slot_idx = len(obj.data.materials) - 1

    had_existing_uv = bool(mesh.uv_layers)
    ensure_uv_map(obj)
    orig_uv = next((u for u in mesh.uv_layers if u.name not in (PEEL_UV_NAME, ops_atlas.ATLAS_UV_NAME)), mesh.uv_layers.active)
    peel_uv = mesh.uv_layers.get(PEEL_UV_NAME)
    if peel_uv is None:
        peel_uv = mesh.uv_layers.new(name=PEEL_UV_NAME)
        buf = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        orig_uv.data.foreach_get("uv", buf)
        peel_uv.data.foreach_set("uv", buf)
    mesh.uv_layers.active = peel_uv
    mesh.uv_layers.active_render = peel_uv

    existing_uvs = None
    if had_existing_uv:
        existing_uvs = {
            fi: [tuple(orig_uv.data[li].uv) for li in mesh.polygons[fi].loop_indices]
            for fi in target_faces
        }

    tex_aspect = float(sw_entry.get("aspect", 1.0)) if sw_entry else 1.0
    is_seamless = (sw_entry.get("seamless_mode", "STITCH") != "OFF") if sw_entry else True
    uv_map, eff_mode = surf_mod.project_surface_uvs(
        verts_w, faces, target_faces,
        mode=str(params.get("fit_mode") or "AUTO"),
        is_flat=is_flat,
        has_existing_uv=had_existing_uv,
        existing_loop_uvs=existing_uvs,
        is_seamless=is_seamless,
        texture_aspect=tex_aspect,
        repeats=float(params.get("repeats", 1.0)),
        turn_degrees=int(params.get("turn_degrees", 0)),
        world_scale=float(params.get("world_scale", 1.0)),
    )

    tbl = _load_swatch_table(mesh)
    if sw_name in tbl:
        sw_id = tbl.index(sw_name) + 1
    else:
        tbl.append(sw_name)
        sw_id = len(tbl)
        _save_swatch_table(mesh, tbl)

    # Re-fetch CustomData attribute handles after uv_layers.new() (which can reallocate mesh CustomData blocks).
    a_sw, a_orig = _ensure_paint_attributes(mesh)
    u_lo, v_lo, u_hi, v_hi = 1e9, 1e9, -1e9, -1e9
    for fi in target_faces:
        poly = mesh.polygons[fi]
        if int(a_orig.data[fi].value) < 0:
            a_orig.data[fi].value = int(poly.material_index)
        poly.material_index = slot_idx
        a_sw.data[fi].value = sw_id
        face_sw[fi] = sw_name
        loop_uvs = uv_map.get(fi)
        if loop_uvs and len(loop_uvs) == len(poly.loop_indices):
            for li, (u_val, v_val) in zip(poly.loop_indices, loop_uvs):
                peel_uv.data[li].uv = (u_val, v_val)
                u_lo, u_hi = min(u_lo, u_val), max(u_hi, u_val)
                v_lo, v_hi = min(v_lo, v_val), max(v_hi, v_val)

    _sync_paint_summary_prop(obj, face_sw)
    mesh.update()
    has_tiled = (u_lo < -1e-4 or u_hi > 1.0 + 1e-4 or v_lo < -1e-4 or v_hi > 1.0 + 1e-4)
    return {
        "ok": True,
        "operation": "PAINT_SURFACE",
        "target_object": obj.name,
        "swatch_name": sw_name,
        "material": mat.name,
        "uv_layer": PEEL_UV_NAME,
        "surface_id": sel_surface_id,
        "part_id": sel_part_id,
        "fit_mode": eff_mode,
        "faces_updated": len(target_faces),
        "uv_bounds": [round(u_lo, 4), round(v_lo, 4), round(u_hi, 4), round(v_hi, 4)] if u_lo <= u_hi else [0.0, 0.0, 1.0, 1.0],
        "has_tiled_uvs": bool(has_tiled),
        "painted_coverage_frac": round(len(face_sw) / float(max(n_faces, 1)), 4),
    }
