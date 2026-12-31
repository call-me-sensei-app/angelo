# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Passive GPU Viewport Overlays for Level Blockout: Walkability Slope Map, Jump-Arc HUD, Markers & Resize Handles."""

import json
import math

import bpy
from bpy.app.handlers import persistent
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from .traversal import classify_surface_slope, resolve_player_metrics

_STATE = {
    "mode": "OFF",
    "walk_tris": [],
    "steep_tris": [],
    "wall_tris": [],
    "jump_arc": [],
    "jump_verdict": "",
    "marker_lines": [],
    "flow_lines": [],
    "handle_3d": None,
    "handle_hud": None,
}

_COL_WALK = (0.18, 0.82, 0.36, 0.36)
_COL_STEEP = (0.95, 0.72, 0.16, 0.42)
_COL_WALL = (0.88, 0.24, 0.20, 0.28)
_COL_ARC_OK = (0.20, 0.90, 0.56, 0.95)
_COL_ARC_BAD = (0.95, 0.26, 0.24, 0.95)
_COL_MARKER = (0.24, 0.84, 0.98, 0.95)
_COL_FLOW = (0.98, 0.78, 0.22, 0.95)


def _scene_metrics(scene):
    raw = scene.get("angelo_ld_player_metrics_v1") if scene is not None else None
    if raw:
        try:
            return resolve_player_metrics(json.loads(raw))
        except Exception:
            pass
    return resolve_player_metrics("FPS_STANDARD")


def rebuild_overlay_cache(scene, *, jump_result=None):
    """Collect read-only world-space GPU batches for walkability slopes, markers, flow paths, and jump arc."""
    metrics = _scene_metrics(scene)
    walk_tris, steep_tris, wall_tris = [], [], []
    marker_lines, flow_lines = [], []

    for obj in scene.objects:
        if obj.hide_viewport:
            continue
        if obj.type == "MESH" and obj.data is not None and not obj.get("angelo_ld_volume_role") in ("CUTTER", "ROOM"):
            if len(obj.data.polygons) > 25000:
                continue
            mw = obj.matrix_world
            m3 = mw.to_3x3()
            verts = obj.data.vertices
            for poly in obj.data.polygons:
                if len(poly.vertices) < 3:
                    continue
                nw = (m3 @ poly.normal).normalized() if poly.normal.length > 1e-6 else Vector((0, 0, 1))
                cls = classify_surface_slope(nw.z, metrics)
                if cls == "CEILING":
                    continue
                pts = [tuple(mw @ verts[vi].co + nw * 0.004) for vi in poly.vertices]
                bucket = walk_tris if cls == "WALKABLE" else (steep_tris if cls == "STEEP" else wall_tris)
                for k in range(1, len(pts) - 1):
                    bucket.extend([pts[0], pts[k], pts[k + 1]])
        if obj.get("angelo_ld_marker"):
            loc = obj.matrix_world.translation
            s = 0.35
            x, y, z = loc.x, loc.y, loc.z
            # Octahedral wireframe diamond glyph
            top, bot = (x, y, z + 1.6 * s), (x, y, z)
            ring = [(x + s, y, z + 0.8 * s), (x, y + s, z + 0.8 * s), (x - s, y, z + 0.8 * s), (x, y - s, z + 0.8 * s)]
            for i in range(4):
                p0, p1 = ring[i], ring[(i + 1) % 4]
                marker_lines.extend([p0, p1, top, p0, bot, p0])
        if obj.type == "CURVE" and obj.get("angelo_ld_flow_path"):
            mw = obj.matrix_world
            for sp in obj.data.splines:
                pts = [tuple(mw @ p.co[:3]) for p in (sp.bezier_points if sp.type == "BEZIER" else sp.points)]
                for i in range(len(pts) - 1):
                    flow_lines.extend([pts[i], pts[i + 1]])

    _STATE["walk_tris"] = walk_tris
    _STATE["steep_tris"] = steep_tris
    _STATE["wall_tris"] = wall_tris
    _STATE["marker_lines"] = marker_lines
    _STATE["flow_lines"] = flow_lines
    if jump_result is not None:
        arc = jump_result.get("arc_points") or []
        segs = []
        for i in range(len(arc) - 1):
            segs.extend([tuple(arc[i]), tuple(arc[i + 1])])
        _STATE["jump_arc"] = segs
        _STATE["jump_verdict"] = str(jump_result.get("verdict") or "")


def _draw_3d():
    if bpy.app.background or _STATE["mode"] == "OFF":
        return
    mode = _STATE["mode"]
    gpu.state.blend_set("ALPHA")
    prev_depth = gpu.state.depth_test_get()
    try:
        if mode in ("WALKABILITY", "ALL"):
            gpu.state.depth_test_set("LESS_EQUAL")
            tsh = gpu.shader.from_builtin("UNIFORM_COLOR")
            for tris, col in (
                (_STATE["walk_tris"], _COL_WALK),
                (_STATE["steep_tris"], _COL_STEEP),
                (_STATE["wall_tris"], _COL_WALL),
            ):
                if tris:
                    tsh.uniform_float("color", col)
                    batch_for_shader(tsh, "TRIS", {"pos": tris}).draw(tsh)
        lsh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        lsh.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        gpu.state.depth_test_set("NONE")
        if mode in ("JUMP_ARC", "ALL") and _STATE["jump_arc"]:
            ok = _STATE["jump_verdict"] in ("WALKABLE", "STEP_UP", "JUMPABLE", "MANTLE")
            lsh.uniform_float("lineWidth", 3.5)
            lsh.uniform_float("color", _COL_ARC_OK if ok else _COL_ARC_BAD)
            batch_for_shader(lsh, "LINES", {"pos": _STATE["jump_arc"]}).draw(lsh)
        if mode in ("MARKERS", "ALL"):
            if _STATE["marker_lines"]:
                lsh.uniform_float("lineWidth", 2.2)
                lsh.uniform_float("color", _COL_MARKER)
                batch_for_shader(lsh, "LINES", {"pos": _STATE["marker_lines"]}).draw(lsh)
            if _STATE["flow_lines"]:
                lsh.uniform_float("lineWidth", 3.0)
                lsh.uniform_float("color", _COL_FLOW)
                batch_for_shader(lsh, "LINES", {"pos": _STATE["flow_lines"]}).draw(lsh)
    finally:
        gpu.state.depth_test_set(prev_depth)
        gpu.state.blend_set("NONE")


def _draw_hud():
    if bpy.app.background or _STATE["mode"] == "OFF":
        return
    from ... import chat_view, ui_kit, ui_tokens

    region = getattr(bpy.context, "region", None)
    if region is None:
        return
    txt = f"LD Blockout · {_STATE['mode']}"
    if _STATE["jump_verdict"]:
        txt += f" · Traversal: {_STATE['jump_verdict']}"
    with ui_tokens.themed():
        tw = chat_view.measure(txt, 12.0, font=0, scale=1.0)
        bw, bh = tw + 24.0, 28.0
        x, y = max(16.0, 0.5 * (region.width - bw)), max(16.0, region.height - 54.0)
        gpu.state.blend_set("ALPHA")
        try:
            chat_view.shape(x, y, bw, bh, ui_tokens.OVERLAY_FILL, 14.0)
            ui_kit.outline((x, y, bw, bh), 14.0, 1.0, ui_tokens.DARK["EDGE"])
            chat_view.text(txt, x + 12.0, y + 8.0, 12.0, ui_tokens.OVERLAY_TEXT, font=0)
        finally:
            gpu.state.blend_set("NONE")


def clear_overlay():
    _STATE["mode"] = "OFF"
    for k in ("walk_tris", "steep_tris", "wall_tris", "jump_arc", "marker_lines", "flow_lines"):
        _STATE[k] = []
    _STATE["jump_verdict"] = ""
    for hk in ("handle_3d", "handle_hud"):
        h = _STATE.get(hk)
        if h is not None:
            _STATE[hk] = None
            try:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
            except (ValueError, ReferenceError, RuntimeError):
                pass


def set_overlay_mode(mode, scene=None, *, jump_result=None):
    md = str(mode or "OFF").upper()
    if md == "OFF":
        clear_overlay()
        return {"overlay_mode": "OFF"}
    scene = scene or bpy.context.scene
    rebuild_overlay_cache(scene, jump_result=jump_result)
    _STATE["mode"] = md
    if not bpy.app.background:
        if _STATE["handle_3d"] is None:
            _STATE["handle_3d"] = bpy.types.SpaceView3D.draw_handler_add(_draw_3d, (), "WINDOW", "POST_VIEW")
        if _STATE["handle_hud"] is None:
            _STATE["handle_hud"] = bpy.types.SpaceView3D.draw_handler_add(_draw_hud, (), "WINDOW", "POST_PIXEL")
        from ... import live_windows
        for _w, area in live_windows.window_areas(bpy.context.window_manager):
            if area.type == "VIEW_3D":
                area.tag_redraw()
    return {
        "overlay_mode": md,
        "walkable_tris": len(_STATE["walk_tris"]) // 3,
        "steep_tris": len(_STATE["steep_tris"]) // 3,
        "markers_drawn": len(_STATE["marker_lines"]) // 24,
    }


@persistent
def _on_load_pre(*_args):
    clear_overlay()


class ANGELO_OT_ld_resize_handles(bpy.types.Operator):
    """Snap active parametric LD blockout shape's width/depth/height cleanly to metric increments."""

    bl_idname = "angelo.ld_resize_handles"
    bl_label = "Snap LD Blockout Dimensions"
    bl_description = "Resize the active parametric Level Blockout shape cleanly on the metric grid"
    bl_options = {"REGISTER", "UNDO"}

    snap_step: bpy.props.FloatProperty(name="Grid Snap (m)", default=0.25, min=0.05, max=2.0)
    delta_width: bpy.props.FloatProperty(name="Delta Width", default=0.0, min=-50.0, max=50.0)
    delta_depth: bpy.props.FloatProperty(name="Delta Depth", default=0.0, min=-50.0, max=50.0)
    delta_height: bpy.props.FloatProperty(name="Delta Height", default=0.0, min=-50.0, max=50.0)

    @classmethod
    def poll(cls, context):
        obj = getattr(context, "active_object", None)
        return obj is not None and obj.type == "MESH" and bool(obj.get("angelo_ld_shape_v1"))

    def execute(self, context):
        from .shapes import LD_SHAPE_PROP, build_or_update_ld_shape_object

        obj = context.active_object
        recipe = json.loads(obj[LD_SHAPE_PROP])
        st = max(0.05, float(self.snap_step))
        for key, delta in (("width", self.delta_width), ("depth", self.delta_depth), ("height", self.delta_height)):
            val = max(st, float(recipe.get(key, 2.0)) + float(delta))
            recipe[key] = round(round(val / st) * st, 4)
        build_or_update_ld_shape_object(context.scene, obj.name, recipe, _scene_metrics(context.scene), target_obj=obj)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_ld_resize_handles,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    clear_overlay()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
