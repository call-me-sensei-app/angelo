# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Game-engine baking for Painterly Foliage: vectorized LOD0-3, split normals, attributes & atomic GLB/FBX export (bpy)."""

import hashlib

import bpy
import numpy as np

from ...refusal_codes import RefusalError
from ...v300_path_guard import _is_within, require_write_path, safe_filename
from . import brush_atlas, build_ops, export_ops, gn_builder, look_math, shader_builder
from .spec import ATLAS_TILE_MUL, MODIFIER_NAME

_STRIP_LOD_META_KEYS = frozenset({
    "root_object",
    "canopy_object",
    "trunk_object",
    "shadow_proxy_object",
    "collection",
    "scatter_asset_object",
    "scatter_asset_collection",
    "in_place",
    "had_materials",
    "orig_material_slot0",
    "orig_materials",
    "orig_scale",
})


def _remove_prior_baked_lod(lod_name, owner_uid=""):
    """Remove a previously baked LOD object (and its orphaned mesh) only if tagged role=='baked_lod'."""
    old = bpy.data.objects.get(lod_name)
    if old is None:
        return
    ometa = build_ops.read_meta(old) or {}
    if ometa.get("role") != "baked_lod":
        return
    if owner_uid and ometa.get("owner_uid") and ometa.get("owner_uid") != owner_uid:
        return
    old_mesh = old.data if isinstance(old.data, bpy.types.Mesh) else None
    bpy.data.objects.remove(old, do_unlink=True)
    if old_mesh is not None and old_mesh.users == 0:
        bpy.data.meshes.remove(old_mesh)


def _select_and_activate(context, obj):
    vl = getattr(context, "view_layer", None)
    if vl is None or obj is None:
        return
    try:
        for o in vl.objects:
            o.select_set(False)
        obj.select_set(True)
        vl.objects.active = obj
    except Exception:
        pass


def _extract_evaluated_canopy_arrays(context, canopy_obj):
    """Evaluate canopy GN modifier at rest (Realize=True, Bake Rest=True) and extract all arrays."""
    mod = canopy_obj.modifiers.get(MODIFIER_NAME)
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        raise ValueError(f"Object '{canopy_obj.name}' has no {MODIFIER_NAME} modifier")

    is_ro = canopy_obj.library is not None or (
        canopy_obj.override_library is not None and not getattr(canopy_obj, "is_editable", True)
    )
    prev = gn_builder.read_modifier_inputs(mod)
    prev_realize = bool(prev.get("Realize", True))
    prev_bake = bool(prev.get("Bake Rest", False))
    tmp_obj = None
    eval_target = canopy_obj
    try:
        if is_ro and (not prev_realize or not prev_bake):
            tmp_obj = canopy_obj.copy()
            build_ops.editable_collection_for(context, canopy_obj).objects.link(tmp_obj)
            tmp_mod = tmp_obj.modifiers.get(MODIFIER_NAME)
            gn_builder.set_modifier_inputs(tmp_mod, {"Realize": True, "Bake Rest": True})
            eval_target = tmp_obj
        elif not is_ro:
            gn_builder.set_modifier_inputs(mod, {"Realize": True, "Bake Rest": True})
        dg = build_ops.get_depsgraph(context)
        dg.update()
        eval_obj = eval_target.evaluated_get(dg)
        em = bpy.data.meshes.new_from_object(eval_obj, preserve_all_data_layers=True, depsgraph=dg)
    finally:
        if tmp_obj is not None:
            bpy.data.objects.remove(tmp_obj, do_unlink=True)
        elif not is_ro:
            gn_builder.set_modifier_inputs(mod, {"Realize": prev_realize, "Bake Rest": prev_bake})
        build_ops.get_depsgraph(context).update()

    try:
        n_v, n_l, n_p = len(em.vertices), len(em.loops), len(em.polygons)
        if n_v == 0 or n_p == 0:
            raise ValueError(f"Evaluated canopy '{canopy_obj.name}' produced empty geometry")

        verts = np.empty(n_v * 3, dtype=np.float32)
        em.vertices.foreach_get("co", verts)
        verts = verts.reshape(-1, 3)

        loop_v = np.empty(n_l, dtype=np.int32)
        em.loops.foreach_get("vertex_index", loop_v)

        p_starts = np.empty(n_p, dtype=np.int32)
        p_totals = np.empty(n_p, dtype=np.int32)
        em.polygons.foreach_get("loop_start", p_starts)
        em.polygons.foreach_get("loop_total", p_totals)

        cn = np.empty(n_l * 3, dtype=np.float32)
        em.corner_normals.foreach_get("vector", cn)
        cn = cn.reshape(-1, 3)

        uv_layer = em.uv_layers.get("UVMap") or (em.uv_layers[0] if len(em.uv_layers) else None)
        uv0 = np.zeros((n_l, 2), dtype=np.float32)
        if uv_layer is not None:
            raw_uv = np.empty(n_l * 2, dtype=np.float32)
            uv_layer.data.foreach_get("uv", raw_uv)
            uv0 = raw_uv.reshape(-1, 2)

        pf_card = np.full((n_v, 4), 0.5, dtype=np.float32)
        attr_card = em.attributes.get("pf_card")
        if attr_card is not None:
            if len(attr_card.data) == n_v:
                raw = np.empty(n_v * 4, dtype=np.float32)
                attr_card.data.foreach_get("color", raw)
                pf_card = raw.reshape(-1, 4)
            elif len(attr_card.data) == n_l:
                raw = np.empty(n_l * 4, dtype=np.float32)
                attr_card.data.foreach_get("color", raw)
                pf_card[loop_v] = raw.reshape(-1, 4)

        pf_pivot = verts.copy()
        attr_piv = em.attributes.get("pf_pivot")
        if attr_piv is not None and len(attr_piv.data) == n_v:
            raw = np.empty(n_v * 3, dtype=np.float32)
            attr_piv.data.foreach_get("vector", raw)
            pf_pivot = raw.reshape(-1, 3)

        wind_mask = np.full((n_v,), 0.5, dtype=np.float32)
        attr_w = em.attributes.get("wind_mask")
        if attr_w is not None and len(attr_w.data) == n_v:
            attr_w.data.foreach_get("value", wind_mask)

        # Bake exact 2x2 atlas tile offset into UVMap using shared ATLAS_TILE_MUL constant.
        v_r = np.clip(pf_card[loop_v, 0], 0.0, 1.0)
        tile_idx = np.floor(v_r * float(ATLAS_TILE_MUL)).astype(np.int32)
        col_i = (tile_idx % 2).astype(np.float32)
        row_i = (tile_idx // 2).astype(np.float32)
        baked_uv0 = np.empty_like(uv0)
        baked_uv0[:, 0] = uv0[:, 0] * 0.5 + col_i * 0.5
        baked_uv0[:, 1] = uv0[:, 1] * 0.5 + row_i * 0.5

        return {
            "verts": verts,
            "loop_v": loop_v,
            "p_starts": p_starts,
            "p_totals": p_totals,
            "corner_normals": cn,
            "uv0": baked_uv0,
            "pf_card": pf_card,
            "pf_pivot": pf_pivot,
            "wind_mask": wind_mask,
            "card_size_m": float(prev.get("Card Size", 0.46)),
        }
    finally:
        bpy.data.meshes.remove(em)


def _gather_kept_loops_vectorized(p_starts, p_totals, kept_polys):
    """Return flat kept loop indices & kept polygon totals in pure vectorized NumPy (zero Python loops)."""
    ks = p_starts[kept_polys]
    kt = p_totals[kept_polys]
    if len(kt) == 0:
        return np.empty((0,), dtype=np.int32), kt
    if np.all(kt == kt[0]):
        k = int(kt[0])
        idx = (ks[:, None] + np.arange(k, dtype=np.int32)[None, :]).reshape(-1)
        return idx, kt
    total_l = int(kt.sum())
    base = np.repeat(ks, kt)
    # Within-polygon offsets [0, 1, ..., t-1] without Python loops:
    starts_out = np.zeros(len(kt), dtype=np.int32)
    if len(kt) > 1:
        np.cumsum(kt[:-1], out=starts_out[1:])
    offsets = np.arange(total_l, dtype=np.int32) - np.repeat(starts_out, kt)
    return base + offsets, kt


def _reverse_winding_indices(p_totals):
    """Build vectorized permutation reversing each polygon's loop order (0, t-1, ..., 1)."""
    if len(p_totals) == 0:
        return np.empty((0,), dtype=np.int32)
    if np.all(p_totals == p_totals[0]):
        k = int(p_totals[0])
        rev_local = np.array([0] + list(range(k - 1, 0, -1)), dtype=np.int32)
        base = (np.arange(len(p_totals), dtype=np.int32) * k)[:, None]
        return (base + rev_local[None, :]).reshape(-1)
    starts = np.zeros(len(p_totals), dtype=np.int32)
    if len(p_totals) > 1:
        np.cumsum(p_totals[:-1], out=starts[1:])
    total = int(p_totals.sum())
    rep_start = np.repeat(starts, p_totals)
    rep_tot = np.repeat(p_totals, p_totals)
    local_i = np.arange(total, dtype=np.int32) - rep_start
    rev_local = np.where(local_i == 0, 0, rep_tot - local_i)
    return rep_start + rev_local


def _build_baked_card_mesh(name, data, game_mat, *, keep_ratio=1.0, scale_mult=1.0, backface_mode="DUPLICATE"):
    """Construct one game-ready baked card LOD mesh with exact custom split normals, UV0..2, neutral Col & float attrs."""
    verts = data["verts"].copy()
    loop_v = data["loop_v"]
    p_starts, p_totals = data["p_starts"], data["p_totals"]
    cn, uv0 = data["corner_normals"], data["uv0"]
    pf_card, pf_pivot, wind_mask = data["pf_card"], data["pf_pivot"], data["wind_mask"]
    card_size = float(data["card_size_m"]) * float(scale_mult)

    # Independent per-card LOD thinning hash (uses quantized card pivot + rand_hue, NEVER pf_card.R tile selector!).
    poly_first_v = loop_v[p_starts]
    piv_q = np.round(pf_pivot[poly_first_v] * 1000.0).astype(np.int64)
    h_u = (
        (piv_q[:, 0] * 73856093) ^ (piv_q[:, 1] * 19349663) ^ (piv_q[:, 2] * 83492791)
    ) & 0xFFFFFFFF
    h_u = ((h_u ^ (h_u >> 16)) * 2246822519) & 0xFFFFFFFF
    card_keep_u = ((h_u ^ (h_u >> 13)) & 0xFFFFFF).astype(np.float64) / float(0x1000000)
    if keep_ratio < 0.999:
        keep_mask = card_keep_u <= float(keep_ratio)
        if not keep_mask.any():
            keep_mask[0] = True
    else:
        keep_mask = np.ones((len(p_starts),), dtype=bool)

    kept_polys = np.nonzero(keep_mask)[0]
    if abs(scale_mult - 1.0) > 1e-4:
        verts = pf_pivot + (verts - pf_pivot) * float(scale_mult)

    kept_lidx, raw_ptot = _gather_kept_loops_vectorized(p_starts, p_totals, kept_polys)
    raw_lv = loop_v[kept_lidx]
    raw_cn = cn[kept_lidx]
    raw_uv0 = uv0[kept_lidx]

    used_v, inv_idx = np.unique(raw_lv, return_inverse=True)
    c_verts = verts[used_v]
    c_piv = pf_pivot[used_v]
    c_card = pf_card[used_v]
    c_wind = wind_mask[used_v]
    c_lv = inv_idx.astype(np.int32)

    # Backface handling: DUPLICATE creates reverse-wound twin faces offset -1e-4 along geometric normal to avoid Z-fighting.
    if str(backface_mode or "DUPLICATE").upper() == "DUPLICATE":
        v_offset = len(c_verts)
        # Estimate per-vertex geometric normal from front polygon first 3 vertices for clean -1e-4 separation.
        p_st_front = np.zeros(len(raw_ptot), dtype=np.int32)
        if len(raw_ptot) > 1:
            np.cumsum(raw_ptot[:-1], out=p_st_front[1:])
        v0 = c_verts[c_lv[p_st_front]]
        v1 = c_verts[c_lv[p_st_front + 1]]
        v2 = c_verts[c_lv[p_st_front + 2]]
        fn = np.cross(v1 - v0, v2 - v0)
        fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-8)
        v_gn = np.zeros_like(c_verts)
        np.add.at(v_gn, c_lv, np.repeat(fn, raw_ptot, axis=0))
        v_gn /= np.maximum(np.linalg.norm(v_gn, axis=1, keepdims=True), 1e-8)
        back_verts = c_verts - v_gn * 1e-4

        rev_perm = _reverse_winding_indices(raw_ptot)
        c_verts = np.concatenate([c_verts, back_verts], axis=0)
        c_piv = np.concatenate([c_piv, c_piv], axis=0)
        c_card = np.concatenate([c_card, c_card], axis=0)
        c_wind = np.concatenate([c_wind, c_wind], axis=0)
        c_lv = np.concatenate([c_lv, c_lv[rev_perm] + v_offset], axis=0)
        raw_cn = np.concatenate([raw_cn, raw_cn[rev_perm]], axis=0)
        raw_uv0 = np.concatenate([raw_uv0, raw_uv0[rev_perm]], axis=0)
        raw_ptot = np.concatenate([raw_ptot, raw_ptot], axis=0)

    n_v, n_l, n_p = len(c_verts), len(c_lv), len(raw_ptot)
    p_st = np.zeros((n_p,), dtype=np.int32)
    if n_p > 1:
        np.cumsum(raw_ptot[:-1], out=p_st[1:])

    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(n_v)
    mesh.vertices.foreach_set("co", np.ascontiguousarray(c_verts, dtype=np.float32).reshape(-1))
    mesh.loops.add(n_l)
    mesh.loops.foreach_set("vertex_index", c_lv)
    mesh.polygons.add(n_p)
    mesh.polygons.foreach_set("loop_start", p_st)
    mesh.polygons.foreach_set("loop_total", raw_ptot)
    mesh.polygons.foreach_set("use_smooth", np.ones((n_p,), dtype=bool))

    if game_mat is not None:
        mesh.materials.append(game_mat)
        mesh.polygons.foreach_set("material_index", np.zeros((n_p,), dtype=np.int32))

    # UV0: baked atlas quadrant UVMap; UV1: card pivot XY; UV2: (pivot Z, card_size).
    uv_l0 = mesh.uv_layers.new(name="UVMap")
    uv_l0.data.foreach_set("uv", np.ascontiguousarray(raw_uv0, dtype=np.float32).reshape(-1))
    piv_l = c_piv[c_lv]
    uv_l1 = mesh.uv_layers.new(name="UV_PivotXY")
    uv_l1.data.foreach_set("uv", np.ascontiguousarray(piv_l[:, :2], dtype=np.float32).reshape(-1))
    uv_l2 = mesh.uv_layers.new(name="UV_PivotZSize")
    uv2_arr = np.stack([piv_l[:, 2], np.full((n_l,), card_size, dtype=np.float32)], axis=1).astype(np.float32)
    uv_l2.data.foreach_set("uv", uv2_arr.reshape(-1))

    # Neutral white Col (COLOR_0) so glTF 2.0 viewers never darken baked albedo via baseColor * COLOR_0!
    col_attr = mesh.attributes.new(name="Col", type="BYTE_COLOR", domain="CORNER")
    col_attr.data.foreach_set("color", np.ones((n_l * 4,), dtype=np.float32))

    # Linear float32 custom attributes (exported verbatim in glTF _PF_* without V-flip or sRGB darkening).
    for attr_name, values in (
        ("_pf_wind_mask", np.clip(c_wind, 0.0, 1.0).astype(np.float32)),
        ("_pf_wind_phase", np.clip(c_card[:, 1], 0.0, 1.0).astype(np.float32)),
        ("_pf_sky_ao", np.clip(c_card[:, 3], 0.0, 1.0).astype(np.float32)),
        ("_pf_card_size", np.full((n_v,), card_size, dtype=np.float32)),
    ):
        a = mesh.attributes.new(name=attr_name, type="FLOAT", domain="POINT")
        a.data.foreach_set("value", values)
    piv_attr = mesh.attributes.new(name="_pf_pivot", type="FLOAT_VECTOR", domain="POINT")
    piv_attr.data.foreach_set("vector", np.ascontiguousarray(c_piv, dtype=np.float32).reshape(-1))

    mesh.update(calc_edges=True)

    unit_cn = raw_cn / np.maximum(np.linalg.norm(raw_cn, axis=1, keepdims=True), 1e-6)
    mesh.normals_split_custom_set(np.ascontiguousarray(unit_cn, dtype=np.float32))

    check_cn = np.empty(n_l * 3, dtype=np.float32)
    mesh.corner_normals.foreach_get("vector", check_cn)
    check_cn = check_cn.reshape(-1, 3)
    dots = np.clip((check_cn * unit_cn).sum(axis=1), -1.0, 1.0)
    med_err = float(np.median(np.degrees(np.arccos(dots))))
    n_hash = hashlib.sha256(np.round(check_cn, 3).astype(np.float32).tobytes()).hexdigest()[:16]
    tris = int(np.maximum(0, raw_ptot - 2).sum())
    return mesh, {"verts": n_v, "tris": tris, "normal_median_err_deg": round(med_err, 4), "normal_hash": n_hash}


def _build_proxy_lod3(context, canopy_obj, name, ramp, coll, lod_base_meta):
    """Build ultra-light decimated proxy LOD3 with baked painterly canopy vertex color."""
    _remove_prior_baked_lod(name, owner_uid=lod_base_meta.get("owner_uid", ""))
    dup_mesh = canopy_obj.data.copy()
    dup_mesh.name = f"{name}_Mesh"
    obj = bpy.data.objects.new(name, dup_mesh)
    coll.objects.link(obj)
    mod = obj.modifiers.new("Decimate", "DECIMATE")
    mod.ratio = 0.25
    dg = build_ops.get_depsgraph(context)
    dg.update()
    baked = bpy.data.meshes.new_from_object(obj.evaluated_get(dg))
    baked.name = f"{name}_BakedMesh"
    obj.modifiers.clear()
    old_m = obj.data
    obj.data = baked
    if old_m.users == 0:
        bpy.data.meshes.remove(old_m)

    n_v = len(baked.vertices)
    if n_v > 0:
        nrm = np.empty(n_v * 3, dtype=np.float32)
        baked.vertices.foreach_get("normal", nrm)
        nz = np.clip(nrm.reshape(-1, 3)[:, 2] * 0.5 + 0.5, 0.0, 1.0)
        lit = np.asarray(ramp["lit"][:3], dtype=np.float32)
        sh = np.asarray(ramp["shadow"][:3], dtype=np.float32)
        rgb = sh[None, :] * (1.0 - nz[:, None]) + lit[None, :] * nz[:, None]
        rgba = np.concatenate([np.clip(rgb, 0.0, 1.0), np.ones((n_v, 1), dtype=np.float32)], axis=1)
        col = baked.attributes.new(name="Col", type="BYTE_COLOR", domain="POINT")
        col.data.foreach_set("color", rgba.astype(np.float32).reshape(-1))
        baked.polygons.foreach_set("use_smooth", [True] * len(baked.polygons))

    baked.materials.clear()
    lod3_mat = shader_builder.build_lod3_vertex_color_material(f"{name}_Mat")
    baked.materials.append(lod3_mat)

    obj.matrix_world = canopy_obj.matrix_world.copy()
    obj.hide_viewport = True
    obj.hide_render = True
    build_ops.write_meta(obj, {**lod_base_meta, "role": "baked_lod", "lod_level": 3, "lod3_material": lod3_mat.name})
    tris = sum(max(0, len(p.vertices) - 2) for p in baked.polygons)
    return obj, {"lod": 3, "object": obj.name, "verts": n_v, "tris": int(tris)}


def bake_game_ready_canopy(
    context,
    canopy_obj,
    *,
    meta,
    mask_atlas_rgba,
    ramp,
    lod_count=3,
    backface_mode="DUPLICATE",
    export_format="NONE",
    output_dir=None,
    overwrite=False,
    trunk_obj=None,
):
    """Bake a live painterly canopy into game-ready custom-normal LOD0..LOD3 + optional atomic GLB/FBX export."""
    base_name = canopy_obj.name.removesuffix("_Canopy") or canopy_obj.name
    safe_stem = safe_filename(base_name, fallback="painterly_tree")
    fmt = str(export_format or "NONE").upper()
    out_dir = out_file = None
    preexisted = False
    if fmt != "NONE":
        out_dir = require_write_path(output_dir, forbid_symlinks=True)
        ext = ".glb" if fmt == "GLB" else ".fbx"
        out_file = out_dir / f"{safe_stem}_LOD0{ext}"
        if out_file.is_symlink() or getattr(out_file, "is_junction", lambda: False)():
            raise RefusalError(f"Export target cannot be a symlink: {out_file}", code="READ_ONLY")
        if not _is_within(out_file, out_dir):
            raise RefusalError(f"Export file escapes output directory: {out_file}", code="READ_ONLY")
        preexisted = out_file.exists()
        if preexisted and not overwrite:
            raise ValueError(f"Export file already exists (pass overwrite=True): {out_file}")

    data = _extract_evaluated_canopy_arrays(context, canopy_obj)
    albedo_rgba = brush_atlas.build_baked_albedo_atlas(mask_atlas_rgba, ramp["lit"], ramp["mid"], ramp["shadow"])
    albedo_img = shader_builder.pack_float_rgba_image(f"{base_name}_GameAlbedoAtlas", albedo_rgba, is_data=False)
    single_sided = str(backface_mode or "DUPLICATE").upper() == "DUPLICATE"
    game_mat = shader_builder.build_game_ready_mask_material(f"{base_name}_GameLeafMat", albedo_img, single_sided=single_sided)

    coll = build_ops.editable_collection_for(context, canopy_obj)
    n_lods = max(1, min(4, int(lod_count or 1)))
    lod_base_meta = {k: v for k, v in (meta or {}).items() if k not in _STRIP_LOD_META_KEYS}
    lod_base_meta.update({
        "source_canopy": canopy_obj.name,
        "game_material": game_mat.name,
        "albedo_image": albedo_img.name,
    })

    lod_objs, lod_reports = [], []
    for lv in range(min(3, n_lods)):
        keep, sc = look_math.lod_level_params(lv)
        lod_name = f"{base_name}_LOD{lv}"
        _remove_prior_baked_lod(lod_name, owner_uid=lod_base_meta.get("owner_uid", ""))
        mesh, stats = _build_baked_card_mesh(
            f"{lod_name}_Mesh", data, game_mat,
            keep_ratio=keep, scale_mult=sc, backface_mode=backface_mode,
        )
        if stats["normal_median_err_deg"] > 0.5:
            bpy.data.meshes.remove(mesh)
            raise RuntimeError(f"Baked custom normals drifted ({stats['normal_median_err_deg']} deg > 0.5 deg)")
        obj = bpy.data.objects.new(lod_name, mesh)
        coll.objects.link(obj)
        obj.matrix_world = canopy_obj.matrix_world.copy()
        obj.hide_viewport = (lv > 0)
        obj.hide_render = (lv > 0)
        build_ops.write_meta(obj, {
            **lod_base_meta,
            "role": "baked_lod",
            "lod_level": lv,
            "backface_mode": backface_mode,
            "baked_normal_hash": stats["normal_hash"],
            "baked_loop_count": len(mesh.loops),
        })
        lod_objs.append(obj)
        lod_reports.append({"lod": lv, "object": obj.name, **stats})

    if n_lods >= 4:
        lod3_obj, lod3_rep = _build_proxy_lod3(context, canopy_obj, f"{base_name}_LOD3", ramp, coll, lod_base_meta)
        lod_objs.append(lod3_obj)
        lod_reports.append(lod3_rep)

    export_report = None
    if fmt != "NONE":
        export_report = export_ops.export_baked_assets(context, lod_objs, trunk_obj, ramp, base_name, fmt, out_dir, out_file, preexisted)

    _select_and_activate(context, lod_objs[0])
    return {
        "lod_objects": [o.name for o in lod_objs],
        "lods": lod_reports,
        "game_material": game_mat.name,
        "albedo_image": albedo_img.name,
        "backface_mode": backface_mode,
        "export": export_report,
    }
