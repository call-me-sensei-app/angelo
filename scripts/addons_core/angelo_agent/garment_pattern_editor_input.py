# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive keyboard, mouse, trackpad, scrub & 3D grab event router for Angelo's 2D Pattern CAD Editor."""

import math
import time

from .cloth_fabric_kes import read_panel_fabrics
from .garment_pattern_editor_layout import (
    FABRIC_PARAMS,
    OVERLAY_KEYS,
    SNAP_KEYS,
    SNAP_TOOLTIPS,
    TOOLS,
    in_rect,
)
from .garment_pattern_editor_sim import begin_live_grab, build_live_session, end_live_grab, update_live_grab
from .garment_pattern_graph_mesh import manage_pattern_snapshots
from .garment_pattern_graph_ops import read_garment_graph
from .ui_text import iface_, n_

MSG_SNAPSHOT_SAVED = n_("Saved snapshot '{name}'")
MSG_SNAPSHOT_RESTORED = n_("Restored snapshot '{name}'")
MSG_SEAM_ADDED = n_("Added seam {a} <-> {b}")
MSG_SEAM_KIND = n_("Seam kind: {kind}")
MSG_SEAM_DELETED = n_("Removed selected seam")
MSG_SIM_RESET = n_("Reset garment to placed 2D pattern")
MSG_TEMPLATE_CONFIRM = n_("Click template again within 3s to switch (replaces current pattern)")
MSG_UNDO = n_("Undid pattern edit")
MSG_REDO = n_("Redid pattern edit")


def handle_ui_click(op, context, mx, my, *, fine=False):
    ly, st = op._layout, op._state
    body, garment = op._objects(context)
    for k in TOOLS:
        if in_rect(ly["tools"][k], mx, my):
            st.tool, st.sew_first = k, None
            st.draft_pts_mm.clear()
            return "HANDLED"
    if in_rect(ly["template_btn"], mx, my):
        now = time.monotonic()
        if now > float(st.template_confirm_until):
            st.template_confirm_until = now + 3.0
            st.set_notice(iface_(MSG_TEMPLATE_CONFIRM), 3.0)
            return "HANDLED"
        st.template_confirm_until = 0.0
        st.cycle_template(ly["canvas"])
        op._rebuild_garment(context)
        return "HANDLED"
    if in_rect(ly["apply_btn"], mx, my):
        op._finish(context, commit=True)
        return "FINISHED"
    if in_rect(ly["cancel_btn"], mx, my):
        op._finish(context, commit=False)
        return "CANCELLED"
    for k in SNAP_KEYS:
        if in_rect(ly["snaps"][k], mx, my):
            st.snap_flags[k] = not st.snap_flags[k]
            return "HANDLED"
    for k in OVERLAY_KEYS:
        if in_rect(ly["overlays"][k], mx, my):
            st.overlays[k] = not st.overlays[k]
            return "HANDLED"
    if in_rect(ly["fit_btn"], mx, my):
        st.fit_view(ly["canvas"])
        return "HANDLED"
    for k, rect in ly["sim_btns"].items():
        if not in_rect(rect, mx, my):
            continue
        if k == "SIMULATE":
            st.sim_running = not st.sim_running
        elif k == "RESET":
            st.sim_running = False
            op._rebuild_garment(context)
            st.set_notice(iface_(MSG_SIM_RESET))
        elif k == "SNAP_SAVE" and garment is not None:
            sname = "Snap_%d" % (len(st.snapshots) + 1)
            manage_pattern_snapshots(garment, mode="SAVE", snapshot_name=sname)
            if sname not in st.snapshots:
                st.snapshots.append(sname)
            st.set_notice(iface_(MSG_SNAPSHOT_SAVED, name=sname))
        elif k == "SNAP_RESTORE" and garment is not None and st.snapshots:
            sname = st.snapshots[-1]
            st.sim_running = False
            op._close_sim()
            manage_pattern_snapshots(garment, mode="RESTORE", snapshot_name=sname, scene=context.scene, body_obj=body)
            restored_g = read_garment_graph(garment, allow_fallback=False)
            if restored_g is not None:
                st.reload_from_graph(restored_g, read_panel_fabrics(garment.data))
            st.sim_stats["verts"] = len(garment.data.vertices)
            st.set_notice(iface_(MSG_SNAPSHOT_RESTORED, name=sname))
        elif k == "THICKEN_COL":
            st.thicken_collision_only = not st.thicken_collision_only
            op._close_sim()
        return "HANDLED"
    if in_rect(ly["panel_nav"], mx, my):
        rx, _ry, rw, _rh = ly["panel_nav"]
        st.cycle_panel(-1 if mx < rx + 0.5 * rw else 1)
        return "HANDLED"
    if in_rect(ly["fabric_nav"], mx, my):
        rx, _ry, rw, _rh = ly["fabric_nav"]
        st.cycle_fabric_preset(-1 if mx < rx + 0.5 * rw else 1)
        op._sync_fabric(context)
        return "HANDLED"
    for bkey, rect in ly["behavior_btns"].items():
        if in_rect(rect, mx, my):
            st.set_active_fabric(behavior=bkey)
            op._sync_fabric(context)
            return "HANDLED"
    for pspec in FABRIC_PARAMS:
        pkey = pspec[0]
        cell = ly["param_cells"][pkey]
        if in_rect(cell["minus"], mx, my):
            st.nudge_fabric_param(pkey, -1, fine=fine)
            op._sync_fabric(context)
            return "HANDLED"
        if in_rect(cell["plus"], mx, my):
            st.nudge_fabric_param(pkey, 1, fine=fine)
            op._sync_fabric(context)
            return "HANDLED"
        if in_rect(cell["box"], mx, my):
            st.dragging = "SCRUB"
            st.scrub_param = pkey
            st.scrub_start_val = float(st.active_fabric().get(pkey, 0.0))
            st.drag_origin_px = (mx, my)
            return "HANDLED"
    return None


def _zoom_canvas(st, crect, mx, my, factor):
    before = st.canvas_to_world_mm(mx, my, crect)
    st.zoom = max(0.06, min(2.5, st.zoom * factor))
    after = st.canvas_to_world_mm(mx, my, crect)
    st.pan_mm[0] += before[0] - after[0]
    st.pan_mm[1] += before[1] - after[1]


def _update_hover(st, ly, mx, my, scale, bypass_snap):
    st.hover_tooltip = ""
    for k in SNAP_KEYS:
        if in_rect(ly["snaps"][k], mx, my):
            st.hover_tooltip = iface_(SNAP_TOOLTIPS[k])
            st.hover_vert = st.hover_edge = st.cursor_mm = st.snap_target_mm = None
            return
    if in_rect(ly["canvas"], mx, my):
        wx, wy = st.canvas_to_world_mm(mx, my, ly["canvas"])
        (sx, sy), hit = st.snap_point_with_hit(wx, wy, bypass=bypass_snap, scale=scale)
        st.cursor_mm = (sx, sy)
        st.snap_target_mm = (sx, sy) if hit else None
        st.hover_vert = st.pick_vertex(mx, my, ly["canvas"], pick_px=10.0 * scale)
        st.hover_edge = st.pick_edge(mx, my, ly["canvas"], pick_px=8.0 * scale) if st.hover_vert is None else None
    else:
        st.hover_vert = st.hover_edge = st.cursor_mm = st.snap_target_mm = None


def handle_key_press(op, context, event):
    st, ly = op._state, op._layout
    cmd = bool(event.ctrl or event.oskey)
    if cmd and event.type == "Z":
        ok = st.redo() if event.shift else st.undo()
        if ok:
            op._rebuild_garment(context) if st.dirty_mesh else op._sync_fabric(context)
            st.set_notice(iface_(MSG_REDO if event.shift else MSG_UNDO))
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}
    if cmd and event.type == "Y":
        if st.redo():
            op._rebuild_garment(context) if st.dirty_mesh else op._sync_fabric(context)
            st.set_notice(iface_(MSG_REDO))
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}
    if cmd or event.alt:
        # Never swallow global Blender chords like Ctrl+S, Cmd+S, Alt+Q, etc.
        return {"PASS_THROUGH"}
    if event.type == "ESC":
        if st.draft_pts_mm or st.sew_first is not None:
            st.draft_pts_mm.clear()
            st.sew_first = None
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        op._finish(context, commit=False)
        return {"CANCELLED"}
    if event.type in {"RET", "NUMPAD_ENTER"}:
        if st.draft_pts_mm and st.commit_draft():
            op._rebuild_garment(context)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        op._finish(context, commit=True)
        return {"FINISHED"}
    if event.type == "SPACE":
        st.sim_running = not st.sim_running
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}
    if event.type == "F":
        st.fit_view(ly["canvas"])
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}
    if event.type == "R" and st.reverse_last_seam():
        op._rebuild_garment(context)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}
    if event.type == "K":
        nxt = st.cycle_selected_seam_kind()
        if nxt is not None:
            op._rebuild_garment(context)
            st.set_notice(iface_(MSG_SEAM_KIND, kind=nxt))
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
    if event.type in {"X", "DEL", "BACK_SPACE"}:
        if st.delete_selected_vertex():
            op._rebuild_garment(context)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if st.delete_selected_seam():
            op._rebuild_garment(context)
            st.set_notice(iface_(MSG_SEAM_DELETED))
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
    return None


def route_pointer_event(op, context, event, mx, my):
    st, ly = op._state, op._layout
    scale = float(ly.get("scale", 1.0))

    if st.dragging == "CLOTH_3D":
        if event.type == "MOUSEMOVE":
            tgt_3d = op._ray_hit_3d_garment(context, event, depth_ref=st.grab_target)
            if tgt_3d is not None:
                update_live_grab(op._sess, tgt_3d, st)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            end_live_grab(op._sess, st)
            st.dragging = None
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        return {"RUNNING_MODAL"}

    if not in_rect(ly["pane"], mx, my) and st.dragging is None:
        if event.type == "LEFTMOUSE" and event.value == "PRESS" and not (event.alt or event.ctrl or event.shift):
            hit_3d = op._ray_hit_3d_garment(context, event)
            if hit_3d is not None:
                body, garment = op._objects(context)
                if garment is not None and garment.data is not None:
                    if st.dirty_mesh:
                        garment = op._rebuild_garment(context)
                    if op._sess is None:
                        op._sess, op._sim_ctx = build_live_session(garment, body, st.thicken_collision_only, context.view_layer)
                    if begin_live_grab(op._sess, hit_3d, st):
                        st.dragging, st.sim_running = "CLOTH_3D", True
                        context.area.tag_redraw()
                        return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    if event.type == "MIDDLEMOUSE":
        if event.value == "RELEASE":
            if st.dragging == "PAN":
                st.dragging = None
            return {"RUNNING_MODAL"}
        if event.value == "PRESS" and in_rect(ly["canvas"], mx, my):
            st.dragging, st.drag_last_mm = "PAN", (mx, my)
            return {"RUNNING_MODAL"}

    if event.type == "TRACKPADPAN" and in_rect(ly["canvas"], mx, my):
        dx, dy = float(event.mouse_x - event.mouse_prev_x), float(event.mouse_y - event.mouse_prev_y)
        st.pan_mm[0] += dx / max(st.zoom, 0.04)
        st.pan_mm[1] += dy / max(st.zoom, 0.04)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    if event.type == "TRACKPADZOOM" and in_rect(ly["canvas"], mx, my):
        delta = float(event.mouse_y - event.mouse_prev_y)
        _zoom_canvas(st, ly["canvas"], mx, my, math.exp(delta * 0.01))
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
        if in_rect(ly["canvas"], mx, my):
            _zoom_canvas(st, ly["canvas"], mx, my, 1.14 if event.type == "WHEELUPMOUSE" else (1.0 / 1.14))
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        for pspec in FABRIC_PARAMS:
            pkey = pspec[0]
            if in_rect(ly["param_cells"][pkey]["box"], mx, my):
                st.nudge_fabric_param(pkey, 1 if event.type == "WHEELUPMOUSE" else -1, fine=event.shift)
                op._sync_fabric(context)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}

    if event.type == "MOUSEMOVE":
        if st.dragging == "PAN":
            st.pan_mm[0] -= (mx - st.drag_last_mm[0]) / max(st.zoom, 0.04)
            st.pan_mm[1] -= (my - st.drag_last_mm[1]) / max(st.zoom, 0.04)
            st.drag_last_mm = (mx, my)
        elif st.dragging == "SCRUB" and st.scrub_param is not None:
            st.set_fabric_param_scrub(st.scrub_param, st.scrub_start_val, mx - st.drag_origin_px[0], fine=event.shift)
            op._sync_fabric(context)
        elif st.dragging == "VERT" and st.selected_vert is not None:
            if not st.drag_moved and math.hypot(mx - st.drag_origin_px[0], my - st.drag_origin_px[1]) >= 4.0 * scale:
                st.push_undo()
                st.drag_moved = True
            if st.drag_moved:
                st.drag_vertex_to(st.selected_vert[0], st.selected_vert[1], mx, my, ly["canvas"], bypass_snap=event.shift, scale=scale)
        elif st.dragging == "PANEL":
            if not st.drag_moved and math.hypot(mx - st.drag_origin_px[0], my - st.drag_origin_px[1]) >= 4.0 * scale:
                st.drag_moved = True
            if st.drag_moved:
                wx, wy = st.canvas_to_world_mm(mx, my, ly["canvas"])
                st.move_panel_by_mm(st.active_panel_idx, wx - st.drag_last_mm[0], wy - st.drag_last_mm[1])
                st.drag_last_mm = (wx, wy)
        else:
            _update_hover(st, ly, mx, my, scale, event.shift)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    if event.type == "LEFTMOUSE" and event.value == "RELEASE":
        was_vert = (st.dragging == "VERT" and st.drag_moved)
        st.dragging, st.scrub_param, st.drag_moved, st.snap_target_mm = None, None, False, None
        if was_vert and st.dirty_mesh:
            op._rebuild_garment(context)
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    if event.type == "RIGHTMOUSE" and event.value == "PRESS" and in_rect(ly["canvas"], mx, my):
        if st.tool in ("DRAW_PANEL", "INTERNAL_LINE") and st.commit_draft():
            op._rebuild_garment(context)
        elif st.tool == "SELECT":
            eh = st.pick_edge(mx, my, ly["canvas"], pick_px=8.0 * scale)
            if eh is not None:
                st.insert_vertex_on_edge(eh[0], eh[1], mx, my, ly["canvas"], scale=scale)
                op._rebuild_garment(context)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    if event.type == "LEFTMOUSE" and event.value == "PRESS":
        if event.alt and in_rect(ly["canvas"], mx, my):
            st.dragging, st.drag_last_mm = "PAN", (mx, my)
            return {"RUNNING_MODAL"}
        res = handle_ui_click(op, context, mx, my, fine=event.shift)
        if res in ("FINISHED", "CANCELLED"):
            return {res}
        if res == "HANDLED":
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if in_rect(ly["canvas"], mx, my):
            if st.tool in ("DRAW_PANEL", "INTERNAL_LINE"):
                if st.add_draft_point(mx, my, ly["canvas"], bypass_snap=event.shift, scale=scale):
                    op._rebuild_garment(context)
            elif st.tool == "SEW_EDGES":
                eh = st.pick_edge(mx, my, ly["canvas"], pick_px=9.0 * scale)
                if eh is not None:
                    seam = st.click_sew_edge(eh[0], eh[1])
                    if seam is not None:
                        st.set_notice(iface_(MSG_SEAM_ADDED, a=seam["panel_a"], b=seam["panel_b"]))
                        op._rebuild_garment(context)
            else:
                vh = st.pick_vertex(mx, my, ly["canvas"], pick_px=10.0 * scale)
                if vh is not None:
                    st.active_panel_idx, st.selected_vert, st.dragging = vh[0], vh, "VERT"
                    st.drag_origin_px, st.drag_moved = (mx, my), False
                else:
                    sh = st.pick_seam(mx, my, ly["canvas"], pick_px=9.0 * scale)
                    if sh >= 0:
                        st.selected_seam_idx, st.selected_vert = sh, None
                    else:
                        ph = st.pick_panel(mx, my, ly["canvas"])
                        if ph >= 0:
                            st.active_panel_idx, st.selected_vert, st.selected_seam_idx = ph, None, -1
                            st.dragging, st.drag_origin_px, st.drag_moved = "PANEL", (mx, my), False
                            st.drag_last_mm = st.canvas_to_world_mm(mx, my, ly["canvas"])
            context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    return {"RUNNING_MODAL"}
