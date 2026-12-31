# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged transactional ``angelo_scene_program`` kernels for Garment Studio.

Runs strictly on disposable staged IDs owned by ``StagedActionContext``. Every deliberate refusal
raises ``RefusalError(message, code=...)``.
"""

import inspect

import bpy

from .action_budget import _modifier_bound, _update_stage
from .action_context import _mesh, _readback
from .cloth_refit_spec import MAX_BODY_VERTS, MAX_GARMENT_VERTS
from .cloth_refit_weights import find_body_armature
from .garment_studio_ops import (
    apply_garment_trim_and_shade,
    create_pattern_garment_obj,
    finalize_garment_quads,
    sew_and_drape_garment,
)
from .garment_stylized_folds import apply_stylized_folds
from .wrinkle_map_baker import run_wrinkle_pipeline
from .program_names import name_created
from .refusal_codes import RefusalError
from .shape_key_ops import _require_private_keys


def _check_not_linked(obj, label):
    if obj is None:
        return
    sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def _resolve_armature(context, params, body_obj, kind):
    if params.get("armature") is not None:
        arm = context.resolve(params["armature"])
        if arm.type != "ARMATURE":
            raise RefusalError("%s armature must resolve to an ARMATURE object" % kind, code="VALIDATION")
        return arm
    return find_body_armature(body_obj)


def apply_garment_pattern_create(context, _obj, operation):
    """Staged creation kernel for ``garment_pattern_create``."""
    params = operation["parameters"]
    body_obj = context.resolve(params["body_object"])
    _mesh(context, body_obj, readonly=True, max_vertices=MAX_BODY_VERTS)
    arm_obj = _resolve_armature(context, params, body_obj, "garment_pattern_create")
    try:
        tier_preset = str(params.get("tier_preset") or "NONE").upper()
        tier_count = params.get("tier_count")
        if params["block"] == "PLEATED_SKIRT" and (tier_preset != "NONE" or (tier_count is not None and int(tier_count) > 1)):
            from .studios.parametric_character.multitier_skirt import build_multitier_skirt_object
            created, res = build_multitier_skirt_object(
                body_obj,
                None,
                name=params["name"],
                tier_preset=tier_preset,
                tier_count=tier_count,
                pleat_count=(12 if params["pleat_count"] is None else int(params["pleat_count"])),
                pleat_style=("KNIFE" if params.get("pleat_style", "AUTO") == "AUTO" else params["pleat_style"]),
                pleat_depth_ratio=params.get("pleat_depth_ratio"),
                tier_radial_gap_mm=params.get("tier_radial_gap_mm", 8.0),
                base_length_mm=max(100.0, 340.0 + float(params.get("hem_offset_mm", 0.0))),
                ease_mm=(12.0 if params["ease_mm"] is None else float(params["ease_mm"])),
                tier_colors=params.get("tier_colors") or None,
                fabric_preset=params.get("fabric_preset"),
                layer_order=params.get("layer_order") or 0,
                context=context,
            )
            if arm_obj is not None:
                mod = created.modifiers.new("Armature", "ARMATURE")
                mod.object = arm_obj
                res["armature"] = arm_obj.name
        else:
            created, res = create_pattern_garment_obj(
                body_obj,
                name=params["name"],
                block=params["block"],
                armature_obj=arm_obj,
                fabric_preset=params["fabric_preset"],
                layer_order=params["layer_order"],
                ease_mm=params["ease_mm"],
                hem_offset_mm=params["hem_offset_mm"],
                pleat_count=params["pleat_count"],
                pleat_style=params.get("pleat_style", "AUTO"),
                pleat_depth_ratio=params.get("pleat_depth_ratio", 0.55),
                quad_density_cm=params["quad_density_cm"],
                open_front=params["open_front"],
                size_preset=params.get("size_preset", "AVATAR_FIT"),
                collection=None,
                link_to_collection=False,
                track_id=context.track_id,
            )
    except OverflowError as err:
        raise RefusalError("garment_pattern_create: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("garment_pattern_create: %s" % err, code="VALIDATION") from err

    alias_raw = params["alias"]
    context.add_object(created, alias_raw)
    alias = ("$" + alias_raw) if alias_raw else None
    committed = name_created(context, created, params["name"], alias, bpy.data.objects.get)
    if committed != params["name"]:
        raise RefusalError("garment_pattern_create NAME_TAKEN: another object is named %r" % params["name"][:64], code="VALIDATION")
    _update_stage(context)
    res.pop("object", None)
    res["name"] = committed
    return _readback(created, operation, created=True, alias=alias, object=committed, **res)


def apply_garment_sew_drape(context, obj, operation):
    """Staged kernel for ``garment_sew_drape`` (supports simultaneous multi-layer drape)."""
    params = operation["parameters"]
    _mesh(context, obj, max_vertices=MAX_GARMENT_VERTS)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "garment_sew_drape target")

    body_obj = context.resolve(params["body_object"])
    _mesh(context, body_obj, readonly=True, max_vertices=MAX_BODY_VERTS)
    arm_obj = _resolve_armature(context, params, body_obj, "garment_sew_drape")

    extra_objs = []
    for ref in params["garments"]:
        g_obj = context.resolve(ref)
        _mesh(context, g_obj, max_vertices=MAX_GARMENT_VERTS)
        _require_private_keys(context, g_obj)
        _check_not_linked(g_obj, "garment_sew_drape garment")
        extra_objs.append(g_obj)

    try:
        res = sew_and_drape_garment(
            obj, body_obj,
            stacked_garments=extra_objs,
            armature_obj=arm_obj,
            fabric_preset=params["fabric_preset"],
            layer_order=params["layer_order"],
            layer_gap_mm=params["layer_gap_mm"],
            sim_steps=params["sim_steps"],
            seam_stiffness=params["seam_stiffness"],
            variant_seed=params["variant_seed"],
            self_collision=params["self_collision"],
            transfer_weights=params["transfer_weights"],
            weight_smooth_iters=params["weight_smooth_iters"],
            tag_spring_chains=params["tag_spring_chains"],
        )
    except OverflowError as err:
        raise RefusalError("garment_sew_drape: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("garment_sew_drape: %s" % err, code="VALIDATION") from err

    _update_stage(context)
    writes = {}
    for ref, g_obj in zip(params["garments"], extra_objs):
        _modifier_bound(context, g_obj, prospective=True)
        if not ref.startswith("$"):
            writes[ref] = ["object", "mesh", "modifiers", "vertex_groups", "kind:garment_sew_drape"]
    _modifier_bound(context, obj, prospective=True)
    extra = {"writes": writes} if writes else {}
    return _readback(obj, operation, **extra, **res)


def apply_garment_quad_finalize(context, obj, operation):
    """Staged kernel for ``garment_quad_finalize``."""
    params = operation["parameters"]
    _mesh(context, obj, max_vertices=MAX_GARMENT_VERTS)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "garment_quad_finalize target")
    body_obj = context.resolve(params["body_object"])
    _mesh(context, body_obj, readonly=True, max_vertices=MAX_BODY_VERTS)

    try:
        res = finalize_garment_quads(
            obj, body_obj,
            clean_fold_strength=params["clean_fold_strength"],
            clean_fold_iters=params["clean_fold_iters"],
            weld_seams=params["weld_seams"],
            metric_uvs=params["metric_uvs"],
            proxy_normal_blend=params["proxy_normal_blend"],
            recompute_seam_ao=params["recompute_seam_ao"],
        )
    except OverflowError as err:
        raise RefusalError("garment_quad_finalize: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("garment_quad_finalize: %s" % err, code="VALIDATION") from err

    _update_stage(context)
    return _readback(obj, operation, **res)


def apply_garment_trim_shade(context, obj, operation):
    """Staged kernel for ``garment_trim_shade``."""
    params = operation["parameters"]
    _mesh(context, obj, max_vertices=MAX_GARMENT_VERTS)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "garment_trim_shade target")

    try:
        res = apply_garment_trim_and_shade(
            obj,
            fabric_preset=params["fabric_preset"],
            base_color=params["base_color"],
            shadow_color=params["shadow_color"],
            rim_strength=params["rim_strength"],
            rolled_hem_mm=params["rolled_hem_mm"],
            seam_piping_mm=params["seam_piping_mm"],
            add_collar=params["add_collar"],
            add_hardware=params["add_hardware"],
            outline_mm=params["outline_mm"],
            bake_seam_ao=params["bake_seam_ao"],
            material_name=params["material_name"],
            context=context,
        )
        if str(params.get("costume_trim") or "NONE").upper() != "NONE":
            from .studios.parametric_character.costume_trims import add_costume_trim_to_host
            created_trims, t_res = add_costume_trim_to_host(
                obj, context.scene,
                trim_kind=params["costume_trim"],
                trim_zone=params.get("costume_trim_zone", "CHEST_CENTER"),
                trim_scale=params.get("costume_trim_scale", 1.0),
                trim_color=params.get("costume_trim_color", [0.90, 0.24, 0.52, 1.0]),
                mirror_x=bool(params.get("costume_trim_mirror_x", True)),
                context=context,
            )
            c_names = []
            for t_o in created_trims:
                context.add_object(t_o, None)
                c_names.append(name_created(context, t_o, t_o.name, None, bpy.data.objects.get, requested=False))
            t_res["created_trims"] = c_names
            res["costume_trim"] = t_res
    except OverflowError as err:
        raise RefusalError("garment_trim_shade: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("garment_trim_shade: %s" % err, code="VALIDATION") from err

    _update_stage(context)
    _modifier_bound(context, obj, prospective=True)
    return _readback(obj, operation, **res)


def apply_garment_stylized_folds(context, obj, operation):
    """Staged kernel for ``garment_stylized_folds`` (poly fold sketch-cut or physics planar finish)."""
    params = operation["parameters"]
    _mesh(context, obj)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "garment_stylized_folds target")

    body_obj = None
    if params["body_object"] is not None:
        body_obj = context.resolve(params["body_object"])
        _mesh(context, body_obj, readonly=True)

    try:
        res = apply_stylized_folds(
            obj,
            mode=params["mode"],
            body_obj=body_obj,
            strokes=params["strokes"],
            mirror_x=params["mirror_x"],
            peak_offset_mm=params["peak_offset_mm"],
            valley_offset_mm=params["valley_offset_mm"],
            bevel_width_mm=params["bevel_width_mm"],
            bevel_segments=params["bevel_segments"],
            crease_angle_deg=params["crease_angle_deg"],
            min_clearance_mm=params["min_clearance_mm"],
            weighted_normal_weight=params["weighted_normal_weight"],
            weighted_normal_thresh=params["weighted_normal_thresh"],
            keep_sharp=params["keep_sharp"],
            viewport_levels=params["viewport_levels"],
            render_levels=params["render_levels"],
            bake_game_normals=params["bake_game_normals"],
            apply_subdiv_for_game=params["apply_subdiv_for_game"],
            scene=context.scene,
            view_layer=context.scene.view_layers[0] if context.scene.view_layers else None,
        )
    except OverflowError as err:
        raise RefusalError("garment_stylized_folds: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("garment_stylized_folds: %s" % err, code="VALIDATION") from err

    _update_stage(context)
    _modifier_bound(context, obj, prospective=True)
    return _readback(obj, operation, **res)


def apply_wrinkle_tension_maps(context, obj, operation):
    """Staged transactional kernel for ``wrinkle_tension_maps`` (zero disk I/O; tracked images & nodes)."""
    params = operation["parameters"]
    _mesh(context, obj)
    _check_not_linked(obj, "wrinkle_tension_maps target")

    body_obj = None
    if params["body_object"] is not None:
        body_obj = context.resolve(params["body_object"])
        _mesh(context, body_obj, readonly=True)
    arm_obj = None
    if params["armature"] is not None:
        arm_obj = context.resolve(params["armature"])
        if arm_obj.type != "ARMATURE":
            raise RefusalError("wrinkle_tension_maps armature must resolve to an ARMATURE object", code="VALIDATION")

    sig_params = inspect.signature(run_wrinkle_pipeline).parameters
    extra_kw = {}
    if body_obj is not None:
        if "body_obj" in sig_params:
            extra_kw["body_obj"] = body_obj
        elif "body_object" in sig_params:
            extra_kw["body_object"] = body_obj
    if arm_obj is not None:
        if "armature_obj" in sig_params:
            extra_kw["armature_obj"] = arm_obj
        elif "armature" in sig_params:
            extra_kw["armature"] = arm_obj

    try:
        res = run_wrinkle_pipeline(
            obj,
            operation=params["operation"],
            target_mode=params["target_mode"],
            resolution=params["resolution"],
            tension_sensitivity=params["tension_sensitivity"],
            compress_normal_strength=params["compress_normal_strength"],
            stretch_normal_strength=params["stretch_normal_strength"],
            wrinkle_ao_strength=params["wrinkle_ao_strength"],
            sim_steps=params["sim_steps"],
            fabric_preset=params["fabric_preset"],
            compress_shape_key=params["compress_shape_key"],
            stretch_shape_key=params["stretch_shape_key"],
            compress_frame=params["compress_frame"],
            stretch_frame=params["stretch_frame"],
            region_gains=params["region_gains"],
            pack_images=params["pack_images"],
            context=context,
            track_id=context.track_id,
            scene=context.scene,
            view_layer=context.scene.view_layers[0] if context.scene.view_layers else None,
            defer_modifier_to_commit=True,
            **extra_kw,
        )
    except OverflowError as err:
        raise RefusalError("wrinkle_tension_maps: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("wrinkle_tension_maps: %s" % err, code="VALIDATION") from err

    unused_refs = []
    if body_obj is not None and not any(k in extra_kw for k in ("body_obj", "body_object")):
        unused_refs.append("body_object")
    if arm_obj is not None and not any(k in extra_kw for k in ("armature_obj", "armature")):
        unused_refs.append("armature")
    if unused_refs:
        res.setdefault("warnings", []).append(
            "Ignored unused reference parameter(s) in current wrinkle pipeline: %s" % ", ".join(unused_refs)
        )

    if params["operation"] in ("INSTALL_TENSION", "FULL_PIPELINE"):
        context.extras.setdefault("v250_wrinkle_tension_modifiers", []).append(
            (operation["target"], float(params["tension_sensitivity"]))
        )
    _update_stage(context)
    _modifier_bound(context, obj, prospective=True)
    return _readback(obj, operation, **res)


def commit_staged_wrinkle_modifiers(stage, live_scene, undo_journal):
    """Install staged live ``Angelo_Wrinkle_Tension`` Geometry Nodes modifiers onto committed objects."""
    from .wrinkle_maps_spec import WRINKLE_MOD_NAME
    from .wrinkle_tension_engine import install_tension_geonodes_modifier

    entries = stage.extras.get("v250_wrinkle_tension_modifiers") or ()
    originals = getattr(stage, "originals", {})
    aliases = getattr(stage.context, "aliases", {})
    for target_handle, sensitivity in entries:
        live_obj = originals.get(target_handle) or aliases.get(target_handle)
        if live_obj is None or live_obj.type != "MESH":
            continue
        prev_ng = live_obj.modifiers[WRINKLE_MOD_NAME].node_group if WRINKLE_MOD_NAME in live_obj.modifiers else None
        _mod, new_ng, _cnt = install_tension_geonodes_modifier(live_obj, sensitivity=sensitivity)

        def _rollback(target=live_obj, old_ng=prev_ng, created_ng=new_ng):
            m = target.modifiers.get(WRINKLE_MOD_NAME)
            if old_ng is not None:
                if m is None:
                    m = target.modifiers.new(WRINKLE_MOD_NAME, "NODES")
                m.node_group = old_ng
            elif m is not None:
                target.modifiers.remove(m)
            if created_ng is not None and created_ng.users == 0:
                bpy.data.node_groups.remove(created_ng)

        undo_journal.append(_rollback)
