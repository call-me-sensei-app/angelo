# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Proxy-free hair normals, selective strand fixes, and one-click HM pipeline generation."""

import json

from . import (
    hair_hm_math as hmath,
    hair_hm_spec as hspec,
    hair_strand_ops as sops,
    hair_strip_uv_ops as uvops,
    hair_texture_v2_math as t2math,
    hair_texture_v2_ops as t2ops,
)
from .hair_hm_gizmo import (
    _find_owned_hm_image,
    _light_obj_direction,
    _read_existing_hm_overlay,
    _set_receipt,
    _strand_uv_boxes,
    _write_hm_recipe,
    _write_packed_hm_image,
    ensure_hm_light_gizmo,
    read_hm_recipe,
)
from .hair_hm_shader import _acquire_hm_material, _wire_hm_shader


def run_hair_hm_normals(
    obj,
    *,
    head_obj=None,
    mode="HYBRID_ANIME",
    dome_mix=0.72,
    strand_smooth=0.55,
    tip_preserve=0.40,
):
    """Compute and apply proxy-free anime hair custom split normals on any hair mesh."""
    sops.check_hair_mutation_policy(obj, hspec.POLICY_HM_NORMALS, in_place=True)
    analysis, verts, faces, _uvs = sops.analyze_hair_object(obj, head_obj=head_obj, world_space=False)
    res = hmath.compute_hair_normals(
        verts, faces, analysis,
        mode=mode, dome_mix=dome_mix, strand_smooth=strand_smooth, tip_preserve=tip_preserve,
    )
    mesh = obj.data
    mesh.shade_smooth()
    mesh.normals_split_custom_set(res["loop_normals"])
    mesh.update()
    receipt = {
        "action": "hair_hm_normals",
        "object": obj.name,
        **res["metrics"],
    }
    _set_receipt(receipt)
    return receipt


def run_hair_hm_fix_strands(
    obj,
    *,
    head_obj=None,
    strand_ids=None,
    face_indices=None,
    action="RECOMPUTE",
    strength=0.75,
):
    """Selectively fix, smooth, flip, or dome-push custom normals on chosen strands or selected faces."""
    sops.check_hair_mutation_policy(obj, hspec.POLICY_HM_NORMALS, in_place=True)
    mesh = obj.data
    analysis, verts, faces, _uvs = sops.analyze_hair_object(obj, head_obj=head_obj, world_space=False)

    # Read existing custom/corner normals
    if hasattr(mesh, "corner_normals") and len(mesh.corner_normals) == len(mesh.loops):
        cur = [tuple(cn.vector) for cn in mesh.corner_normals]
    else:
        if hasattr(mesh, "calc_normals_split"):
            mesh.calc_normals_split()
        cur = [tuple(lp.normal) for lp in mesh.loops]

    # When neither strand_ids nor face_indices are given, use currently selected polygons if any
    sel_faces = list(face_indices) if face_indices is not None else None
    if sel_faces is None and not strand_ids:
        sel = [p.index for p in mesh.polygons if p.select]
        if sel:
            sel_faces = sel

    res = hmath.fix_strand_normals(
        verts, faces, cur, analysis,
        target_strand_ids=strand_ids, target_face_indices=sel_faces,
        action=action, strength=strength,
    )
    mesh.shade_smooth()
    mesh.normals_split_custom_set(res["loop_normals"])
    mesh.update()
    receipt = {
        "action": "hair_hm_fix_strands",
        "object": obj.name,
        **res["metrics"],
    }
    _set_receipt(receipt)
    return receipt


def run_hair_hm_generate_all(
    context,
    obj,
    *,
    head_obj=None,
    light_target=None,
    slot_index=0,
    resolution=512,
    normal_mode="HYBRID_ANIME",
    dome_mix=0.72,
    strand_smooth=0.55,
    shader_mode="EEVEE_HM_CEL",
    ring_preset="DEFAULT",
    base_color=None,
    shadow_color=None,
    deep_shadow_color=None,
    rim_color=None,
    ring_color=None,
    shadow_threshold=0.48,
    shadow_softness=0.06,
    hm_influence=0.68,
    shadow_bias=0.50,
    crevice_strength=0.42,
    edge_shadow=0.30,
    root_shadow=0.18,
    comb_freq=18.0,
    seed=7,
    uv_name="",
    compute_normals=True,
    create_light_gizmo=True,
    stage=None,
):
    """One-click Anime Hair HM Toolkit pipeline: Strip UV (if missing) + Hair Normals + HM Map + Live Ring + Light Gizmo + HM Shader."""
    sops.check_hair_mutation_policy(obj, hspec.POLICY_HM_STUDIO, in_place=True, slot_index=slot_index)
    mesh = obj.data

    # Auto-rectify Strip UVs when the hair mesh has no UV layer yet
    auto_uv_created = False
    if not mesh.uv_layers:
        uvops.run_hair_strip_uv(obj, head_obj=head_obj, mode="STRIP")
        auto_uv_created = True
    uv_layer = mesh.uv_layers.get(uv_name) if uv_name else mesh.uv_layers.active
    if uv_layer is None:
        uv_layer = mesh.uv_layers.active

    # 1. Proxy-Free Hair Normals (optional; works on any single-user hair mesh)
    normals_receipt = None
    if compute_normals and mesh.users <= 1:
        normals_receipt = run_hair_hm_normals(
            obj, head_obj=head_obj, mode=normal_mode, dome_mix=dome_mix, strand_smooth=strand_smooth,
        )

    # 2. Acquire material & preserve/seed recipe
    mat, slot_index = _acquire_hm_material(obj, slot_index, stage=stage)
    existing = read_hm_recipe(mat) or hspec.default_hm_recipe()
    recipe = dict(existing)

    # Inherit base/shadow colors from Hair Texture v2 recipe if caller didn't override
    if base_color is None and isinstance(mat.get(t2math.TEXTURE_V2_PROP), str):
        try:
            v2 = json.loads(mat[t2math.TEXTURE_V2_PROP])
            if v2.get("mid_rgb"):
                base_color = [*v2["mid_rgb"][:3], 1.0]
            if shadow_color is None and v2.get("shadow_rgb"):
                shadow_color = [*v2["shadow_rgb"][:3], 1.0]
            if rim_color is None and v2.get("rim_rgb"):
                rim_color = [*v2["rim_rgb"][:3], 1.0]
        except (ValueError, TypeError):
            pass

    res = max(256, min(2048, int(resolution)))
    recipe.update({
        "uv_map": uv_layer.name,
        "resolution": res,
        "normal_mode": str(normal_mode).upper(),
        "shader_mode": str(shader_mode).upper(),
        "shadow_threshold": float(shadow_threshold),
        "shadow_softness": float(shadow_softness),
        "hm_influence": float(hm_influence),
        "shadow_bias": float(shadow_bias),
        "crevice_strength": float(crevice_strength),
        "edge_shadow": float(edge_shadow),
        "root_shadow": float(root_shadow),
        "comb_freq": float(comb_freq),
        "seed": int(seed),
    })
    if base_color is not None:
        recipe["base_color"] = list(base_color)
        if shadow_color is None:
            sh = t2math.compute_harmonized_shadow_rgb(base_color[:3])
            recipe["shadow_color"] = [sh[0], sh[1], sh[2], 1.0]
            dsh = t2math.compute_harmonized_shadow_rgb(sh, (-0.04, 0.14, -0.22))
            recipe["deep_shadow_color"] = [dsh[0], dsh[1], dsh[2], 1.0]
    if shadow_color is not None:
        recipe["shadow_color"] = list(shadow_color)
    if deep_shadow_color is not None:
        recipe["deep_shadow_color"] = list(deep_shadow_color)
    if rim_color is not None:
        recipe["rim_color"] = list(rim_color)

    if not existing.get("images"):
        # First-time HM setup: initialize Ring Layers from requested preset
        first_ring = hspec.default_ring_layer(ring_preset)
        if ring_color is not None:
            first_ring["color"] = list(ring_color)
        recipe["ring_layers"] = [first_ring]
        recipe["active_ring_layer"] = first_ring["name"]
    elif ring_color is not None:
        for rl in recipe["ring_layers"]:
            if rl["name"] == recipe["active_ring_layer"]:
                rl["color"] = list(ring_color)

    # 3. Analyze strands & generate multi-channel HM Map + Live Ring
    analysis, verts, faces, face_uvs = sops.analyze_hair_object(
        obj, head_obj=head_obj, world_space=True, uv_name=uv_layer.name,
    )
    strand_boxes = _strand_uv_boxes(analysis, face_uvs)
    raycast_fn = t2ops._build_bvh_raycaster(obj)
    hm_ov = _read_existing_hm_overlay(mat)

    hm_res = hmath.generate_hm_map(
        res, res, verts, faces, face_uvs, analysis,
        strand_boxes=strand_boxes or None,
        shadow_bias=recipe["shadow_bias"],
        crevice_strength=recipe["crevice_strength"],
        edge_shadow=recipe["edge_shadow"],
        root_shadow=recipe["root_shadow"],
        comb_freq=recipe["comb_freq"],
        seed=recipe["seed"],
        raycast_fn=raycast_fn,
        hm_overlay_rgba=hm_ov,
    )
    ring_res = hmath.composite_ring_layers(
        res, res, recipe["ring_layers"],
        strand_boxes=strand_boxes or None, seed=recipe["seed"],
    )

    # 4. Resolve or create 3D Light Direction Gizmo
    light_obj = light_target
    gizmo_created = False
    if light_obj is None and create_light_gizmo:
        light_obj, gizmo_created = ensure_hm_light_gizmo(
            context, obj, existing_name=recipe.get("light_gizmo", ""),
            light_dir=tuple(recipe["light_dir"]), stage=stage,
        )
    if light_obj is not None:
        recipe["light_gizmo"] = light_obj.name
        ldir = _light_obj_direction(light_obj, tuple(recipe["light_dir"]))
        recipe["light_dir"] = [round(ldir.x, 5), round(ldir.y, 5), round(ldir.z, 5)]

    # 5. Pack images & wire dynamic HM Shader
    prefix = f"{mat.name[:30]}"
    img_hm = _write_packed_hm_image(
        f"{prefix}_HMMap", hm_res["hm_rgba"], colorspace="Non-Color",
        stage=stage, owned_img=_find_owned_hm_image(mat, "hm_map"),
    )
    img_gray = _write_packed_hm_image(
        f"{prefix}_HMGray", hm_res["hm_gray"], colorspace="Non-Color",
        stage=stage, owned_img=_find_owned_hm_image(mat, "hm_gray"),
    )
    img_ring = _write_packed_hm_image(
        f"{prefix}_LiveRing", ring_res["ring_rgba"], colorspace="sRGB",
        stage=stage, owned_img=_find_owned_hm_image(mat, "ring_map"),
    )
    recipe["images"] = {
        "hm_map": img_hm.name,
        "hm_gray": img_gray.name,
        "ring_map": img_ring.name,
    }
    recipe = _write_hm_recipe(mat, recipe)
    driven = _wire_hm_shader(
        mat, recipe, uv_layer.name, img_hm, img_gray, img_ring,
        light_obj=light_obj, stage=stage,
    )

    receipt = {
        "action": "hair_hm_generate_all",
        "object": obj.name,
        "material": mat.name,
        "uv_map": uv_layer.name,
        "auto_uv_created": auto_uv_created,
        "resolution": res,
        "shader_mode": recipe["shader_mode"],
        "normal_mode": recipe["normal_mode"],
        "normals_applied": normals_receipt is not None,
        "light_gizmo": light_obj.name if light_obj is not None else "",
        "created_gizmo": gizmo_created,
        "light_driven": driven,
        "ring_layers": [l["name"] for l in recipe["ring_layers"]],
        "active_ring_layer": recipe["active_ring_layer"],
        "images": dict(recipe["images"]),
        "hm_metrics": hm_res["metrics"],
        "ring_metrics": ring_res["metrics"],
    }
    _set_receipt(receipt)
    return receipt
