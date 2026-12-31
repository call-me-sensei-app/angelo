# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Panel-cache, undo, and pointer event handlers for ``hair_sculpt_tool``."""

import bpy

from . import (
    hair_sculpt_core as core,
    hair_sculpt_draw as draw_mod,
    hair_sculpt_math as hmath,
    hair_sculpt_modal_helpers as mhelp,
    input_policy,
)
from .hair_sculpt_spec import PANEL_META_PROP, PANEL_TAG, SCALP_REF_PROP
from .refusal_codes import RefusalError
from .ui_text import rpt_

MIN_STROKE_STEP = 0.006


def refresh_panel_cache(op, context):
    from . import hair_panel_workflow_math as pmath, hair_panel_workflow_ops as hpops
    p_pts, p_strands = [], []
    active_nm = op._active_panel_name
    for o in context.scene.objects:
        if o.type == "MESH" and o.get(PANEL_TAG) and o.data is not None and not o.hide_viewport and not o.hide_get():
            mw = o.matrix_world
            p_pts.extend(tuple(mw @ v.co) for v in o.data.vertices)
            canvas = hpops.read_panel_strands(o)
            if canvas.get("strands"):
                try:
                    islands, _su, _sv = hpops.read_panel_islands(o)
                    is_active = (not active_nm) or (o.name == active_nm)
                    for st in canvas["strands"]:
                        isl_idx = max(0, min(len(islands) - 1, int(st.get("island", 0))))
                        isl = islands[isl_idx]
                        verts, tris = pmath.strand_polygon_3d(isl["grid"], st, outward_sign=isl["outward_sign"])
                        if verts and tris:
                            p_strands.append((verts, tris, tuple(st.get("color_rgba", (0.4, 0.85, 0.8, 0.78))), is_active))
                except ValueError:
                    pass
    op._panel_points_cache = p_pts
    op._panel_strands_cache = p_strands


def pick_panel_hit(op, context, event, *, max_dist=0.14):
    """Pick visible panel, island index, UV, 3D point & normal, preserving direct raycast hit object & face."""
    from . import hair_panel_workflow_math as pmath, hair_panel_workflow_ops as hpops
    origin, direction = draw_mod.ray(context, event)
    hit = draw_mod.raycast_surface_hit(
        context, origin, direction,
        prefer_panels=True, clearance_m=float(op.clearance_mm) * 0.001,
    )
    if hit is not None and hit[1] and hit[2] is not None:
        pt, _is_p, hit_obj, face_idx, nrm = hit
        try:
            islands, _su, _sv = hpops.read_panel_islands(hit_obj)
            isl_idx = None
            for isl in islands:
                if isl["face_start"] <= face_idx < isl["face_start"] + isl["face_count"]:
                    isl_idx = int(isl["index"])
                    break
            if isl_idx is not None:
                uv, _d = pmath.project_world_to_panel_uv(islands[isl_idx]["grid"], pt)
            else:
                isl_idx, uv, _d = pmath.project_world_to_panel_islands(islands, pt)
            return hit_obj, islands, isl_idx, uv, pt, nrm
        except ValueError:
            pass

    panels = op._visible_panels(context.scene)
    if not panels:
        return None
    pt = hit[0] if hit is not None else draw_mod.project_to_depth_plane(context, event, op._depth_ref)
    best, best_d = None, float(max_dist)
    for p_obj in panels:
        try:
            islands, _su, _sv = hpops.read_panel_islands(p_obj)
            isl_idx, uv, d = pmath.project_world_to_panel_islands(islands, pt)
            if d < best_d:
                pos, nrm, _, _ = pmath.evaluate_panel_uv(
                    islands[isl_idx]["grid"], uv[0], uv[1], outward_sign=islands[isl_idx]["outward_sign"],
                )
                best_d = d
                best = (p_obj, islands, isl_idx, uv, pos, nrm)
        except ValueError:
            continue
    return best


def ray_plane_intersect(context, event, plane_origin, plane_normal):
    origin, direction = draw_mod.ray(context, event)
    denom = (
        direction[0] * plane_normal[0]
        + direction[1] * plane_normal[1]
        + direction[2] * plane_normal[2]
    )
    if abs(denom) < 1e-6:
        return draw_mod.project_to_depth_plane(context, event, plane_origin)
    diff = (plane_origin[0] - origin[0], plane_origin[1] - origin[1], plane_origin[2] - origin[2])
    t = (diff[0] * plane_normal[0] + diff[1] * plane_normal[1] + diff[2] * plane_normal[2]) / denom
    if t < 0.0:
        return draw_mod.project_to_depth_plane(context, event, plane_origin)
    return (origin[0] + direction[0] * t, origin[1] + direction[1] * t, origin[2] + direction[2] * t)


def rollback_sculpt_tx(op, context):
    tx = getattr(op, "_sculpt_tx", None)
    if not tx:
        return
    op._sculpt_tx = None
    op._sculpt_anchor_pt = None
    panel = context.scene.objects.get(tx["panel_name"]) if getattr(context, "scene", None) else None
    if panel is not None and panel.type == "MESH" and panel.data is not None:
        verts = tx["before_local_verts"]
        if len(verts) == len(panel.data.vertices):
            for v, co in zip(panel.data.vertices, verts):
                v.co = co
            panel.data.update()
        if tx["before_meta"] is None:
            if PANEL_META_PROP in panel:
                del panel[PANEL_META_PROP]
        else:
            panel[PANEL_META_PROP] = tx["before_meta"]
        op._refresh_panel_cache(context)


def resolve_marker_parent_id(panel, tier, island):
    if tier == "TRUNK":
        return ""
    from . import hair_panel_workflow_ops as hpops
    want = ("TRUNK",) if tier == "BRANCH" else ("BRANCH", "TRUNK")
    strands = hpops.read_panel_strands(panel).get("strands") or ()
    for wanted_tier in want:
        for st in reversed(strands):
            if int(st.get("island", 0)) == int(island) and str(st.get("tier", "TRUNK")).upper() == wanted_tier:
                return str(st.get("id", ""))
    return ""


def undo_last_stroke(op, context):
    scene = context.scene
    if op.tool_mode == "PANEL_MARKER":
        from . import hair_panel_workflow_math as pmath
        while op._marker_undo_stack:
            pname, prev_json = op._marker_undo_stack.pop()
            panel = scene.objects.get(pname)
            if panel is not None and panel.get(PANEL_TAG):
                if prev_json:
                    panel[pmath.PANEL_STRANDS_PROP] = prev_json
                elif pmath.PANEL_STRANDS_PROP in panel:
                    del panel[pmath.PANEL_STRANDS_PROP]
                op._clear_pending_outline()
                op._refresh_panel_cache(context)
                bpy.ops.ed.undo_push(message="Undo Panel Hair Strand")   # i18n: undo history entry, named in English
                op.report({"INFO"}, rpt_("Undid last panel strand stroke"))
                return
        return
    if op.tool_mode == "PANEL_SCULPT":
        while op._sculpt_undo_stack:
            pname, prev_verts, prev_meta = op._sculpt_undo_stack.pop()
            panel = scene.objects.get(pname)
            if panel is not None and panel.type == "MESH" and panel.data is not None and len(panel.data.vertices) == len(prev_verts):
                for v, co in zip(panel.data.vertices, prev_verts):
                    v.co = co
                panel.data.update()
                if prev_meta is None:
                    if PANEL_META_PROP in panel:
                        del panel[PANEL_META_PROP]
                else:
                    panel[PANEL_META_PROP] = prev_meta
                op._refresh_panel_cache(context)
                bpy.ops.ed.undo_push(message="Undo Shape Hair Panel")   # i18n: undo history entry, named in English
                op.report({"INFO"}, rpt_("Undid last panel shaping stroke"))
                return
        return
    if op.tool_mode == "SKETCH_REF":
        while op._sketch_undo_stack:
            sname, prev_cnt = op._sketch_undo_stack.pop()
            obj = scene.objects.get(sname)
            if obj is not None and obj.type == "CURVE" and obj.data is not None:
                splines = obj.data.splines
                while len(splines) > prev_cnt:
                    splines.remove(splines[-1])
                if prev_cnt == 0 and len(splines) == 0:
                    data = obj.data
                    bpy.data.objects.remove(obj, do_unlink=True)
                    if data.users == 0 and data.name in bpy.data.curves:
                        bpy.data.curves.remove(data)
                bpy.ops.ed.undo_push(message="Undo Hair Sketch Stroke")   # i18n: undo history entry, named in English
                op.report({"INFO"}, rpt_("Removed last 3D hair sketch stroke"))
                return
        return
    obj = None
    while op._session_created_uids:
        uid = op._session_created_uids.pop()
        found = next((o for o in scene.objects if o.type == "CURVE" and int(o.session_uid) == uid), None)
        if found is not None:
            obj = found
            break
    if obj is None:
        return
    target_name, curve_data = obj.name, obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if curve_data is not None and curve_data.users == 0 and curve_data.name in bpy.data.curves:
        bpy.data.curves.remove(curve_data)
    op._unbridged_names = [n for n in op._unbridged_names if n != target_name]
    op._guide_names = [n for n in op._guide_names if n != target_name]
    op._refresh_cache(context)
    bpy.ops.ed.undo_push(message="Remove Hair Guide")   # i18n: undo history entry, named in English
    op.report({"INFO"}, rpt_("Removed last guide curve"))


def handle_release(op, context, event):
    op._drawing = False
    op._active_panel_islands_cache = None
    op._marker_mirror_stroke_3d = []
    if op.tool_mode == "DRAW":
        op._commit_stroke(context)
    elif op.tool_mode == "CURVE_BRUSH" and len(op._stroke) >= 2:
        mhelp.apply_viewport_curve_brush(context, op._stroke, island_mask=op.island_mask, scalp=op._session_scalp(context))
        bpy.ops.ed.undo_push(message="Hair Curve Brush")   # i18n: undo history entry, named in English
        op._stroke = []
    elif op.tool_mode == "SCISSORS" and op._scissors_start and op._scissors_end:
        if mhelp.cut_curves_by_screen_line(context, op._scissors_start, op._scissors_end):
            bpy.ops.ed.undo_push(message="Hair Scissors Cut")   # i18n: undo history entry, named in English
        op._scissors_start = op._scissors_end = None
        op._refresh_cache(context)
    elif op.tool_mode == "BRUSH":
        bpy.ops.ed.undo_push(message="Hair Anchor Brush")   # i18n: undo history entry, named in English
        op._prev_pt3d = None
    elif op.tool_mode == "PANEL_SCULPT":
        if event.type == "WINDOW_DEACTIVATE":
            op._rollback_sculpt_tx(context)
        elif op._sculpt_tx is not None:
            tx = op._sculpt_tx
            op._sculpt_tx = None
            op._sculpt_undo_stack.append((tx["panel_name"], tx["before_local_verts"], tx["before_meta"]))
            bpy.ops.ed.undo_push(message="Shape Hair Drawing Panel")   # i18n: undo history entry, named in English
            op._refresh_panel_cache(context)
        op._prev_pt3d = None
        op._sculpt_anchor_pt = None
    elif op.tool_mode == "SKETCH_REF" and len(op._stroke) >= 2:
        from . import hair_panel_workflow_math as pmath, hair_panel_workflow_ops as hpops
        head = op._session_scalp(context)
        head_nm = head.name if head is not None else ""
        prev_cnt = 0
        for o in context.scene.objects:
            if o.type == "CURVE" and o.get(pmath.SKETCH_TAG) and str(o.get(SCALP_REF_PROP) or "") == head_nm:
                prev_cnt = len(o.data.splines) if o.data is not None else 0
                break
        c_obj, _r = hpops.run_sketch_plan(context, head, strokes_world=[op._stroke])
        if c_obj is not None:
            op._sketch_undo_stack.append((c_obj.name, prev_cnt))
        bpy.ops.ed.undo_push(message="Sketch 3D Hair Plan")   # i18n: undo history entry, named in English
        op._stroke = []
        op._refresh_cache(context)
    elif op.tool_mode == "PANEL_MARKER" and len(op._marker_uv_stroke) >= 2:
        from . import hair_panel_workflow_math as pmath, hair_panel_workflow_ops as hpops
        panel = context.scene.objects.get(op._active_panel_name)
        if panel is not None:
            prev_json = str(panel.get(pmath.PANEL_STRANDS_PROP) or "")
            isl_idx = int(op._active_panel_island)
            try:
                if op._marker_erase:
                    hpops.erase_strands_on_panel(
                        panel, op._marker_uv_stroke,
                        radius_u=max(0.03, op.brush_radius_px * 0.0012),
                        mirror_x=bool(op.mirror_x), island=isl_idx,
                    )
                    op._marker_undo_stack.append((panel.name, prev_json))
                    bpy.ops.ed.undo_push(message="Erase Panel Hair Strand")   # i18n: undo history entry, named in English
                else:
                    u0, v0 = op._marker_uv_stroke[0]
                    u1, v1 = op._marker_uv_stroke[-1]
                    is_closed = len(op._marker_uv_stroke) >= 6 and ((u1 - u0) ** 2 + (v1 - v0) ** 2) ** 0.5 < 0.14
                    if is_closed:
                        op._pending_outline_uv = list(op._marker_uv_stroke)
                        op._pending_outline_island = isl_idx
                        op._pending_outline_panel = panel.name
                        islands, _su, _sv = hpops.read_panel_islands(panel)
                        isl = islands[max(0, min(len(islands) - 1, isl_idx))]
                        out_pts = []
                        for pu, pv in op._pending_outline_uv:
                            pos, nrm, _, _ = pmath.evaluate_panel_uv(isl["grid"], pu, pv, outward_sign=isl["outward_sign"])
                            out_pts.append((pos[0] + nrm[0] * 0.004, pos[1] + nrm[1] * 0.004, pos[2] + nrm[2] * 0.004))
                        op._pending_outline_3d = out_pts
                        try:
                            tmp_canvas = pmath.empty_strand_canvas()
                            tmp_added = pmath.add_outline_fill_strand(tmp_canvas, op._pending_outline_uv, island=isl_idx)
                            op._pending_outline_fill_3d = pmath.strand_polygon_3d(
                                isl["grid"], tmp_added[0], normal_offset_m=0.003, outward_sign=isl["outward_sign"],
                            )
                        except ValueError:
                            op._pending_outline_fill_3d = ([], [])
                        op.report({"INFO"}, rpt_("Right-click inside the outlined lock to fill it (or right-click outside to clear)"))
                    else:
                        pid = op._resolve_marker_parent_id(panel, op._marker_tier, isl_idx)
                        hpops.paint_strand_on_panel(
                            panel, op._marker_uv_stroke,
                            width_u=max(0.04, min(0.28, op.brush_radius_px * 0.0022)),
                            tier=op._marker_tier, parent_id=pid,
                            mirror_x=bool(op.mirror_x), island=isl_idx,
                        )
                        op._marker_undo_stack.append((panel.name, prev_json))
                        op._clear_pending_outline()
                        bpy.ops.ed.undo_push(message="Paint Panel Hair Strand")   # i18n: undo history entry, named in English
            except (RefusalError, ValueError) as err:
                op.report({"WARNING"}, str(err))
            op._refresh_panel_cache(context)
        op._marker_uv_stroke = []
        op._stroke = []
    context.area.tag_redraw()
    if event.type == "WINDOW_DEACTIVATE" or not input_policy.over_region(event, context.area, context.region):
        return {"PASS_THROUGH"}
    return {"RUNNING_MODAL"}


def handle_marker_right_click(op, context, event):
    if op._pending_outline_uv:
        from . import hair_panel_workflow_math as pmath, hair_panel_workflow_ops as hpops
        panel = context.scene.objects.get(op._pending_outline_panel or op._active_panel_name)
        if panel is not None:
            pt = op._sample_pointer(context, event)
            isl_idx = int(op._pending_outline_island)
            try:
                islands, _su, _sv = hpops.read_panel_islands(panel)
                isl = islands[max(0, min(len(islands) - 1, isl_idx))]
                uv, _d = pmath.project_world_to_panel_uv(isl["grid"], pt)
                if not pmath.point_in_polygon_2d(uv, op._pending_outline_uv):
                    op._clear_pending_outline()
                    op.report({"INFO"}, rpt_("Cleared pending strand outline"))
                    return {"RUNNING_MODAL"}
                prev_json = str(panel.get(pmath.PANEL_STRANDS_PROP) or "")
                pid = op._resolve_marker_parent_id(panel, op._marker_tier, isl_idx)
                hpops.paint_strand_on_panel(
                    panel, op._pending_outline_uv, outline_fill=True, fill_seed_uv=uv,
                    tier=op._marker_tier, parent_id=pid,
                    mirror_x=bool(op.mirror_x), island=isl_idx,
                )
                op._marker_undo_stack.append((panel.name, prev_json))
                op._clear_pending_outline()
                op._refresh_panel_cache(context)
                bpy.ops.ed.undo_push(message="Fill Panel Hair Lock")   # i18n: undo history entry, named in English
                return {"RUNNING_MODAL"}
            except (RefusalError, ValueError) as err:
                op.report({"WARNING"}, str(err))
                return {"RUNNING_MODAL"}
        op._clear_pending_outline()
        return {"RUNNING_MODAL"}
    op.report({"INFO"}, rpt_("Draw a closed outline first, then right-click inside to fill (press Esc to exit)"))
    return {"RUNNING_MODAL"}


def handle_left_press(op, context, event):
    op._mouse_xy = (float(event.mouse_region_x), float(event.mouse_region_y))
    if op.tool_mode == "SCISSORS":
        op._drawing, op._scissors_start, op._scissors_end = True, op._mouse_xy, op._mouse_xy
        return {"RUNNING_MODAL"}
    pt = op._sample_pointer(context, event)
    if op.tool_mode == "LOOP_GUIDE":
        mhelp.apply_loop_guide_z(context.scene, pt[2])
        bpy.ops.ed.undo_push(message="Add Hair Loop Guide")   # i18n: undo history entry, named in English
        return {"RUNNING_MODAL"}
    op._stroke_hit_panel, op._prev_pt3d = False, pt
    op._drawing, op._stroke = True, [pt]
    if op.tool_mode in {"PANEL_SCULPT", "PANEL_MARKER"}:
        from . import hair_panel_workflow_math as pmath, hair_panel_workflow_ops as hpops
        picked = op._pick_panel_hit(context, event, max_dist=(0.18 if op.tool_mode == "PANEL_SCULPT" else 0.12))
        if picked is None:
            op._drawing, op._stroke = False, []
            if not op._visible_panels(context.scene):
                op.report({"WARNING"}, rpt_("No Drawing Panels in scene — click Add Drawing Panel on the Stylized Hair card first"))
            return {"RUNNING_MODAL"}
        best_p, islands, isl_idx, best_uv, hit_pt, hit_nrm = picked
        op._active_panel_name = best_p.name
        op._active_panel_island = isl_idx
        op._hover_panel_pt, op._hover_panel_normal = hit_pt, hit_nrm
        op._depth_ref = hit_pt
        if op.tool_mode == "PANEL_SCULPT":
            mw = best_p.matrix_world
            world_verts = [tuple(mw @ v.co) for v in best_p.data.vertices]
            nearest_v = min(world_verts, key=lambda vco: hmath.v_dist(vco, hit_pt)) if world_verts else hit_pt
            soft_r = max(0.02, op.brush_radius_px * 0.0012)
            anchor_pt = nearest_v if hmath.v_dist(nearest_v, hit_pt) <= soft_r * 0.65 else hit_pt
            _orig, ray_dir = draw_mod.ray(context, event)
            view_nrm = tuple(ray_dir.normalized()) if ray_dir.length > 1e-6 else (0.0, 1.0, 0.0)
            owner_head = hpops.resolve_panel_owner_head(context, best_p) or op._session_scalp(context)
            depsgraph = context.evaluated_depsgraph_get() if owner_head is not None else None
            bvh = core.build_world_bvh(owner_head, depsgraph=depsgraph) if (owner_head is not None and float(op.clearance_mm) > 0.0) else None
            ref_c = core.head_world_center(owner_head, depsgraph=depsgraph) if owner_head is not None else None
            op._sculpt_anchor_pt = anchor_pt
            op._sculpt_tx = {
                "panel_name": best_p.name,
                "before_local_verts": [tuple(v.co) for v in best_p.data.vertices],
                "before_meta": best_p.get(PANEL_META_PROP),
                "anchor_world": anchor_pt,
                "plane_origin": anchor_pt,
                "plane_normal": view_nrm,
                "bvh": bvh,
                "ref_center": ref_c,
                "head_name": owner_head.name if owner_head is not None else "",
            }
            op._stroke = []
        else:
            op._active_panel_islands_cache = islands
            op._marker_erase = bool(event.ctrl)
            op._marker_uv_stroke = [best_uv]
            isl = islands[isl_idx]
            pos0, nrm0, _, _ = pmath.evaluate_panel_uv(isl["grid"], best_uv[0], best_uv[1], outward_sign=isl["outward_sign"])
            op._stroke = [(pos0[0] + nrm0[0] * 0.004, pos0[1] + nrm0[1] * 0.004, pos0[2] + nrm0[2] * 0.004)]
            if op.mirror_x:
                m_isl = islands[max(0, min(len(islands) - 1, int(isl["mirror_island"])))]
                mu = (1.0 - best_uv[0]) if isl["mirror_flip_u"] else best_uv[0]
                mp0, mn0, _, _ = pmath.evaluate_panel_uv(m_isl["grid"], mu, best_uv[1], outward_sign=m_isl["outward_sign"])
                op._marker_mirror_stroke_3d = [(mp0[0] + mn0[0] * 0.004, mp0[1] + mn0[1] * 0.004, mp0[2] + mn0[2] * 0.004)]
            else:
                op._marker_mirror_stroke_3d = []
        op._refresh_panel_cache(context)
    return {"RUNNING_MODAL"}


def handle_mouse_move(op, context, event):
    op._mouse_xy = (float(event.mouse_region_x), float(event.mouse_region_y))
    op._marker_erase = bool(event.ctrl)
    if op.tool_mode == "SCISSORS":
        if op._drawing:
            op._scissors_end = op._mouse_xy
        return {"RUNNING_MODAL"}
    if op.tool_mode == "PANEL_SCULPT" and not op._drawing:
        picked = op._pick_panel_hit(context, event, max_dist=0.18)
        if picked is not None:
            op._hover_panel_pt, op._hover_panel_normal = picked[4], picked[5]
        else:
            op._hover_panel_pt = None
        return {"RUNNING_MODAL"}
    pt = op._sample_pointer(context, event)
    op._loop_disc_z = pt[2] if op.tool_mode == "LOOP_GUIDE" else None
    if op._drawing:
        if op.tool_mode == "BRUSH" and op._prev_pt3d is not None:
            delta = tuple(pt[a] - op._prev_pt3d[a] for a in range(3))
            bmode = "SMOOTH" if event.shift else ("SHRINK" if event.alt else ("INFLATE" if event.ctrl else "MOVE"))
            mhelp.apply_viewport_brush_step(
                context, pt, delta, radius_m=max(0.015, op.brush_radius_px * 0.001),
                mode=bmode, island_mask=op.island_mask, scalp=op._session_scalp(context),
            )
            op._prev_pt3d = pt
            op._refresh_cache(context)
        elif op.tool_mode == "PANEL_SCULPT" and op._sculpt_tx is not None:
            from . import hair_panel_workflow_ops as hpops
            tx = op._sculpt_tx
            panel = context.scene.objects.get(tx["panel_name"])
            if panel is not None and panel.data is not None and len(panel.data.vertices) == len(tx["before_local_verts"]):
                cur_pt = op._ray_plane_intersect(context, event, tx["plane_origin"], tx["plane_normal"])
                delta = tuple(cur_pt[a] - tx["anchor_world"][a] for a in range(3))
                for v, co in zip(panel.data.vertices, tx["before_local_verts"]):
                    v.co = co
                if tx["before_meta"] is None:
                    if PANEL_META_PROP in panel:
                        del panel[PANEL_META_PROP]
                else:
                    panel[PANEL_META_PROP] = tx["before_meta"]
                head = context.scene.objects.get(tx["head_name"]) if tx["head_name"] else None
                hpops.shape_panel_soft(
                    panel, head, anchor_xyz=tx["anchor_world"],
                    delta_xyz=delta, soft_radius_m=max(0.02, op.brush_radius_px * 0.0012),
                    mirror_x=bool(op.mirror_x), clearance_mm=float(op.clearance_mm),
                    bvh=tx["bvh"], ref_center=tx["ref_center"],
                )
                op._sculpt_anchor_pt = cur_pt
                op._hover_panel_pt = cur_pt
                op._refresh_panel_cache(context)
        elif op.tool_mode == "PANEL_MARKER" and op._active_panel_name:
            from . import hair_panel_workflow_math as pmath, hair_panel_workflow_ops as hpops
            panel = context.scene.objects.get(op._active_panel_name)
            if panel is not None:
                try:
                    islands = op._active_panel_islands_cache
                    if islands is None:
                        islands, _su, _sv = hpops.read_panel_islands(panel)
                        op._active_panel_islands_cache = islands
                    isl_idx = max(0, min(len(islands) - 1, int(op._active_panel_island)))
                    isl = islands[isl_idx]
                    uv, _d = pmath.project_world_to_panel_uv(isl["grid"], pt)
                    if not op._marker_uv_stroke or ((uv[0] - op._marker_uv_stroke[-1][0]) ** 2 + (uv[1] - op._marker_uv_stroke[-1][1]) ** 2) ** 0.5 >= 0.015:
                        op._marker_uv_stroke.append(uv)
                        pos, nrm, _, _ = pmath.evaluate_panel_uv(isl["grid"], uv[0], uv[1], outward_sign=isl["outward_sign"])
                        op._stroke.append((pos[0] + nrm[0] * 0.004, pos[1] + nrm[1] * 0.004, pos[2] + nrm[2] * 0.004))
                        if op.mirror_x:
                            m_isl = islands[max(0, min(len(islands) - 1, int(isl["mirror_island"])))]
                            mu = (1.0 - uv[0]) if isl["mirror_flip_u"] else uv[0]
                            mp, mn, _, _ = pmath.evaluate_panel_uv(m_isl["grid"], mu, uv[1], outward_sign=m_isl["outward_sign"])
                            op._marker_mirror_stroke_3d.append((mp[0] + mn[0] * 0.004, mp[1] + mn[1] * 0.004, mp[2] + mn[2] * 0.004))
                except ValueError:
                    pass
        elif not op._stroke or hmath.v_dist(op._stroke[-1], pt) >= MIN_STROKE_STEP:
            op._stroke.append(pt)
    return {"RUNNING_MODAL"}
