# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector join & clearance UI section, transition mode controls, and streaming rig clearance evaluator."""

from . import card_kit as kit, motion_combo_spec as spec
from .ui_text import iface_, n_

MODE_LABEL = n_("Join Mode")
MODE_AUDITION = n_("Audition Cut")
MODE_CONTINUOUS = n_("Continuous Performance")
CLOCK_SUMMARY = n_("{samples} samples · {intervals} intervals ({fps} fps)")
CLOCK_SUMMARY_NOFPS = n_("{samples} samples · {intervals} intervals")
CHECK_BTN = n_("Check Joins & Clearance")
HEALTH_OK = n_("All {slots} slot joins and clearances passed")
HEALTH_WARN = n_("{warnings} join warnings ({slots} slots)")
HEALTH_ERR = n_("{issues} join/clearance issues found")
CLEARANCE_FAIL = n_("Garment clearance deficit on {name} ({mm} mm at F{frame})")


def _eval_mesh_world(obj, deps, *, need_tris=False):
    import numpy as np

    ev = obj.evaluated_get(deps)
    me = ev.to_mesh()
    try:
        nv = len(me.vertices)
        co = np.empty(nv * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        mw = np.asarray(ev.matrix_world, dtype=np.float64)
        pts = co.reshape(nv, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
        if not need_tris:
            return pts, None
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        tris = np.empty(nt * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", tris)
        return pts, tris.reshape(nt, 3)
    finally:
        ev.to_mesh_clear()


def evaluate_rig_clearance_frames(scene, body_object, collider_objects, f0, f1, *, clearance_mm=4.0):
    """Stream animated body & per-frame animated collider meshes without materializing all frames in RAM."""
    import bpy
    from . import motion_contact_clearance as mcc

    deps = bpy.context.evaluated_depsgraph_get()
    cur_f, cur_sub = int(scene.frame_current), float(scene.frame_subframe)
    results = {}
    try:
        for col_obj in collider_objects:
            def _body_gen():
                for f in range(int(f0), int(f1) + 1):
                    scene.frame_set(f, subframe=0.0)
                    pts, _ = _eval_mesh_world(body_object, deps, need_tris=False)
                    yield pts

            def _col_gen(co=col_obj):
                for _f in range(int(f0), int(f1) + 1):
                    yield _eval_mesh_world(co, deps, need_tris=True)

            results[col_obj.name] = mcc.screen_body_garment_clearance(
                _body_gen(), None, None, clearance_mm=clearance_mm, collider_frames=_col_gen(),
            )
    finally:
        scene.frame_set(cur_f, subframe=cur_sub)
    return results


def _timeline_clock_stats(items):
    if not items:
        return 0, 0, None
    f0 = min(int(it["start"]) for it in items)
    f1 = max(int(it["end"]) for it in items)
    samples = max(0, f1 - f0 + 1)
    intervals = max(0, samples - 1)
    fps = next((it.get("fps") for it in items if it.get("fps")), None)
    return samples, intervals, fps


def draw_checks_section(card, b, items):
    """Render transition mode toggle, sample/interval readout, and one-click join/clearance health banner."""
    mode = getattr(card, "transition_mode", "AUDITION_CUT")
    b.gap(6)
    b.paragraph(iface_(MODE_LABEL), 12, kit.MUTED)
    b.gap(3)
    b.buttons(
        [
            ("set_transition_mode", "AUDITION_CUT", iface_(MODE_AUDITION),
             "primary" if mode == "AUDITION_CUT" else "secondary", True),
            ("set_transition_mode", "CONTINUOUS_PERFORMANCE", iface_(MODE_CONTINUOUS),
             "primary" if mode == "CONTINUOUS_PERFORMANCE" else "secondary", True),
        ],
        align="left",
        size=11.5,
        height=26,
    )
    samples, intervals, fps = _timeline_clock_stats(items)
    if samples > 0:
        b.gap(4)
        txt = (
            iface_(CLOCK_SUMMARY, samples=samples, intervals=intervals, fps=round(float(fps), 2))
            if fps else iface_(CLOCK_SUMMARY_NOFPS, samples=samples, intervals=intervals)
        )
        b.paragraph(txt, 11.5, kit.MUTED)
    b.gap(5)
    b.buttons(
        [("check_joins", None, iface_(CHECK_BTN), "secondary", bool(items))],
        align="left",
        size=12,
        height=26,
    )
    rep = getattr(card, "last_check_report", None)
    if isinstance(rep, dict):
        joins = rep.get("joins") or {}
        issues = joins.get("issues") or ()
        warns = joins.get("warnings") or ()
        clr = rep.get("garment_clearance") or {}
        bad_clr = [(nm, r) for nm, r in clr.items() if isinstance(r, dict) and not r.get("ok", True)]
        b.gap(5)
        if rep.get("ok") and not warns:
            b.notice("done", iface_(HEALTH_OK, slots=joins.get("slot_count", len(items))))
        elif not rep.get("ok") or issues or bad_clr:
            lines = [str(it.get("detail") or it.get("code")) for it in issues[:3]]
            for nm, r in bad_clr[:2]:
                w = r.get("worst") or {}
                lines.append(iface_(CLEARANCE_FAIL, name=nm, mm=w.get("signed_mm", 0.0), frame=w.get("frame", 0)))
            b.notice("error", iface_(HEALTH_ERR, issues=len(issues) + len(bad_clr)), "\n".join(lines))
        else:
            lines = [str(w.get("detail") or w.get("code")) for w in warns[:2]]
            b.notice("warn", iface_(HEALTH_WARN, warnings=len(warns), slots=joins.get("slot_count", len(items))),
                     "\n".join(lines))


def run_checks_on_card(card, rig, scene):
    """Run ``check_timeline_on_rig`` for the active Pose Connector card and populate overlay feedback."""
    from . import motion_combo as poses, motion_combo_ops as ops

    items = ops.effective_timeline_items(card)
    mode = getattr(card, "transition_mode", "AUDITION_CUT")
    stamped = [dict(it, transition_mode=mode) for it in items]
    # Auto-detect skinned body & garment/prop colliders parented to or deformed by rig.
    rig_meshes = [
        o for o in getattr(scene, "objects", ())
        if getattr(o, "type", None) == "MESH" and not o.hide_viewport and (
            o.parent == rig or any(m.type == "ARMATURE" and m.object == rig for m in getattr(o, "modifiers", ()))
        )
    ]
    body_obj = next((o for o in rig_meshes if "body" in o.name.lower() or o.get("angelo_role") == "body"), None)
    colliders = [o for o in rig_meshes if o is not body_obj and (o.get("angelo_garment_collider") or "obi" in o.name.lower())]
    rep = poses.check_timeline_on_rig(
        rig, {"items": stamped, "transitions": card.transitions},
        body_object=body_obj, collider_objects=colliders,
    )
    card.last_check_report = rep
    # Extract contact anchor positions (root positions at anchored slots) and 3D clearance warning segments.
    anchors_3d = []
    by_id = {str(it.get("id")): it for it in stamped}
    for anc in (rep.get("joins") or {}).get("anchors") or ():
        it = by_id.get(str(anc.get("slot_id")))
        if it is not None:
            anchors_3d.append(spec._item_root_at(it, "start"))
    warn_segs = []
    for _nm, cr in (rep.get("garment_clearance") or {}).items():
        if isinstance(cr, dict):
            warn_segs.extend(cr.get("warning_segments") or ())
    card.contact_anchors = anchors_3d
    card.clearance_warnings = warn_segs
    if card.show_ghost_overlay or warn_segs:
        card.show_ghost_overlay = True
        ops.refresh_ghost_overlay(card)
    return rep
