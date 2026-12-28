# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native kernels for ``TEMP_PIVOT``, ``MULTI_PIVOT_APPLY``, and ``MULTI_PIVOT_INSPECT``."""

from . import animator_pivot_apply as papply, animator_pivot_session as psess, animator_pivot_xform as px
from .animator_staged_ops import _guard_private_action, _guard_private_armature_data, _live_object_name
from .refusal_codes import RefusalError


def apply_pivot_motion_op(context, obj, operation):
    """Dispatch ``TEMP_PIVOT``, ``MULTI_PIVOT_APPLY``, or ``MULTI_PIVOT_INSPECT`` on a staged target."""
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
    if obj.animation_data is not None and obj.animation_data.action is not None:
        context.owned_ids.add(obj.animation_data.action)
    res["target_object"] = live_name
    return {"kind": "anim_motion_tools", "operation": op, "target": operation["target"], **res}
