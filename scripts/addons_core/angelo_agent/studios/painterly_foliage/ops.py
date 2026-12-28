# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live execution dispatcher for Angelo v4.0.0 Painterly Foliage Studio (bpy)."""

import math
import uuid

import bpy
from mathutils import Matrix

from ...refusal_codes import RefusalError
from . import build_ops, gn_builder, look_math, ops_edit, presets, restyle_ops, shader_builder, tree_skeleton
from .ops_helpers import (
    add_to_foliage_palette,
    err_receipt,
    generate_atlas_for_params,
    is_owner_match,
    load_custom_alpha_array,
    ok_receipt,
    op_inspect,
    require_editable,
    require_readable_object,
    resolve_camera,
    resolve_ramp_from_params,
    select_and_activate,
    tune_cycles_bounces,
)
from .spec import (
    MODIFIER_NAME,
    clamp_atlas_resolution,
    resolve_op_bool,
    resolve_op_target,
    validate_operation_params,
)


def _op_create_tree(context, params):
    preset_key = str(params.get("preset") or "BROADLEAF").upper()
    cfg = presets.resolve_tree_preset(preset_key)
    seed = int(params["seed"]) if params.get("seed") is not None else 7
    height_m = float(params["height_m"]) if params.get("height_m") is not None else float(cfg["height_m"])
    base_name = (str(params.get("name") or f"Painterly_{preset_key.title()}").strip()[:44] or "Painterly_Tree")

    brush_style = str(params.get("brush_style") or cfg["brush_style"]).upper()
    atlas_res = clamp_atlas_resolution(params.get("atlas_resolution"), 1024)
    palette = str(params.get("palette") or cfg["palette"]).upper()
    card_mode = str(params.get("card_mode") or "FANNED").upper()
    live_mode = str(params.get("live_mode") or "REALIZED").upper()
    shadow_source = str(params.get("shadow_source") or "PROXY").upper()
    max_cards = int(params["max_cards"]) if params.get("max_cards") is not None else int(cfg["max_cards"])
    card_size = float(params["card_size_m"]) if params.get("card_size_m") is not None else float(cfg["card_size_m"]) * (height_m / float(cfg["height_m"]))
    req_density = float(params["card_density"]) if params.get("card_density") is not None else float(cfg["card_density"])
    scale_jitter = float(params["scale_jitter"]) if params.get("scale_jitter") is not None else float(cfg["scale_jitter"])
    roll_jitter = float(params["roll_jitter"]) if params.get("roll_jitter") is not None else float(cfg["roll_jitter"])
    cup = float(params["cup"]) if params.get("cup") is not None else float(cfg["cup"])
    fan_spread = float(params["fan_spread"]) if params.get("fan_spread") is not None else float(cfg["fan_spread"])
    edge_fluff = float(params["edge_fluff"]) if params.get("edge_fluff") is not None else float(cfg["edge_fluff"])
    cluster_var = float(params["cluster_variation"]) if params.get("cluster_variation") is not None else float(cfg["cluster_variation"])
    normal_blend = float(params["normal_blend"]) if params.get("normal_blend") is not None else float(cfg["normal_blend"])
    hue_jitter = float(params["hue_jitter"]) if params.get("hue_jitter") is not None else float(cfg["hue_jitter"])
    value_jitter = float(params["value_jitter"]) if params.get("value_jitter") is not None else float(cfg["value_jitter"])
    rim_strength = float(params["rim_strength"]) if params.get("rim_strength") is not None else float(cfg["rim_strength"])
    wind_strength = float(params["wind_strength"]) if params.get("wind_strength") is not None else float(cfg["wind_strength"])
    wind_speed = float(params["wind_speed"]) if params.get("wind_speed") is not None else float(cfg["wind_speed"])
    shadow_density = float(params["shadow_density"]) if params.get("shadow_density") is not None else 0.65
    density_mask = str(params.get("density_mask") or "")
    tune_render = resolve_op_bool("CREATE_TREE", params, "tune_render", True)
    add_pal = resolve_op_bool("CREATE_TREE", params, "add_to_foliage_palette", False)

    # Preflight camera, ramp, and custom alpha path BEFORE creating any scene datablocks!
    view_cam = resolve_camera(context, params.get("camera_object")) if (card_mode == "BILLBOARD" or params.get("camera_object")) else None
    ramp = resolve_ramp_from_params({**params, "palette": palette})
    atlas_rgba, atlas_sha = generate_atlas_for_params(brush_style, atlas_res, seed, params.get("custom_alpha_path"))

    loc_raw = params.get("location")
    if isinstance(loc_raw, (list, tuple)) and len(loc_raw) >= 3:
        root_loc = (float(loc_raw[0]), float(loc_raw[1]), float(loc_raw[2]))
    elif getattr(context, "scene", None) is not None and hasattr(context.scene, "cursor"):
        root_loc = tuple(float(c) for c in context.scene.cursor.location)
    else:
        root_loc = (0.0, 0.0, 0.0)

    owner_uid = uuid.uuid4().hex[:10]
    lobes = tree_skeleton.generate_canopy_lobes(preset_key, height_m=height_m, seed=seed)
    skel = tree_skeleton.generate_branch_skeleton(preset_key, height_m=height_m, lobes=lobes, seed=seed)

    coll = build_ops.ensure_tree_collection(context, base_name)
    root_empty = bpy.data.objects.new(base_name, None)
    root_empty.empty_display_type = "PLAIN_AXES"
    root_empty.empty_display_size = 0.5
    root_empty.location = root_loc
    coll.objects.link(root_empty)

    trunk_obj = bark_mat = None
    if cfg.get("has_trunk", True) and len(skel["nodes"]) > 0:
        swept = tree_skeleton.sweep_skeleton_mesh(skel, lobes)
        bark_mat = shader_builder.build_painterly_bark_material(f"{base_name}_PF_Bark", ramp)
        trunk_mesh = build_ops.build_trunk_mesh(f"{base_name}_TrunkMesh", swept, bark_material=bark_mat)
        trunk_obj = bpy.data.objects.new(f"{base_name}_Trunk", trunk_mesh)
        coll.objects.link(trunk_obj)
        trunk_obj.parent = root_empty
        trunk_obj.matrix_parent_inverse = Matrix.Identity(4)

    canopy_mesh = build_ops.build_metaball_proxy_mesh(context, lobes, f"{base_name}_CanopyMesh")
    canopy_obj = bpy.data.objects.new(f"{base_name}_Canopy", canopy_mesh)
    coll.objects.link(canopy_obj)
    canopy_obj.parent = root_empty
    canopy_obj.matrix_parent_inverse = Matrix.Identity(4)

    atlas_img = shader_builder.pack_float_rgba_image(f"{base_name}_BrushAtlas", atlas_rgba, is_data=True)
    leaf_mat = shader_builder.build_painterly_foliage_material(
        f"{base_name}_PF_Leaf", atlas_img, ramp,
        live_mode=live_mode, shadow_source=shadow_source,
        hue_jitter=hue_jitter, value_jitter=value_jitter,
        rim_strength=rim_strength, shadow_density=shadow_density, use_tiled_uv=True,
    )
    canopy_mesh.materials.append(leaf_mat)

    area = build_ops.mesh_surface_area(canopy_mesh)
    radius = build_ops.mesh_bounding_radius(canopy_mesh)
    eff_density = look_math.effective_density_for_budget(area, req_density, max_cards)
    min_spacing = max(0.02, min(card_size * 0.42, 0.85 / math.sqrt(max(eff_density, 0.5))))

    gn_builder.attach_painterly_modifier(
        canopy_obj,
        leaf_material=leaf_mat,
        animated_wind=(wind_strength > 1e-4),
        input_values={
            "Density": float(eff_density), "Min Spacing": float(min_spacing), "Density Mask": density_mask,
            "Seed": int(seed), "Card Size": float(card_size), "Scale Jitter": float(scale_jitter),
            "Roll Jitter": float(roll_jitter), "Card Cup": float(cup), "Fan Spread": float(fan_spread),
            "Edge Fluff": float(edge_fluff), "Cluster Variation": float(cluster_var),
            "Normal Blend": float(normal_blend), "Wind Strength": float(wind_strength),
            "Wind Speed": float(wind_speed), "Billboard": (card_mode == "BILLBOARD"),
            "View Camera": view_cam if card_mode == "BILLBOARD" else None,
            "Realize": (live_mode == "REALIZED"), "Bake Rest": False,
        },
    )

    sh_obj = build_ops.build_shadow_proxy(canopy_obj, coll, card_size_m=card_size, shadow_source=shadow_source, owner_uid=owner_uid)
    est_cards = look_math.estimate_card_count(area, eff_density, max_cards)
    crossings = look_math.estimate_transparent_crossings(est_cards, card_size, radius)
    bounces = tune_cycles_bounces(context, crossings, apply_tune=tune_render)

    warnings = []
    if card_mode == "BILLBOARD" and view_cam is None:
        warnings.append("billboard_missing_camera")

    pal_sync = scatter_obj_name = scatter_coll_name = None
    if add_pal:
        pal_sync, pal_warn, scatter_obj_name, scatter_coll_name = add_to_foliage_palette(
            context, canopy_obj, trunk_obj, root_empty, preset_key, owner_uid=owner_uid,
        )
        if pal_warn:
            warnings.append(pal_warn)

    meta_payload = {
        "role": "live_canopy", "owner_uid": owner_uid, "preset": preset_key, "seed": seed, "height_m": height_m,
        "collection": coll.name, "root_object": root_empty.name,
        "trunk_object": trunk_obj.name if trunk_obj else None,
        "canopy_object": canopy_obj.name, "shadow_proxy_object": sh_obj.name,
        "scatter_asset_object": scatter_obj_name, "scatter_asset_collection": scatter_coll_name,
        "leaf_material": leaf_mat.name, "bark_material": bark_mat.name if bark_mat else None,
        "atlas_image": atlas_img.name, "atlas_sha": atlas_sha, "atlas_resolution": atlas_res,
        "brush_style": brush_style, "custom_alpha_path": params.get("custom_alpha_path") or "",
        "palette": palette,
        "base_color": list(params["base_color"]) if params.get("base_color") is not None else None,
        "lit_color": list(params["lit_color"]) if params.get("lit_color") is not None else None,
        "mid_color": list(params["mid_color"]) if params.get("mid_color") is not None else None,
        "shadow_color": list(params["shadow_color"]) if params.get("shadow_color") is not None else None,
        "rim_color": list(params["rim_color"]) if params.get("rim_color") is not None else None,
        "bark_color": list(params["bark_color"]) if params.get("bark_color") is not None else None,
        "max_cards": max_cards, "card_density": float(eff_density), "card_size_m": float(card_size),
        "normal_blend": normal_blend, "wind_strength": wind_strength, "wind_speed": wind_speed,
        "hue_jitter": hue_jitter, "value_jitter": value_jitter, "rim_strength": rim_strength,
        "shadow_density": shadow_density, "density_mask": density_mask,
        "card_mode": card_mode, "live_mode": live_mode, "shadow_source": shadow_source, "lobes": lobes,
    }
    build_ops.write_meta(root_empty, meta_payload)
    build_ops.write_meta(canopy_obj, meta_payload)

    # Select & activate root Empty so G/R/S moves the complete tree assembly together!
    select_and_activate(context, root_empty)
    changed = [o.name for o in (root_empty, trunk_obj, canopy_obj, sh_obj) if o is not None]
    return ok_receipt(
        "CREATE_TREE",
        changed=changed,
        warnings=warnings,
        next_ops=("Use SET_PARAMS on the root or canopy to tune look/wind/palette.", "Use BAKE_GAME_READY for game-engine LOD0-LOD3 & GLB/FBX export."),
        object=canopy_obj.name, root_object=root_empty.name,
        trunk_object=trunk_obj.name if trunk_obj else None,
        shadow_proxy_object=sh_obj.name, collection=coll.name,
        location=list(root_loc), preset=preset_key, brush_style=brush_style, palette=palette,
        atlas_sha=atlas_sha, proxy_area_m2=round(area, 3), estimated_cards=est_cards,
        estimated_evaluated_verts=look_math.estimate_evaluated_vertices(est_cards, live_mode=live_mode),
        cycles_bounces=bounces, foliage_palette=pal_sync,
    )


def _op_dress_proxy(context, params):
    pname = resolve_op_target("DRESS_PROXY", params)
    proxy_obj = bpy.data.objects.get(pname)
    in_place = resolve_op_bool("DRESS_PROXY", params, "in_place", True)
    tune_render = resolve_op_bool("DRESS_PROXY", params, "tune_render", True)
    add_pal = resolve_op_bool("DRESS_PROXY", params, "add_to_foliage_palette", False)
    err = require_editable(proxy_obj, pname, field="proxy_object") if in_place else require_readable_object(proxy_obj, pname, field="proxy_object")
    if err:
        return err
    if proxy_obj.type != "MESH" or proxy_obj.data is None:
        return err_receipt("VALIDATION", f"Proxy '{proxy_obj.name}' must be a mesh object.", field="proxy_object")
    if in_place:
        other_mods = [m.name for m in proxy_obj.modifiers if m.name != MODIFIER_NAME]
        if other_mods:
            return err_receipt(
                "VALIDATION",
                f"Proxy '{proxy_obj.name}' has non-painterly modifiers ({', '.join(other_mods)}); apply them first or pass in_place=False.",
                field="in_place",
            )
        if len(proxy_obj.data.polygons) == 0:
            return err_receipt("VALIDATION", f"Proxy '{proxy_obj.name}' has no polygons to scatter cards onto.", field="proxy_object")

    preset_key = str(params.get("preset") or "BROADLEAF").upper()
    cfg = presets.resolve_tree_preset(preset_key)
    seed = int(params["seed"]) if params.get("seed") is not None else 7
    brush_style = str(params.get("brush_style") or cfg["brush_style"]).upper()
    atlas_res = clamp_atlas_resolution(params.get("atlas_resolution"), 1024)
    palette = str(params.get("palette") or cfg["palette"]).upper()
    card_mode = str(params.get("card_mode") or "FANNED").upper()
    live_mode = str(params.get("live_mode") or "REALIZED").upper()
    shadow_source = str(params.get("shadow_source") or "PROXY").upper()
    max_cards = int(params["max_cards"]) if params.get("max_cards") is not None else int(cfg["max_cards"])
    wind_strength = float(params["wind_strength"]) if params.get("wind_strength") is not None else float(cfg["wind_strength"])
    wind_speed = float(params["wind_speed"]) if params.get("wind_speed") is not None else float(cfg["wind_speed"])
    normal_blend = float(params["normal_blend"]) if params.get("normal_blend") is not None else float(cfg["normal_blend"])
    density_mask = str(params.get("density_mask") or "")

    # Preflight camera, ramp, and custom alpha path BEFORE modifying scene or creating copies!
    view_cam = resolve_camera(context, params.get("camera_object")) if (card_mode == "BILLBOARD" or params.get("camera_object")) else None
    ramp = resolve_ramp_from_params({**params, "palette": palette})
    atlas_rgba, atlas_sha = generate_atlas_for_params(brush_style, atlas_res, seed, params.get("custom_alpha_path"))

    coll = build_ops.editable_collection_for(context, proxy_obj)
    if in_place:
        canopy_obj = proxy_obj
        if canopy_obj.data.users > 1:
            canopy_obj.data = canopy_obj.data.copy()
    else:
        dg = build_ops.get_depsgraph(context)
        dg.update()
        dup_mesh = bpy.data.meshes.new_from_object(proxy_obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        if len(dup_mesh.polygons) == 0:
            bpy.data.meshes.remove(dup_mesh)
            return err_receipt("VALIDATION", f"Evaluated proxy '{proxy_obj.name}' has no polygons.", field="proxy_object")
        dup_mesh.name = f"{proxy_obj.name}_PainterlyMesh"
        canopy_obj = bpy.data.objects.new(f"{proxy_obj.name}_Painterly", dup_mesh)
        canopy_obj.matrix_world = proxy_obj.matrix_world.copy()
        coll.objects.link(canopy_obj)

    prior_meta = build_ops.read_meta(canopy_obj) if in_place else None
    if prior_meta and is_owner_match(canopy_obj, prior_meta):
        had_materials = prior_meta.get("had_materials", len(canopy_obj.data.materials) > 0)
        orig_slot0 = prior_meta.get("orig_material_slot0")
        owner_uid = prior_meta.get("owner_uid") or uuid.uuid4().hex[:10]
        prior_orig_scale = prior_meta.get("orig_scale")
    else:
        had_materials = len(canopy_obj.data.materials) > 0
        orig_slot0 = canopy_obj.data.materials[0].name if (had_materials and canopy_obj.data.materials[0] is not None) else None
        owner_uid = uuid.uuid4().hex[:10]
        prior_orig_scale = None

    scale_baked, orig_scale = build_ops.apply_object_scale_into_mesh(canopy_obj)
    if prior_orig_scale is not None:
        orig_scale = tuple(prior_orig_scale)
    canopy_obj.data.polygons.foreach_set("use_smooth", [True] * len(canopy_obj.data.polygons))

    area = build_ops.mesh_surface_area(canopy_obj.data)
    if area <= 1e-6:
        if not in_place:
            dm = canopy_obj.data
            bpy.data.objects.remove(canopy_obj, do_unlink=True)
            if dm is not None and dm.users == 0:
                bpy.data.meshes.remove(dm)
        return err_receipt("VALIDATION", f"Proxy '{proxy_obj.name}' has zero surface area.", field="proxy_object")

    radius = build_ops.mesh_bounding_radius(canopy_obj.data)
    card_size = float(params["card_size_m"]) if params.get("card_size_m") is not None else max(0.14, min(0.85, radius * 0.24))
    req_density = float(params["card_density"]) if params.get("card_density") is not None else float(cfg["card_density"])
    eff_density = look_math.effective_density_for_budget(area, req_density, max_cards)
    min_spacing = max(0.02, min(card_size * 0.42, 0.85 / math.sqrt(max(eff_density, 0.5))))

    hue_jitter = float(params["hue_jitter"]) if params.get("hue_jitter") is not None else float(cfg["hue_jitter"])
    value_jitter = float(params["value_jitter"]) if params.get("value_jitter") is not None else float(cfg["value_jitter"])
    rim_strength = float(params["rim_strength"]) if params.get("rim_strength") is not None else float(cfg["rim_strength"])
    shadow_density = float(params["shadow_density"]) if params.get("shadow_density") is not None else 0.65

    atlas_img = shader_builder.pack_float_rgba_image(f"{canopy_obj.name}_BrushAtlas", atlas_rgba, is_data=True)
    leaf_mat = shader_builder.build_painterly_foliage_material(
        f"{canopy_obj.name}_PF_Leaf", atlas_img, ramp,
        live_mode=live_mode, shadow_source=shadow_source,
        hue_jitter=hue_jitter, value_jitter=value_jitter,
        rim_strength=rim_strength, shadow_density=shadow_density, use_tiled_uv=True,
    )
    if not len(canopy_obj.data.materials):
        canopy_obj.data.materials.append(leaf_mat)
    else:
        canopy_obj.data.materials[0] = leaf_mat

    gn_builder.attach_painterly_modifier(
        canopy_obj,
        leaf_material=leaf_mat,
        animated_wind=(wind_strength > 1e-4),
        input_values={
            "Density": float(eff_density), "Min Spacing": float(min_spacing), "Density Mask": density_mask,
            "Seed": int(seed), "Card Size": float(card_size),
            "Scale Jitter": float(params.get("scale_jitter") if params.get("scale_jitter") is not None else cfg["scale_jitter"]),
            "Roll Jitter": float(params.get("roll_jitter") if params.get("roll_jitter") is not None else cfg["roll_jitter"]),
            "Card Cup": float(params.get("cup") if params.get("cup") is not None else cfg["cup"]),
            "Fan Spread": float(params.get("fan_spread") if params.get("fan_spread") is not None else cfg["fan_spread"]),
            "Edge Fluff": float(params.get("edge_fluff") if params.get("edge_fluff") is not None else cfg["edge_fluff"]),
            "Cluster Variation": float(params.get("cluster_variation") if params.get("cluster_variation") is not None else cfg["cluster_variation"]),
            "Normal Blend": float(normal_blend), "Wind Strength": float(wind_strength),
            "Wind Speed": float(wind_speed), "Billboard": (card_mode == "BILLBOARD"),
            "View Camera": view_cam if card_mode == "BILLBOARD" else None,
            "Realize": (live_mode == "REALIZED"), "Bake Rest": False,
        },
    )

    sh_obj = build_ops.build_shadow_proxy(canopy_obj, coll, card_size_m=card_size, shadow_source=shadow_source, owner_uid=owner_uid)
    est_cards = look_math.estimate_card_count(area, eff_density, max_cards)
    crossings = look_math.estimate_transparent_crossings(est_cards, card_size, radius)
    bounces = tune_cycles_bounces(context, crossings, apply_tune=tune_render)

    warnings = []
    if card_mode == "BILLBOARD" and view_cam is None:
        warnings.append("billboard_missing_camera")
    if density_mask and (density_mask not in canopy_obj.vertex_groups and density_mask not in canopy_obj.data.attributes):
        warnings.append(f"density_mask_not_found:{density_mask}")

    pal_sync = None
    if add_pal:
        pal_sync, pal_warn, _so, _sc = add_to_foliage_palette(context, canopy_obj, None, None, preset_key, owner_uid=owner_uid)
        if pal_warn:
            warnings.append(pal_warn)

    meta_payload = {
        **(prior_meta if (prior_meta and is_owner_match(canopy_obj, prior_meta)) else {}),
        "role": "live_canopy", "owner_uid": owner_uid, "preset": preset_key, "seed": seed,
        "canopy_object": canopy_obj.name, "in_place": in_place,
        "had_materials": had_materials, "orig_material_slot0": orig_slot0,
        "scale_baked": bool(scale_baked or (prior_meta or {}).get("scale_baked", False)),
        "orig_scale": list(orig_scale) if (scale_baked or prior_orig_scale is not None) else None,
        "shadow_proxy_object": sh_obj.name, "leaf_material": leaf_mat.name,
        "atlas_image": atlas_img.name, "atlas_sha": atlas_sha, "atlas_resolution": atlas_res,
        "brush_style": brush_style, "custom_alpha_path": params.get("custom_alpha_path") or "",
        "palette": palette,
        "base_color": list(params["base_color"]) if params.get("base_color") is not None else None,
        "lit_color": list(params["lit_color"]) if params.get("lit_color") is not None else None,
        "mid_color": list(params["mid_color"]) if params.get("mid_color") is not None else None,
        "shadow_color": list(params["shadow_color"]) if params.get("shadow_color") is not None else None,
        "rim_color": list(params["rim_color"]) if params.get("rim_color") is not None else None,
        "bark_color": list(params["bark_color"]) if params.get("bark_color") is not None else None,
        "max_cards": max_cards, "card_density": float(eff_density), "card_size_m": float(card_size),
        "normal_blend": normal_blend, "wind_strength": wind_strength, "wind_speed": wind_speed,
        "hue_jitter": hue_jitter, "value_jitter": value_jitter, "rim_strength": rim_strength,
        "shadow_density": shadow_density, "density_mask": density_mask,
        "card_mode": card_mode, "live_mode": live_mode, "shadow_source": shadow_source,
    }
    build_ops.write_meta(canopy_obj, meta_payload)
    select_and_activate(context, canopy_obj)
    return ok_receipt(
        "DRESS_PROXY",
        changed=[canopy_obj.name, sh_obj.name],
        warnings=warnings,
        next_ops=("Use SET_PARAMS to tweak density, brush, palette, or wind.", "Use BAKE_GAME_READY for game-engine export."),
        object=canopy_obj.name, shadow_proxy_object=sh_obj.name, scale_baked=scale_baked,
        brush_style=brush_style, palette=palette, atlas_sha=atlas_sha,
        proxy_area_m2=round(area, 3), estimated_cards=est_cards,
        cycles_bounces=bounces, foliage_palette=pal_sync,
    )


def _op_restyle_mesh(context, params):
    sname = resolve_op_target("RESTYLE_MESH", params)
    src_obj = bpy.data.objects.get(sname)
    in_place = resolve_op_bool("RESTYLE_MESH", params, "in_place", False)
    err = require_editable(src_obj, sname, field="source_object") if in_place else require_readable_object(src_obj, sname, field="source_object")
    if err:
        return err
    if src_obj.type != "MESH" or src_obj.data is None:
        return err_receipt("VALIDATION", f"Source '{src_obj.name}' must be a mesh object.", field="source_object")

    proxy_obj = bpy.data.objects.get(params["proxy_object"]) if params.get("proxy_object") else None
    palette = str(params.get("palette") or "SUMMER_MEADOW").upper()
    ramp = resolve_ramp_from_params({**params, "palette": palette})
    seed = int(params["seed"]) if params.get("seed") is not None else 7
    custom_rgba = None
    if str(params.get("brush_style") or "").upper() == "CUSTOM" and params.get("custom_alpha_path"):
        custom_rgba = load_custom_alpha_array(params["custom_alpha_path"])

    res = restyle_ops.restyle_existing_mesh(
        context, src_obj,
        normal_source=str(params.get("normal_source") or "LOBES").upper(),
        proxy_obj=proxy_obj, leaf_material_name=params.get("leaf_material"),
        brush_style=params.get("brush_style"), custom_alpha_rgba=custom_rgba,
        atlas_resolution=clamp_atlas_resolution(params.get("atlas_resolution"), 1024),
        seed=seed, ramp=ramp,
        normal_blend=float(params["normal_blend"]) if params.get("normal_blend") is not None else 0.88,
        hue_jitter=float(params["hue_jitter"]) if params.get("hue_jitter") is not None else 0.04,
        value_jitter=float(params["value_jitter"]) if params.get("value_jitter") is not None else 0.09,
        rim_strength=float(params["rim_strength"]) if params.get("rim_strength") is not None else 0.38,
        shadow_source=str(params.get("shadow_source") or "CARDS").upper(),
        shadow_density=float(params["shadow_density"]) if params.get("shadow_density") is not None else 0.65,
        in_place=in_place,
    )
    out_obj = res["object"]
    build_ops.write_meta(out_obj, {
        "role": "restyled_mesh", "owner_uid": uuid.uuid4().hex[:10],
        "source_object": src_obj.name, "canopy_object": out_obj.name, "in_place": in_place,
        "orig_materials": res.get("orig_materials"), "had_custom_normals": res.get("had_custom_normals"),
        "leaf_material": res["leaf_material"], "atlas_image": res.get("atlas_image"),
        "brush_style": res["brush_style"], "atlas_sha": res["atlas_sha"],
        "palette": palette, "normal_source": res["normal_source"], "uv_map": res.get("uv_map"),
    })
    return ok_receipt(
        "RESTYLE_MESH",
        changed=[out_obj.name],
        warnings=res.get("warnings", ()),
        object=out_obj.name, source_object=src_obj.name,
        updated_vertices=res["updated_vertices"], leaf_islands=res["leaf_islands"],
        leaf_slots=res["leaf_slots"], uv_map=res["uv_map"],
        normal_source=res["normal_source"], brush_style=res["brush_style"],
        atlas_sha=res["atlas_sha"], leaf_material=res["leaf_material"],
    )


def execute_painterly_foliage(context, params):
    """Main typed entry point for ``painterly_foliage_ops`` (called by v400 registry & UI operators)."""
    try:
        op = validate_operation_params(params)
    except ValueError as err:
        return err_receipt("VALIDATION", str(err))
    try:
        if op == "INSPECT":
            return op_inspect(context, params)
        if op == "CREATE_TREE":
            return _op_create_tree(context, params)
        if op == "DRESS_PROXY":
            return _op_dress_proxy(context, params)
        if op == "RESTYLE_MESH":
            return _op_restyle_mesh(context, params)
        if op == "SET_PARAMS":
            return ops_edit.op_set_params(context, params)
        if op == "BAKE_GAME_READY":
            return ops_edit.op_bake_game_ready(context, params)
        if op == "REMOVE":
            return ops_edit.op_remove(context, params)
        return err_receipt("VALIDATION", f"Unhandled operation: {op}")
    except RefusalError as rerr:
        return err_receipt(rerr.code, str(rerr))
    except (ValueError, RuntimeError, FileNotFoundError) as err:
        return err_receipt("VALIDATION", str(err))
    except OSError as oerr:
        return err_receipt("IO_ERROR", str(oerr))


def apply_painterly_foliage_ops(context, operation):
    """Staged / live v4.0.0 scene-program entrypoint dispatched by ``action_v400_registry``."""
    params = dict(operation.get("parameters") or {})
    op_u = str(params.get("operation") or "INSPECT").upper()
    try:
        resolved = resolve_op_target(op_u, params, envelope_target=operation.get("target"))
    except ValueError as err:
        return err_receipt("VALIDATION", str(err))
    if resolved:
        if op_u == "DRESS_PROXY" and not params.get("proxy_object") and not params.get("target_object"):
            params["proxy_object"] = resolved
        elif op_u == "RESTYLE_MESH" and not params.get("source_object") and not params.get("target_object"):
            params["source_object"] = resolved
        elif op_u in ("INSPECT", "SET_PARAMS", "BAKE_GAME_READY", "REMOVE") and not params.get("target_object"):
            params["target_object"] = resolved
    return execute_painterly_foliage(context, params)
