# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Pixel Pencil's cursor: the outline of the texels a click would paint, drawn on the model or the image
(doc/angelo/pixel_art.rst, "The Pixel Pencil").

As the pointer moves with the tool active, ``angelo.pixel_hover`` (on the tool's MOUSEMOVE, passing the event on)
casts it onto the surface as a stroke does, takes the brush's block of whole texels there (``pixel_art_math.footprint``)
and keeps the edges around it (``outline``). In the 3D view each texel corner is placed on the hit triangle's plane
through its UV-to-surface map; in the Image Editor it is the image coordinate itself. The draw handlers draw the
outline in the area it was made for while the tool is still active. Reading only: nothing is written.
"""

import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import pixel_art_math as pam
from . import pixel_art_paint as pp

COLOUR = (1.0, 1.0, 1.0, 0.9)
TOOLS = frozenset({"angelo.pixel_pencil", "angelo.pixel_pencil_image"})
_outline = {"area": 0, "points": [], "space": ""}   # The last hover's area pointer and its outline.
_handles = []


def _tool_props(context):
    space = context.space_data
    tools = context.workspace.tools
    tool = (tools.from_space_image_mode("PAINT", create=False) if space.type == "IMAGE_EDITOR"
            else tools.from_space_view3d_mode("PAINT_TEXTURE", create=False))
    if tool is None or tool.idname not in TOOLS:
        return None
    return tool.operator_properties("angelo.pixel_paint")


def outline_at(context, coord, *, ctrl=False):
    """The outline under ``coord`` (region pixels) as a flat list of segment end points: world points in the 3D view,
    region points in the Image Editor; [] off the surface."""
    props = _tool_props(context)
    image, uv_map = pp.canvas(context)
    if props is None or image is None or pp.texels is None:
        return []
    try:
        surface = pp.paint_surface(context, uv_map)
        found = pp.hit_at(context, surface, coord)
        if found is None:
            return []
        triangle, uv = found
        canvas = pp.TexelCanvas(image, pp.repeats(context))
        hit = canvas.hit(uv)
        if hit is None:
            return []
        canvas.read(hit)
    except pp.PaintRefusal:
        return []
    size = 1 if ctrl or props.mode in {"FILL", "PICK"} else props.size
    texels = pam.footprint(*hit.position, size, props.round_tip, bounds=hit.size)
    width, height = hit.size
    u, v = hit.origin
    corners = [(u + x / width, v + y / height) for edge in pam.outline(texels) for x, y in edge]
    if surface is None:
        return [context.region.view2d.view_to_region(*point, clip=False) for point in corners]
    points = surface.world_at(triangle, corners)
    return [] if points is None else [tuple(p) for p in points]


class ANGELO_OT_pixel_hover(bpy.types.Operator):
    bl_idname = "angelo.pixel_hover"
    bl_label = "Pixel Pencil"
    bl_description = ""   # Internal: no button shows it, so no tooltip.
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type in {"VIEW_3D", "IMAGE_EDITOR"}

    def invoke(self, context, event):
        coord = (event.mouse_region_x, event.mouse_region_y)
        try:
            points = outline_at(context, coord, ctrl=event.ctrl)
        except Exception:   # A cursor never stops the pointer: no outline this time.
            points = []
        if points or _outline["points"]:
            _outline.update(area=context.area.session_uid, points=points, space=context.space_data.type)
            context.area.tag_redraw()
        return {"PASS_THROUGH"}


def _draw(kind):
    context = bpy.context
    if not _outline["points"] or _outline["space"] != kind or context.area is None \
            or context.area.session_uid != _outline["area"] or _tool_props(context) is None:
        return
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("NONE")   # The outline shows over the surface it lies on.
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", 1.5)
    shader.uniform_float("color", COLOUR)
    points = _outline["points"] if kind == "VIEW_3D" else [(x, y, 0.0) for x, y in _outline["points"]]
    batch_for_shader(shader, "LINES", {"pos": points}).draw(shader)
    gpu.state.blend_set("NONE")


def register():
    bpy.utils.register_class(ANGELO_OT_pixel_hover)
    if not bpy.app.background:
        _handles.append((bpy.types.SpaceView3D,
                         bpy.types.SpaceView3D.draw_handler_add(_draw, ("VIEW_3D",), "WINDOW", "POST_VIEW")))
        _handles.append((bpy.types.SpaceImageEditor,
                         bpy.types.SpaceImageEditor.draw_handler_add(_draw, ("IMAGE_EDITOR",), "WINDOW", "POST_PIXEL")))


def unregister():
    while _handles:
        space, handle = _handles.pop()
        space.draw_handler_remove(handle, "WINDOW")
    _outline.update(area=0, points=[], space="")
    bpy.utils.unregister_class(ANGELO_OT_pixel_hover)
