# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D viewport gesture for strand-local texture edits. No painted data is written until release."""

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform

from . import hair_sculpt_draw as draw, hair_texture_ops as paint, input_policy, ui_tokens
from .hair_texture_math import Atlas
from .hair_texture_spec import MAX_POINTS
from .ui_text import iface_, rpt_


def preview(context):
    if context.area and context.area.type == "VIEW_3D":
        shading = context.space_data.shading
        if shading.type in {"SOLID", "WIREFRAME"}:
            shading.type = "MATERIAL"


def identity(context):
    obj = context.active_object
    if obj is None or obj.type != "MESH" or obj.mode != "OBJECT":
        return None
    mat = obj.active_material
    return (context.scene.session_uid, obj.session_uid, obj.data.session_uid, obj.active_material_index,
            mat.session_uid if mat else 0)


class Surface:
    """A drag owns a snapshot of the evaluated triangles. UV and hit IDs refer to the same triangle."""

    def __init__(self, context, obj):
        import numpy as np

        slot = obj.active_material_index
        _, stack, ids, local, count = paint.layout(obj, slot)
        self.signature = stack["signature"]
        graph = context.evaluated_depsgraph_get()
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.data
        if len(mesh.loops) > 800000 or len(mesh.vertices) > 800000:
            raise ValueError("Lower viewport subdivision before painting hair")
        self.atlas = Atlas(stack["resolution"], count)
        if "atlas_uv" in stack:
            coords = paint._read_uv(mesh, stack["atlas_uv"])
        else:
            # Newly generated faces lack an island ID until an atlas has been installed.
            corners = np.empty(len(mesh.loops), dtype=np.int32)
            mesh.loops.foreach_get("vertex_index", corners)
            if len(corners) != len(ids) or not np.array_equal(corners, [c.vertex_index for c in obj.data.loops]):
                raise ValueError("Add a Marks layer first to map this modified mesh")
            coords = self.atlas.coordinates(ids, local)
        self.coords = coords
        self.points = [evaluated.matrix_world @ v.co for v in mesh.vertices]
        self.triangles = [tuple(t.vertices) for t in mesh.loop_triangles]
        self.loops = [tuple(t.loops) if t.material_index == slot else None for t in mesh.loop_triangles]
        self.bvh = BVHTree.FromPolygons(self.points, self.triangles, all_triangles=True)

    def hit(self, context, event):
        origin, direction = draw.ray(context, event)
        visible, _, _, _, obj, _ = context.scene.ray_cast(context.evaluated_depsgraph_get(), origin, direction)
        if not visible or obj != context.active_object:
            return None
        pos, _, index, _ = self.bvh.ray_cast(origin, direction)
        if pos is None or self.loops[index] is None:
            return None
        a, b, c = (self.points[i] for i in self.triangles[index])
        uv = [Vector((*self.coords[i], 0)) for i in self.loops[index]]
        p = barycentric_transform(pos, a, b, c, *uv)
        atlas = self.atlas
        x, y = p.x * atlas.resolution, p.y * atlas.resolution
        col, row = int(x // atlas.width), int(y // atlas.height)
        strand = row * atlas.columns + col
        if min(col, row) < 0 or col >= atlas.columns or strand >= atlas.count:
            return None
        u = (x - col * atlas.width - 2.5) / float(atlas.scale[0])
        v = (y - row * atlas.height - 2.5) / float(atlas.scale[1])
        if not (-0.001 <= u <= 1.001 and -0.001 <= v <= 1.001):
            return None
        return strand, [min(1, max(0, u)), min(1, max(0, v))]


def _overlay(op, context):
    if not draw._same_view(op, context) or len(op.screen_points) < 2:
        return
    points = op.screen_points
    if op.mode == "LOOP":
        points = [*points, points[0]]
    with ui_tokens.themed():
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 3.0)
        shader.uniform_float("color", ui_tokens.AMBER)
        batch_for_shader(shader, "LINE_STRIP", {"pos": points}).draw(shader)


class ANGELO_OT_hair_texture_draw(bpy.types.Operator):
    bl_idname = "angelo.hair_texture_draw"
    bl_label = "Paint Hair Texture"
    bl_description = "Drag across one UV strand to fill it, draw a loop or brush a masked line. Esc stops painting"
    bl_options = {"BLOCKING"}

    @classmethod
    def poll(cls, context):
        return context.area and context.area.type == "VIEW_3D" and identity(context) is not None

    def invoke(self, context, event):
        if not context.region_data:
            self.report({"ERROR"}, rpt_("Start painting in the 3D Viewport"))
            return {"CANCELLED"}
        try:
            paint.target(context.active_object, context.active_object.active_material_index)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self._binding = identity(context)
        self._region_uid = context.region.session_uid
        self._scene_uid = context.scene.session_uid
        self._view_layer_name = context.view_layer.name
        self._clear()
        self._handle = draw.track_draw_handle(bpy.types.SpaceView3D.draw_handler_add(
            _overlay, (self, context), "WINDOW", "POST_PIXEL"))
        try:
            context.window_manager.modal_handler_add(self)
            context.window.cursor_modal_set("CROSSHAIR")
            context.workspace.status_text_set(iface_(
                "Drag on one strand to paint • Release to apply • Esc cancels a stroke or exits"))
        except Exception:
            self.cancel(context)
            raise
        return {"RUNNING_MODAL"}

    def _clear(self):
        self.surface = self.strand = None
        self.screen_points, self.points = [], []

    def _sample(self, context, event):
        xy = (event.mouse_region_x, event.mouse_region_y)
        if self.screen_points and (Vector(self.screen_points[-1]) - Vector(xy)).length < 1.5:
            return
        hit = self.surface.hit(context, event)
        if hit is None or (self.strand is not None and self.strand != hit[0]):
            # When the cursor crosses the silhouette, stop the mark at the first edge it reached.
            if self.strand is not None:
                self.stopped = True
            return
        self.strand, uv = hit
        if len(self.points) == MAX_POINTS:
            self.points = self.points[::2]
            self.screen_points = self.screen_points[::2]
        self.points.append(uv)
        self.screen_points.append(xy)
        context.area.tag_redraw()

    def _commit(self, context):
        from . import grant_guard
        if not self.points:
            raise ValueError("Draw on a visible strand in the active material slot")
        obj = context.active_object
        brush = context.window_manager.angelo_hair_brush
        params = {"operation": "STROKE", "slot_index": obj.active_material_index, "layer": self.layer,
                  "stroke": {"strand": self.strand, "points": self.points, "mode": self.mode,
                             "color": list(brush.color), "radius": brush.radius, "target": brush.target,
                             "softness": brush.softness, "fade_start": brush.fade_start, "fade_end": brush.fade_end,
                             "hm_role": getattr(brush, "hm_role", "SHADOW"),
                             "tilt": float(getattr(brush, "tilt", 0.0)),
                             "jagged": float(getattr(brush, "jagged", 0.0))}}
        if not obj.active_material or paint.STACK not in obj.active_material:
            params["resolution"] = int(brush.resolution)
        paint.apply_texture(obj, params, expected_signature=self.surface.signature)
        preview(context)
        self._binding = identity(context)
        brush.layer = self.layer
        if not grant_guard.script_running() and bpy.ops.ed.undo_push.poll():
            bpy.ops.ed.undo_push(message=iface_("Paint Hair Texture"))

    def modal(self, context, event):
        if (not draw._same_view(self, context) or identity(context) != self._binding
                or event.type == "WINDOW_DEACTIVATE"):
            self.cancel(context)
            return {"CANCELLED", "PASS_THROUGH"}
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if not input_policy.over_region(event, context.area, context.region):
            if self.surface is not None:
                self.stopped = True
                if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                    self._clear()
                    context.area.tag_redraw()
            return {"PASS_THROUGH"}
        if self.surface is None and event.type == "Z" and (event.ctrl or event.oskey):
            self.cancel(context)
            return {"FINISHED", "PASS_THROUGH"}
        if event.type in {"RIGHTMOUSE", "ESC"} and event.value == "PRESS":
            if self.surface is None:
                self.cancel(context)
                return {"FINISHED"}
            self._clear()
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        try:
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                obj = context.active_object
                brush = context.window_manager.angelo_hair_brush
                layers = paint.layer_summary(obj.active_material)
                active = next((item for item in layers if item["name"] == brush.layer), layers[-1] if layers else None)
                self.layer, self.mode = active["name"] if active else "Marks", brush.mode
                self.surface = Surface(context, obj)
                self.stopped = False
                self._sample(context, event)
            elif self.surface is not None:
                if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"} and not self.stopped:
                    self._sample(context, event)
                if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                    if not self.stopped:
                        self._sample(context, event)
                    self._commit(context)
                    self._clear()
                    context.area.tag_redraw()
            elif (event.type in input_policy.FOCUS_GESTURES or event.type in input_policy.POINTER_KEYS
                  or event.type in {"MOUSEMOVE", "Z"} or event.type.startswith("NDOF_")):
                return {"PASS_THROUGH"}
        except (ValueError, RuntimeError, ReferenceError) as error:
            self.report({"WARNING"}, str(error))
            self._clear()
            context.area.tag_redraw()
        except Exception:
            self.cancel(context)
            raise
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        draw.remove_draw_handle(getattr(self, "_handle", None))
        self._handle = None
        self._clear()
        if context.window:
            context.window.cursor_modal_restore()
        if context.workspace:
            context.workspace.status_text_set(None)
        if context.area:
            context.area.tag_redraw()
