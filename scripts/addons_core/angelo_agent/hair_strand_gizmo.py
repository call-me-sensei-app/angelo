# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Viewport Click-Strand Spline Gizmo, Live Semantic Diff Overlay & Turnaround 2D Epipolar Rail Tracer (Entry #6)."""

import json
import math

import bpy
from bpy.app.handlers import persistent
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
import numpy as np

from . import hair_lock_patch as lock_patch
from .ui_text import rpt_

_GIZMO_STATE = {
    "active": False,
    "root_name": "",
    "lock_id": "",
    "control_points": [],      # list of (x, y, z)
    "selected_pt": -1,
    "handle_3d": None,
    "handle_hud": None,
}

_ORANGE_HIGHLIGHT = (0.98, 0.52, 0.14, 0.95)
_BLUE_CENTERLINE = (0.22, 0.58, 0.98, 0.95)
_NODE_COLOR = (0.95, 0.97, 1.0, 0.98)
_NODE_ACTIVE = (1.0, 0.72, 0.18, 1.0)


def epipolar_rail_pair_to_lock_spec(
    lock_id,
    front_left_px,
    front_right_px,
    side_center_px,
    *,
    img_w=512,
    img_h=512,
    bounds_front=(-0.22, 0.22, 1.35, 1.79),
    bounds_side=(-0.22, 0.22, 1.35, 1.79),
    thickness_mm=5.5,
):
    """Triangulate Front left/right rails + Side centerline along shared horizontal epipolar lines into a spline_3d lock."""
    fl = np.asarray(front_left_px, dtype=np.float64)
    fr = np.asarray(front_right_px, dtype=np.float64)
    sc = np.asarray(side_center_px, dtype=np.float64)
    if len(fl) < 2 or len(fr) < 2 or len(sc) < 2:
        raise ValueError("Epipolar rail triangulation requires at least 2 points per rail")
    n = max(len(fl), len(fr), len(sc))

    def _resamp2d(pts):
        u0 = np.linspace(0.0, 1.0, len(pts))
        u1 = np.linspace(0.0, 1.0, n)
        return np.column_stack([np.interp(u1, u0, pts[:, 0]), np.interp(u1, u0, pts[:, 1])])

    fl_r, fr_r, sc_r = _resamp2d(fl), _resamp2d(fr), _resamp2d(sc)
    fc_r = 0.5 * (fl_r + fr_r)

    fx0, fx1, fz0, fz1 = [float(v) for v in bounds_front]
    sy0, sy1, sz0, sz1 = [float(v) for v in bounds_side]
    x_w = fx0 + (fc_r[:, 0] / max(img_w - 1, 1)) * (fx1 - fx0)
    z_w = fz1 - (fc_r[:, 1] / max(img_h - 1, 1)) * (fz1 - fz0)
    # Match Side Y via horizontal epipolar correspondence on shared vertical coordinate (image row y)
    side_y_sorted_idx = np.argsort(sc_r[:, 1])
    side_row = sc_r[side_y_sorted_idx, 1]
    side_col = sc_r[side_y_sorted_idx, 0]
    y_col_epipolar = np.interp(fc_r[:, 1], side_row, side_col)
    y_w = sy0 + (y_col_epipolar / max(img_w - 1, 1)) * (sy1 - sy0)

    width_px = np.linalg.norm(fr_r - fl_r, axis=1)
    mm_per_px = (fx1 - fx0) * 1000.0 / max(img_w, 1)
    widths_mm = np.maximum(2.5, width_px * mm_per_px)
    return {
        "id": str(lock_id),
        "mode": "spline_3d",
        "points_xyz": np.round(np.column_stack([x_w, y_w, z_w]), 5).tolist(),
        "widths_mm": np.round(widths_mm, 3).tolist(),
        "thickness_mm": float(thickness_mm),
        "samples_v": int(n),
        "profile": "CRESCENT",
    }


def _draw_strand_gizmo_3d():
    if not _GIZMO_STATE["active"] or not _GIZMO_STATE["control_points"]:
        return
    pts = _GIZMO_STATE["control_points"]
    if len(pts) < 2:
        return
    shader_line = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    shader_pt = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.depth_test_set("NONE")
    gpu.state.blend_set("ALPHA")
    try:
        # Blue centerline spline
        vp = gpu.state.viewport_get()
        shader_line.bind()
        shader_line.uniform_float("viewportSize", (float(vp[2]), float(vp[3])))
        shader_line.uniform_float("lineWidth", 3.0)
        shader_line.uniform_float("color", _BLUE_CENTERLINE)
        segs = []
        for i in range(len(pts) - 1):
            segs.extend([pts[i], pts[i + 1]])
        batch_for_shader(shader_line, "LINES", {"pos": segs}).draw(shader_line)

        # Orange highlight bounding segments for active strand (supports nested Trunk -> Branch -> Twig locks)
        root = bpy.data.objects.get(_GIZMO_STATE["root_name"])
        if root is not None:
            for ch in root.children_recursive:
                if ch.type == "MESH" and ch.get("angelo_hair_lock_id") == _GIZMO_STATE["lock_id"]:
                    mw = ch.matrix_world
                    edge_pts = []
                    for e in ch.data.edges[:600]:
                        edge_pts.append(tuple(mw @ ch.data.vertices[e.vertices[0]].co))
                        edge_pts.append(tuple(mw @ ch.data.vertices[e.vertices[1]].co))
                    if edge_pts:
                        shader_line.uniform_float("lineWidth", 1.5)
                        shader_line.uniform_float("color", _ORANGE_HIGHLIGHT)
                        batch_for_shader(shader_line, "LINES", {"pos": edge_pts}).draw(shader_line)
                    break

        # Circular control nodes
        gpu.state.point_size_set(10.0)
        shader_pt.bind()
        shader_pt.uniform_float("color", _NODE_COLOR)
        batch_for_shader(shader_pt, "POINTS", {"pos": pts}).draw(shader_pt)
        sel = _GIZMO_STATE["selected_pt"]
        if 0 <= sel < len(pts):
            gpu.state.point_size_set(14.0)
            shader_pt.uniform_float("color", _NODE_ACTIVE)
            batch_for_shader(shader_pt, "POINTS", {"pos": [pts[sel]]}).draw(shader_pt)
    finally:
        gpu.state.point_size_set(1.0)
        gpu.state.blend_set("NONE")
        gpu.state.depth_test_set("LESS_EQUAL")


def clear_strand_gizmo():
    _GIZMO_STATE["active"] = False
    _GIZMO_STATE["control_points"] = []
    _GIZMO_STATE["selected_pt"] = -1
    for key in ("handle_3d", "handle_hud"):
        h = _GIZMO_STATE[key]
        if h is not None:
            _GIZMO_STATE[key] = None
            try:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
            except (ValueError, ReferenceError, RuntimeError):
                pass


def activate_strand_gizmo(root_obj, lock_id):
    """Select a single strand for interactive spline-gizmo editing (rebuilds ONLY that lock on drag)."""
    raw = root_obj.get("angelo_hair_spec_json")
    if not raw:
        raise ValueError(f"'{root_obj.name}' has no angelo_hair_spec_json")
    spec = json.loads(raw)
    _, _, lock = lock_patch._find_lock_in_spec(spec, lock_id)
    if lock is None or "points_xyz" not in lock:
        raise KeyError(f"Editable spline lock {lock_id!r} not found on '{root_obj.name}'")
    _GIZMO_STATE["active"] = True
    _GIZMO_STATE["root_name"] = root_obj.name
    _GIZMO_STATE["lock_id"] = str(lock_id)
    _GIZMO_STATE["control_points"] = [tuple(float(c) for c in pt[:3]) for pt in lock["points_xyz"]]
    _GIZMO_STATE["selected_pt"] = 0
    if not bpy.app.background and _GIZMO_STATE["handle_3d"] is None:
        _GIZMO_STATE["handle_3d"] = bpy.types.SpaceView3D.draw_handler_add(_draw_strand_gizmo_3d, (), "WINDOW", "POST_VIEW")
    return {"root": root_obj.name, "lock_id": str(lock_id), "control_point_count": len(_GIZMO_STATE["control_points"])}


def drag_strand_gizmo_point(scene, point_index, new_xyz):
    """Apply a live spline-gizmo control point drag in-place and sync back to ``angelo_hair_spec_json``."""
    if not _GIZMO_STATE["active"]:
        raise ValueError("Strand spline gizmo is not active")
    root = bpy.data.objects.get(_GIZMO_STATE["root_name"])
    if root is None:
        clear_strand_gizmo()
        raise ValueError("Active hair root no longer exists")
    receipt = lock_patch.apply_in_place_lock_patches(
        scene,
        root,
        [{"op": "move_point", "lock_id": _GIZMO_STATE["lock_id"], "point_index": int(point_index), "xyz": list(new_xyz)}],
    )
    _GIZMO_STATE["control_points"][int(point_index)] = tuple(float(c) for c in new_xyz[:3])
    _GIZMO_STATE["selected_pt"] = int(point_index)
    return receipt


class ANGELO_OT_hair_strand_gizmo(bpy.types.Operator):
    bl_idname = "angelo.hair_strand_gizmo"
    bl_label = "Edit Hair Strand Spline Gizmo"
    bl_description = "Click a stylized hair lock to show its orange highlight & blue centerline spline handles"
    bl_options = {"REGISTER", "UNDO"}

    lock_id: bpy.props.StringProperty(name="Lock ID", default="")
    clear: bpy.props.BoolProperty(name="Clear Gizmo", default=False)

    def execute(self, context):
        if self.clear:
            clear_strand_gizmo()
            return {"FINISHED"}
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_("Select a hair lock or hair spec root first"))
            return {"CANCELLED"}
        root = None
        cur = obj
        seen = set()
        while cur is not None and id(cur) not in seen:
            seen.add(id(cur))
            if cur.get("angelo_hair_spec_json"):
                root = cur
                break
            cur = cur.parent
        lid = self.lock_id or (str(obj.get("angelo_hair_lock_id") or "") if obj != root else "")
        if root is None or not lid:
            self.report({"ERROR"}, rpt_("Active object is not part of a StylizedHairSpec lock hierarchy"))
            return {"CANCELLED"}
        activate_strand_gizmo(root, lid)
        return {"FINISHED"}


@persistent
def _on_load_pre(*_args):
    clear_strand_gizmo()


def register():
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    clear_strand_gizmo()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)


CLASSES = (ANGELO_OT_hair_strand_gizmo,)
