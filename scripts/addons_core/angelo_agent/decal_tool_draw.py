# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Viewport hover preview drawing for ``angelo.decal_place`` (split from ``decal_tool``, 500-line budget).

Draws a WYSIWYG conforming preview mesh on curved hosts in ``CONFORM`` mode (throttled and cached, skipping
relaxation during hover so dragging stays silky smooth, and falling back cleanly to the tangent quad on huge
>60k-tri meshes or empty patches). GPU geometry only, no UI text.
"""

import math
import time

import bpy
import gpu
import numpy as np
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader

from . import decal, decal_geometry as geo, decal_seat, ui_tokens

PREVIEW_ALPHA = 0.75
CONFORM_BORDER_COLOR = (0.95, 0.68, 0.18, 0.95)   # Distinct warm amber frame in Conform Wrap mode.
_PREVIEW_MAX_HOST_TRIS = 60_000
_PREVIEW_MIN_INTERVAL = 0.035   # Seconds between fresh CONFORM hover projections (~28 Hz cap).


class HoverPreviewCache:
    """Throttled cache of the live CONFORM hover patch so mouse moves stay responsive."""

    __slots__ = ("_key", "_last_ts", "_verts", "_uvs", "_edges")

    def __init__(self):
        self._key = None
        self._last_ts = 0.0
        self._verts = None
        self._uvs = None
        self._edges = None

    def clear(self):
        self._key = None
        self._verts = None
        self._uvs = None
        self._edges = None

    def get(self, host, box, angle_deg, crease_deg, scale, *, force=False):
        key = (
            host.session_uid,
            tuple(np.round(box[:3, 3], 4)),
            tuple(np.round(box[:3, 2], 3)),
            tuple(np.round(box[:3, 0], 3)),
            round(float(scale), 5),
            round(float(angle_deg), 1),
            round(float(crease_deg), 1),
        )
        if key == self._key:
            return self._verts, self._uvs, self._edges
        now = time.perf_counter()
        if not force and self._verts is not None and (now - self._last_ts) < _PREVIEW_MIN_INTERVAL:
            return self._verts, self._uvs, self._edges
        self._last_ts = now
        self._key = key
        try:
            if len(host.data.polygons) > _PREVIEW_MAX_HOST_TRIS:
                self._verts = self._uvs = self._edges = None
                return None, None, None
            surf = decal.surface(host)
            if len(surf.triangles) == 0 or len(surf.triangles) > _PREVIEW_MAX_HOST_TRIS:
                self._verts = self._uvs = self._edges = None
                return None, None, None
            offset = max(geo.default_offset((scale, scale), surf.diagonal) * 3.0, 1e-4)
            patch = geo.project(
                surf.triangles, box, offset, math.radians(min(float(angle_deg), 180.0)),
                bounds=surf.bounds, projection="CONFORM", crease_angle=math.radians(float(crease_deg)),
                adjacency=surf.adjacency_for_box(box), tri_vertices=surf.tri_vertices, relax=True,
            )
            if patch.empty or len(patch.loop_total) == 0:
                self._verts = self._uvs = self._edges = None
                return None, None, None
            self._verts, self._uvs, self._edges = _triangulate_patch(patch)
        except (RuntimeError, ReferenceError, ValueError):
            self._verts = self._uvs = self._edges = None
        return self._verts, self._uvs, self._edges


def _triangulate_patch(patch):
    """Fan-triangulate ``patch`` polygons for GPU preview and extract boundary edge pairs."""
    pos = patch.positions
    c_uv = patch.corner_uv if patch.corner_uv is not None else patch.uv[patch.corner_vertex]
    tri_pos = []
    tri_uv = []
    edge_counts = {}
    for start, total in zip(patch.loop_start, patch.loop_total):
        s, t = int(start), int(total)
        if t < 3:
            continue
        v0 = int(patch.corner_vertex[s])
        u0 = c_uv[s]
        for k in range(1, t - 1):
            v1 = int(patch.corner_vertex[s + k])
            v2 = int(patch.corner_vertex[s + k + 1])
            tri_pos.append(pos[v0])
            tri_pos.append(pos[v1])
            tri_pos.append(pos[v2])
            tri_uv.append(u0)
            tri_uv.append(c_uv[s + k])
            tri_uv.append(c_uv[s + k + 1])
        for k in range(t):
            a = int(patch.corner_vertex[s + k])
            b = int(patch.corner_vertex[s + ((k + 1) % t)])
            ek = (a, b) if a < b else (b, a)
            edge_counts[ek] = edge_counts.get(ek, 0) + 1
    if not tri_pos:
        return None, None, None
    border = []
    for (a, b), cnt in edge_counts.items():
        if cnt == 1:
            border.append(tuple(pos[a]))
            border.append(tuple(pos[b]))
    verts = [tuple(p) for p in tri_pos]
    uvs = [(float(u[0]), float(u[1])) for u in tri_uv]
    return verts, uvs, border


def draw_hover_preview(operator, preview_data):
    """Draw the decal preview under the cursor using precomputed modal arrays (never evaluates depsgraph in draw)."""
    region = bpy.context.region
    region_uid = getattr(operator, "_region_uid", None)
    if operator.hit is None or region is None \
            or (region_uid is not None and getattr(region, "session_uid", None) != region_uid):
        return
    matrix = operator._box()
    is_conform = getattr(operator, "projection", "PLANAR") == "CONFORM"
    gpu.state.blend_set("ALPHA")

    drawn_conform = False
    if is_conform and isinstance(preview_data, tuple) and len(preview_data) == 3:
        verts, uvs, border = preview_data
        if verts:
            if operator.preview is not None:
                img_shader = gpu.shader.from_builtin("IMAGE_COLOR")
                img_shader.uniform_sampler("image", operator.preview)
                img_shader.uniform_float("color", (1.0, 1.0, 1.0, PREVIEW_ALPHA))
                batch_for_shader(img_shader, "TRIS", {"pos": verts, "texCoord": uvs}).draw(img_shader)
            if border:
                line_shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
                line_shader.uniform_float("viewportSize", (region.width, region.height))
                line_shader.uniform_float("lineWidth", 2.5)
                line_shader.uniform_float("color", CONFORM_BORDER_COLOR)
                batch_for_shader(line_shader, "LINES", {"pos": border}).draw(line_shader)
            drawn_conform = True

    if not drawn_conform:
        corners = [matrix[:3, :3] @ np.array((x, y, 0.0)) + matrix[:3, 3]
                   for x, y in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5), (-0.5, -0.5))]
        lift = matrix[:3, 2] / max(np.linalg.norm(matrix[:3, 2]), 1e-30) * 1e-3 * operator.scale
        if operator.preview is not None:
            image = gpu.shader.from_builtin("IMAGE_COLOR")
            quad = [tuple(c + lift) for c in corners[:4]]
            image.uniform_sampler("image", operator.preview)
            image.uniform_float("color", (1.0, 1.0, 1.0, PREVIEW_ALPHA))
            batch_for_shader(image, "TRI_FAN", {"pos": quad,
                                                "texCoord": ((0, 0), (1, 0), (1, 1), (0, 1))}).draw(image)
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.uniform_float("viewportSize", (region.width, region.height))
        shader.uniform_float("lineWidth", 2.5 if is_conform else 2.0)
        shader.uniform_float("color", CONFORM_BORDER_COLOR if is_conform else ui_tokens.TEAL)
        batch_for_shader(shader, "LINE_STRIP", {"pos": [tuple(c + lift) for c in corners]}).draw(shader)

    gpu.state.blend_set("NONE")


def hover_raycast(context, event, projection):
    """Raycast under cursor past existing decals; returns ``(obj, loc, nrm, diagonal)`` or None (modal only)."""
    region, view = context.region, context.region_data
    xy = (event.mouse_region_x, event.mouse_region_y)
    origin = view3d_utils.region_2d_to_origin_3d(region, view, xy)
    direction = view3d_utils.region_2d_to_vector_3d(region, view, xy)
    graph = context.evaluated_depsgraph_get()
    start = origin
    for _ in range(16):
        found, location, normal, index, obj, _matrix = context.scene.ray_cast(graph, start, direction)
        if not found:
            return None
        if obj.type == "MESH" and not obj.angelo_decal.is_decal:
            if normal.dot(direction) > 0:
                normal = -normal
            loc = np.array(location, dtype=np.float64)
            nrm = np.array(normal.normalized(), dtype=np.float64)
            if projection == "CONFORM" and len(obj.data.polygons) <= _PREVIEW_MAX_HOST_TRIS:
                try:
                    surf = decal.surface(obj, graph)
                    if len(surf.triangles) <= _PREVIEW_MAX_HOST_TRIS:
                        local_n = np.array(obj.matrix_world.to_3x3().transposed() @ normal, dtype=np.float64)
                        nrm = decal_seat.smooth_hit(surf, loc, nrm, polygon=index, native_normal=local_n)
                except (RuntimeError, ReferenceError, ValueError):
                    pass
            mw = np.asarray(obj.matrix_world, dtype=np.float64)
            bb = np.asarray(obj.bound_box, dtype=np.float64)
            pts = bb @ mw[:3, :3].T + mw[:3, 3]
            diagonal = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))) if len(pts) else 1.0
            return obj, loc, nrm, max(diagonal, 1e-4)
        start = location + direction * 1e-5
    return None


def restore_shading(context, area_uid, prev_shading):
    """Restore viewport shading switched by ``_show_as_rendered`` if still in Material Preview."""
    from . import live_windows
    space = None
    area = getattr(context, "area", None)
    if area is not None and getattr(area, "session_uid", None) == area_uid:
        space = getattr(context, "space_data", None) or getattr(getattr(area, "spaces", None), "active", None)
    if space is None:
        wm = getattr(bpy.context, "window_manager", None)
        for _win, candidate in (live_windows.window_areas(wm) if wm is not None else ()):
            if getattr(candidate, "session_uid", None) == area_uid:
                space = getattr(getattr(candidate, "spaces", None), "active", None)
                break
    if space is not None and getattr(space, "type", None) == "VIEW_3D" \
            and getattr(getattr(space, "shading", None), "type", None) == "MATERIAL":
        space.shading.type = prev_shading
