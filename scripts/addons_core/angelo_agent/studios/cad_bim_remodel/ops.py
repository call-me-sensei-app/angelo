# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``cad_bim_remodel_ops`` (Agentic CAD/BIM Remodeling & 3-Way Revision Sync)."""

from __future__ import annotations

import time

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ...v300_path_guard import require_read_path
from . import rebuild as _reb
from . import remodel as _rem
from . import sync as _sync
from .spec import CAD_BIM_REMODEL_SCHEMA

_ALLOWED_KEYS = frozenset(CAD_BIM_REMODEL_SCHEMA["properties"].keys())


def apply_cad_bim_remodel_ops(context, operation):
    """Execute ``cad_bim_remodel_ops`` live."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "DIAGNOSE").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "cad_bim_remodel_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    if scene is None:
        return make_error_receipt("cad_bim_remodel_ops", "VALIDATION", "No active scene")

    dry_run = bool(p.get("dry_run", True))
    try:
        targets = _rem._resolve_targets(scene, p.get("target_objects") or (), p.get("collection"))
    except ValueError as exc:
        return make_error_receipt("cad_bim_remodel_ops", "NOT_FOUND", str(exc))

    if op == "DIAGNOSE":
        rep = _rem.diagnose_cad_bim(scene, targets)
        return make_measured_receipt(
            "cad_bim_remodel_ops", op, measured=rep, scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CLEAN_PLANAR":
        res = _rem.clean_planar_cad(
            scene, targets,
            angle_deg=float(p.get("angle_deg", 1.5)),
            weld_dist_m=float(p.get("weld_dist_m", 1e-4)),
            rebase_origins=bool(p.get("rebase_origins", True)),
            add_arch_bevel=bool(p.get("add_arch_bevel", True)),
            bevel_width_m=float(p.get("bevel_width_m", 0.003)),
            dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "cad_bim_remodel_ops", op, measured=res, changed=ch[:20],
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RESOLVE_ZFIGHTING":
        res = _rem.resolve_zfighting(
            scene, targets,
            plane_tol_m=float(p.get("plane_tol_m", 0.001)),
            offset_m=float(p.get("offset_m", 0.0015)),
            dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "cad_bim_remodel_ops", op, measured=res, changed=ch[:20],
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "AUTO_INSTANCE":
        res = _rem.auto_instance_families(
            scene, targets, shape_tol_m=float(p.get("shape_tol_m", 0.005)), dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "cad_bim_remodel_ops", op, measured=res, changed=ch[:20],
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "METRIC_UV":
        res = _rem.apply_metric_arch_uv(
            scene, targets,
            tile_size_m=float(p.get("tile_size_m", 1.0)),
            uv_layer=str(p.get("uv_layer") or "UVMap"),
            dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "cad_bim_remodel_ops", op, measured=res, changed=ch[:20],
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "REBUILD_ARCHITECTURAL":
        res = _reb.rebuild_architectural_element(
            scene, targets,
            role=str(p.get("role") or "AUTO"),
            frame_width_m=float(p.get("frame_width_m", 0.06)),
            frame_depth_m=float(p.get("frame_depth_m", 0.08)),
            mullion_cols=int(p.get("mullion_cols", 2)),
            mullion_rows=int(p.get("mullion_rows", 1)),
            bevel_width_m=float(p.get("bevel_width_m", 0.003)),
            force=bool(p.get("force", False)),
            dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "cad_bim_remodel_ops", op, measured=res, changed=ch[:20],
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "REGISTER_BASELINE":
        try:
            res = _sync.register_baseline(
                scene, targets,
                source_path=str(p.get("source_path") or ""),
                revision_id=str(p.get("revision_id") or "rev_1"),
                replace_baseline=bool(p.get("replace_baseline", False)),
                explicit_scope=bool(p.get("target_objects") or p.get("collection")),
                dry_run=dry_run,
            )
        except ValueError as exc:
            return make_error_receipt("cad_bim_remodel_ops", "CONFLICT", str(exc))
        return make_measured_receipt(
            "cad_bim_remodel_ops", op, measured=res,
            scene_changed=not dry_run and bool(res.get("registered_count")),
            undo_steps=1 if (not dry_run and res.get("registered_count")) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"INSPECT_REVISION_DIFF", "APPLY_REVISION_SYNC"}:
        src_p = p.get("source_path")
        if src_p:
            try:
                src_p = str(require_read_path(src_p, forbid_symlinks=True))
            except Exception as exc:
                return make_error_receipt("cad_bim_remodel_ops", "PATH_REFUSED", str(exc), field="source_path")
        try:
            if op == "INSPECT_REVISION_DIFF":
                show_ov = bool(p.get("show_overlay", False))
                res = _sync.inspect_revision_diff(
                    scene, source_path=src_p, staging_collection=p.get("staging_collection"),
                    move_tol_m=float(p.get("move_tol_m", 0.002)), show_overlay=show_ov,
                )
                return make_measured_receipt(
                    "cad_bim_remodel_ops", op, measured=res, scene_changed=bool(res.get("overlay_applied")), undo_steps=0,
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            res = _sync.apply_revision_sync(
                scene, source_path=src_p, staging_collection=p.get("staging_collection"),
                revision_id=p.get("revision_id"),
                move_tol_m=float(p.get("move_tol_m", 0.002)),
                quarantine_deleted=bool(p.get("quarantine_deleted", True)),
                auto_instance_added=bool(p.get("auto_instance_added", True)),
                preserve_remodeled_backup=bool(p.get("preserve_remodeled_backup", True)),
                allow_mass_delete=bool(p.get("allow_mass_delete", False)),
                show_overlay=bool(p.get("show_overlay", False)),
                dry_run=dry_run,
            )
            ch = res.pop("changed", [])
            return make_measured_receipt(
                "cad_bim_remodel_ops", op, measured=res, changed=ch[:20],
                scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        except Exception as exc:
            return make_error_receipt("cad_bim_remodel_ops", "VALIDATION", str(exc))

    if op == "CLEAR_DIFF_OVERLAY":
        res = _sync.clear_diff_overlay(scene)
        return make_measured_receipt(
            "cad_bim_remodel_ops", op, measured=res, scene_changed=bool(res.get("restored_colors")),
            undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("cad_bim_remodel_ops", "UNSUPPORTED_OP", f"Unknown cad_bim_remodel_ops op: {op}", field="operation")


__all__ = ("apply_cad_bim_remodel_ops",)
