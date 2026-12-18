# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live-trail guards, overlay refresh, transactional rollback, and pointer-drag helpers for Motion Trails."""

import math
import time

try:
    import bpy
    from bpy_extras import view3d_utils
    from mathutils import Vector
except ImportError:
    bpy = view3d_utils = Vector = None

from . import (
    animator_sliders_core as sl_core,
    animator_tools_math as tmath,
    input_policy,
    live_windows,
    viewport_hud,
)
from .animator_trails_sampling import (
    _strict_active_slot_fcurves,
    capture_mesh_ghosts,
    nudge_motion_trail_bezier_handle,
    nudge_motion_trail_keyframe,
)


def _tag_anim_editors_redraw(context=None):
    """Redraw 3D Viewports, Graph Editors, and Dope Sheets via ``live_windows`` for live F-Curve sync."""
    if bpy is None:
        return
    try:
        ctx = context or bpy.context
        window = getattr(ctx, "window", None)
        for area in live_windows.areas(window):
            if area.type in ("VIEW_3D", "GRAPH_EDITOR", "DOPESHEET_EDITOR"):
                area.tag_redraw()
    except Exception:
        pass


def _depsgraph_hits_live_target(overlay, scene, depsgraph):
    """Return True if ``depsgraph.updates`` touches the live trail target, its action, or active camera."""
    updates = getattr(depsgraph, "updates", None) if depsgraph is not None else None
    if updates is None:
        return True
    if not updates:
        return False
    target_name = overlay["live_target"]
    tgt = scene.objects.get(target_name) if (scene is not None and target_name) else None
    tgt_ad = getattr(tgt, "animation_data", None) if tgt is not None else None
    cam = getattr(scene, "camera", None) if (overlay["live_space"] == "CAMERA" and scene is not None) else None
    watched = {x for x in (tgt, getattr(tgt, "data", None), getattr(tgt_ad, "action", None), cam) if x is not None}
    return any(
        (orig := getattr(u.id, "original", u.id)) in watched or getattr(orig, "name", None) == target_name
        for u in updates
    )


def _is_live_trail_blocked(bpy_mod):
    """Return True while playback or a modal transform/edit tool is active so trail sampling waits cleanly."""
    if bpy_mod is None:
        return False
    ctx = getattr(bpy_mod, "context", None)
    if getattr(getattr(ctx, "screen", None), "is_animation_playing", False):
        return True
    try:
        from . import edit_tool_hold
        if edit_tool_hold.running():
            return True
    except Exception:
        pass
    wm = getattr(ctx, "window_manager", None)
    if wm is not None:
        try:
            return bool(input_policy.operations(wm))
        except Exception:
            pass
    return False


def refresh_cached_ghosts(overlay, install_fn, scene, view_layer=None):
    """Refresh active Speed Ghosts and their speed badges atomically when a ghost config is installed."""
    cfg = overlay.get("ghost_cfg")
    if not cfg or scene is None:
        return
    mesh = scene.objects.get(cfg.get("mesh") or "")
    if mesh is None or mesh.type != "MESH":
        return
    try:
        res = capture_mesh_ghosts(
            scene,
            mesh,
            frames=cfg.get("frames"),
            ghost_mode=cfg.get("ghost_mode", "WIREFRAME"),
            color_by_speed=bool(cfg.get("color_by_speed", False)),
            view_layer=view_layer,
        )
        install_fn(
            past_lines=res["past_lines"],
            future_lines=res["future_lines"],
            ghost_colored_lines=res["ghost_colored_lines"],
            ghost_line_colors=res["ghost_line_colors"],
            ghost_tris=res["ghost_tris"],
            ghost_tri_colors=res["ghost_tri_colors"],
            ghost_points=res["ghost_points"],
            ghost_point_colors=res["ghost_point_colors"],
            ghost_labels=res["speed_labels"] if cfg.get("color_by_speed") else [],
        )
    except Exception:
        pass


def refresh_active_overlays(overlay, overlay_active_fn, sample_fn, install_fn, scene, view_layer=None):
    """Refresh any active displayed motion trail and cached speed ghosts after a timing edit."""
    if not overlay_active_fn() or scene is None:
        return
    tcfg = overlay.get("trail_cfg")
    if tcfg:
        tgt = scene.objects.get(tcfg.get("target") or "")
        if tgt is not None:
            try:
                res = sample_fn(
                    scene,
                    tgt,
                    bone_name=tcfg.get("bone_name", ""),
                    frame_start=int(tcfg.get("frame_start", 1)),
                    frame_end=int(tcfg.get("frame_end", 24)),
                    space=tcfg.get("space", "WORLD"),
                    view_layer=view_layer,
                )
                install_fn(
                    trail_lines=res["trail_lines"],
                    trail_colors=res["trail_colors"],
                    trail_beads=res["trail_beads"],
                    trail_knots=res["trail_knots"],
                    trail_handle_lines=res["trail_handle_lines"],
                    trail_handle_points=res["trail_handle_points"],
                    trail_labels=res["speed_labels"],
                    trail_space=res["space"],
                )
            except Exception:
                pass
    refresh_cached_ghosts(overlay, install_fn, scene, view_layer=view_layer)
    _tag_anim_editors_redraw()


def _capture_trail_transaction(scene, target_obj, bone_name):
    """Capture full reversible snapshot of target (and connected parent) curves & static transforms."""
    bone_names = [bone_name] if bone_name else None
    parent_bone = ""
    if target_obj.type == "ARMATURE" and bone_name and bone_name in target_obj.pose.bones:
        pb = target_obj.pose.bones[bone_name]
        if pb.bone.use_connect and pb.parent is not None:
            parent_bone = pb.parent.name
            bone_names = [bone_name, parent_bone]

    entries = sl_core._collect_target_entries(
        scene, target_obj, bone_names=bone_names, include_shape_keys=False, only_selected_bones=False,
    )
    fcurve_snaps = sl_core._snapshot_fcurves(entries) if entries else {}
    existing_curve_keys = {
        (fc.data_path, int(fc.array_index)) for fc in _strict_active_slot_fcurves(target_obj)
    }

    static_transforms = []
    entities = []
    if target_obj.type == "ARMATURE" and bone_name and bone_name in target_obj.pose.bones:
        entities.append(("POSE_BONE", bone_name, target_obj.pose.bones[bone_name]))
        if parent_bone and parent_bone in target_obj.pose.bones:
            entities.append(("POSE_BONE", parent_bone, target_obj.pose.bones[parent_bone]))
    else:
        entities.append(("OBJECT", "", target_obj))
    for kind, bnm, ent in entities:
        static_transforms.append((
            kind,
            bnm,
            tuple(float(v) for v in ent.location),
            str(ent.rotation_mode),
            tuple(float(v) for v in ent.rotation_euler),
            tuple(float(v) for v in ent.rotation_quaternion),
            tuple(float(v) for v in ent.rotation_axis_angle),
        ))

    ad = getattr(target_obj, "animation_data", None)
    return {
        "fcurve_snaps": fcurve_snaps,
        "existing_curve_keys": existing_curve_keys,
        "static_transforms": static_transforms,
        "had_action": bool(ad is not None and ad.action is not None),
    }


def _restore_trail_transaction(scene, target_obj, tx, view_layer=None):
    """Restore exact pre-edit F-Curves, prune transaction-created curves, and restore static transforms."""
    if target_obj is None or not tx:
        return
    # Remove any curves newly created during the edit session/drag.
    existing_keys = tx.get("existing_curve_keys", set())
    try:
        from . import anim_channels
        bag = anim_channels.channelbag(target_obj, ensure=False)
        if bag is not None and hasattr(bag, "fcurves"):
            for fc in list(bag.fcurves):
                if (fc.data_path, int(fc.array_index)) not in existing_keys:
                    bag.fcurves.remove(fc)
    except Exception:
        pass
    snaps = tx.get("fcurve_snaps")
    if snaps:
        sl_core._restore_fcurves(snaps)
    for kind, bnm, loc, rmode, reul, rquat, raa in tx.get("static_transforms", ()):
        ent = target_obj.pose.bones.get(bnm) if (kind == "POSE_BONE" and target_obj.type == "ARMATURE") else target_obj
        if ent is None:
            continue
        ent.location = loc
        ent.rotation_mode = rmode
        ent.rotation_euler = reul
        ent.rotation_quaternion = rquat
        ent.rotation_axis_angle = raa
    if view_layer is not None:
        view_layer.update()


def refresh_modal_trail(op, overlay, sample_fn, install_fn, context, *, install=True):
    """Re-sample trail knots/handles for an active edit modal and optionally refresh the GPU overlay."""
    res = sample_fn(
        context.scene,
        op._target,
        bone_name=op._bone_name,
        frame_start=op._fs,
        frame_end=op._fe,
        space=op._space,
        view_layer=context.view_layer,
    )
    if install:
        install_fn(
            trail_lines=res["trail_lines"],
            trail_colors=res["trail_colors"],
            trail_beads=res["trail_beads"],
            trail_knots=res["trail_knots"],
            trail_handle_lines=res["trail_handle_lines"],
            trail_handle_points=res["trail_handle_points"],
            trail_labels=res["speed_labels"],
            trail_space=res["space"],
            trail_cfg={
                "target": op._target.name,
                "bone_name": op._bone_name,
                "frame_start": op._fs,
                "frame_end": op._fe,
                "space": op._space,
            },
        )
    kset = set(res["knot_frames"])
    op._cur_knots = {f: Vector(pos) for f, pos in res["samples"] if f in kset}
    op._cur_handles = {
        (int(h["frame"]), str(h["side"])): Vector(h["handle_pos"]) for h in res["trail_handles"]
    }
    op._cur_handle_disp = {
        (int(h["frame"]), str(h["side"])): Vector(h["display_pos"]) for h in res["trail_handles"]
    }
    op._cur_speeds = dict(res.get("speeds_mps") or ())
    op._cam_disp_to_world = dict(res.get("cam_disp_to_world") or ())
    if op._active_kind == "HANDLE" and (op._active_frame, op._active_side) in op._cur_handle_disp:
        p = op._cur_handle_disp[(op._active_frame, op._active_side)]
        overlay["active_pick_point"] = (float(p.x), float(p.y), float(p.z))
    elif op._active_frame in op._cur_knots:
        p = op._cur_knots[op._active_frame]
        overlay["active_pick_point"] = (float(p.x), float(p.y), float(p.z))
    return res


def pick_trail_element(op, context, mouse_xy, *, prefer_handle=False):
    """Pick knot or 3D Bezier handle (knots within 14px win unless Alt pulls a handle; collapsed handles never block knots)."""
    scale = viewport_hud.ui_scale(context)
    mx, my = float(mouse_xy[0]), float(mouse_xy[1])
    knot_win_r = 14.0 * scale
    handle_r = 22.0 * scale
    knot_r = 44.0 * scale
    min_sep = 8.0 * scale

    best_k, best_kd = None, knot_r
    knot_2d = {}
    for f, pos in (op._cur_knots or {}).items():
        p2d = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, pos)
        if p2d is not None:
            knot_2d[f] = p2d
            d = math.hypot(p2d.x - mx, p2d.y - my)
            if d < best_kd:
                best_k, best_kd = f, d

    best_h, best_hd = None, handle_r
    for (f, side), pos in (op._cur_handle_disp or {}).items():
        p2d = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, pos)
        if p2d is None:
            continue
        kp2d = knot_2d.get(f)
        if not prefer_handle and kp2d is not None:
            if math.hypot(p2d.x - kp2d.x, p2d.y - kp2d.y) < min_sep:
                continue
        d = math.hypot(p2d.x - mx, p2d.y - my)
        if d < best_hd:
            best_h, best_hd = (f, side), d

    # Direct hit on knot center wins over handles unless Alt is held to pull out a handle.
    if best_k is not None and best_kd <= knot_win_r and not prefer_handle:
        return "KNOT", best_k, ""
    if best_h is not None:
        return "HANDLE", best_h[0], best_h[1]
    if best_k is not None:
        return "KNOT", best_k, ""
    return None, None, ""


def display_delta_to_world(op, frame, delta_disp):
    """Convert display-space delta back to world space at ``frame`` when editing in Camera space."""
    if op._space != "CAMERA":
        return delta_disp
    m3 = (op._cam_disp_to_world or {}).get(int(frame))
    if m3 is None:
        return delta_disp
    w = tmath._mat3_mul_vec(m3, (float(delta_disp.x), float(delta_disp.y), float(delta_disp.z)))
    return Vector(w)


def apply_axis_constraint(op, delta):
    if op._axis_lock == "X":
        return Vector((delta.x, 0.0, 0.0))
    if op._axis_lock == "Y":
        return Vector((0.0, delta.y, 0.0))
    if op._axis_lock == "Z":
        return Vector((0.0, 0.0, delta.z))
    return delta


def handle_modal_leftmouse(op, overlay, context, event, refresh_ghosts_fn):
    """Handle LEFTMOUSE press/release for knot/handle drag begin and commit."""
    if event.value == "PRESS" and context.region_data is not None:
        kind, frm, side = op._pick_element(
            context, (event.mouse_region_x, event.mouse_region_y), prefer_handle=bool(event.alt),
        )
        if kind is not None:
            op._active_kind, op._active_frame, op._active_side = kind, frm, side
            op._drag_tx = _capture_trail_transaction(context.scene, op._target, op._bone_name)
            op._dragging = True
            op._drag_dist_m = 0.0
            op._last_drag_refresh = 0.0
            if kind == "HANDLE" and (frm, side) in (op._cur_handle_disp or {}):
                p = op._cur_handle_disp[(frm, side)]
                op._drag_start_world = p.copy()
                overlay["active_pick_point"] = (float(p.x), float(p.y), float(p.z))
            elif frm in (op._cur_knots or {}):
                p = op._cur_knots[frm]
                op._drag_start_world = p.copy()
                overlay["active_pick_point"] = (float(p.x), float(p.y), float(p.z))
    elif event.value == "RELEASE":
        was_dragging = op._dragging
        op._dragging = False
        op._drag_tx = None
        op._drag_dist_m = 0.0
        if was_dragging:
            op._refresh_trail(context)
            refresh_ghosts_fn(context.scene, context.view_layer)


def handle_modal_mousemove(op, overlay, context, event, *, min_dt):
    """Handle hover picking and throttled 3D drag updates; returns ``(throttled, warning_msg)``."""
    if not op._dragging:
        h_kind, h_frm, h_side = op._pick_element(
            context, (event.mouse_region_x, event.mouse_region_y), prefer_handle=bool(event.alt),
        )
        if h_kind == "HANDLE" and (h_frm, h_side) in (op._cur_handle_disp or {}):
            hp = op._cur_handle_disp[(h_frm, h_side)]
            overlay["hover_pick_point"] = (float(hp.x), float(hp.y), float(hp.z))
        elif h_kind == "KNOT" and h_frm in (op._cur_knots or {}):
            hp = op._cur_knots[h_frm]
            overlay["hover_pick_point"] = (float(hp.x), float(hp.y), float(hp.z))
        else:
            overlay["hover_pick_point"] = None
        return False, None
    if op._active_frame is None:
        return False, None
    now = time.monotonic()
    if (now - op._last_drag_refresh) < min_dt:
        return True, None
    if op._active_kind == "HANDLE":
        cur = (op._cur_handle_disp or {}).get((op._active_frame, op._active_side))
    else:
        cur = (op._cur_knots or {}).get(op._active_frame)
    if cur is None:
        return False, None
    dst = view3d_utils.region_2d_to_location_3d(
        context.region, context.region_data, (event.mouse_region_x, event.mouse_region_y), cur,
    )
    delta_w = op._apply_axis_constraint(op._display_delta_to_world(op._active_frame, dst - cur))
    if delta_w.length <= 1e-5:
        return False, None
    try:
        if op._active_kind == "HANDLE":
            nudge_motion_trail_bezier_handle(
                context.scene, op._target, op._active_frame, op._active_side,
                (delta_w.x, delta_w.y, delta_w.z), bone_name=op._bone_name,
                view_layer=context.view_layer, aligned=bool(event.shift),
            )
        else:
            nudge_motion_trail_keyframe(
                context.scene, op._target, op._active_frame,
                (delta_w.x, delta_w.y, delta_w.z), bone_name=op._bone_name,
                view_layer=context.view_layer,
            )
        op._dirty = True
        op._last_drag_refresh = now
        op._refresh_trail(context)
        if op._drag_start_world is not None and overlay["active_pick_point"] is not None:
            op._drag_dist_m = (Vector(overlay["active_pick_point"]) - op._drag_start_world).length
    except ValueError as err:
        return False, str(err)
    return False, None
