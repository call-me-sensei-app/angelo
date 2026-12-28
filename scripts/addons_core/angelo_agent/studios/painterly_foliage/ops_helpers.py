# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared receipt, ownership, duplicate re-ownership, scatter palette & inspection helpers for Painterly Foliage (bpy)."""

import hashlib
import uuid

import bpy
import numpy as np

from ... import foliage_gen_build, foliage_props, foliage_system, scatter_spec, v330_live_gn_registry as live_gn
from ...v300_path_guard import require_read_path
from .._shared.validation import make_error_receipt, make_measured_receipt
from . import brush_atlas, build_ops, gn_builder, look_math, shader_builder
from .spec import MAX_CARDS_CEILING, META_KEY, MODIFIER_NAME, normalize_rgb

_OWNED_MEMBER_KEYS = ("root_object", "trunk_object", "canopy_object", "shadow_proxy_object")


def err_receipt(code, message, **extra):
    return make_error_receipt("painterly_foliage_ops", code, message, **extra)


def ok_receipt(operation, *, changed=(), warnings=(), next_ops=(), external_effects=(), scene_changed=True, **measured):
    rec = make_measured_receipt(
        "painterly_foliage_ops",
        operation,
        measured=measured,
        changed=changed,
        warnings=warnings,
        external_effects=external_effects,
        next_ops=next_ops,
        scene_changed=scene_changed,
        undo_steps=0 if not scene_changed else 1,
    )
    for k, v in measured.items():
        if k not in rec:
            rec[k] = v
    return rec


def select_and_activate(context, obj):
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


def require_readable_object(obj, name, field="target_object"):
    if obj is None:
        return err_receipt("NOT_FOUND", f"Object '{name}' not found.", field=field)
    return None


def require_editable(obj, name, field="target_object"):
    if obj is None:
        return err_receipt("NOT_FOUND", f"Object '{name}' not found.", field=field)
    if obj.library is not None or (obj.override_library is not None and not getattr(obj, "is_editable", True)):
        return err_receipt("READ_ONLY", f"Object '{obj.name}' is linked read-only.", field=field)
    if obj.type == "MESH" and obj.data is not None:
        if obj.data.library is not None or (obj.data.override_library is not None and not getattr(obj.data, "is_editable", True)):
            return err_receipt("READ_ONLY", f"Mesh data on '{obj.name}' is linked read-only.", field=field)
    return None


def is_owner_match(obj, meta):
    """Return True if ``obj`` is listed as a member of ``meta`` (False for Shift+D duplicates!)."""
    if obj is None or not meta:
        return False
    if meta.get("role") == "baked_lod":
        return True
    owned = {meta.get(k) for k in _OWNED_MEMBER_KEYS if meta.get(k)}
    return (not owned) or (obj.name in owned)


def resolve_canopy_object(obj):
    """Resolve root/trunk/shadow_proxy to its live canopy; preserve baked_lod and Shift+D duplicates as themselves."""
    if obj is None:
        return None
    meta = build_ops.read_meta(obj)
    if meta and meta.get("role") == "baked_lod":
        return obj
    if obj.type == "MESH" and obj.modifiers.get(MODIFIER_NAME) is not None:
        return obj
    if meta and is_owner_match(obj, meta):
        cname = meta.get("canopy_object")
        if cname:
            c = bpy.data.objects.get(cname)
            if c is not None:
                return c
    if obj.type == "EMPTY":
        for ch in obj.children:
            if ch.type == "MESH" and ch.modifiers.get(MODIFIER_NAME) is not None:
                return ch
    return obj if obj.type == "MESH" else None


def reown_duplicate_canopy(context, canopy_obj, meta):
    """Detach a Shift+D duplicated canopy from its source assembly so edits never mutate the original tree."""
    new_meta = dict(meta or {})
    new_uid = uuid.uuid4().hex[:10]
    for drop_k in ("root_object", "trunk_object", "collection", "scatter_asset_object", "scatter_asset_collection"):
        new_meta.pop(drop_k, None)
    new_meta["owner_uid"] = new_uid
    new_meta["canopy_object"] = canopy_obj.name
    new_meta["in_place"] = False
    if canopy_obj.data is not None and canopy_obj.data.users > 1:
        canopy_obj.data = canopy_obj.data.copy()
    old_mat = bpy.data.materials.get(new_meta.get("leaf_material") or "")
    if old_mat is not None and old_mat.users > 1:
        dup_mat = old_mat.copy()
        dup_mat.name = f"{canopy_obj.name}_PF_Leaf"
        new_meta["leaf_material"] = dup_mat.name
        if len(canopy_obj.data.materials):
            canopy_obj.data.materials[0] = dup_mat
        mod = canopy_obj.modifiers.get(MODIFIER_NAME)
        if mod is not None:
            gn_builder.set_modifier_inputs(mod, {"Leaf Material": dup_mat})
    old_img = bpy.data.images.get(new_meta.get("atlas_image") or "")
    if old_img is not None and old_img.users > 1:
        new_meta["atlas_image"] = f"{canopy_obj.name}_BrushAtlas"
    coll = build_ops.editable_collection_for(context, canopy_obj)
    sh_obj = build_ops.build_shadow_proxy(
        canopy_obj, coll,
        card_size_m=float(new_meta.get("card_size_m", 0.46)),
        shadow_source=new_meta.get("shadow_source", "PROXY"),
        owner_uid=new_uid,
    )
    new_meta["shadow_proxy_object"] = sh_obj.name
    build_ops.write_meta(canopy_obj, new_meta)
    return new_meta


def resolve_camera(context, name=None):
    """Resolve explicit camera name (empty string ``""`` clears to None) or scene active camera."""
    if name is not None:
        trimmed = str(name).strip()
        if not trimmed:
            return None
        cam = bpy.data.objects.get(trimmed)
        if cam is None:
            raise ValueError(f"Camera object '{trimmed}' not found")
        if cam.type != "CAMERA":
            raise ValueError(f"camera_object '{trimmed}' has type '{cam.type}', expected 'CAMERA'")
        return cam
    if context.scene and context.scene.camera is not None and context.scene.camera.type == "CAMERA":
        return context.scene.camera
    return next((o for o in context.scene.objects if o.type == "CAMERA"), None)


def tune_cycles_bounces(context, crossings, *, apply_tune=True):
    """Check and optionally raise Cycles ``transparent_max_bounces`` (never lowers it, capped at 128)."""
    cycles = getattr(context.scene, "cycles", None)
    rec = look_math.recommended_transparent_bounces(crossings)
    if cycles is None or not hasattr(cycles, "transparent_max_bounces"):
        return {"current": None, "recommended": rec, "tuned": False, "low": False}
    cur = int(cycles.transparent_max_bounces)
    if apply_tune and cur < rec:
        cycles.transparent_max_bounces = rec
        return {"current": rec, "previous": cur, "recommended": rec, "tuned": True, "low": False}
    return {"current": cur, "recommended": rec, "tuned": False, "low": cur < rec}


def load_custom_alpha_array(path_str):
    resolved = require_read_path(str(path_str or ""), forbid_symlinks=True)
    return foliage_gen_build.load_image_rgba(str(resolved), max_side=2048)


def generate_atlas_for_params(brush_style, resolution, seed, custom_alpha_path=None):
    custom_arr = None
    if str(brush_style).upper() == "CUSTOM" and custom_alpha_path:
        custom_arr = load_custom_alpha_array(custom_alpha_path)
    return brush_atlas.generate_brush_atlas(brush_style, resolution=resolution, seed=seed, custom_rgba=custom_arr)


def resolve_ramp_from_params(params, prev_meta=None):
    pm = prev_meta or {}
    palette = params.get("palette") or pm.get("palette") or "SUMMER_MEADOW"
    return look_math.derive_painterly_ramp(
        palette=palette,
        base_color=normalize_rgb(params["base_color"], (0.3, 0.55, 0.22)) if params.get("base_color") is not None else pm.get("base_color"),
        lit_color=normalize_rgb(params["lit_color"], (0.6, 0.8, 0.22)) if params.get("lit_color") is not None else pm.get("lit_color"),
        mid_color=normalize_rgb(params["mid_color"], (0.25, 0.54, 0.24)) if params.get("mid_color") is not None else pm.get("mid_color"),
        shadow_color=normalize_rgb(params["shadow_color"], (0.09, 0.26, 0.28)) if params.get("shadow_color") is not None else pm.get("shadow_color"),
        rim_color=normalize_rgb(params["rim_color"], (0.86, 0.94, 0.44)) if params.get("rim_color") is not None else pm.get("rim_color"),
        bark_color=normalize_rgb(params["bark_color"], (0.29, 0.20, 0.14)) if params.get("bark_color") is not None else pm.get("bark_color"),
    )


def add_to_foliage_palette(context, canopy_obj, trunk_obj, root_empty, preset, *, owner_uid=""):
    """Register a whole tree (via Collection-Instance Empty when trunk+canopy) or lone canopy into Foliage Studio."""
    exclude = [o for o in (canopy_obj, trunk_obj, root_empty) if o is not None]
    surf = foliage_props.auto_ground_surface(context, exclude)
    target_sys = foliage_system.find_target_system(context)
    if target_sys is None and surf is None:
        return None, "foliage_palette_skipped:no_ground_surface_in_scene", None, None

    base = canopy_obj.name.removesuffix("_Canopy") or canopy_obj.name
    grp = "TREES" if preset not in ("BUSH", "CLOUD") else "SHRUBS"
    scatter_obj = None
    scatter_coll = None
    try:
        if trunk_obj is not None:
            # Instance ONLY trunk + canopy (never ShadowProxy!) centered at root_empty.location so Pick Instance scatters whole trees.
            scatter_coll = bpy.data.collections.new(f"{base}_ScatterAsset")
            if root_empty is not None:
                scatter_coll.instance_offset = root_empty.location.copy()
            scatter_coll.objects.link(trunk_obj)
            scatter_coll.objects.link(canopy_obj)
            scatter_obj = bpy.data.objects.new(f"{base}_ScatterInst", None)
            scatter_obj.instance_type = "COLLECTION"
            scatter_obj.instance_collection = scatter_coll
            scatter_obj.hide_viewport = True
            scatter_obj.hide_render = True
            context.scene.collection.objects.link(scatter_obj)
            build_ops.write_meta(scatter_obj, {"role": "scatter_asset", "canopy_object": canopy_obj.name, "owner_uid": owner_uid})
            objs = [scatter_obj]
        else:
            objs = [canopy_obj]
        sys_obj, idx = foliage_system.add_species(context, target_sys, objs, name=base, surface=surf, group=grp)
        return (
            {"system": sys_obj.name, "species_index": int(idx)},
            None,
            scatter_obj.name if scatter_obj else None,
            scatter_coll.name if scatter_coll else None,
        )
    except scatter_spec.ScatterError as serr:
        if scatter_obj is not None and scatter_obj.name in bpy.data.objects:
            bpy.data.objects.remove(scatter_obj, do_unlink=True)
        if scatter_coll is not None and scatter_coll.name in bpy.data.collections:
            bpy.data.collections.remove(scatter_coll)
        return None, f"foliage_palette_skipped:{serr}", None, None


def cleanup_unused_datablocks(node_groups=(), mat_names=(), img_names=()):
    for ng in node_groups:
        if ng is not None and ng.name in bpy.data.node_groups and ng.users == 0:
            bpy.data.node_groups.remove(ng)
    for mn in mat_names:
        if mn:
            m = bpy.data.materials.get(mn)
            if m is not None and m.users == 0:
                bpy.data.materials.remove(m)
    for imn in img_names:
        if imn:
            im = bpy.data.images.get(imn)
            if im is not None and im.users == 0:
                bpy.data.images.remove(im)


def inspect_one(context, obj):
    """Inspect one painterly canopy, restyled mesh, or baked LOD and emit warnings + recovery hints."""
    direct_meta = build_ops.read_meta(obj) or {}
    if direct_meta.get("role") == "baked_lod":
        canopy = obj
        meta = direct_meta
    else:
        canopy = resolve_canopy_object(obj)
        meta = build_ops.read_meta(canopy) or direct_meta

    warnings, hints = [], []
    info = {
        "object": canopy.name if canopy else obj.name,
        "role": meta.get("role", "live_canopy" if (canopy and canopy.modifiers.get(MODIFIER_NAME)) else "unknown"),
        "preset": meta.get("preset"),
        "brush_style": meta.get("brush_style"),
        "palette": meta.get("palette"),
        "live_mode": meta.get("live_mode", "REALIZED"),
        "card_mode": meta.get("card_mode", "FANNED"),
        "shadow_source": meta.get("shadow_source", "PROXY"),
    }
    if canopy is None:
        warnings.append("missing_canopy_mesh")
        hints.append("Target has no Painterly Foliage canopy mesh; select the tree root or canopy object.")
        info["warnings"], info["hints"] = warnings, hints
        return info

    if canopy.library is not None or (canopy.data is not None and canopy.data.library is not None):
        warnings.append("linked_or_library_proxy")
        hints.append("Use in_place=False to create a local editable painterly copy.")

    sx, sy, sz = (float(c) for c in canopy.scale)
    if abs(sx - 1.0) > 1e-3 or abs(sy - 1.0) > 1e-3 or abs(sz - 1.0) > 1e-3:
        warnings.append("non_unit_scale")
        hints.append("Apply object scale (Ctrl+A -> Scale) so Poisson card density stays uniform.")

    if meta.get("role") == "baked_lod":
        info["lod_level"] = meta.get("lod_level")
        info["source_canopy"] = meta.get("source_canopy")
        if canopy.type == "MESH" and canopy.data is not None:
            if int(meta.get("lod_level", 0)) < 3:
                if not canopy.data.has_custom_normals:
                    warnings.append("baked_custom_normals_cleared_post_bake")
                    hints.append("Re-run BAKE_GAME_READY on the live canopy; avoid Merge by Distance on baked LODs.")
                else:
                    exp_loops = meta.get("baked_loop_count")
                    if exp_loops is not None and len(canopy.data.loops) != int(exp_loops):
                        warnings.append("baked_topology_modified_post_bake")
                        hints.append("Topology changed after bake; re-run BAKE_GAME_READY to restore exact split normals.")
                    else:
                        cn = np.empty(len(canopy.data.loops) * 3, dtype=np.float32)
                        canopy.data.corner_normals.foreach_get("vector", cn)
                        cur_hash = hashlib.sha256(np.round(cn.reshape(-1, 3), 3).astype(np.float32).tobytes()).hexdigest()[:16]
                        if meta.get("baked_normal_hash") and cur_hash != meta["baked_normal_hash"]:
                            warnings.append("baked_custom_normals_modified_post_bake")
                            hints.append("Custom normals changed post-bake; re-run BAKE_GAME_READY.")
            info["verts"] = len(canopy.data.vertices)
            info["tris"] = sum(max(0, len(p.vertices) - 2) for p in canopy.data.polygons)
        info["warnings"], info["hints"] = warnings, hints
        return info

    mod = canopy.modifiers.get(MODIFIER_NAME)
    if mod is not None and mod.type == "NODES":
        if list(canopy.modifiers).index(mod) != 0:
            warnings.append("modifiers_ahead_of_gn")
            hints.append("Move ANGELO_PAINTERLY_FOLIAGE to the top of the modifier stack.")
        ok, _man, detail = live_gn.verify_tree_manifest(mod.node_group)
        info["gn_verified"], info["gn_detail"] = bool(ok), detail
        if not ok:
            warnings.append(f"gn_unverified:{detail}")
            hints.append("Run SET_PARAMS with rebuild_gn=True to restore the verified Angelo node tree.")

        is_closed, open_e, nonm_e = build_ops.check_mesh_manifold_closed(canopy.data)
        info["proxy_closed"] = bool(is_closed)
        if not is_closed:
            warnings.append(f"open_or_non_manifold_proxy(open={open_e},non_manifold={nonm_e})")
            hints.append("Close open proxy holes or use a manifold hull so canopy normals point smoothly outward.")

        vals = gn_builder.read_modifier_inputs(mod)
        area = build_ops.mesh_surface_area(canopy.data)
        radius = build_ops.mesh_bounding_radius(canopy.data)
        dens, csize = float(vals.get("Density", 48.0)), float(vals.get("Card Size", 0.46))
        realize = bool(vals.get("Realize", True))
        is_bb = bool(vals.get("Billboard", False))
        est_cards = look_math.estimate_card_count(area, dens, meta.get("max_cards", MAX_CARDS_CEILING))
        est_verts = look_math.estimate_evaluated_vertices(est_cards, live_mode="REALIZED" if realize else "INSTANCED")
        crossings = look_math.estimate_transparent_crossings(est_cards, csize, radius)
        bounces = tune_cycles_bounces(context, crossings, apply_tune=False)
        info.update({
            "proxy_area_m2": round(area, 3), "estimated_cards": est_cards,
            "estimated_evaluated_verts": est_verts, "estimated_transparent_crossings": crossings,
            "cycles_bounces": bounces,
            "live_mode": "REALIZED" if realize else "INSTANCED",
            "card_mode": "BILLBOARD" if is_bb else "FANNED",
        })
        if bounces["low"]:
            warnings.append(f"cycles_transparent_bounces_low({bounces['current']}<{bounces['recommended']})")
            hints.append("Run SET_PARAMS with tune_render=True or use Fix Bounces in the Anime Card.")
        if is_bb and vals.get("View Camera") is None:
            warnings.append("billboard_missing_camera")
            hints.append("Add a Camera to the scene or pass camera_object in SET_PARAMS for BILLBOARD mode.")
        dmask = str(vals.get("Density Mask") or "").strip()
        if dmask and (dmask not in canopy.vertex_groups and dmask not in canopy.data.attributes):
            warnings.append(f"density_mask_not_found:{dmask}")
            hints.append(f"Create vertex group or float attribute '{dmask}' on '{canopy.name}', or clear density_mask=''.")
        if not realize:
            warnings.append("instanced_mode_foliage_realize_drops_pf_nl")
            hints.append("Use BAKE_GAME_READY (or switch to live_mode='REALIZED') before making editable.")

    info["warnings"], info["hints"] = warnings, hints
    return info


def op_inspect(context, params):
    tname = params.get("target_object")
    if tname:
        obj = bpy.data.objects.get(tname)
        if obj is None:
            return err_receipt("NOT_FOUND", f"Object '{tname}' not found.", field="target_object")
        item = inspect_one(context, obj)
        return ok_receipt("INSPECT", scene_changed=False, warnings=item.get("warnings", ()), next_ops=item.get("hints", ()), item=item)

    items, seen = [], set()
    for o in context.scene.objects:
        if o.name in seen:
            continue
        if o.modifiers.get(MODIFIER_NAME) is not None or o.get(META_KEY):
            ometa = build_ops.read_meta(o) or {}
            if ometa.get("role") in ("shadow_proxy", "scatter_asset"):
                continue
            target = o if ometa.get("role") == "baked_lod" else (resolve_canopy_object(o) or o)
            if target.name in seen:
                continue
            seen.add(target.name)
            items.append(inspect_one(context, target))
    cycles = getattr(context.scene, "cycles", None)
    all_w = [w for it in items for w in it.get("warnings", ())]
    all_h = list(dict.fromkeys(h for it in items for h in it.get("hints", ())))
    return ok_receipt(
        "INSPECT",
        scene_changed=False,
        warnings=all_w,
        next_ops=all_h,
        count=len(items),
        items=items,
        render_engine=getattr(context.scene.render, "engine", "BLENDER_EEVEE"),
        cycles_transparent_max_bounces=int(getattr(cycles, "transparent_max_bounces", 8)) if cycles else None,
    )
