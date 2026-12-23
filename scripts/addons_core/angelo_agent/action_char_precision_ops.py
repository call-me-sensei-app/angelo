# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged transactional ``angelo_scene_program`` kernels for the Character Modeling Precision Pack (L3).

Runs strictly on disposable staged IDs owned by ``StagedActionContext`` with atomic commit/rollback,
linked-library refusal, private shape-key checks, and quantitative read-back.
"""

import re

import bmesh

from .action_budget import _modifier_bound, _update_stage
from .action_context import _mesh, _readback
from .action_selectors import select_edges, select_faces
from .cloth_refit_pipeline import _mesh_world_arrays
from .cloth_refit_weights import find_body_armature
from .poly_flow_extrude import apply_set_flow, apply_smart_extrude
from .pose_space_rbf import capture_pose_rbf_corrective
from .ref_board_overlay import audit_meshes_five_views, stage_pending_ref_board_overlay
from .refusal_codes import RefusalError
from .shape_key_ops import _require_private_keys
from . import v330_selector_handles as _sel_h


_STAGED_COPY_RE = re.compile(r"^__angelo_copy_[0-9a-fA-F]+_")


def _live_object_name(context, handle, staged_obj):
    originals = getattr(context, "originals", None)
    if isinstance(originals, dict):
        if handle and originals.get(handle) is not None:
            return originals[handle].name
        staged_uid = getattr(staged_obj, "session_uid", None)
        for h, staged in getattr(context, "objects", {}).items():
            if (staged is staged_obj or (staged_uid is not None and getattr(staged, "session_uid", None) == staged_uid)):
                orig = originals.get(h)
                if orig is not None:
                    return orig.name
    return _STAGED_COPY_RE.sub("", staged_obj.name)


def _check_not_linked(obj, label):
    if obj is None:
        return
    sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def apply_mesh_set_flow(context, obj, operation):
    """Staged kernel for ``mesh_set_flow``."""
    params = operation["parameters"]
    _mesh(context, obj)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "mesh_set_flow target")

    edge_indices = _sel_h.select_edge_indices(context, obj, params)
    if not edge_indices:
        raise RefusalError("mesh_set_flow requires edge_indices, edge_selector, or selector matching >= 1 edge", code="VALIDATION")

    try:
        res = apply_set_flow(
            obj,
            edge_indices=edge_indices,
            strength=params["strength"],
            iterations=params["iterations"],
            preserve_boundaries=params["preserve_boundaries"],
            respect_symmetry=params["respect_symmetry"],
        )
    except ValueError as err:
        raise RefusalError("mesh_set_flow: %s" % err, code="VALIDATION") from err

    if params.get("out") is not None:
        res["result_handles"] = _sel_h.capture_set_flow(context, obj, params["out"], edge_indices)
    _update_stage(context)
    return _readback(obj, operation, **res)


def apply_mesh_smart_extrude(context, obj, operation):
    """Staged kernel for ``mesh_smart_extrude``."""
    params = operation["parameters"]
    _mesh(context, obj)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "mesh_smart_extrude target")

    face_indices = _sel_h.select_face_indices(context, obj, params)
    if not face_indices:
        raise RefusalError("mesh_smart_extrude requires face_indices, face_selector, or selector matching >= 1 face", code="VALIDATION")
    out_snap = _sel_h.snapshot_mesh(obj.data, face_indices=face_indices, params=params) if params.get("out") is not None else None
    prov = _sel_h.tag_mesh_provenance(obj.data) if out_snap is not None else None

    try:
        res = apply_smart_extrude(
            obj,
            face_indices=face_indices,
            distance=params["distance"],
            direction=params["direction"],
            merge_threshold_mm=params["merge_threshold_mm"],
            dissolve_coplanar=params["dissolve_coplanar"],
        )
        if out_snap is not None:
            out_snap["provenance"] = _sel_h.collect_mesh_provenance_diff(obj.data, out_snap)
    except ValueError as err:
        raise RefusalError("mesh_smart_extrude: %s" % err, code="VALIDATION") from err
    finally:
        if prov is not None:
            _sel_h.clear_mesh_provenance(obj.data, prov)

    context.topology_versions[obj] = context.topology_versions.get(obj, 0) + 1
    if out_snap is not None:
        res["result_handles"] = _sel_h.capture_smart_extrude(context, obj, params["out"], out_snap)
    _update_stage(context)
    return _readback(obj, operation, **res)


def apply_pose_rbf_corrective(context, obj, operation):
    """Staged kernel for ``pose_rbf_corrective``."""
    params = operation["parameters"]
    _mesh(context, obj)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "pose_rbf_corrective target")

    arm_obj = context.resolve(params["armature"]) if params.get("armature") is not None else find_body_armature(obj)
    if arm_obj is None or arm_obj.type != "ARMATURE":
        raise RefusalError("pose_rbf_corrective requires an armature (explicit or bound to target mesh)", code="VALIDATION")

    posed_obj = None
    if params.get("source") is not None:
        posed_obj = context.resolve(params["source"])
        _mesh(context, posed_obj, readonly=True)

    arm_handle = params.get("armature")
    live_arm_name = _live_object_name(context, arm_handle, arm_obj)

    try:
        res = capture_pose_rbf_corrective(
            obj, arm_obj, params["bone_name"],
            shape_key_name=params["shape_key_name"],
            kernel=params["kernel"],
            radius_deg=params["radius_deg"],
            posed_target_mesh=posed_obj,
            mirror_x=params["mirror_x"],
            mirror_bone_name=params["mirror_bone_name"],
            mirror_key_name=params["mirror_key_name"],
            apply_drivers=params["apply_drivers"],
            defer_handler=True,
            armature_name_override=live_arm_name,
            view_layer=context.view_layer,
            update=lambda: _update_stage(context),
        )
    except ValueError as err:
        raise RefusalError("pose_rbf_corrective: %s" % err, code="VALIDATION") from err

    if res.get("runtime_rbf_active"):
        context.extras["v250_rbf_runtime_handler"] = True
    if obj.data.shape_keys is not None:
        context.track_id(obj.data.shape_keys)
    _update_stage(context)
    _modifier_bound(context, obj, prospective=True)
    return _readback(obj, operation, **res)


def apply_ref_board_audit(context, obj, operation):
    """Staged read-only audit kernel for ``ref_board_audit``."""
    params = operation["parameters"]
    _mesh(context, obj, readonly=True)

    ref_obj = None
    if params.get("reference") is not None:
        ref_obj = context.resolve(params["reference"])
        _mesh(context, ref_obj, readonly=True)

    tv, _te, tt = _mesh_world_arrays(obj)
    rv, rt = (None, None)
    if ref_obj is not None:
        rv, _re, rt = _mesh_world_arrays(ref_obj)

    report = audit_meshes_five_views(
        tv, tt, rv, rt,
        views=tuple(params["views"]),
        resolution=params["resolution"],
        iou_min=params["iou_min"],
        p95_mm_max=params["p95_mm_max"],
        tri_budget=params["tri_budget"],
    )
    if params["install_overlay"]:
        stage_pending_ref_board_overlay(context, report)
    return _readback(obj, operation, **report)
