# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""SET_PARAMS and REMOVE operations for Painterly Foliage Studio (bpy)."""

import math

import bmesh
import bpy
from mathutils import Matrix

from ... import v330_live_gn_registry as live_gn
from . import bake_ops, build_ops, gn_builder, look_math, shader_builder
from .ops_helpers import (
    cleanup_unused_datablocks,
    err_receipt,
    generate_atlas_for_params,
    is_owner_match,
    ok_receipt,
    reown_duplicate_canopy,
    require_editable,
    require_readable_object,
    resolve_camera,
    resolve_canopy_object,
    resolve_ramp_from_params,
    tune_cycles_bounces,
)
from .spec import (
    ATLAS_TRIGGER_KEYS,
    META_KEY,
    MODIFIER_NAME,
    SHADER_KEYS,
    clamp_atlas_resolution,
    resolve_op_bool,
    resolve_op_target,
)


def op_set_params(context, params):
    """Update live GN / brush / palette / wind / shadow params on an existing painterly canopy."""
    tname = resolve_op_target("SET_PARAMS", params)
    raw_obj = bpy.data.objects.get(tname)
    canopy_obj = resolve_canopy_object(raw_obj)
    err = require_editable(canopy_obj, tname, field="target_object")
    if err:
        return err
    mod = canopy_obj.modifiers.get(MODIFIER_NAME)
    if mod is None or mod.type != "NODES":
        return err_receipt("VALIDATION", f"Object '{canopy_obj.name}' has no {MODIFIER_NAME} modifier.", field="target_object")

    warnings = []
    meta = build_ops.read_meta(canopy_obj) or {}
    if meta and not is_owner_match(canopy_obj, meta):
        meta = reown_duplicate_canopy(context, canopy_obj, meta)
        warnings.append("detached_duplicated_canopy_from_source_assembly")

    cur_vals = gn_builder.read_modifier_inputs(mod)
    rebuild_gn = resolve_op_bool("SET_PARAMS", params, "rebuild_gn", False)
    rebuilt_gn = False
    if mod.node_group is None:
        cur_leaf_mat = bpy.data.materials.get(meta.get("leaf_material") or "") or cur_vals.get("Leaf Material")
        gn_builder.attach_painterly_modifier(canopy_obj, leaf_material=cur_leaf_mat, input_values=cur_vals, rebuild=True)
        mod = canopy_obj.modifiers.get(MODIFIER_NAME)
        rebuilt_gn = True
    else:
        ok, _man, det = live_gn.verify_tree_manifest(mod.node_group)
        if not ok:
            if not rebuild_gn:
                return err_receipt(
                    "VALIDATION",
                    f"Modifier node group on '{canopy_obj.name}' has manual edits ({det}); pass rebuild_gn=True to reset it.",
                    field="rebuild_gn",
                )
            old_ng = mod.node_group
            cur_leaf_mat = bpy.data.materials.get(meta.get("leaf_material") or "") or cur_vals.get("Leaf Material")
            gn_builder.attach_painterly_modifier(canopy_obj, leaf_material=cur_leaf_mat, input_values=cur_vals, rebuild=True)
            mod = canopy_obj.modifiers.get(MODIFIER_NAME)
            if old_ng is not None and old_ng != mod.node_group and old_ng.users == 0:
                bpy.data.node_groups.remove(old_ng)
            rebuilt_gn = True

    for ignored_k in ("height_m", "preset", "name", "location"):
        if params.get(ignored_k) is not None:
            warnings.append(f"ignored_create_only_param:{ignored_k}")

    area = build_ops.mesh_surface_area(canopy_obj.data)
    radius = build_ops.mesh_bounding_radius(canopy_obj.data)
    updates = {}
    max_cards = int(params["max_cards"]) if params.get("max_cards") is not None else int(meta.get("max_cards", 8000))
    if params.get("card_density") is not None or params.get("max_cards") is not None or params.get("card_size_m") is not None:
        req_d = float(params["card_density"]) if params.get("card_density") is not None else float(cur_vals.get("Density", 48.0))
        eff_d = look_math.effective_density_for_budget(area, req_d, max_cards)
        if params.get("card_density") is not None or params.get("max_cards") is not None:
            updates["Density"] = float(eff_d)
            meta["card_density"], meta["max_cards"] = float(eff_d), max_cards
        csize_cur = float(params["card_size_m"]) if params.get("card_size_m") is not None else float(cur_vals.get("Card Size", 0.46))
        updates["Min Spacing"] = max(0.02, min(csize_cur * 0.42, 0.85 / math.sqrt(max(eff_d, 0.5))))

    for pkey, skey, conv in (
        ("card_size_m", "Card Size", float), ("scale_jitter", "Scale Jitter", float), ("roll_jitter", "Roll Jitter", float),
        ("cup", "Card Cup", float), ("fan_spread", "Fan Spread", float), ("edge_fluff", "Edge Fluff", float),
        ("cluster_variation", "Cluster Variation", float), ("normal_blend", "Normal Blend", float),
        ("wind_strength", "Wind Strength", float), ("wind_speed", "Wind Speed", float),
        ("density_mask", "Density Mask", str), ("seed", "Seed", int),
    ):
        if params.get(pkey) is not None:
            updates[skey] = conv(params[pkey])
            meta[pkey] = updates[skey]

    dmask_new = params.get("density_mask")
    if isinstance(dmask_new, str) and dmask_new.strip():
        if dmask_new not in canopy_obj.vertex_groups and dmask_new not in canopy_obj.data.attributes:
            warnings.append(f"density_mask_not_found:{dmask_new}")

    eff_cm = str(params.get("card_mode") or meta.get("card_mode") or "FANNED").upper()
    if params.get("card_mode") is not None:
        updates["Billboard"] = (eff_cm == "BILLBOARD")
        meta["card_mode"] = eff_cm
        if eff_cm == "BILLBOARD":
            cam = resolve_camera(context, params.get("camera_object")) if params.get("camera_object") is not None else (cur_vals.get("View Camera") or resolve_camera(context))
            updates["View Camera"] = cam
            if cam is None:
                warnings.append("billboard_missing_camera")
        else:
            updates["View Camera"] = None
    elif params.get("camera_object") is not None:
        cam = resolve_camera(context, params.get("camera_object"))
        updates["View Camera"] = cam if eff_cm == "BILLBOARD" else None
        if eff_cm == "BILLBOARD" and cam is None:
            warnings.append("billboard_missing_camera")

    if params.get("live_mode") is not None:
        lm = str(params["live_mode"]).upper()
        updates["Realize"] = (lm == "REALIZED")
        meta["live_mode"] = lm

    need_atlas = any(params.get(k) is not None for k in ATLAS_TRIGGER_KEYS)
    atlas_img = bpy.data.images.get(meta.get("atlas_image") or "")
    atlas_regenerated = need_atlas or atlas_img is None
    need_shader = atlas_regenerated or any(params.get(k) is not None for k in SHADER_KEYS)
    if atlas_regenerated:
        brush_style = str(params.get("brush_style") or meta.get("brush_style") or "GOUACHE_CLUSTER").upper()
        atlas_res = clamp_atlas_resolution(params.get("atlas_resolution") or meta.get("atlas_resolution"), 1024)
        seed = int(params["seed"]) if params.get("seed") is not None else int(meta.get("seed", 7))
        custom_path = params.get("custom_alpha_path") if params.get("custom_alpha_path") is not None else meta.get("custom_alpha_path")
        atlas_rgba, atlas_sha = generate_atlas_for_params(brush_style, atlas_res, seed, custom_path)
        atlas_name = meta.get("atlas_image") or f"{canopy_obj.name}_BrushAtlas"
        owned_img = atlas_img if (atlas_img is not None and atlas_img.users <= 1) else None
        atlas_img = shader_builder.pack_float_rgba_image(atlas_name, atlas_rgba, is_data=True, existing_img=owned_img)
        meta.update({
            "brush_style": brush_style, "atlas_resolution": atlas_res,
            "atlas_image": atlas_img.name, "atlas_sha": atlas_sha, "custom_alpha_path": custom_path or "",
        })

    if need_shader:
        if params.get("palette") is not None:
            for rgb_k in ("base_color", "lit_color", "mid_color", "shadow_color", "rim_color", "bark_color"):
                if params.get(rgb_k) is None:
                    meta[rgb_k] = None
        for ck in ("palette", "base_color", "lit_color", "mid_color", "shadow_color", "rim_color", "bark_color",
                   "hue_jitter", "value_jitter", "rim_strength", "shadow_density", "shadow_source"):
            if params.get(ck) is not None:
                meta[ck] = list(params[ck]) if isinstance(params[ck], (list, tuple)) else params[ck]
        ramp = resolve_ramp_from_params(params, prev_meta=meta)
        leaf_mat = bpy.data.materials.get(meta.get("leaf_material") or "")
        leaf_mat = shader_builder.build_painterly_foliage_material(
            meta.get("leaf_material") or f"{canopy_obj.name}_PF_Leaf", atlas_img, ramp,
            live_mode=meta.get("live_mode", "REALIZED"), shadow_source=meta.get("shadow_source", "PROXY"),
            hue_jitter=float(meta.get("hue_jitter", 0.04)), value_jitter=float(meta.get("value_jitter", 0.09)),
            rim_strength=float(meta.get("rim_strength", 0.38)), shadow_density=float(meta.get("shadow_density", 0.65)),
            use_tiled_uv=True, existing_mat=leaf_mat,
        )
        meta["leaf_material"] = leaf_mat.name
        updates["Leaf Material"] = leaf_mat
        if meta.get("bark_material"):
            bmat = bpy.data.materials.get(meta["bark_material"])
            if bmat is not None:
                shader_builder.build_painterly_bark_material(bmat.name, ramp, existing_mat=bmat)

    if params.get("shadow_density") is not None and str(meta.get("shadow_source") or "PROXY").upper() == "PROXY":
        warnings.append("shadow_density_ignored_in_proxy_mode")

    eff_wind = float(updates.get("Wind Strength", cur_vals.get("Wind Strength", meta.get("wind_strength", 0.28))))
    has_stime = any(n.bl_idname == "GeometryNodeInputSceneTime" for n in mod.node_group.nodes)
    if (eff_wind > 1e-4) != has_stime:
        gn_builder.attach_painterly_modifier(canopy_obj, input_values=updates, animated_wind=(eff_wind > 1e-4))
    elif updates:
        gn_builder.set_modifier_inputs(mod, updates)

    sh_obj = bpy.data.objects.get(meta.get("shadow_proxy_object") or "")
    build_ops.update_shadow_proxy_mode(
        canopy_obj, sh_obj,
        card_size_m=float(meta.get("card_size_m", cur_vals.get("Card Size", 0.46))),
        shadow_source=meta.get("shadow_source", "PROXY"),
    )
    build_ops.write_meta(canopy_obj, meta)
    if meta.get("root_object"):
        ro = bpy.data.objects.get(meta["root_object"])
        if ro is not None:
            build_ops.write_meta(ro, meta)

    est_cards = look_math.estimate_card_count(area, float(meta.get("card_density", cur_vals.get("Density", 48.0))), max_cards)
    crossings = look_math.estimate_transparent_crossings(est_cards, float(meta.get("card_size_m", 0.46)), radius)
    bounces = tune_cycles_bounces(context, crossings, apply_tune=resolve_op_bool("SET_PARAMS", params, "tune_render", False))
    return ok_receipt(
        "SET_PARAMS", changed=[canopy_obj.name], warnings=warnings,
        object=canopy_obj.name, updated_keys=sorted(updates.keys()),
        rebuilt_gn=rebuilt_gn, atlas_rebuilt=atlas_regenerated, shader_rebuilt=need_shader,
        estimated_cards=est_cards, cycles_bounces=bounces,
    )


def _restore_baked_scale(obj, orig_scale):
    """Inverse-transform mesh back to ``orig_scale`` when removing an in-place dressed proxy."""
    if not orig_scale or len(orig_scale) < 3 or obj.type != "MESH" or obj.data is None:
        return
    sx, sy, sz = (float(orig_scale[0]), float(orig_scale[1]), float(orig_scale[2]))
    if any(abs(c) < 1e-6 for c in (sx, sy, sz)):
        return
    if abs(sx - 1.0) < 1e-4 and abs(sy - 1.0) < 1e-4 and abs(sz - 1.0) < 1e-4:
        return
    inv_mat = Matrix.Diagonal((1.0 / sx, 1.0 / sy, 1.0 / sz, 1.0))
    obj.data.transform(inv_mat)
    if (sx * sy * sz) < 0.0:
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
            bm.to_mesh(obj.data)
        finally:
            bm.free()
    for ch in list(obj.children):
        ch.matrix_basis = inv_mat @ ch.matrix_basis
    obj.scale = (sx, sy, sz)
    obj.data.update()


def op_remove(context, params):
    """Safely remove a painterly assembly, baked LOD, Shift+D duplicate, or non-destructively restore a user proxy."""
    tname = resolve_op_target("REMOVE", params)
    raw_obj = bpy.data.objects.get(tname)
    err = require_editable(raw_obj, tname, field="target_object")
    if err:
        return err

    direct_meta = build_ops.read_meta(raw_obj)
    has_pf_mod = raw_obj.modifiers.get(MODIFIER_NAME) is not None
    has_pf_child = raw_obj.type == "EMPTY" and any(c.modifiers.get(MODIFIER_NAME) for c in raw_obj.children)
    if not direct_meta and not has_pf_mod and not has_pf_child:
        return err_receipt("VALIDATION", f"Object '{raw_obj.name}' has no Painterly Foliage metadata or modifier.", field="target_object")

    removed, ngs, mats, imgs = [], [], [], []
    if direct_meta and direct_meta.get("role") == "baked_lod":
        mats.extend([direct_meta.get("game_material"), direct_meta.get("lod3_material")])
        imgs.append(direct_meta.get("albedo_image"))
        data, oname = raw_obj.data, raw_obj.name
        bpy.data.objects.remove(raw_obj, do_unlink=True)
        removed.append(oname)
        if isinstance(data, bpy.types.Mesh) and data.users == 0:
            bpy.data.meshes.remove(data)
        cleanup_unused_datablocks(ngs, mats, imgs)
        return ok_receipt("REMOVE", changed=removed, removed=removed)

    if direct_meta and not is_owner_match(raw_obj, direct_meta):
        mod = raw_obj.modifiers.get(MODIFIER_NAME)
        if mod is not None and mod.node_group is not None:
            ngs.append(mod.node_group)
        data, oname = raw_obj.data, raw_obj.name
        bpy.data.objects.remove(raw_obj, do_unlink=True)
        removed.append(oname)
        if isinstance(data, bpy.types.Mesh) and data.users == 0:
            bpy.data.meshes.remove(data)
        cleanup_unused_datablocks(ngs, mats, imgs)
        return ok_receipt("REMOVE", changed=removed, removed=removed)

    canopy_obj = resolve_canopy_object(raw_obj)
    meta = direct_meta or build_ops.read_meta(canopy_obj) or {}
    mats.extend([meta.get("leaf_material"), meta.get("bark_material")])
    imgs.append(meta.get("atlas_image"))

    if meta.get("root_object"):
        member_keys = ("scatter_asset_object", "shadow_proxy_object", "canopy_object", "trunk_object", "root_object")
        for key in member_keys:
            oname = meta.get(key)
            o = bpy.data.objects.get(oname) if oname else None
            if o is not None:
                m_err = require_editable(o, oname, field="target_object")
                if m_err:
                    return m_err
        for key in member_keys:
            oname = meta.get(key)
            o = bpy.data.objects.get(oname) if oname else None
            if o is not None:
                mod = o.modifiers.get(MODIFIER_NAME)
                if mod is not None and mod.node_group is not None:
                    ngs.append(mod.node_group)
                data = o.data
                bpy.data.objects.remove(o, do_unlink=True)
                removed.append(oname)
                if isinstance(data, bpy.types.Mesh) and data.users == 0:
                    bpy.data.meshes.remove(data)
        for ck in ("scatter_asset_collection", "collection"):
            cname = meta.get(ck)
            coll = bpy.data.collections.get(cname) if cname else None
            if coll is not None and len(coll.objects) == 0 and len(coll.children) == 0:
                bpy.data.collections.remove(coll)
    elif meta.get("in_place") is False and (meta.get("role") == "restyled_mesh" or meta.get("canopy_object") == raw_obj.name):
        sh_name = meta.get("shadow_proxy_object")
        sh = bpy.data.objects.get(sh_name) if sh_name else None
        if sh is not None and (build_ops.read_meta(sh) or {}).get("role") == "shadow_proxy":
            sh_data = sh.data if isinstance(sh.data, bpy.types.Mesh) else None
            bpy.data.objects.remove(sh, do_unlink=True)
            removed.append(sh_name)
            if sh_data is not None and sh_data != raw_obj.data and sh_data.users == 0:
                bpy.data.meshes.remove(sh_data)
        mod = raw_obj.modifiers.get(MODIFIER_NAME)
        if mod is not None and mod.node_group is not None:
            ngs.append(mod.node_group)
        data, oname = raw_obj.data, raw_obj.name
        bpy.data.objects.remove(raw_obj, do_unlink=True)
        removed.append(oname)
        if isinstance(data, bpy.types.Mesh) and data.users == 0:
            bpy.data.meshes.remove(data)
    elif meta.get("role") == "restyled_mesh" and meta.get("in_place") is True:
        mesh = raw_obj.data
        orig_mats = meta.get("orig_materials")
        if mesh is not None and isinstance(orig_mats, list):
            mesh.materials.clear()
            for mname in orig_mats:
                mesh.materials.append(bpy.data.materials.get(mname) if mname else None)
        if mesh is not None and not meta.get("had_custom_normals", False):
            cn_attr = mesh.attributes.get("custom_normal")
            if cn_attr is not None:
                try:
                    mesh.attributes.remove(cn_attr)
                except Exception:
                    pass
        if META_KEY in raw_obj:
            del raw_obj[META_KEY]
        removed.append(f"{raw_obj.name}:restyle")
    elif canopy_obj is not None:
        err2 = require_editable(canopy_obj, canopy_obj.name, field="target_object")
        if err2:
            return err2
        mod = canopy_obj.modifiers.get(MODIFIER_NAME)
        if mod is not None:
            if mod.node_group is not None:
                ngs.append(mod.node_group)
            canopy_obj.modifiers.remove(mod)
            removed.append(f"{canopy_obj.name}:{MODIFIER_NAME}")
        if hasattr(canopy_obj, "visible_shadow"):
            canopy_obj.visible_shadow = True
        if canopy_obj.type == "MESH" and canopy_obj.data is not None:
            if meta.get("had_materials") is False and len(canopy_obj.data.materials) == 1:
                canopy_obj.data.materials.clear()
            elif meta.get("had_materials") is True and len(canopy_obj.data.materials) > 0:
                canopy_obj.data.materials[0] = bpy.data.materials.get(meta.get("orig_material_slot0") or "")
            if meta.get("scale_baked") and meta.get("orig_scale"):
                _restore_baked_scale(canopy_obj, meta["orig_scale"])
        sh_name = meta.get("shadow_proxy_object")
        sh = bpy.data.objects.get(sh_name) if sh_name else None
        if sh is not None and (build_ops.read_meta(sh) or {}).get("role") == "shadow_proxy":
            sh_data = sh.data if isinstance(sh.data, bpy.types.Mesh) else None
            bpy.data.objects.remove(sh, do_unlink=True)
            removed.append(sh_name)
            if sh_data is not None and sh_data != canopy_obj.data and sh_data.users == 0:
                bpy.data.meshes.remove(sh_data)
        if META_KEY in canopy_obj:
            del canopy_obj[META_KEY]

    cleanup_unused_datablocks(ngs, mats, imgs)
    return ok_receipt("REMOVE", changed=removed, removed=removed)


def op_bake_game_ready(context, params):
    """Bake live painterly canopy into custom-normal LOD0-3 + optional atomic GLB/FBX export."""
    tname = resolve_op_target("BAKE_GAME_READY", params)
    raw_obj = bpy.data.objects.get(tname)
    canopy_obj = resolve_canopy_object(raw_obj)
    err = require_readable_object(canopy_obj, tname, field="target_object")
    if err:
        return err

    meta = build_ops.read_meta(canopy_obj) or {}
    ramp = resolve_ramp_from_params(params, prev_meta=meta)
    packed_img = bpy.data.images.get(meta.get("atlas_image") or "")
    mask_rgba = shader_builder.read_packed_image_rgba(packed_img)
    if mask_rgba is None:
        brush_style = str(meta.get("brush_style") or "GOUACHE_CLUSTER").upper()
        atlas_res = clamp_atlas_resolution(meta.get("atlas_resolution"), 1024)
        seed = int(meta.get("seed", 7))
        mask_rgba, _sha = generate_atlas_for_params(brush_style, atlas_res, seed, meta.get("custom_alpha_path") or None)

    trunk_obj = bpy.data.objects.get(meta["trunk_object"]) if meta.get("trunk_object") else None
    result = bake_ops.bake_game_ready_canopy(
        context, canopy_obj, meta=meta, mask_atlas_rgba=mask_rgba, ramp=ramp,
        lod_count=int(params["lod_count"]) if params.get("lod_count") is not None else 3,
        backface_mode=str(params.get("backface_mode") or "DUPLICATE").upper(),
        export_format=str(params.get("export_format") or "NONE").upper(),
        output_dir=params.get("output_dir"),
        overwrite=resolve_op_bool("BAKE_GAME_READY", params, "overwrite", False),
        trunk_obj=trunk_obj,
    )
    exp = result.get("export")
    ext_fx = (f"write_file:{exp['path']}",) if isinstance(exp, dict) and exp.get("path") else ()
    return ok_receipt("BAKE_GAME_READY", changed=result["lod_objects"], external_effects=ext_fx, object=canopy_obj.name, **result)
