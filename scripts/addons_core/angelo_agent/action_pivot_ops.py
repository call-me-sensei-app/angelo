# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native kernels for ``TEMP_PIVOT``, ``MULTI_PIVOT_*``, and ``PIVOT_BANK_*``."""

from . import (
    animator_pivot_apply as papply,
    animator_pivot_bank as pbank,
    animator_pivot_math as pmath,
    animator_pivot_session as psess,
    animator_pivot_xform as px,
)
from .animator_staged_ops import _guard_private_action, _guard_private_armature_data, _live_object_name
from .refusal_codes import RefusalError


def apply_pivot_motion_op(context, obj, operation):
    """Dispatch ``TEMP_PIVOT``, ``MULTI_PIVOT_*``, or ``PIVOT_BANK_*`` on a staged target."""
    params = operation["parameters"]
    op = str(params["operation"]).upper()
    live_name = _live_object_name(context, operation["target"], obj)
    bname = (params.get("bone_name") or "").strip()
    fs = params.get("frame_start")
    fe = params.get("frame_end")

    if op == "MULTI_PIVOT_INSPECT":
        try:
            res = papply.inspect_multi_pivot(context.scene, obj, bone_name=bname, view_layer=context.view_layer)
        except RefusalError:
            raise
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        res["target_object"] = live_name
        return {
            "kind": "anim_motion_tools",
            "operation": op,
            "target": operation["target"],
            "target_read_only": True,
            **res,
        }

    if op in ("PIVOT_BANK_SET", "PIVOT_BANK_PRESETS", "PIVOT_BANK_REMOVE"):
        _guard_private_armature_data(context, obj)
        try:
            if op == "PIVOT_BANK_PRESETS":
                res = pbank.auto_populate_contact_presets(
                    context.scene, obj, bone_name=bname, view_layer=context.view_layer,
                )
            elif op == "PIVOT_BANK_REMOVE":
                rm_name = str(params.get("pivot_name") or params.get("bank_name") or "").strip()
                if not rm_name:
                    if bool(params.get("clear_all", False)):
                        rm_name = "*"
                    else:
                        raise ValueError(
                            "PIVOT_BANK_REMOVE requires pivot_name/bank_name (or explicit clear_all=True / pivot_name='*')"
                        )
                res = pbank.remove_bank_pivot(obj, bone_name=bname, name=rm_name)
            else:
                p_name = str(params.get("pivot_name") or params.get("bank_name") or "").strip()
                if not p_name:
                    raise ValueError("PIVOT_BANK_SET requires pivot_name or bank_name")
                existing_piv = pbank.find_bank_pivot(obj, p_name, bone_name=bname)
                raw_axes = params.get("axes_local_deg")
                if raw_axes is None and params.get("delta_rotation_deg") is not None:
                    raw_axes = params.get("delta_rotation_deg")
                raw_kind = params.get("pivot_kind")
                p_space = str(params.get("pivot_space") or "WORLD").upper()
                if params.get("pivot_xyz") is None and existing_piv is not None:
                    if raw_axes is None and not raw_kind:
                        res = pbank.set_active_bank_pivot(obj, bone_name=bname, name=p_name)
                    else:
                        res = pbank.upsert_bank_pivot(
                            context.scene, obj, bone_name=bname, name=p_name,
                            at_local=existing_piv["at_local"],
                            axes_local_deg=raw_axes if raw_axes is not None else existing_piv.get("axes_local_deg", (0.0, 0.0, 0.0)),
                            kind=raw_kind or existing_piv.get("kind", "custom"),
                            provenance=existing_piv.get("provenance", "MANUAL"),
                            activate=True, view_layer=context.view_layer,
                        )
                else:
                    at_local = params.get("pivot_xyz") if p_space == "LOCAL" else None
                    at_world = params.get("pivot_xyz") if p_space != "LOCAL" else None
                    res = pbank.upsert_bank_pivot(
                        context.scene,
                        obj,
                        bone_name=bname,
                        name=p_name,
                        at_local=at_local,
                        at_world=at_world,
                        axes_local_deg=raw_axes if raw_axes is not None else (0.0, 0.0, 0.0),
                        kind=raw_kind or "custom",
                        provenance="MANUAL",
                        activate=True,
                        view_layer=context.view_layer,
                    )
        except RefusalError:
            raise
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        context.extras.setdefault("v250_space_switch_constraints", []).append({
            "kind": "pivot_bank_prop",
            "target_handle": operation["target"],
            "value": obj.get(pbank.BANK_PROP),
        })
        res["target_object"] = live_name
        return {"kind": "anim_motion_tools", "operation": op, "target": operation["target"], **res}

    if op == "PIVOT_BANK_ROTATE":
        _guard_private_armature_data(context, obj)
        _guard_private_action(context, obj, operation["target"])
        d_rot = params.get("delta_rotation_deg")
        if d_rot is None or max(abs(float(c)) for c in d_rot) <= 1e-6:
            raise RefusalError(
                "PIVOT_BANK_ROTATE requires a nonzero delta_rotation_deg [rx, ry, rz] in degrees",
                code="VALIDATION",
            )
        do_key = params.get("keyframe")
        if do_key is False:
            k_loc = False
            k_rot = False
        else:
            k_loc = bool(params.get("key_location", True))
            k_rot = bool(params.get("key_rotation", True))
        try:
            psess.assert_no_active_pivot_session(context.scene, target_obj=obj, bone_name=bname)
            res = pbank.rotate_around_active_pivot(
                context.scene,
                obj,
                d_rot,
                bone_name=bname,
                pivot_name=str(params.get("pivot_name") or params.get("bank_name") or ""),
                key_location=k_loc,
                key_rotation=k_rot,
                view_layer=context.view_layer,
            )
        except RefusalError:
            raise
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        created_action = res.pop("created_action", None)
        if created_action is not None:
            context.track_id(created_action)
        if obj.animation_data is not None and obj.animation_data.action is not None:
            context.owned_ids.add(obj.animation_data.action)
        res["target_object"] = live_name
        return {"kind": "anim_motion_tools", "operation": op, "target": operation["target"], **res}

    _guard_private_armature_data(context, obj)
    _guard_private_action(context, obj, operation["target"])
    try:
        psess.assert_no_active_pivot_session(context.scene, target_obj=obj, bone_name=bname)
        if op == "TEMP_PIVOT":
            res = px.apply_temp_pivot_transform(
                context.scene,
                obj,
                bone_name=bname,
                pivot_xyz=params.get("pivot_xyz") or (0.0, 0.0, 0.0),
                delta_location=params.get("delta_location") or (0.0, 0.0, 0.0),
                delta_rotation_euler_deg=params.get("delta_rotation_deg") or (0.0, 0.0, 0.0),
                frame_start=context.scene.frame_start if fs is None else fs,
                frame_end=context.scene.frame_end if fe is None else fe,
                frame_step=params["frame_step"],
                falloff_frames=params["falloff_frames"],
                key_location=params["key_location"],
                key_rotation=params["key_rotation"],
                view_layer=context.view_layer,
                live_name=live_name,
            )
        else:
            res = papply.apply_multi_pivot_chain(
                context.scene,
                obj,
                params.get("pivots") or (),
                bone_name=bname,
                frame_start=fs,
                frame_end=fe,
                base_motion=params.get("base_motion") or "HOLD",
                falloff_frames=params["falloff_frames"],
                output_mode=params.get("output_mode") or "BASE",
                key_mode=params.get("key_mode") or "DENSE",
                max_slip_mm=params.get("max_slip_mm", pmath.DEFAULT_SPARSE_SLIP_MM),
                layer_name=params.get("layer_name") or "Multi-Pivot",
                key_location=params["key_location"],
                key_rotation=params["key_rotation"],
                view_layer=context.view_layer,
                live_name=live_name,
            )
    except RefusalError:
        raise
    except ValueError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    created_action = res.pop("created_action", None)
    if created_action is not None:
        context.track_id(created_action)
    if str(res.get("verdict", "")).upper() == "FAILED":
        raise RefusalError(
            f"Multi-Pivot verification FAILED (max err {res.get('max_err_mm')} mm, rot {res.get('max_rot_err_deg')} deg); changes rolled back",
            code="CHECK_FAILED",
        )
    if obj.animation_data is not None and obj.animation_data.action is not None:
        context.owned_ids.add(obj.animation_data.action)
    res["target_object"] = live_name
    return {"kind": "anim_motion_tools", "operation": op, "target": operation["target"], **res}
