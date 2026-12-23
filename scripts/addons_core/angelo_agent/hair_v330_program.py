# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged scene-program kernels for Angelo v3.3.0 Hair Studio verbs."""

import bpy

from . import (
    hair_hm_ops as hmops,
    hair_optimize_math as omath,
    hair_refit_ops as rfops,
    hair_rig_ops as rops,
    hair_strand_ops as sops,
    hair_strip_uv_ops as uvops,
    hair_texture_v2_ops as t2ops,
)
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .program_names import current_name, name_created
from .refusal_codes import RefusalError


def _opt_ref(context, ref):
    if not ref:
        return None
    return context.resolve(ref)


def _register_new_staged_object(context, new_obj):
    if new_obj.data is not None:
        context.track_id(new_obj.data)
    context.track_id(new_obj)
    if context.collection.objects.get(new_obj.name) != new_obj:
        context.collection.objects.link(new_obj)
    context.topology_versions[new_obj] = 0
    context.assert_staged(new_obj)
    return name_created(context, new_obj, new_obj.name, None, bpy.data.objects.get, requested=False)


def apply_hair_v330_op(context, obj, operation):
    """Dispatch any of the 8 v3.3.0 object-targeted hair verbs inside ``StagedActionContext``."""
    kind = operation["kind"]
    p = operation["parameters"]
    _mesh(context, obj, readonly=(kind == "hair_analyze_strands"))
    _update_stage(context)

    try:
        if kind == "hair_analyze_strands":
            head = _opt_ref(context, p.get("head_object"))
            analysis, _v, _f, _uv = sops.analyze_hair_object(obj, head_obj=head, world_space=True, uv_name=p.get("uv_name") or None)
            rhythm = omath.audit_hair_rhythm(analysis)
            return _readback(obj, operation, analysis=analysis.to_receipt(), rhythm=rhythm)

        if kind == "hair_strip_uv":
            head = _opt_ref(context, p.get("head_object"))
            receipt = uvops.run_hair_strip_uv(
                obj, head_obj=head, mode=p["mode"], uv_name=p["uv_name"],
                arc_length_weight=p["arc_length_weight"], padding_px=p["padding_px"],
                resolution=p["resolution"], flip_v=p["flip_v"],
                separate_accessories=p["separate_accessories"], mark_seams=p["mark_seams"],
                activate_uv=p["activate_uv"],
            )
            _update_stage(context)
            return _readback(obj, operation, **receipt)

        if kind == "hair_optimize_strands":
            head = _opt_ref(context, p.get("head_object"))
            out_obj, receipt = uvops.run_hair_optimize(
                context, obj, head_obj=head,
                target_tris=p.get("target_tris"), reduction_ratio=p["reduction_ratio"],
                max_centerline_err_frac=p["max_centerline_err_frac"],
                max_angle_deg=p["max_angle_deg"], duplicate=p["duplicate"],
            )
            if out_obj != obj:
                _register_new_staged_object(context, out_obj)
            _update_stage(context)
            return _readback(out_obj, operation, **receipt)

        if kind == "hair_rhythm_vary":
            head = _opt_ref(context, p.get("head_object"))
            receipt = uvops.run_hair_rhythm(
                obj, head_obj=head, width_var=p["width_var"],
                bend_var=p["bend_var"], splay_var=p["splay_var"], seed=p["seed"],
            )
            _update_stage(context)
            return _readback(obj, operation, **receipt)

        if kind == "hair_texture_studio":
            op = p["operation"]
            if op == "SWITCH_COLORWAY":
                receipt = t2ops.run_hair_colorway_switch(
                    obj, slot_index=p["slot_index"], colorway=p["colorway"], stage=context,
                )
            elif op == "BATCH_EXPORT":
                raise RefusalError(
                    "hair_texture_studio BATCH_EXPORT writes PNG files outside the transactional stage; "
                    "invoke bpy.ops.angelo.hair_colorway_batch_export directly after committing the texture bake",
                    code="UNSUPPORTED",
                )
            else:
                head = _opt_ref(context, p.get("head_object"))
                receipt = t2ops.run_hair_texture_studio(
                    obj, head_obj=head, slot_index=p["slot_index"], resolution=p["resolution"],
                    colorway=p["colorway"], adapter=p["adapter"], seed=p["seed"],
                    coarse_freq=p["coarse_freq"], fine_freq=p["fine_freq"],
                    contrast=p["contrast"], edge_ink=p["edge_ink"], relief=p["relief"],
                    ao_samples=p["ao_samples"], shadow_floor=p["shadow_floor"],
                    crown_darken=p["crown_darken"], blush_strength=p["blush_strength"],
                    angel_band_v=p["angel_band_v"], angel_band_width=p["angel_band_width"],
                    base_sheen=p["base_sheen"], uv_name=(p.get("uv_name") or ""), stage=context,
                )
            _update_stage(context)
            return _readback(obj, operation, **receipt)

        if kind == "hair_physics_rig":
            op = p["operation"]
            if op in ("TEST_SWAY", "RESTORE_SWAY"):
                arm = _opt_ref(context, p.get("target_armature"))
                if arm is None:
                    arm = next((m.object for m in obj.modifiers if m.type == "ARMATURE" and m.object and m.object in context.owned_ids), None)
                receipt = rops.run_hair_sway_test(
                    context, arm, motion=p["motion"], frames=p["frames"],
                    restore=(op == "RESTORE_SWAY"),
                )
                return _readback(obj, operation, **receipt)
            head = _opt_ref(context, p.get("head_object"))
            arm = _opt_ref(context, p.get("target_armature"))
            out_arm, receipt = rops.run_hair_physics_rig(
                context, obj, head_obj=head, target_armature=arm,
                head_bone=(p.get("head_bone") or ""), bone_budget=p["bone_budget"],
                max_bones_per_chain=p["max_bones_per_chain"],
                root_pin_v=p["root_pin_v"], smooth_iters=p["smooth_iters"],
                allow_auto_discover_armature=False,
            )
            if receipt.get("created_armature"):
                _register_new_staged_object(context, out_arm)
            _update_stage(context)
            return _readback(obj, operation, **receipt)

        if kind == "hair_refit_avatar":
            target_head = _opt_ref(context, p["target_head"])
            source_head = _opt_ref(context, p.get("source_head"))
            target_head_label = current_name(context.extras, p["target_head"], target_head)
            # Never mutate an unowned live armature during staged APPLY refit; refuse explicitly!
            allow_arm = bool(p["refit_armature"])
            if allow_arm and str(p["mode"]).upper() == "APPLY":
                mod_arm = next((m.object for m in obj.modifiers if m.type == "ARMATURE" and m.object), None)
                if mod_arm is not None and mod_arm not in context.owned_ids:
                    raise RefusalError(
                        f"hair_refit_avatar APPLY with refit_armature=True cannot mutate unowned live armature "
                        f"'{mod_arm.name}'; use mode='SHAPE_KEY', pass refit_armature=False, or rig inside the same program",
                        code="VALIDATION",
                    )
            receipt = rfops.run_hair_refit_avatar(
                context, obj, target_head, source_head=source_head,
                mode=p["mode"], clearance_mm=p["clearance_mm"],
                preserve_thickness=p["preserve_thickness"], refit_armature=allow_arm,
                target_head_name=target_head_label,
            )
            _update_stage(context)
            return _readback(obj, operation, **receipt)

        if kind == "hair_custom_shapekeys":
            head = _opt_ref(context, p.get("head_object"))
            receipt = rfops.run_hair_custom_shapekeys(
                obj, head_obj=head, keys=(p.get("keys") or None), intensity=p["intensity"],
            )
            _update_stage(context)
            return _readback(obj, operation, **receipt)

        if kind == "hair_hm_studio":
            op = p["operation"]
            head = _opt_ref(context, p.get("head_object"))
            ltarget = _opt_ref(context, p.get("light_target"))
            if op == "COMPUTE_NORMALS":
                receipt = hmops.run_hair_hm_normals(
                    obj, head_obj=head, mode=p["normal_mode"], dome_mix=p["dome_mix"],
                    strand_smooth=p["strand_smooth"], tip_preserve=p["tip_preserve"],
                )
            elif op == "FIX_STRAND_NORMALS":
                receipt = hmops.run_hair_hm_fix_strands(
                    obj, head_obj=head, strand_ids=(p.get("strand_ids") or None),
                    action=p["fix_action"], strength=p["fix_strength"],
                )
            elif op in ("UPDATE_RING", "ADD_RING_LAYER", "SELECT_RING_LAYER", "REMOVE_RING_LAYER"):
                ring_act = {
                    "UPDATE_RING": "UPDATE", "ADD_RING_LAYER": "ADD",
                    "SELECT_RING_LAYER": "SELECT", "REMOVE_RING_LAYER": "REMOVE",
                }[op]
                patch = {}
                for pk, rk in (
                    ("ring_shape", "shape"), ("ring_blend", "blend"), ("ring_visible", "visible"),
                    ("band_v", "band_v"), ("thickness", "thickness"), ("wave", "wave"),
                    ("round_angle", "round_angle"), ("jagged", "jagged"), ("sections", "sections"),
                    ("top_length", "top_length"), ("bottom_length", "bottom_length"),
                    ("sharpness", "sharpness"), ("fade_top", "fade_top"), ("fade_bottom", "fade_bottom"),
                    ("tip_taper", "tip_taper"), ("intensity", "intensity"),
                    ("light_follow", "light_follow"), ("ring_color", "color"),
                ):
                    if p.get(pk) is not None:
                        patch[rk] = p[pk]
                hm_patch = {
                    "shadow_threshold": p["shadow_threshold"],
                    "shadow_softness": p["shadow_softness"],
                    "hm_influence": p["hm_influence"],
                }
                for ck in ("base_color", "shadow_color", "rim_color"):
                    if p.get(ck) is not None:
                        hm_patch[ck] = p[ck]
                receipt = hmops.run_hair_hm_update_ring(
                    obj, slot_index=p["slot_index"], action=ring_act,
                    layer_name=(p.get("ring_layer") or ""), preset=p["ring_preset"],
                    patch=(patch or None), hm_patch=hm_patch, stage=context,
                )
            elif op == "SET_LIGHT_GIZMO":
                receipt = hmops.run_hair_hm_set_light_gizmo(
                    context, obj, slot_index=p["slot_index"],
                    light_target=ltarget, light_dir=p.get("light_dir"), stage=context,
                )
                if receipt.get("created_gizmo") and receipt.get("light_gizmo"):
                    gobj = context.collection.objects.get(receipt["light_gizmo"])
                    if gobj is not None:
                        _register_new_staged_object(context, gobj)
            else:  # GENERATE_ALL, GENERATE_HM_MAP, APPLY_HM_SHADER
                receipt = hmops.run_hair_hm_generate_all(
                    context, obj, head_obj=head, light_target=ltarget,
                    slot_index=p["slot_index"], resolution=p["resolution"],
                    normal_mode=p["normal_mode"], dome_mix=p["dome_mix"],
                    strand_smooth=p["strand_smooth"], shader_mode=p["shader_mode"],
                    ring_preset=p["ring_preset"], base_color=p.get("base_color"),
                    shadow_color=p.get("shadow_color"), rim_color=p.get("rim_color"),
                    ring_color=p.get("ring_color"), shadow_threshold=p["shadow_threshold"],
                    shadow_softness=p["shadow_softness"], hm_influence=p["hm_influence"],
                    shadow_bias=p["shadow_bias"], crevice_strength=p["crevice_strength"],
                    edge_shadow=p["edge_shadow"], root_shadow=p["root_shadow"],
                    comb_freq=p["comb_freq"], seed=p["seed"], uv_name=(p.get("uv_name") or ""),
                    compute_normals=(op == "GENERATE_ALL"),
                    create_light_gizmo=bool(p["create_light_gizmo"]),
                    stage=context,
                )
                if receipt.get("created_gizmo") and receipt.get("light_gizmo"):
                    gobj = context.collection.objects.get(receipt["light_gizmo"])
                    if gobj is not None:
                        _register_new_staged_object(context, gobj)
            _update_stage(context)
            return _readback(obj, operation, **receipt)

    except (ValueError, RuntimeError) as err:
        raise RefusalError(str(err), code="VALIDATION") from err

    return None
