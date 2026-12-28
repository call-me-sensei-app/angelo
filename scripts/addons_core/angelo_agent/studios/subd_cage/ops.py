# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``subd_cage_ops`` (Low-LoD SubD Control Cages & Topology Auditor)."""

from __future__ import annotations

import time

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from . import audit as _aud
from . import reconstruct as _rec
from .spec import SUBD_CAGE_SCHEMA

_ALLOWED_KEYS = frozenset(SUBD_CAGE_SCHEMA["properties"].keys())


def _resolve_mesh_obj(scene, name, fallback_active=None):
    if name:
        obj = scene.objects.get(name)
        if obj is None or obj.type != "MESH" or obj.data is None:
            return None, "NOT_FOUND", f"Mesh object '{name}' not found in scene"
        return obj, None, None
    if (
        fallback_active is not None
        and fallback_active.name in scene.objects
        and fallback_active.type == "MESH"
        and fallback_active.data is not None
    ):
        return fallback_active, None, None
    return None, "VALIDATION", "No target_object specified and no active mesh object selected"


def apply_subd_cage_ops(context, operation):
    """Execute ``subd_cage_ops`` live."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "AUDIT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "subd_cage_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    if scene is None:
        return make_error_receipt("subd_cage_ops", "VALIDATION", "No active scene")

    active_o = getattr(context, "active_object", None) or getattr(bpy.context, "active_object", None)
    obj, err_code, err_msg = _resolve_mesh_obj(scene, p.get("target_object"), fallback_active=active_o)
    if obj is None:
        return make_error_receipt("subd_cage_ops", err_code or "VALIDATION", err_msg or "No target mesh object found", field="target_object")

    dry_run = bool(p.get("dry_run", True))

    if op == "AUDIT":
        ref_o = None
        if p.get("reference_object"):
            ref_o, r_code, r_msg = _resolve_mesh_obj(scene, p.get("reference_object"))
            if ref_o is None:
                return make_error_receipt("subd_cage_ops", r_code or "NOT_FOUND", r_msg or "Reference mesh not found", field="reference_object")
        rep = _aud.audit_subd_topology(obj, reference_obj=ref_o, sharp_angle_deg=float(p.get("sharp_angle_deg", 32.0)))
        warns = rep.pop("warnings", [])
        return make_measured_receipt(
            "subd_cage_ops", op, measured=rep, warnings=warns[:12],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RECONSTRUCT_CAGE":
        try:
            res = _rec.reconstruct_subd_cage(
                scene, obj,
                target_faces=int(p.get("target_faces", 1500)),
                sharp_angle_deg=float(p.get("sharp_angle_deg", 32.0)),
                edge_support=str(p.get("edge_support", "BEVEL_WEIGHT")),
                holding_offset_m=float(p.get("holding_offset_m", 0.015)),
                crease_weight=float(p.get("crease_weight", 0.85)),
                bevel_weight=float(p.get("bevel_weight", 1.0)),
                bevel_width_m=float(p.get("bevel_width_m", 0.008)),
                bevel_segments=int(p.get("bevel_segments", 2)),
                viewport_levels=int(p.get("viewport_levels", 0)),
                render_levels=int(p.get("render_levels", 2)),
                symmetry=str(p.get("symmetry", "NONE")),
                curvature_weight=float(p.get("curvature_weight", 0.35)),
                strip_baked_bevels=bool(p.get("strip_baked_bevels", True)),
                try_reverse_subd=bool(p.get("try_reverse_subd", True)),
                max_deviation_pct=float(p.get("max_deviation_pct", 2.5)),
                keep_original=bool(p.get("keep_original", False)),
                dry_run=dry_run,
            )
        except ValueError as exc:
            return make_error_receipt("subd_cage_ops", "CONFLICT", str(exc))
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "subd_cage_ops", op, measured=res, changed=ch,
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ADD_HOLDING_LOOPS":
        res = _rec.add_holding_loops(
            obj,
            sharp_angle_deg=float(p.get("sharp_angle_deg", 32.0)),
            offset_m=float(p.get("holding_offset_m", 0.015)),
            edge_indices=p.get("edge_indices"),
            attach_subsurf=bool(p.get("attach_subsurf", True)),
            viewport_levels=int(p.get("viewport_levels", 0)),
            render_levels=int(p.get("render_levels", 2)),
            dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "subd_cage_ops", op, measured=res, changed=ch,
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SET_CREASE":
        res = _rec.set_crease_weights(
            obj,
            sharp_angle_deg=float(p.get("sharp_angle_deg", 32.0)),
            crease_weight=float(p.get("crease_weight", 0.85)),
            edge_indices=p.get("edge_indices"),
            attach_subsurf=bool(p.get("attach_subsurf", True)),
            viewport_levels=int(p.get("viewport_levels", 0)),
            render_levels=int(p.get("render_levels", 2)),
            dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "subd_cage_ops", op, measured=res, changed=ch,
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SET_BEVEL_WEIGHT":
        res = _rec.set_bevel_weights(
            obj,
            sharp_angle_deg=float(p.get("sharp_angle_deg", 32.0)),
            bevel_weight=float(p.get("bevel_weight", 1.0)),
            bevel_width_m=float(p.get("bevel_width_m", 0.008)),
            bevel_segments=int(p.get("bevel_segments", 2)),
            edge_indices=p.get("edge_indices"),
            attach_subsurf=bool(p.get("attach_subsurf", True)),
            viewport_levels=int(p.get("viewport_levels", 0)),
            render_levels=int(p.get("render_levels", 2)),
            dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "subd_cage_ops", op, measured=res, changed=ch,
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "FLOW_CONNECT":
        res = _rec.flow_connect_edges(
            obj, edge_indices=p.get("edge_indices"), strength=float(p.get("flow_strength", 0.85)), dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "subd_cage_ops", op, measured=res, changed=ch,
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CONVERT_BAKED_BEVEL":
        try:
            res = _rec.convert_baked_bevels(
                scene, obj,
                bevel_width_m=float(p.get("bevel_width_m", 0.008)),
                bevel_segments=int(p.get("bevel_segments", 2)),
                attach_subsurf=bool(p.get("attach_subsurf", True)),
                viewport_levels=int(p.get("viewport_levels", 0)),
                render_levels=int(p.get("render_levels", 2)),
                dry_run=dry_run,
            )
        except ValueError as exc:
            return make_error_receipt("subd_cage_ops", "VALIDATION", str(exc))
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "subd_cage_ops", op, measured=res, changed=ch,
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("subd_cage_ops", "UNSUPPORTED_OP", f"Unknown subd_cage_ops op: {op}", field="operation")


__all__ = ("apply_subd_cage_ops",)
