# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged typed scene-program kernels for profile-free avatar clothing refit.

Runs strictly on disposable staged IDs owned by ``StagedActionContext``. Every deliberate refusal
raises ``RefusalError(message, code=...)`` (never unclassified plain exceptions).
"""

import re

from .action_budget import _modifier_bound, _update_stage
from .action_context import _mesh, _readback
from .cloth_refit_clipping import detect_and_fix_clipping
from .cloth_refit_export import export_garment_setup
from .cloth_refit_ops import run_avatar_refit
from .cloth_refit_spec import (
    MAX_BODY_VERTS,
    MAX_GARMENT_VERTS,
    cloth_refit_writes_body,
    mask_group_name,
    mask_modifier_name,
    refit_shape_key_name,
    toggle_property_name,
)
from .cloth_refit_weights import find_body_armature
from .refusal_codes import RefusalError
from .shape_key_ops import _require_private_keys, _stage_identity_map


def _check_not_linked_or_override(obj, label):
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


_STAGED_COPY_PREFIX_RE = re.compile(r"__angelo_copy_[0-9a-fA-F]+_")


def clean_staged_receipt(value, staged_to_live=None):
    """Strip internal ``__angelo_copy_<hex>_`` stage prefixes and restore live object names in receipts."""
    if isinstance(value, str):
        if staged_to_live and value in staged_to_live:
            return staged_to_live[value]
        return _STAGED_COPY_PREFIX_RE.sub("", value)
    if isinstance(value, dict):
        return {k: clean_staged_receipt(v, staged_to_live) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_staged_receipt(v, staged_to_live) for v in value]
    if isinstance(value, tuple):
        return tuple(clean_staged_receipt(v, staged_to_live) for v in value)
    return value


def _stage_name_map(context, pairs):
    mapping = {}
    for ref, obj in pairs:
        if obj is not None:
            mapping[obj.name] = _live_name(context, ref, obj)
    return mapping


def _live_name(context, ref, fallback_obj):
    if not ref:
        return _STAGED_COPY_PREFIX_RE.sub("", fallback_obj.name)
    raw = context.extras.get("live_names", {}).get(ref, fallback_obj.name)
    return _STAGED_COPY_PREFIX_RE.sub("", raw)


def apply_cloth_refit_avatar(context, obj, operation):
    """Staged kernel for ``cloth_refit_avatar``: profile-free align + XPBD collision + weight repaint."""
    params = operation["parameters"]
    _mesh(context, obj, max_vertices=MAX_GARMENT_VERTS)
    _require_private_keys(context, obj)
    _check_not_linked_or_override(obj, "cloth_refit_avatar target")

    body_obj = context.resolve(params["body_object"])
    _mesh(context, body_obj, readonly=True, max_vertices=MAX_BODY_VERTS)
    src_body = None
    if params["source_body"] is not None:
        src_body = context.resolve(params["source_body"])
        _mesh(context, src_body, readonly=True, max_vertices=MAX_BODY_VERTS)
    arm_obj = _resolve_armature(context, params, body_obj, "cloth_refit_avatar")

    if len(obj.data.vertices) > MAX_GARMENT_VERTS:
        raise RefusalError("cloth_refit_avatar garment exceeds %d vertex budget" % MAX_GARMENT_VERTS, code="LIMIT_EXCEEDED")
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise RefusalError("cloth_refit_avatar body_object exceeds %d vertex budget" % MAX_BODY_VERTS, code="LIMIT_EXCEEDED")
    if len(obj.data.vertices) < 3 or len(body_obj.data.vertices) < 4 or len(body_obj.data.polygons) == 0:
        raise RefusalError("cloth_refit_avatar requires valid garment and body mesh geometry with faces", code="VALIDATION")

    live_body = _live_name(context, params["body_object"], body_obj)
    try:
        res = run_avatar_refit(
            obj, body_obj,
            source_body=src_body, armature_obj=arm_obj,
            align_mode=params["align_mode"],
            match_rest_pose=params["match_rest_pose"],
            clearance_mm=params["clearance_mm"],
            ease_mm=params["ease_mm"],
            hem_offset_mm=params["hem_offset_mm"],
            stiffness=params["stiffness"],
            bend_stiffness=params["bend_stiffness"],
            sim_steps=params["sim_steps"],
            pin_groups=params["pin_groups"],
            fabric_preset=params["fabric_preset"],
            variant_seed=params["variant_seed"],
            transfer_weights=params["transfer_weights"],
            weight_transfer_mode=params["weight_transfer_mode"],
            weight_smooth_iters=params["weight_smooth_iters"],
            inpaint_mode=params.get("inpaint_mode", "POINT"),
            anatomy_guard=params.get("anatomy_guard", "AUTO"),
            transfer_mask=params.get("transfer_mask") or "",
            inpaint_mask=params.get("inpaint_mask") or "",
            invert_transfer_mask=bool(params.get("invert_transfer_mask", False)),
            invert_inpaint_mask=bool(params.get("invert_inpaint_mask", False)),
            inpaint_threshold=params.get("inpaint_threshold", 0.5),
            max_distance=params.get("max_distance"),
            max_normal_angle=params.get("max_normal_angle", 60.0),
            smooth_strength=params.get("smooth_strength", 0.25),
            preserve_rigid_islands=params["preserve_rigid_islands"],
            max_bone_influences=params["max_bone_influences"],
            tag_spring_chains=params["tag_spring_chains"],
            store_as_shape_key=params["store_as_shape_key"],
            shape_key_name=params["shape_key_name"],
            avatar_label=live_body,
            depsgraph=context.view_layer.depsgraph,
            identity_map=_stage_identity_map(context),
            stage_context=context,
        )
    except OverflowError as err:
        raise RefusalError("cloth_refit_avatar: %s" % err, code="LIMIT_EXCEEDED") from err
    except (ValueError, RuntimeError) as err:
        raise RefusalError("cloth_refit_avatar: %s" % err, code="VALIDATION") from err

    _update_stage(context)
    _modifier_bound(context, obj, prospective=True)
    name_map = _stage_name_map(context, [
        (operation["target"], obj), (params["body_object"], body_obj),
        (params.get("source_body"), src_body), (params.get("armature"), arm_obj),
    ])
    return _readback(obj, operation, **clean_staged_receipt(res, name_map))


def apply_cloth_refit_clipping_fix(context, obj, operation):
    """Staged kernel for ``cloth_refit_clipping_fix``: multi-pose clipping scan & automatic repair."""
    params = operation["parameters"]
    scan_only = bool(params.get("scan_only", False))
    _mesh(context, obj, readonly=scan_only, max_vertices=MAX_GARMENT_VERTS)
    if not scan_only:
        _require_private_keys(context, obj)
        _check_not_linked_or_override(obj, "cloth_refit_clipping_fix target")

    writes_body = cloth_refit_writes_body("cloth_refit_clipping_fix", params)
    body_obj = context.resolve(params["body_object"])
    _mesh(context, body_obj, readonly=(not writes_body), max_vertices=MAX_BODY_VERTS)
    if writes_body:
        _check_not_linked_or_override(body_obj, "cloth_refit_clipping_fix body_object")
    arm_obj = _resolve_armature(context, params, body_obj, "cloth_refit_clipping_fix")

    # L2-07: never pose a live, borrowed, or linked armature pre-commit!
    if arm_obj is not None:
        _check_not_linked_or_override(arm_obj, "cloth_refit_clipping_fix armature")
        if arm_obj not in context.owned_ids:
            live_arm = _STAGED_COPY_PREFIX_RE.sub("", arm_obj.name)
            raise RefusalError(
                "cloth_refit_clipping_fix cannot pose an undeclared or borrowed armature: "
                "pass parameters['armature']=%r explicitly so the stage can pose an owned copy" % live_arm,
                code="UNSUPPORTED",
            )

    if len(obj.data.vertices) > MAX_GARMENT_VERTS:
        raise RefusalError("cloth_refit_clipping_fix garment exceeds %d vertex budget" % MAX_GARMENT_VERTS, code="LIMIT_EXCEEDED")
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise RefusalError("cloth_refit_clipping_fix body_object exceeds %d vertex budget" % MAX_BODY_VERTS, code="LIMIT_EXCEEDED")
    if len(obj.data.vertices) < 3 or len(body_obj.data.vertices) < 4 or len(body_obj.data.polygons) == 0:
        raise RefusalError("cloth_refit_clipping_fix requires valid garment and body mesh geometry with faces", code="VALIDATION")

    live_garment = _live_name(context, operation["target"], obj)
    eff_mask_grp = mask_group_name(live_garment, params["mask_group"])
    eff_mask_mod = mask_modifier_name(None, garment_name=live_garment)

    try:
        res = detect_and_fix_clipping(
            context.scene, context.view_layer, body_obj, obj, arm_obj,
            pose_profile=params["pose_profile"],
            frame_start=params["frame_start"],
            frame_end=params["frame_end"],
            frame_step=params["frame_step"],
            fix_mode=params["fix_mode"],
            clearance_mm=params["clearance_mm"],
            max_iterations=params["max_iterations"],
            create_corrective_keys=params["create_corrective_keys"],
            mask_covered_body=params["mask_covered_body"],
            mask_group=eff_mask_grp,
            mask_modifier=eff_mask_mod,
            preserve_rigid_islands=params["preserve_rigid_islands"],
            scan_only=scan_only,
            stage_context=context,
        )
    except OverflowError as err:
        raise RefusalError("cloth_refit_clipping_fix: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("cloth_refit_clipping_fix: %s" % err, code="VALIDATION") from err

    _update_stage(context)
    writes = {}
    body_ref = params["body_object"]
    if writes_body and not body_ref.startswith("$") and res.get("masked_body_vertices", 0) > 0:
        _modifier_bound(context, body_obj, prospective=True)
        writes[body_ref] = ["object", "mesh", "modifiers", "vertex_groups", "kind:cloth_refit_clipping_fix"]
    extra = {"writes": writes} if writes else {}
    name_map = _stage_name_map(context, [
        (operation["target"], obj), (params["body_object"], body_obj), (params.get("armature"), arm_obj),
    ])
    return _readback(obj, operation, **extra, **clean_staged_receipt(res, name_map))


def apply_cloth_refit_export_toggle(context, obj, operation):
    """Staged kernel for ``cloth_refit_export_toggle``: Shape Key export + body sync + toggle setup."""
    params = operation["parameters"]
    _mesh(context, obj, max_vertices=MAX_GARMENT_VERTS)
    _require_private_keys(context, obj)
    _check_not_linked_or_override(obj, "cloth_refit_export_toggle target")

    mode = params["export_mode"]
    writes_body = cloth_refit_writes_body("cloth_refit_export_toggle", params)
    body_obj = context.resolve(params["body_object"])
    _mesh(context, body_obj, readonly=(not writes_body), max_vertices=MAX_BODY_VERTS)
    if writes_body:
        _check_not_linked_or_override(body_obj, "cloth_refit_export_toggle body_object")
    arm_obj = None
    if params["armature"] is not None:
        arm_obj = context.resolve(params["armature"])
        if arm_obj.type != "ARMATURE":
            raise RefusalError("cloth_refit_export_toggle armature must resolve to an ARMATURE object", code="VALIDATION")
        if mode in ("TOGGLE", "BOTH"):
            _check_not_linked_or_override(arm_obj, "cloth_refit_export_toggle armature")

    live_garment = _live_name(context, operation["target"], obj)
    live_body = _live_name(context, params["body_object"], body_obj)
    try:
        eff_sk_name = refit_shape_key_name(live_body, params["shape_key_name"], original_key=(mode == "ORIGINAL_KEY"))
    except ValueError as err:
        raise RefusalError("cloth_refit_export_toggle: %s" % err, code="VALIDATION") from err
    eff_tog_prop = toggle_property_name(live_garment, params["toggle_property"])
    eff_mask_grp = mask_group_name(live_garment, params["mask_group"])
    eff_mask_mod = mask_modifier_name(params["mask_modifier"], garment_name=live_garment)

    try:
        res = export_garment_setup(
            obj, body_obj, arm_obj,
            export_mode=mode,
            shape_key_name=eff_sk_name,
            sync_body_shape_keys=params["sync_body_shape_keys"],
            toggle_property=eff_tog_prop,
            default_visible=params["default_visible"],
            mask_covered_body=params["mask_covered_body"],
            mask_group=eff_mask_grp,
            mask_modifier=eff_mask_mod,
            auto_detect_armature=(params["armature"] is not None),
            depsgraph=context.view_layer.depsgraph,
            identity_map=_stage_identity_map(context),
            stage_context=context,
        )
    except OverflowError as err:
        raise RefusalError("cloth_refit_export_toggle: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("cloth_refit_export_toggle: %s" % err, code="VALIDATION") from err

    writes = {}
    if mode in ("TOGGLE", "BOTH"):
        ctrl_ref = params["armature"] if arm_obj is not None else params["body_object"]
        ctrl_obj = arm_obj if arm_obj is not None else body_obj
        context.extras.setdefault("cloth_refit_toggles", []).append({
            "controller_ref": ctrl_ref,
            "controller_uid": int(ctrl_obj.session_uid),
            "garment_ref": operation["target"],
            "garment_uid": int(obj.session_uid),
            "body_ref": params["body_object"],
            "body_uid": int(body_obj.session_uid),
            "toggle_prop": eff_tog_prop,
            "default_visible": bool(params["default_visible"]),
            "mask_covered_body": bool(params["mask_covered_body"]),
            "mask_group": eff_mask_grp,
            "mask_modifier": eff_mask_mod,
        })
        body_ref = params["body_object"]
        if not body_ref.startswith("$"):
            _modifier_bound(context, body_obj, prospective=True)
            writes[body_ref] = ["object", "mesh", "modifiers", "vertex_groups", "kind:cloth_refit_export_toggle"]
        arm_ref = params.get("armature")
        if arm_ref and not arm_ref.startswith("$"):
            writes[arm_ref] = ["object", "kind:cloth_refit_export_toggle"]
        res["controller"] = _live_name(context, ctrl_ref, ctrl_obj) if ctrl_ref else ctrl_obj.name

    _update_stage(context)
    extra = {"writes": writes} if writes else {}
    name_map = _stage_name_map(context, [
        (operation["target"], obj), (params["body_object"], body_obj), (params.get("armature"), arm_obj),
    ])
    return _readback(obj, operation, **extra, **clean_staged_receipt(res, name_map))
