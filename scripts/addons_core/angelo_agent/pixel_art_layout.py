# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel Art's base surface, private UV Layout pass and final UV measurements."""

from contextlib import contextmanager, nullcontext
from itertools import count
import logging

import bmesh
import bpy
import numpy as np
from bpy_extras import uv_inspect

from . import live_target, pixel_art_math as pam, uv_layout, uv_layout_refusals, uv_layout_snapshot, mesh_buffers
from .pixel_art import BAD_SURFACE, BAD_UVS, NO_AREA, NO_EDIT, NO_UVS, TOO_DENSE, UV_FULL, UV_MAP
from .uv_layout_refusals import Refusal

LOG = logging.getLogger(__name__)

# UV Layout's float32 cross products and squared norms must also fit when the object is very long and thin.
MAX_LAYOUT_SPAN = float(np.finfo(np.float32).max) ** 0.25 / 4


def _array(collection, property, dtype, width=1):
    values = np.empty(len(collection) * width, dtype=dtype)
    if len(values):
        collection.foreach_get(property, values)
    return values if width == 1 else values.reshape(-1, width)


def uv_coords(layer):
    return _array(layer.uv, "vector", np.float32, 2)


class Surface:
    """The mesh's polygon rings and areas. World translation does not enter either area calculation."""

    def __init__(self, mesh):
        self.vertices = _array(mesh.loops, "vertex_index", np.int32)
        self.starts = _array(mesh.polygons, "loop_start", np.int32)
        sizes = np.diff(self.starts, append=len(self.vertices))
        self.faces = np.repeat(np.arange(len(sizes), dtype=np.int32), sizes)
        self.following = np.arange(1, len(self.vertices) + 1, dtype=np.int32)
        self.following[self.starts + sizes - 1] = self.starts
        # The triangles the renderer samples the texture through: a face can keep UV area while one of them
        # collapses (a corner snap) or folds over the other (a convex face drawn concave in UV).
        self.triangles = _array(mesh.loop_triangles, "loops", np.int32, 3)
        self.triangle_faces = _array(mesh.loop_triangles, "polygon_index", np.int32)
        positions = _array(mesh.vertices, "co", np.float32, 3).astype(np.float64)[self.vertices[self.triangles]]
        self.solid = np.hypot.reduce(np.cross(positions[:, 1] - positions[:, 0], positions[:, 2] - positions[:, 0]),
                                     axis=1) > 0

    def world_areas(self, mesh, matrix):
        matrix = np.asarray(matrix, dtype=np.float64)
        coords = _array(mesh.vertices, "co", np.float32, 3).astype(np.float64)
        if not (np.isfinite(matrix).all() and np.isfinite(coords).all()):
            raise Refusal(BAD_SURFACE, name=mesh.name)
        corners = coords[self.vertices]
        offsets = (corners - corners[self.starts[self.faces]]) @ matrix[:3, :3].T
        vectors = np.add.reduceat(np.cross(offsets, offsets[self.following]), self.starts, axis=0)
        areas = np.hypot.reduce(vectors, axis=1) * 0.5
        if not np.isfinite(areas).all() or not np.isfinite(areas.sum()):
            raise Refusal(BAD_SURFACE, name=mesh.name)
        return areas

    def uv_areas(self, coordinates):
        coords = coordinates.astype(np.float64)
        offsets = coords - coords[self.starts[self.faces]]
        other = offsets[self.following]
        cross = offsets[:, 0] * other[:, 1] - offsets[:, 1] * other[:, 0]
        return np.abs(np.add.reduceat(cross, self.starts)) * 0.5

    def unusable_faces(self, coordinates):
        """Faces with a solid triangle whose UVs have no area, or with solid triangles of both windings."""
        corners = coordinates.astype(np.float64)[self.triangles]
        first, second = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
        winding = np.sign(first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0])
        count = len(self.starts)
        flat = np.bincount(self.triangle_faces, weights=self.solid & (winding == 0), minlength=count)
        positive = np.bincount(self.triangle_faces, weights=self.solid & (winding > 0), minlength=count)
        negative = np.bincount(self.triangle_faces, weights=self.solid & (winding < 0), minlength=count)
        return (flat > 0) | ((positive > 0) & (negative > 0))

    def island_labels(self, coordinates):
        """UV Layout density groups faces by a shared vertex with an equal UV. Visit each corner once."""
        parents = list(range(len(self.starts)))
        ranks = [0] * len(parents)
        anchors = {}

        def root(face):
            while parents[face] != face:
                parents[face] = parents[parents[face]]
                face = parents[face]
            return face

        for face, vertex, (u, v) in zip(self.faces.tolist(), self.vertices.tolist(), coordinates.tolist()):
            other = anchors.setdefault((vertex, u, v), face)
            if other == face:
                continue
            a, b = root(face), root(other)
            if a != b:
                if ranks[a] < ranks[b]:
                    a, b = b, a
                parents[b] = a
                ranks[a] += ranks[a] == ranks[b]
        _roots, labels = np.unique([root(i) for i in range(len(parents))], return_inverse=True)
        return labels

    def islands_with_texel(self, coords, size, labels, covered=None):
        """Which UV islands contain an in-image texel centre under the native coverage rule."""
        if not len(labels):
            return np.empty(0, dtype=bool)
        island_count = int(labels.max()) + 1
        if island_count == 1 and covered is not None:
            return np.array([covered.any()])

        corner_labels = labels[self.faces]
        lows = np.full((island_count, 2), np.inf, dtype=np.float32)
        highs = np.full_like(lows, -np.inf)
        np.minimum.at(lows, corner_labels, coords)
        np.maximum.at(highs, corner_labels, coords)
        first, last = pam.texel_centre_bounds(lows, highs, size)
        candidates = (first <= last).all(axis=1)
        owns = np.zeros(island_count, dtype=bool)
        if not candidates.any():
            return owns

        triangle_labels = labels[self.triangle_faces]
        for start in range(0, len(triangle_labels), pam.TEXEL_BATCH):
            batch = slice(start, start + pam.TEXEL_BATCH)
            islands = triangle_labels[batch]
            probe = candidates[islands] & ~owns[islands]
            if probe.any():
                corners = coords[self.triangles[batch][probe]]
                owns[islands[probe][pam.triangles_cover_near_centres(corners, size)]] = True

        # A box can enclose a centre outside every triangle. Rasterize unresolved islands in their own boxes,
        # including centres on shared edges that the strict interior test leaves for the native top-left rule.
        unresolved = candidates & ~owns
        if not unresolved.any():
            return owns
        pending = np.flatnonzero(unresolved[triangle_labels])
        grouped = pending[np.argsort(triangle_labels[pending], kind="stable")]
        islands, starts = np.unique(triangle_labels[grouped], return_index=True)
        for island, start, end in zip(islands, starts, np.r_[starts[1:], len(grouped)]):
            corners = coords[self.triangles[grouped[start:end]]].reshape(-1, 2)
            triangles = np.arange(len(corners), dtype=np.int32).reshape(-1, 3)
            owns[island] = _rasterize(corners, triangles, size, origin=first[island],
                                     extent=last[island] - first[island] + 1).any()
        return owns

    def measurements(self, coords, areas, size, labels=None):
        """Use the same area and connectivity for the setup and the read-only check."""
        width, height = size
        uv = self.uv_areas(coords)
        if labels is None:
            labels = self.island_labels(coords)
        island_uv = np.bincount(labels, weights=uv)
        island_area = np.bincount(labels, weights=areas)
        density_scale = np.sqrt(width * height)
        outside = (~np.isfinite(coords) | (coords < 0.0) | (coords > 1.0)).any(axis=1)
        return {"faces": len(uv), "faces_outside": int(np.count_nonzero(np.logical_or.reduceat(outside, self.starts))),
                "collapsed_faces": int(np.count_nonzero((areas > 0) & (~(uv > 0) | self.unusable_faces(coords)))),
                "density_px_per_m": pam.density_spread(uv, areas, density_scale),
                "island_density_px_per_m": pam.density_spread(island_uv, island_area, density_scale),
                "uv_islands": len(island_uv)}


def coverage(mesh, coords, width, height):
    """Native centre sampling of the actual UV triangles. Each byte counts the faces covering that texel."""
    triangles = _array(mesh.loop_triangles, "loops", np.int32, 3)
    return _rasterize(coords, triangles, (width, height))


def _rasterize(coords, triangles, size, *, origin=(0, 0), extent=None):
    """Crop in whole texels after projection, so the native test samples the same centres as the full image."""
    from _bpy import _angelo_reduce

    positions = np.zeros((len(coords), 3), dtype=np.float32)
    positions[:, :2] = coords
    width, height = size
    columns, rows = size if extent is None else extent
    view = np.array([[width, 0, 0, -origin[0], 0, height, 0, -origin[1]]], dtype=np.float32)
    side = int(max(columns, rows))
    samples = _angelo_reduce.rasterize(positions, triangles, view, side)
    return np.frombuffer(samples, dtype=np.uint8).reshape(side, side)[:rows, :columns]


def inspect(obj, uv_map, side):
    report = uv_inspect.inspect([obj], uv_map=uv_map, texture_size=side, mips=-1)
    return report["overlap"]["faces"], report["stacked_islands"]


def available_name(mesh, preferred=UV_MAP):
    """Reserve the map name against every attribute and the UV pin layer Blender derives from it."""
    names = {attribute.name for attribute in mesh.attributes}
    for number in count():
        name = preferred if number == 0 else f"{preferred}.{number:03}"
        if name not in names and f".pn.{name}" not in names:
            return name


@contextmanager
def _layout_mesh(obj, name, unwrap):
    """Only the private mesh ever enters Edit Mode. All other selection bits stay as they were."""
    scene, layer = bpy.context.scene, bpy.context.view_layer
    confined = uv_layout_snapshot.is_confined()
    viewport = None if confined else getattr(bpy.context, "space_data", None)
    # Refuse before creating the scratch mesh or entering Edit Mode if another edit session sits in this layer.
    uv_layout.require_clean_edit_context([], layer, include_hidden=confined, viewport=viewport,
                                         include_shared_data=confined)
    scene_ref, layer_ref = live_target.scene_ref(scene), live_target.view_layer_ref(layer)
    selected, active = [each for each in layer.objects if each.select_get()], layer.objects.active
    mesh = obj.data.copy()
    work = None
    try:
        work = bpy.data.objects.new("Pixel Art UV Layout", mesh)
        scene.collection.objects.link(work)
        if mesh.shape_keys is not None:
            work.shape_key_clear()   # Layout measures the basis at the object's world scale.
        coords = _array(mesh.vertices, "co", np.float32, 3).astype(np.float64)
        points = (coords - coords[0]) @ np.asarray(obj.matrix_world, dtype=np.float64)[:3, :3].T
        span = float(np.abs(points).max())
        scale = MAX_LAYOUT_SPAN / span if span > MAX_LAYOUT_SPAN else 1.0
        mesh_buffers.write_positions(mesh, (points * scale).astype(np.float32).ravel())
        mesh.update()
        uv = mesh.uv_layers.new(name=name, do_init=unwrap == "KEEP")
        if uv is None or uv.name != name:
            raise Refusal(UV_FULL, name=obj.name)
        mesh.uv_layers.active = uv
        for each in selected:
            each.select_set(False)
        work.select_set(True)
        layer.objects.active = work
        with bpy.context.temp_override(object=work, active_object=work, edit_object=work, selected_objects=[work],
                                       selected_editable_objects=[work]):   # edit_object: else the window's layer's.
            try:
                yield work, uv.name, scale  # Edit Mode rebuilds the scratch RNA; only this owned map is rebound.
            finally:
                if work.mode == "EDIT":
                    uv_layout_snapshot.leave_edit_sessions(
                        {work.session_uid: uv_layout_snapshot.edit_lifetime(work)},
                        scene_ref(), layer_ref, LOG, allow_stock=confined)
    finally:
        if work is not None:
            bpy.data.objects.remove(work)
        bpy.data.meshes.remove(mesh)
        layer.objects.active = active
        for each in selected:
            each.select_set(True)


UNFOLD_STAGES = 2   # Folded faces unwrapped again as patches, then any still folded each an island of its own.


def _scalar_settings(settings):
    """ToolSettings' writable plain values (Blender's unwrap writes several back to the scene)."""
    kinds = {"BOOLEAN", "INT", "FLOAT", "ENUM", "STRING"}
    values = {}
    for prop in settings.bl_rna.properties:
        if prop.type in kinds and not prop.is_readonly and prop.identifier != "rna_type":
            value = getattr(settings, prop.identifier)
            values[prop.identifier] = tuple(value) if getattr(prop, "is_array", False) else value
    return values


def _unfold(obj, each_face):
    """Unwrap folded faces angle-based (as patches, then with per-face seams) on the private edit mesh without
    writing ``ToolSettings.mesh_select_mode`` (whose RNA setter converts every window's edit selection)."""
    edit = bmesh.from_edit_mesh(obj.data)
    uv_layer = edit.loops.layers.uv.active
    if not len(edit.faces) or uv_layer is None:
        return frozenset()
    # Same analysis as layout's check: Blender's select_overlap skips faces sharing a vertex.
    found = uv_inspect.inspect([obj], uv_map=uv_layer.name, texture_size=1024, mips=-1,
                               include_hidden=False, face_limit=len(edit.faces))
    objects = found.get("objects") or []
    faces = frozenset(objects[0]["overlap"]) if objects else frozenset()
    if faces:
        # Clear history before replacing scratch selection (EDBM_update asserts every history element is selected)
        # and avoid writing ToolSettings.mesh_select_mode, use_uv_select_sync, or use_edge_path_live_unwrap.
        edit.select_history.clear()
        for seq in (edit.faces, edit.edges, edit.verts):
            for elem in seq:
                elem.select_set(False)
        edit.faces.ensure_lookup_table()
        for index in faces:
            face = edit.faces[index]
            face.select_set(True)
            if each_face:   # The private mesh's own seams.
                for edge in face.edges:
                    if not edge.hide:
                        edge.seam = True
        edit.uv_select_sync_valid = False
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        # Clear area/region only from the Image/UV Editor (avoids only_selected_uvs); keep 3D View for Local View.
        override = (bpy.context.temp_override(area=None, region=None)
                    if getattr(bpy.context.area, "type", None) == "IMAGE_EDITOR" else nullcontext())
        with override:
            bpy.ops.uv.unwrap("EXEC_DEFAULT", False, method="ANGLE_BASED", fill_holes=True, correct_aspect=True,
                              use_subsurf_data=False, margin_method="SCALED", margin=0.0, no_flip=False, iterations=10,
                              use_weights=False)
        edit = bmesh.from_edit_mesh(obj.data)
        for face in edit.faces:
            face.select_set(True)
        edit.uv_select_sync_valid = False
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    return faces


@contextmanager
def _scene_settings_kept():
    """Keep the person's RNA and native unwrap ToolSettings across the private layout on success and refusal."""
    from _bpy import _angelo_uv_inspect
    scene = bpy.context.scene
    settings = scene.tool_settings
    before, native = _scalar_settings(settings), _angelo_uv_inspect.unwrap_settings(scene)
    try:
        yield
    except BaseException as reason:   # The layout's own refusal or fault is what the person hears, never a cleanup's.
        try:
            _put_back(scene, before, native)
        except Exception as error:
            reason.add_note("ToolSettings not fully put back: %s" % (str(error) or type(error).__name__))
        raise
    _put_back(scene, before, native)


def _put_back(scene, before, native):
    """Every kept value back on ``scene``, each tried; the first failure is raised once all were tried."""
    from _bpy import _angelo_uv_inspect
    settings, failures = scene.tool_settings, []
    for name, value in before.items():
        try:
            current = getattr(settings, name)
            if (tuple(current) if isinstance(value, tuple) else current) != value:
                if name == "use_uv_select_sync":   # Avoid ED_uvedit_select_sync_multi rebuilding other sessions' UVs.
                    _angelo_uv_inspect.set_uv_select_sync(scene, value)
                else:
                    setattr(settings, name, value)
        except Exception as error:
            failures.append(error)
    try:
        _angelo_uv_inspect.set_unwrap_settings(scene, native)
    except Exception as error:
        failures.append(error)
    if failures:
        raise failures[0]


def _pack(obj, spec, side, density, name):
    unwrap = spec["unwrap"]
    stage = UNFOLD_STAGES if unwrap == "KEEP" else 0   # The person's own UVs are never rearranged.
    passes = 0
    seams = _array(obj.data.edges, "use_seam", bool)   # The private mesh's own, before any unfold marks more.
    scene, layer = bpy.context.scene, bpy.context.view_layer
    scene_ref, layer_ref = live_target.scene_ref(scene), live_target.view_layer_ref(layer)
    confined = uv_layout_snapshot.is_confined()
    viewport = None if confined else getattr(bpy.context, "space_data", None)
    while side <= pam.MAX_TEXTURE:
        passes += 1
        if stage == 0 and unwrap != "KEEP":   # Unwrapping again from the start: without seams an earlier pass added.
            obj.data.edges.foreach_set("use_seam", seams)
        uv_layout.require_clean_edit_context([obj], layer, include_hidden=confined, viewport=viewport,
                                             include_shared_data=confined)
        if bpy.ops.object.mode_set("EXEC_DEFAULT", False, mode="EDIT") != {"FINISHED"} or obj.mode != "EDIT":
            raise Refusal(NO_EDIT)
        bmesh.from_edit_mesh(obj.data).select_history.clear()
        opened = {obj.session_uid: uv_layout_snapshot.edit_lifetime(obj)}
        failed = None
        try:
            result = uv_layout.run([obj], {"texture_size": side, "density": density, "mips": 0,
                                           "unwrap": unwrap, "packer": "FAST", "rotate": True})
        except uv_layout_refusals.Refusal as error:
            if error.template is not uv_layout_refusals.TOO_WIDE or side == pam.MAX_TEXTURE:
                failed = error
                raise
            unwrap = spec["unwrap"]   # UV Layout restored the pre-unwrap map: unwrap and unfold again.
            stage = UNFOLD_STAGES if unwrap == "KEEP" else 0
        except BaseException as error:
            failed = error
            raise
        else:
            if stage < UNFOLD_STAGES:   # Packed: every island apart, so only true folds overlap now.
                each_face, stage = stage == 1, stage + 1
                if _unfold(obj, each_face):
                    unwrap = "KEEP"   # Pack the new charts apart from the rest at this size, then check again.
                    continue
                stage = UNFOLD_STAGES
            if result["tiles"] == [1001]:
                return side, passes
            unwrap = "KEEP"   # This pass finished and kept its new charts.
        finally:
            cleanup_error = uv_layout_snapshot.leave_edit_sessions(
                opened, scene_ref(), layer_ref, LOG, allow_stock=confined)
            if cleanup_error is not None:
                if failed is not None:
                    failed.add_note(cleanup_error)
                else:
                    raise RuntimeError(cleanup_error)
        side *= 2
    raise Refusal(TOO_DENSE, density=round(spec["density"]), limit=pam.MAX_TEXTURE, name=name)


def _snap_islands(surface, coords, side, labels):
    corner_labels = labels[surface.faces]
    lows = np.full((int(labels.max()) + 1, 2), np.inf, dtype=np.float32)
    np.minimum.at(lows, corner_labels, coords)
    snapped = coords + (np.rint(lows * side) / side - lows)[corner_labels]
    size = (side, side)
    # With one island the ordinary coverage raster already answers the ownership question.
    covered = _rasterize(snapped, surface.triangles, size) if len(lows) == 1 else None
    missing = ~surface.islands_with_texel(snapped, size, labels, covered)
    if not missing.any():
        return snapped, covered

    triangle_labels = labels[surface.triangle_faces]
    moved_triangles = missing[triangle_labels]
    owners = triangle_labels[moved_triangles]
    corners = coords[surface.triangles[moved_triangles]].astype(np.float64)
    first, second = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
    areas = np.abs(first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0])
    largest = np.zeros(len(missing))
    np.maximum.at(largest, owners, areas)
    if (largest[missing] == 0.0).any():
        raise Refusal(BAD_UVS)
    tied = areas == largest[owners]
    chosen = np.full(len(missing), len(areas), dtype=np.intp)
    np.minimum.at(chosen, owners[tied], np.flatnonzero(tied))

    # Place the original packed triangles directly so the whole move is at most half a texel per axis.
    centroids = corners[chosen[missing]].mean(axis=1)
    offsets = np.zeros(lows.shape, dtype=np.float64)
    offsets[missing] = (np.floor(centroids * side) + 0.5) / side - centroids
    moved = missing[corner_labels]
    snapped[moved] = coords[moved] + offsets[corner_labels[moved]]
    # Validate the float32 result. The whole-image check below handles the single-island case.
    if len(lows) > 1 and not surface.islands_with_texel(snapped, size, labels).all():
        raise Refusal(BAD_UVS)
    return snapped, None


def layout(obj, spec, surface, areas, scratch_prefix):
    """Return the validated new UVs, measurements and coverage. The original mesh has yet to be edited."""
    mesh = obj.data
    if spec["unwrap"] == "KEEP" and not mesh.uv_layers.active:
        raise Refusal(NO_UVS, name=obj.name)
    if len(mesh.uv_layers) >= 8:
        raise Refusal(UV_FULL, name=obj.name)
    area = float(areas.sum())
    if area <= 0.0:
        raise Refusal(NO_AREA, name=obj.name)
    try:
        side = pam.texture_side(area, spec["density"])
    except ValueError:
        raise Refusal(TOO_DENSE, density=round(spec["density"]), limit=pam.MAX_TEXTURE, name=obj.name) from None

    name = available_name(mesh)
    scratch_name = available_name(mesh, scratch_prefix)
    with _layout_mesh(obj, scratch_name, spec["unwrap"]) as (work, owned_name, scale):
        density = spec["density"] / scale
        if density > 1e6:   # UV Layout's finite input range.
            raise Refusal(BAD_SURFACE, name=obj.name)
        with _scene_settings_kept():
            side, passes = _pack(work, spec, side, density, obj.name)
        work_mesh = work.data
        uv = work_mesh.uv_layers.get(owned_name)
        if uv is None:
            raise Refusal(BAD_UVS)
        coords = uv_coords(uv)
        # BMesh may rebuild storage on mode exit. The corner indices must still address the original rings.
        if (not np.array_equal(surface.vertices, _array(work_mesh.loops, "vertex_index", np.int32))
                or not np.array_equal(surface.starts, _array(work_mesh.polygons, "loop_start", np.int32))
                or not np.isfinite(coords).all()):
            raise Refusal(BAD_UVS)
        snap = spec["snap"]
        if snap == "CORNERS":
            coords = pam.snap_corners(coords, side, side).astype(np.float32)
        labels = surface.island_labels(coords)
        covered = None
        if snap == "ISLANDS":
            coords, covered = _snap_islands(surface, coords, side, labels)
        uv.uv.foreach_set("vector", coords.ravel())
        facts = surface.measurements(coords, areas, (side, side), labels)
        if facts["faces_outside"] or facts["collapsed_faces"]:
            raise Refusal(BAD_UVS)
        overlaps, stacks = inspect(work, owned_name, side)
        if overlaps or stacks:
            raise Refusal(BAD_UVS)
        if covered is None:
            covered = _rasterize(coords, surface.triangles, (side, side))
            if not covered.any():
                raise Refusal(BAD_UVS)
        if (covered > 1).any():
            raise Refusal(BAD_UVS)
        facts["islands_without_texel"] = 0
        if snap != "ISLANDS":
            owns = surface.islands_with_texel(coords, (side, side), labels, covered)
            facts["islands_without_texel"] = int(np.count_nonzero(~owns))
    return name, coords, side, passes, facts, covered
