# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Pixel Pencil: whole texels painted on a model in Texture Paint mode, or on the image in the Image Editor's
paint mode (doc/angelo/pixel_art.rst, "The Pixel Pencil").

Each mouse position is cast onto the evaluated mesh (a BVH built once per mesh state), the hit's UV on the painted
UV map names one texel, and the brush covers a block of whole texels around it, never part of one. Between mouse
samples the texels are joined by an 8-connected line, so a fast stroke has no gaps; with Pixel Perfect a one-texel
line drops the corner texels that would double its steps. Fill floods the touching texels of one colour; Pick takes
a texel's colour into the palette. Writes go through ``_bpy._angelo_texels``: each stroke is one native Undo step and
only the texels it changed are uploaded.
"""

from collections import OrderedDict
import hashlib
from typing import NamedTuple

import bpy
import numpy as np
from bpy_extras import view3d_utils
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.interpolate import poly_3d_calc

from . import app_hooks, pixel_art_colour, pixel_art_math as pam, mesh_buffers
from .render_extensions import frame_change_contract
from .ui_text import n_

try:
    from _bpy import _angelo_texels as texels
except ImportError:   # A build without the native module: the tool says so instead of painting without Undo.
    texels = None

STEP_PX = 2.0      # Screen pixels between the samples of a stroke.
MAX_JOIN = 8       # Maximum texel distance for a join on the same island and tile.
MODES = (("PENCIL", n_("Pencil"), n_("Paint whole texels")),
         ("ERASE", n_("Erase"), n_("Make whole texels transparent")),
         ("FILL", n_("Fill"), n_("Fill the touching texels of the color clicked")),
         ("PICK", n_("Pick"), n_("Take the color of the texel clicked")))
NO_NATIVE = n_("This build cannot paint texels (its native texel writer is missing)")
NO_UVS = n_("The mesh has no UV map to paint through")
NO_BUFFER = n_("The image has no paintable pixels under the pointer")
START_FAILED = n_("The Pixel Pencil could not start a stroke. Finish any active edit and try again.")
STROKE_ENDED = n_("The Pixel Pencil stroke ended. Start a new stroke.")


class PaintRefusal(RuntimeError):
    """An expected Pencil refusal whose message is translated by the operator."""


def _read(depsgraph, obj, uv_map):
    """The evaluated mesh's world positions, triangles, UVs and connectivity, as arrays."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        count = len(mesh.vertices)
        co = np.empty(count * 3, dtype=np.float64)
        mesh_buffers.read_positions(mesh, co)
        world = evaluated.matrix_world
        co = co.reshape(-1, 3) @ np.array(world.to_3x3()).T + np.array(world.translation)
        tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tris)
        loops = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", loops)
        layer = mesh.uv_layers.get(uv_map) if uv_map else mesh.uv_layers.active
        if layer is None:
            raise PaintRefusal(NO_UVS)
        uv = np.empty(len(mesh.loops) * 2, dtype=np.float64)
        layer.uv.foreach_get("vector", uv)
        vertices = np.empty(len(mesh.loops), dtype=np.int32)
        edges = np.empty_like(vertices)
        starts = np.empty(len(mesh.polygons), dtype=np.int32)
        faces = np.empty(len(mesh.loop_triangles), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", vertices)
        mesh.loops.foreach_get("edge_index", edges)
        mesh.polygons.foreach_get("loop_start", starts)
        mesh.loop_triangles.foreach_get("polygon_index", faces)
    finally:
        evaluated.to_mesh_clear()
    return co, tris, loops, uv, vertices, edges, starts, faces


def _fingerprint(arrays):
    digest = hashlib.blake2b(digest_size=16)
    for array in arrays:
        digest.update(np.asarray(array.shape, dtype=np.int64))
        digest.update(np.ascontiguousarray(array))
    return digest.digest()


class _Surface:
    """An object's evaluated triangles in world space, with the paint map's UVs and island IDs."""

    def __init__(self, arrays):
        co, tris, loops, uv, vertices, edges, starts, faces = arrays
        self.fingerprint = _fingerprint(arrays)
        self.suspect = False   # An update that may have changed the evaluated surface: compare before reuse.
        uv = uv.reshape(-1, 2)
        self.co, self.tris = co, tris.reshape(-1, 3)
        self.uvs = uv[loops.reshape(-1, 3)]   # (triangles, 3 corners, uv)
        self.islands = pam.edge_islands(vertices, edges, starts, uv)[faces]
        self.bvh = BVHTree.FromPolygons(co.tolist(), self.tris.tolist(), all_triangles=True)

    def hit(self, origin, direction):
        """(triangle, UV) hit by a world-space ray, or None off the mesh."""
        location, _normal, index, _distance = self.bvh.ray_cast(origin, direction)
        if index is None:
            return None
        corners = [Vector(self.co[v]) for v in self.tris[index]]
        weights = poly_3d_calc(corners, location)
        uv = tuple(float(sum(w * self.uvs[index][i][axis] for i, w in enumerate(weights))) for axis in (0, 1))
        return index, uv

    def world_at(self, index, uvs):
        """World points of ``uvs`` on triangle ``index``'s plane (its UV-to-surface map, carried past its edges), or
        None when the triangle has no UV area."""
        uv0, uv1, uv2 = (np.asarray(self.uvs[index][i]) for i in range(3))
        p0, p1, p2 = (self.co[v] for v in self.tris[index])
        basis = np.array([uv1 - uv0, uv2 - uv0]).T
        if abs(np.linalg.det(basis)) < 1e-12:
            return None
        ab = np.linalg.solve(basis, (np.asarray(uvs, dtype=np.float64) - uv0).T).T
        return p0 + ab[:, :1] * (p1 - p0) + ab[:, 1:] * (p2 - p0)


_SURFACE_VIEW_LIMIT = 2   # Keep the previous view available when switching between views.
_surfaces = OrderedDict()   # One (original object UID, mesh UID, UV map) and surface per recent view.
last_stroke = {}   # The last stroke's counts (samples, hits, texels written): what a QA run reads.
_active_stroke = None   # The Python owner of the writer's one open stroke, including one-shot Fill.


def _view_key(depsgraph):
    # The original layer's native session UID survives renaming and distinguishes recreated layers.
    return depsgraph.scene.session_uid, depsgraph.view_layer.angelo_lifetime


def surface(context, obj, uv_map):
    """Cache the last paint target in each recent evaluated view. An object-level geometry update (including a
    stroke's image update) rechecks the fingerprint of the evaluated arrays and rebuilds only when they differ."""
    depsgraph = context.evaluated_depsgraph_get()
    view_key = _view_key(depsgraph)
    target_key = (obj.session_uid, obj.data.session_uid, uv_map)
    cached_key, found = _surfaces.get(view_key, (None, None))
    if cached_key != target_key:
        found = None
    if found is None or found.suspect:
        arrays = _read(depsgraph, obj, uv_map)
        if found is not None and _fingerprint(arrays) == found.fingerprint:
            found.suspect = False
        else:
            found = _Surface(arrays)
            _surfaces[view_key] = target_key, found
            if len(_surfaces) > _SURFACE_VIEW_LIMIT:
                _surfaces.popitem(last=False)
    _surfaces.move_to_end(view_key)
    return found


def paint_surface(context, uv_map):
    """The 3D paint target, or None for the Image Editor."""
    if context.space_data.type == "IMAGE_EDITOR":
        return None
    obj = context.active_object
    if obj is None or obj.type != "MESH":
        raise PaintRefusal(STROKE_ENDED)
    return surface(context, obj, uv_map)


def hit_at(context, target, coord):
    """(triangle or None, UV) under the pointer, or None off the mesh."""
    if target is None:
        return None, context.region.view2d.region_to_view(*coord)
    origin = view3d_utils.region_2d_to_origin_3d(context.region, context.region_data, coord)
    direction = view3d_utils.region_2d_to_vector_3d(context.region, context.region_data, coord)
    return target.hit(origin, direction)


def repeats(context):
    space = context.space_data
    return space.type != "IMAGE_EDITOR" or space.show_repeat


@frame_change_contract()   # On a frame change it only drops cached paint surfaces: the scene is not touched.
@bpy.app.handlers.persistent
def _forget(_scene, depsgraph):
    """Apply geometry and transform updates to the surface owned by this evaluated view."""
    if not _surfaces or depsgraph is None or depsgraph.mode != "VIEWPORT":
        return
    view_key = _view_key(depsgraph)
    entry = _surfaces.get(view_key)
    if entry is None:
        return
    (object_uid, mesh_uid, _uv_map), found = entry
    for update in depsgraph.updates:
        uid = update.id.original.session_uid
        if (uid == mesh_uid and update.is_updated_geometry) or (uid == object_uid and update.is_updated_transform):
            del _surfaces[view_key]
            return
        if uid == object_uid and update.is_updated_geometry:
            found.suspect = True


@bpy.app.handlers.persistent
def _forget_all(*_args):
    _surfaces.clear()


def canvas(context):
    """(image, UV map name or None for the active map) painted in this space, or (None, None)."""
    space = context.space_data
    if space is not None and space.type == "IMAGE_EDITOR":
        return space.image, None
    paint = context.tool_settings.image_paint
    obj = context.active_object
    if paint.mode == "IMAGE":
        return paint.canvas, None
    material = obj.active_material if obj is not None else None
    if material is None or not material.texture_paint_slots:
        return None, None
    index = min(material.paint_active_slot, len(material.texture_paint_slots) - 1)
    slot = material.texture_paint_slots[index]
    return material.texture_paint_images[index], (slot.uv_layer or None)


def ink(context):
    """The colour painted (display r, g, b): the palette's active colour, else the brush's."""
    paint = context.tool_settings.image_paint
    palette = paint.palette
    if palette is not None and palette.colors.active is not None:
        return pixel_art_colour.palette_srgb(palette.colors.active.color)
    ups = paint.unified_paint_settings
    colour = ups.color if ups.use_unified_color or paint.brush is None else paint.brush.color
    return pixel_art_colour.to_srgb(colour)


def take(context, colour):
    """``colour`` becomes the painted colour: the palette's entry of that colour (added when it has none)."""
    paint = context.tool_settings.image_paint
    colour = tuple(pixel_art_colour.round_bytes(colour[:3]) / 255.0)
    linear = pixel_art_colour.from_srgb(colour)
    palette = paint.palette
    if palette is not None:
        entry = next((c for c in palette.colors if pixel_art_colour.palette_srgb(c.color) == colour), None)
        if entry is None:
            entry = palette.colors.new()
            entry.color = linear
        palette.colors.active = entry
    ups = paint.unified_paint_settings
    ups.color = linear
    if paint.brush is not None and not ups.use_unified_color:
        paint.brush.color = linear


class TexelHit(NamedTuple):
    tile: int
    origin: tuple[int, int]   # UV origin of the UDIM tile or visible copy of a repeated image.
    size: tuple[int, int]
    position: tuple[float, float]   # Tile-local texel units, retaining the fraction within a texel.

    @property
    def texel(self):
        return tuple(map(int, self.position))


class TexelCanvas:
    """Resolve a UV against the image's own tiles. Read each hit tile's size once for a stroke."""

    def __init__(self, image, repeat):
        self.image, self.repeat = image, repeat
        self.tiled = image.source == "TILED"
        self._sizes = {}

    def hit(self, uv):
        mapped = pam.tile_at(uv, tiled=self.tiled, repeat=self.repeat)
        if mapped is None:
            return None
        tile, origin, (u, v) = mapped
        size = self._sizes.get(tile)
        if size is None:
            if self.image.source not in {"FILE", "GENERATED", "TILED"}:
                raise PaintRefusal(NO_BUFFER)
            # Blender may alias a request for 1001 to the first tile. Require the exact tile to exist.
            data = next((entry for entry in self.image.tiles if entry.number == tile), None) if self.tiled else self.image
            if data is None or min(size := tuple(data.size)) <= 0:
                raise PaintRefusal(NO_BUFFER)
            self._sizes[tile] = size
        return TexelHit(tile, origin, size, (u * size[0], v * size[1]))

    def read(self, hit):
        """Check the same buffer the native writer would acquire, before opening Undo."""
        try:
            colour = texels.read(self.image, hit.tile, *hit.texel)
        except ValueError:
            raise PaintRefusal(NO_BUFFER) from None
        if colour is None:
            raise PaintRefusal(NO_BUFFER)
        return colour


class Stroke:
    """One stroke's texels: what to paint and what to put back for each new UV sample."""

    def __init__(self, image, size, round_tip, pixel_perfect, colour, *, repeat=True):
        self.image, self.size, self.round_tip = image, size, round_tip
        self.colour = (*colour[:3], colour[3] if len(colour) > 3 else 1.0)   # Display r, g, b and alpha.
        self.canvas = TexelCanvas(image, repeat)
        self._histories = {} if pixel_perfect and size == 1 else None
        self.perfect = None   # Current tile's Pixel Perfect history.
        self.last = None      # (hit, island) of the previous sample.
        self.previous = None  # Pointer position at the previous event, in region pixels.

    def begin(self, space):
        global _active_stroke
        try:
            recording = texels.begin(self.image, space=space)
        except (ValueError, RuntimeError):
            raise PaintRefusal(START_FAILED) from None
        _active_stroke = self
        if not recording:   # Background strokes have no native pixels to restore.
            self._histories = None
            self.perfect = None
        last_stroke.update(samples=0, hits=0, written=0, events=0)

    def close(self):
        global _active_stroke
        if _active_stroke is self:
            texels.end()   # The native owner can close even when the original Image RNA was freed.
            _active_stroke = None

    def sample(self, context, target, coord):
        found = hit_at(context, target, coord)
        if found is None:
            return None, None
        triangle, uv = found
        island = None if target is None else (target, target.islands[triangle])
        return self.canvas.hit(uv), island

    def move(self, context, uv_map, coord):
        if _active_stroke is not self or not texels.is_open() or canvas(context) != (self.image, uv_map):
            raise PaintRefusal(STROKE_ENDED)
        target = paint_surface(context, uv_map)
        self.paint(self.sample(context, target, point) for point in samples(self.previous, coord))
        self.previous = coord

    def texels_for(self, uv):
        """{tile: [(texel, paint?), ...]} for the next sample of the stroke at ``uv``, in order: True paints the texel,
        False puts it back (Pixel Perfect)."""
        return self.actions(self.canvas.hit(uv), None)

    def actions(self, hit, island):
        if hit is None:
            self.last = None
            return {}
        previous, last_island = self.last if self.last is not None else (None, None)
        self.last = hit, island
        joined = (previous is not None and last_island == island and previous.tile == hit.tile
                  and previous.origin == hit.origin and previous.size == hit.size
                  and max(abs(a - b) for a, b in zip(previous.texel, hit.texel)) <= MAX_JOIN)
        if joined:
            if previous.position == hit.position or (self.size == 1 and previous.texel == hit.texel):
                return {}
            positions = joined_positions(previous, hit)
        else:
            positions = (hit.position,)
            if self._histories is not None:
                self.perfect = self._histories.get(hit.tile)
                if self.perfect is None:
                    self.perfect = self._histories[hit.tile] = pam.PixelPerfect()
                self.perfect.break_path()
        actions = []
        for position in positions:
            block = pam.footprint(*position, self.size, self.round_tip, bounds=hit.size)
            if self.perfect is not None:
                more, back = self.perfect.add(block[0])
                actions += [(t, False) for t in back] + [(t, True) for t in more]
            else:
                actions += [(t, True) for t in block]
        return {hit.tile: actions}

    def apply(self, groups):
        """Write the texels through the native stroke; returns how many were written."""
        written = 0
        try:
            for tile, (paint, restore) in groups.items():
                if restore:
                    texels.restore(self.image, tile, np.array(restore, dtype=np.int32))
                if paint:
                    written += texels.paint(self.image, tile, np.array(paint, dtype=np.int32), self.colour)
        except (ValueError, RuntimeError):
            raise PaintRefusal(NO_BUFFER if texels.is_open() else STROKE_ENDED) from None
        return written

    def paint(self, hits):
        groups = {}
        last_stroke["events"] += 1
        for hit, island in hits:
            last_stroke["samples"] += 1
            last_stroke["hits"] += hit is not None
            for tile, actions in self.actions(hit, island).items():
                last = groups.setdefault(tile, {})   # Per texel, its last action in the event wins.
                last.update(actions)
        last_stroke["written"] += self.apply({
            tile: ([t for t, keep in last.items() if keep], [t for t, keep in last.items() if not keep])
            for tile, last in groups.items()})

    def fill(self, hit):
        try:
            texels.fill(self.image, hit.tile, *hit.texel, self.colour)
        except (ValueError, RuntimeError):
            raise PaintRefusal(NO_BUFFER if texels.is_open() else STROKE_ENDED) from None


def joined_positions(previous, hit):
    """Carry the fractional parts of the two hits along the integer line; the endpoint is the actual hit."""
    start, end = previous.texel, hit.texel
    path = pam.line(start, end)
    for step, point in enumerate(path[1:-1], 1):
        t = step / (len(path) - 1)
        yield tuple(texel + (a - i) * (1 - t) + (b - j) * t
                    for texel, a, b, i, j in zip(point, previous.position, hit.position, start, end))
    yield hit.position


def samples(previous, current):
    """Screen points from ``previous`` to ``current`` (both region coordinates), ``STEP_PX`` apart, current last."""
    if previous is None:
        return [current]
    delta = (current[0] - previous[0], current[1] - previous[1])
    steps = max(1, int(max(abs(delta[0]), abs(delta[1])) / STEP_PX))
    return [(previous[0] + delta[0] * i / steps, previous[1] + delta[1] * i / steps) for i in range(1, steps + 1)]


def register():
    app_hooks.add_handler(bpy.app.handlers.depsgraph_update_post, _forget)
    app_hooks.add_handler(bpy.app.handlers.frame_change_post, _forget)
    app_hooks.add_handler(bpy.app.handlers.load_post, _forget_all)
    app_hooks.add_handler(bpy.app.handlers.undo_post, _forget_all)


def unregister():
    if _active_stroke is not None:
        _active_stroke.close()   # Blender drops modal handlers without cancel when their class is unregistered.
    for handlers, function in ((bpy.app.handlers.depsgraph_update_post, _forget),
                               (bpy.app.handlers.frame_change_post, _forget),
                               (bpy.app.handlers.load_post, _forget_all), (bpy.app.handlers.undo_post, _forget_all)):
        app_hooks.remove_handler(handlers, function)
    _surfaces.clear()
