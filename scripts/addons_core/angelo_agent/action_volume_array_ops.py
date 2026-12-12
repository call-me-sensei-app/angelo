# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native kernels for ``volume_sdf_build``, ``parametric_array_build``, and ``uv_real_world_scale``."""

import json
import re

from . import parametric_array_engine as arr_eng, volume_sdf_engine as sdf_eng
from .parametric_array_geonodes import PENDING_ARRAY_PROP, install_pending_array_modifiers  # noqa: F401
from .refusal_codes import RefusalError
from .volume_sdf_engine import install_pending_volume_sdf_modifiers  # noqa: F401

_STAGING_COPY_RE = re.compile(r"^__angelo_copy_[0-9a-f]+_")


def _strip_staging_prefix(name):
    return _STAGING_COPY_RE.sub("", name) if isinstance(name, str) else name


def _live_name_for_handle(context, handle):
    if not handle:
        return None
    extras = getattr(context, "extras", None) or {}
    renames = extras.get("renames") or getattr(context, "renames", None) or {}
    if handle in renames:
        return renames[handle]
    claims = extras.get("name_claims") or {}
    live_names = extras.get("live_names") or {}
    if isinstance(handle, str) and handle.startswith("$"):
        if handle in live_names:
            return live_names[handle]
        aliased = getattr(context, "aliases", {}).get(handle)
        if aliased is not None:
            return claims.get(aliased.name) or _strip_staging_prefix(aliased.name)
    if handle in live_names:
        return live_names[handle]
    originals = getattr(context, "originals", None)
    if isinstance(originals, dict) and handle in originals:
        return originals[handle].name
    staged = getattr(context, "objects", {}).get(handle)
    if staged is not None:
        return claims.get(staged.name) or _strip_staging_prefix(staged.name)
    return None


def _clean_receipt_object_name(context, handle, obj):
    return _live_name_for_handle(context, handle) or _strip_staging_prefix(obj.name)


def apply_volume_sdf_build(context, obj, operation):
    if obj.type != "MESH" or obj.data is None:
        raise RefusalError("volume_sdf_build requires a MESH target", code="VALIDATION")
    params = operation["parameters"]
    op_handle = params.get("operand")
    operand = context.resolve(op_handle) if op_handle else None
    live_op_names = [_live_name_for_handle(context, op_handle)] if op_handle else []
    bake = bool(params["bake_mesh"])
    try:
        res = sdf_eng.build_volume_sdf(
            context.scene,
            obj,
            operand_obj=operand,
            operation=params["operation"],
            voxel_size=params["voxel_size"],
            smooth_iters=params["smooth_iters"],
            dilate_mm=params["dilate_mm"],
            use_geometry_nodes=params["use_geometry_nodes"],
            bake_mesh=bake,
            view_layer=context.view_layer,
            track_id=context.track_id,
            defer_modifier=(not bake),
            operand_live_names=[n for n in live_op_names if n],
        )
    except (ValueError, RuntimeError) as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc
    ng = res.pop("created_node_group", None)
    if ng is not None:
        context.track_id(ng)
    if not bake:
        context.extras.setdefault("v250_pending_sdf_mods", []).append(operation["target"])
    res["object"] = _clean_receipt_object_name(context, operation["target"], obj)
    return {"kind": "volume_sdf_build", "target": operation["target"], **res}


def apply_parametric_array_build(context, obj, operation):
    if obj.type != "MESH" or obj.data is None:
        raise RefusalError("parametric_array_build requires a MESH target", code="VALIDATION")
    params = operation["parameters"]
    src_handle = params.get("source")
    curve = context.resolve(src_handle) if src_handle else None
    clean_name = _clean_receipt_object_name(context, operation["target"], obj)
    if params["mode"] == "SPLINE" and (curve is None or getattr(curve, "type", None) != "CURVE"):
        raise RefusalError(
            "parametric_array_build SPLINE mode requires a CURVE object in 'source'",
            code="VALIDATION",
        )
    if bool(params.get("non_destructive", False)):
        mode = params["mode"]
        total = int(params["count"]) * (int(params["count_y"]) * int(params["count_z"]) if mode == "GRID" else 1)
        curve_live = _live_name_for_handle(context, src_handle) if src_handle else None
        obj.data[PENDING_ARRAY_PROP] = json.dumps({
            "mode": mode,
            "count": int(params["count"]),
            "count_y": int(params["count_y"]),
            "count_z": int(params["count_z"]),
            "spacing": [float(v) for v in params["spacing"]],
            "radius": float(params["radius"]),
            "align_to_tangent": bool(params["align_to_tangent"]),
            "jitter_scale": float(params["jitter_scale"]),
            "jitter_rot_deg": float(params["jitter_rot_deg"]),
            "seed": int(params["seed"]),
            "curve_name": curve_live,
        }, sort_keys=True)
        context.extras.setdefault("v250_pending_array_mods", []).append(operation["target"])
        return {
            "kind": "parametric_array_build",
            "target": operation["target"],
            "object": clean_name,
            "mode": mode,
            "non_destructive": True,
            "deferred_modifier": True,
            "instance_count": total,
            "vertices": len(obj.data.vertices),
            "faces": len(obj.data.polygons),
        }
    try:
        res = arr_eng.build_parametric_array_bmesh(
            obj,
            mode=params["mode"],
            count=params["count"],
            count_y=params["count_y"],
            count_z=params["count_z"],
            spacing=params["spacing"],
            radius=params["radius"],
            align_to_tangent=params["align_to_tangent"],
            jitter_scale=params["jitter_scale"],
            jitter_rot_deg=params["jitter_rot_deg"],
            seed=params["seed"],
            curve_obj=curve,
        )
    except (ValueError, RuntimeError) as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc
    res["object"] = clean_name
    return {"kind": "parametric_array_build", "target": operation["target"], **res}


def apply_uv_real_world_scale(context, obj, operation):
    if obj.type != "MESH" or obj.data is None:
        raise RefusalError("uv_real_world_scale requires a MESH target", code="VALIDATION")
    params = operation["parameters"]
    try:
        arr_eng.ensure_metric_box_uv(obj)
        res = arr_eng.apply_real_world_uv_scale(
            obj,
            tile_size_m=params["tile_size_m"],
            uv_map=params.get("uv_map"),
            per_island=params["per_island"],
        )
    except (ValueError, RuntimeError) as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc
    res["object"] = _clean_receipt_object_name(context, operation["target"], obj)
    return {"kind": "uv_real_world_scale", "target": operation["target"], **res}
