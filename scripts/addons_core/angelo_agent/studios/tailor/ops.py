# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified action & Blender operator helpers for Garment Studio Tailor Craft & Finished View."""

from .allowance import (
    add_rigid_trim_tack,
    add_topstitch_line,
    remove_rigid_trim_tack,
    remove_topstitch_line,
    set_seam_allowance_spec,
)
from .dressing import back_to_first_start, check_fit_slide, hold_waist_to_body, start_from_solved_frame
from .finished_view import build_finished_view, inspect_finished_view, remove_finished_view
from .seam_service import (
    apply_seam_canonical,
    inspect_tailor_state,
    remove_seam_canonical,
    suggest_seams_canonical,
)


def run_suggest_seams(obj, *, max_ease_pct=35.0, max_gap_m=0.45, max_suggestions=16, exclude_occupied=True):
    """Extract open boundaries on ``obj`` and rank unsewn mutual-best matching seam candidates with handles."""
    return suggest_seams_canonical(
        obj, max_ease_pct=max_ease_pct, max_gap_m=max_gap_m,
        max_suggestions=max_suggestions, exclude_occupied=exclude_occupied,
    )


def apply_tailor_procedural_op(context, obj, operation, *, body=None):
    """Handle Finished View, Seam Allowance, Topstitch, Trim Tack & Tailor Inspect on garment_procedural_shell."""
    p = operation["parameters"]
    op = str(p["operation"]).upper()
    track_id = getattr(context, "track_id", None)
    scene = getattr(context, "scene", None)
    dg = getattr(getattr(context, "view_layer", None), "depsgraph", None)

    if op == "FINISHED_VIEW_INSPECT":
        return inspect_finished_view(obj, depsgraph=dg, evaluate=True)
    if op == "TAILOR_INSPECT":
        return inspect_tailor_state(obj, depsgraph=dg)
    if op == "FINISHED_VIEW_REMOVE":
        return remove_finished_view(obj)
    if op == "FINISHED_VIEW_BUILD":
        return build_finished_view(
            obj,
            smoothness=int(p.get("fv_smoothness", 1)),
            thickness_mm=float(p.get("fv_thickness_mm", 2.0)),
            plies=int(p.get("fv_plies", 1)),
            seam_lines=bool(p.get("fv_seam_lines", True)),
            seam_groove_mm=float(p.get("fv_seam_groove_mm", 0.8)),
            stitch_dents=float(p.get("fv_stitch_dents", 0.5)),
            handmade=float(p.get("fv_handmade", 0.0)),
            piping_mm=float(p.get("fv_piping_mm", 0.0)),
            lining_material=str(p.get("fv_lining_material") or ""),
            facing_group=str(p.get("fv_facing_group") or ""),
            edge_material=str(p.get("fv_edge_material") or ""),
            closure_tol_m=float(p.get("fv_closure_tol_m", 0.015)),
            track_id=track_id,
            depsgraph=dg,
        )
    if op == "SEAM_ALLOWANCE_SET":
        sid = str(p.get("seam_id") or "default")
        sv_in = p.get("seam_verts")
        pa_in, pb_in = None, None
        if not sv_in and sid.lower() not in ("default", "all", "*"):
            # Preserve canonical per-seam vertex lists when updating an existing seam's allowance!
            import json as _json
            from .spec import TAILOR_META_PROP as _TM_PROP
            if "angelo_garment_pattern" in obj.data:
                try:
                    gm = _json.loads(str(obj.data["angelo_garment_pattern"]))
                    trec = (gm.get("tailor_seam_records") or {}).get(sid)
                    if isinstance(trec, dict):
                        pa_in = list(trec.get("verts_a") or ()) or None
                        pb_in = list(trec.get("verts_b") or ()) or None
                        sv_in = list(dict.fromkeys((pa_in or []) + (pb_in or []))) or None
                    if not sv_in:
                        for tsm in (gm.get("tailor_seams") or ()):
                            if isinstance(tsm, dict) and str(tsm.get("seam_id") or "") == sid:
                                sv_in = list(tsm.get("seam_verts") or ()) or None
                                pa_in = list(tsm.get("panel_a_verts") or ()) or pa_in
                                pb_in = list(tsm.get("panel_b_verts") or ()) or pb_in
                                break
                except (ValueError, TypeError):
                    pass
            if not sv_in and _TM_PROP in obj.data:
                try:
                    prev_sa = (_json.loads(str(obj.data[_TM_PROP])).get("seam_allowances") or {}).get(sid)
                    if isinstance(prev_sa, dict):
                        sv_in = list(prev_sa.get("seam_verts") or ()) or None
                        pa_in = list(prev_sa.get("panel_a_verts") or ()) or pa_in
                        pb_in = list(prev_sa.get("panel_b_verts") or ()) or pb_in
                except (ValueError, TypeError):
                    pass
        rec = set_seam_allowance_spec(
            obj,
            seam_id=sid,
            allowance_mode=str(p.get("allowance_mode") or "PRESSED_OPEN"),
            allowance_width_mm=float(p.get("allowance_width_mm", 12.0)),
            allowance_side=str(p.get("allowance_side") or "BOTH"),
            seam_fold_deg=p.get("seam_fold_deg"),
            fold_direction=str(p.get("fold_direction") or "OUTWARD"),
            fold_stiffness_mult=float(p.get("fold_stiffness_mult", 10.0)),
            seam_verts=sv_in,
            panel_a_verts=pa_in,
            panel_b_verts=pb_in,
        )
        return {"object": obj.name, "seam_allowance": rec}
    if op == "TOPSTITCH_ADD":
        edges = p.get("topstitch_edges") or []
        if not edges:
            edge_cnt = {}
            for poly in obj.data.polygons:
                vs = poly.vertices
                m = len(vs)
                for i in range(m):
                    a, b = int(vs[i]), int(vs[(i + 1) % m])
                    ek = (a, b) if a < b else (b, a)
                    edge_cnt[ek] = edge_cnt.get(ek, 0) + 1
            edges = [[a, b] for (a, b), cnt in edge_cnt.items() if cnt == 1][:64]
        rec = add_topstitch_line(
            obj,
            edges,
            line_id=str(p.get("topstitch_id") or "topstitch_1"),
            stretch_nm=float(p.get("topstitch_stretch_nm", 1800.0)),
            shorten=float(p.get("topstitch_shorten", 0.0)),
            bend_mult=float(p.get("topstitch_bend_mult", 2.5)),
        )
        return {"object": obj.name, "topstitch": rec, "edge_count": len(rec["edges"])}
    if op == "TOPSTITCH_REMOVE":
        return remove_topstitch_line(obj, line_id=p.get("topstitch_id"))
    if op == "TRIM_TACK_ADD":
        bary = p.get("tack_barycentric") or (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
        t_ref = p.get("tack_object")
        t_obj = None
        if t_ref:
            if hasattr(context, "resolve"):
                try:
                    t_obj = context.resolve(t_ref)
                except Exception:
                    t_obj = None
            if t_obj is None and scene is not None:
                t_obj = scene.objects.get(str(t_ref).replace("obj:", "", 1))
        rec = add_rigid_trim_tack(
            obj,
            tack_id=str(p.get("tack_id") or "tack_1"),
            trim_kind=str(p.get("tack_kind") or "BUTTON"),
            mass_grams=p.get("tack_mass_grams"),
            anchor_tri=int(p.get("tack_anchor_tri", 0)),
            barycentric=bary,
            trim_object=str(t_ref or ""),
            trim_obj_ref=t_obj,
        )
        return {"object": obj.name, "trim_tack": rec}
    if op == "TRIM_TACK_REMOVE":
        return remove_rigid_trim_tack(obj, tack_id=p.get("tack_id"), scene=scene)
    raise ValueError(f"Unsupported tailor procedural op {op!r}")


def apply_tailor_deformable_op(context, obj, operation, *, colliders=()):
    """Handle START_FROM_FRAME / BACK_TO_FIRST_START / CHECK_FIT_SLIDE / HOLD_WAIST on deformable_physics_sim."""
    p = operation["parameters"]
    op = str(p["operation"]).upper()
    scene = context.scene
    depsgraph = getattr(getattr(context, "view_layer", None), "depsgraph", None)
    body = None
    if p.get("body_object") is not None:
        body = context.resolve(p["body_object"]) if hasattr(context, "resolve") else (scene.objects.get(p["body_object"]) if scene else None)
    if body is None and colliders:
        body = colliders[0]
    if body is None and p.get("pin_target") is not None:
        body = context.resolve(p["pin_target"]) if hasattr(context, "resolve") else (scene.objects.get(p["pin_target"]) if scene else None)

    if op == "START_FROM_FRAME":
        return start_from_solved_frame(obj, scene, frame=p.get("start_frame"), depsgraph=depsgraph)
    if op == "BACK_TO_FIRST_START":
        return back_to_first_start(obj)
    if op == "CHECK_FIT_SLIDE":
        return check_fit_slide(obj, body, depsgraph=depsgraph)
    if op == "HOLD_WAIST":
        return hold_waist_to_body(
            obj, body,
            pin_group_name=str(p.get("pin_group") or "angelo_pin"),
            hold_stiffness=float(p.get("attach_stiffness", 850.0)),
            hold_damping=float(p.get("hold_damping", 0.18)),
            clear=bool(p.get("clear_hold", False)),
        )
    raise ValueError(f"Unsupported tailor deformable op {op!r}")


def apply_seam_allowance(obj, *, seam_id="default", allowance_mode="PRESSED_OPEN",
                         allowance_width_mm=12.0, allowance_side="BOTH",
                         seam_fold_deg=None, fold_direction="OUTWARD",
                         fold_stiffness_mult=10.0, seam_verts=None):
    return set_seam_allowance_spec(
        obj, seam_id=seam_id, allowance_mode=allowance_mode,
        allowance_width_mm=allowance_width_mm, allowance_side=allowance_side,
        seam_fold_deg=seam_fold_deg, fold_direction=fold_direction,
        fold_stiffness_mult=fold_stiffness_mult, seam_verts=seam_verts,
    )


def dispatch_deformable_tailor_or_refine(op, context, obj, operation, params, colliders):
    """Unified dispatcher for Tailor dressing and Multi-Pass IPC refinement ops on deformable_physics_sim."""
    if op in ("START_FROM_FRAME", "BACK_TO_FIRST_START", "HOLD_WAIST", "CHECK_FIT_SLIDE"):
        return apply_tailor_deformable_op(context, obj, operation, colliders=colliders)
    if op == "REFINE_SHELLS":
        from ..ipc_refine.ops import refine_shells_from_animation
        return refine_shells_from_animation(
            obj,
            max_increase=params.get("refine_max_increase", 2.0),
            fabric_preset=params.get("fabric_preset"),
            contact_gap_mm=params.get("refine_contact_gap_mm", 1.0),
            colliders=colliders,
        )
    if op == "RESTORE_COARSE_MESH":
        from ..ipc_refine.ops import restore_coarse_mesh_op
        return restore_coarse_mesh_op(obj, force=bool(params.get("refine_force_restore", False)))
    raise ValueError(f"Unsupported deformable tailor/refine op {op!r}")


__all__ = [
    "apply_seam_allowance",
    "apply_seam_canonical",
    "apply_tailor_deformable_op",
    "apply_tailor_procedural_op",
    "dispatch_deformable_tailor_or_refine",
    "inspect_tailor_state",
    "remove_seam_canonical",
    "run_suggest_seams",
]
