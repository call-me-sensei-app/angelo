# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Ring layer editing, light gizmo rebinding, and HM map export operations."""

import json
from pathlib import Path

import bpy

from . import (
    hair_hm_math as hmath,
    hair_hm_spec as hspec,
    hair_strand_ops as sops,
)
from .hair_hm_gizmo import (
    _direction_to_euler_z,
    _find_owned_hm_image,
    _light_obj_direction,
    _set_receipt,
    _strand_uv_boxes,
    _write_hm_recipe,
    _write_packed_hm_image,
    ensure_hm_light_gizmo,
    read_hm_recipe,
)
from .hair_hm_shader import _acquire_hm_material, _wire_hm_shader


def run_hair_hm_update_ring(
    obj,
    *,
    slot_index=0,
    action="UPDATE",
    layer_name="",
    preset="DEFAULT",
    patch=None,
    hm_patch=None,
    stage=None,
):
    """Fast real-time Live Ring layer editor (UPDATE / ADD / SELECT / REMOVE / TOGGLE_VIS)."""
    sops.check_hair_mutation_policy(obj, hspec.POLICY_HM_STUDIO, in_place=True, slot_index=slot_index)
    mat, slot_index = _acquire_hm_material(obj, slot_index, stage=stage, require_existing_hm=True)
    if mat is None:
        raise ValueError("hair_hm_ring: run Generate All (HM) on this hair material first")
    recipe = read_hm_recipe(mat)
    if recipe is None:
        raise ValueError("hair_hm_ring: invalid HM recipe on material")

    act = str(action or "UPDATE").upper()
    layers = list(recipe["ring_layers"])
    active = recipe["active_ring_layer"]

    if act == "ADD":
        if len(layers) >= hspec.MAX_RING_LAYERS:
            raise ValueError(f"At most {hspec.MAX_RING_LAYERS} ring layers per material")
        names = {l["name"] for l in layers}
        new_l = hspec.default_ring_layer(preset, name=layer_name or None)
        base_n = new_l["name"]
        n = 2
        while new_l["name"] in names:
            new_l["name"] = f"{base_n} {n}"[:48]
            n += 1
        if isinstance(patch, dict):
            new_l.update(patch)
            new_l = hspec.normalize_ring_layer(new_l, fallback_name=new_l["name"])
        layers.append(new_l)
        active = new_l["name"]
    elif act == "SELECT":
        target = layer_name or active
        if target not in {l["name"] for l in layers}:
            raise ValueError(f"Ring layer '{target}' not found")
        active = target
    elif act == "REMOVE":
        if len(layers) <= 1:
            raise ValueError("Keep at least one ring layer")
        target = layer_name or active
        layers = [l for l in layers if l["name"] != target]
        if active not in {l["name"] for l in layers}:
            active = layers[0]["name"]
    elif act == "TOGGLE_VIS":
        target = layer_name or active
        for l in layers:
            if l["name"] == target:
                l["visible"] = not bool(l.get("visible", True))
                break
    else:  # UPDATE
        target = layer_name or active
        found = False
        for i, l in enumerate(layers):
            if l["name"] == target:
                merged = dict(l)
                if isinstance(patch, dict):
                    merged.update(patch)
                layers[i] = hspec.normalize_ring_layer(merged, fallback_name=l["name"])
                found = True
                break
        if not found:
            raise ValueError(f"Ring layer '{target}' not found")

    recipe["ring_layers"] = layers
    recipe["active_ring_layer"] = active
    if isinstance(hm_patch, dict):
        for k in ("shadow_threshold", "shadow_softness", "hm_influence", "rim_strength", "cel_mix",
                  "base_color", "shadow_color", "deep_shadow_color", "rim_color"):
            if k in hm_patch and hm_patch[k] is not None:
                recipe[k] = hm_patch[k]
    recipe = _write_hm_recipe(mat, recipe)

    # Re-composite Live Ring pixels into the owned packed image in-place!
    res = int(recipe["resolution"])
    uv_name = recipe.get("uv_map") or (obj.data.uv_layers.active.name if obj.data.uv_layers.active else "")
    analysis, _v, _f, face_uvs = sops.analyze_hair_object(obj, world_space=True, uv_name=uv_name or None)
    strand_boxes = _strand_uv_boxes(analysis, face_uvs)
    ring_res = hmath.composite_ring_layers(
        res, res, recipe["ring_layers"], strand_boxes=strand_boxes or None, seed=recipe["seed"],
    )
    img_ring = _write_packed_hm_image(
        f"{mat.name[:30]}_LiveRing", ring_res["ring_rgba"], colorspace="sRGB",
        stage=stage, owned_img=_find_owned_hm_image(mat, "ring_map"),
    )
    recipe["images"]["ring_map"] = img_ring.name
    _write_hm_recipe(mat, recipe)

    # Push live shader uniforms without rebuilding the node graph!
    tree = mat.node_tree
    if tree is not None:
        active_cfg = next((l for l in recipe["ring_layers"] if l["name"] == active), recipe["ring_layers"][0])
        for n in tree.nodes:
            if n.type == "TEX_IMAGE" and n.get("angelo_hair_hm_slot") == "ring_map":
                n.image = img_ring
            elif n.type == "VALUE" and n.label == "HM Light Follow":
                n.outputs[0].default_value = float(active_cfg["light_follow"])
            elif n.type == "GROUP" and n.get(hspec.HM_GROUP_TAG):
                n.inputs["ShadowThreshold"].default_value = float(recipe["shadow_threshold"])
                n.inputs["ShadowSoftness"].default_value = float(recipe["shadow_softness"])
                n.inputs["HMInfluence"].default_value = float(recipe["hm_influence"])
                n.inputs["RimStrength"].default_value = float(recipe["rim_strength"])
                n.inputs["CelMix"].default_value = 0.38 if recipe["shader_mode"] == "HYBRID_BSDF" else float(recipe["cel_mix"])
                if not n.inputs["BaseColor"].is_linked:
                    n.inputs["BaseColor"].default_value = tuple(recipe["base_color"])
                n.inputs["ShadowColor"].default_value = tuple(recipe["shadow_color"])
                n.inputs["DeepShadowColor"].default_value = tuple(recipe["deep_shadow_color"])
                n.inputs["RimColor"].default_value = tuple(recipe["rim_color"])

    receipt = {
        "action": "hair_hm_ring",
        "op": act,
        "object": obj.name,
        "material": mat.name,
        "active_ring_layer": recipe["active_ring_layer"],
        "ring_layers": [l["name"] for l in recipe["ring_layers"]],
        "ring_metrics": ring_res["metrics"],
    }
    _set_receipt(receipt)
    return receipt


def run_hair_hm_set_light_gizmo(context, obj, *, slot_index=0, light_target=None, light_dir=None, stage=None):
    """Create or rebind the 3D Light Direction Gizmo / scene Light driving the HM shader."""
    sops.check_hair_mutation_policy(obj, hspec.POLICY_HM_STUDIO, in_place=True, slot_index=slot_index)
    mat, slot_index = _acquire_hm_material(obj, slot_index, stage=stage, require_existing_hm=True)
    if mat is None:
        raise ValueError("hair_hm_light_gizmo: run Generate All (HM) on this hair material first")
    recipe = read_hm_recipe(mat)
    if recipe is None:
        raise ValueError("hair_hm_light_gizmo: invalid HM recipe on material")

    gizmo_created = False
    lobj = light_target
    if lobj is None:
        lobj, gizmo_created = ensure_hm_light_gizmo(
            context, obj, existing_name=recipe.get("light_gizmo", ""),
            light_dir=tuple(light_dir or recipe["light_dir"]), stage=stage,
        )
    if light_dir is not None and lobj is not None and lobj.get(hspec.HM_LIGHT_GIZMO_PROP):
        lobj.rotation_mode = "XYZ"
        lobj.rotation_euler = _direction_to_euler_z(light_dir)

    ldir = _light_obj_direction(lobj, tuple(light_dir or recipe["light_dir"]))
    recipe["light_gizmo"] = lobj.name if lobj is not None else ""
    recipe["light_dir"] = [round(ldir.x, 5), round(ldir.y, 5), round(ldir.z, 5)]
    recipe = _write_hm_recipe(mat, recipe)

    img_hm = _find_owned_hm_image(mat, "hm_map") or bpy.data.images.get(recipe["images"].get("hm_map", ""))
    img_gray = _find_owned_hm_image(mat, "hm_gray") or bpy.data.images.get(recipe["images"].get("hm_gray", ""))
    img_ring = _find_owned_hm_image(mat, "ring_map") or bpy.data.images.get(recipe["images"].get("ring_map", ""))
    driven = False
    if img_hm is not None and img_gray is not None and img_ring is not None:
        driven = _wire_hm_shader(
            mat, recipe, recipe["uv_map"], img_hm, img_gray, img_ring, light_obj=lobj, stage=stage,
        )

    receipt = {
        "action": "hair_hm_light_gizmo",
        "object": obj.name,
        "material": mat.name,
        "light_gizmo": lobj.name if lobj is not None else "",
        "created_gizmo": gizmo_created,
        "light_dir": list(recipe["light_dir"]),
        "light_driven": driven,
    }
    _set_receipt(receipt)
    return receipt


def run_hair_hm_export_maps(obj, export_dir, *, slot_index=0):
    """Export HM Map, Grayscale lilToon Shadow Mask, and Live Ring PNGs + JSON manifest."""
    sops.check_hair_mutation_policy(obj, hspec.POLICY_HM_STUDIO, in_place=True, slot_index=slot_index)
    mat, _link = sops.get_slot_material(obj, slot_index)
    recipe = read_hm_recipe(mat)
    if recipe is None:
        raise ValueError("hair_hm_export_maps: run Generate All (HM) on this material first")

    out_root = Path(export_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in obj.name) or "AngeloHair"

    def _save(img_blk, dst):
        old_p, old_f = img_blk.filepath_raw, img_blk.file_format
        try:
            img_blk.file_format = "PNG"
            img_blk.filepath_raw = str(dst)
            img_blk.save()
        finally:
            img_blk.filepath_raw = old_p
            img_blk.file_format = old_f

    files = {}
    for key, suffix in (("hm_map", "hm_map.png"), ("hm_gray", "hm_shadow_mask.png"), ("ring_map", "ring_mask.png")):
        img = _find_owned_hm_image(mat, key) or bpy.data.images.get(recipe["images"].get(key, ""))
        if img is not None:
            fname = f"{safe}_{suffix}"
            _save(img, out_root / fname)
            files[key] = fname

    manifest = {
        "schema_version": 1,
        "object": obj.name,
        "material": mat.name,
        "resolution": recipe["resolution"],
        "normal_mode": recipe["normal_mode"],
        "shader_mode": recipe["shader_mode"],
        "shadow_threshold": recipe["shadow_threshold"],
        "shadow_softness": recipe["shadow_softness"],
        "hm_influence": recipe["hm_influence"],
        "base_color": recipe["base_color"],
        "shadow_color": recipe["shadow_color"],
        "rim_color": recipe["rim_color"],
        "files": files,
        "liltoon_hints": {
            "shadow_border": recipe["shadow_threshold"],
            "shadow_blur": recipe["shadow_softness"],
            "shadow_color": recipe["shadow_color"][:3],
            "shadow_mask_tex": files.get("hm_gray", ""),
            "matcap_mask_tex": files.get("ring_map", ""),
        },
    }
    mpath = out_root / f"{safe}_hm_manifest.json"
    mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    receipt = {
        "action": "hair_hm_export_maps",
        "object": obj.name,
        "export_dir": str(out_root),
        "manifest": str(mpath),
        "files": files,
    }
    _set_receipt(receipt)
    return receipt
