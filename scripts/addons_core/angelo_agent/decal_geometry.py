# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A decal's mesh: the part of a host surface inside the decal's box, clipped to it and lifted off it. No Blender.

Contract: doc/angelo/decals.rst, "How a decal sits on a surface". A decal is a box: its object's transform maps the
unit cube [-0.5, 0.5]^3 to the world, X and Y spanning the image, Z its depth, the image facing +Z. ``project`` takes
the host's triangles in world space and returns the patch of them inside the box as convex polygons (each a triangle
clipped by the box's six planes, Sutherland-Hodgman, exact because clipping is affine), with:

* every corner's source triangle and barycentric weights, so the caller interpolates any of the host's attributes
  onto the decal exactly (corner data such as UV maps and shading normals per corner, so seams stay seams; point
  data such as vertex groups per vertex);
* the decal's own UVs, the box's X and Y mapped to [0, 1] (no UV work on the host);
* positions lifted ``offset`` off the surface along the patch's own vertex normals (angle-weighted face normals,
  lengthened at creases so every face sits ``offset`` off its triangle), so the decal never shares a depth with the
  host (no z-fighting) and stays watertight where it folds over an edge.

Triangles facing away from the decal by more than ``max_angle`` are left out, so a decal on a thin panel does not
wrap onto its back. Vectorised: only triangles crossing the box's faces are clipped one by one.
"""

import math

import numpy as np

UNIT = 0.5                 # The box's half-size in its own space.
WELD = 1e-7                # Box-space distance under which two patch corners are one vertex.
DEFAULT_MAX_ANGLE = math.radians(80.0)
_PLANES = ((0, -1.0), (0, 1.0), (1, -1.0), (1, 1.0), (2, -1.0), (2, 1.0))   # (axis, side): keep side * x <= UNIT.


class Patch:
    """The clipped patch. Arrays, all float64 unless stated:

    ``positions`` (V, 3) world, lifted; ``surface`` (V, 3) world, on the host; ``uv`` (V, 2) decal UVs;
    ``corner_uv`` (C, 2) optional per-corner decal UVs (CONFORM cut-locus seam support; None means ``uv[corner_vertex]``);
    ``loop_start`` / ``loop_total`` (F,) int; ``corner_vertex`` (C,) int; ``face_triangle`` (F,) int, the host
    triangle each face came from; ``corner_bary`` (C, 3) weights in that triangle; ``vertex_triangle`` (V,) int and
    ``vertex_bary`` (V, 3), one source per vertex for point data; ``coverage``: the share of the box's footprint
    (its X-Y square) the patch covers, from 0 (nothing under the decal) to 1 (all of it, counted once even where
    two surfaces overlap in view of the decal, up to the sum of both); ``unfold_report``: optional distortion/seam
    summary dict in CONFORM mode."""

    __slots__ = ("positions", "surface", "uv", "corner_uv", "loop_start", "loop_total", "corner_vertex",
                 "face_triangle", "corner_bary", "vertex_triangle", "vertex_bary", "coverage", "unfold_report",
                 "built_chart")

    def __init__(self, **fields):
        fields.setdefault("corner_uv", None)
        fields.setdefault("unfold_report", None)
        fields.setdefault("built_chart", None)
        for name in self.__slots__:
            setattr(self, name, fields[name])

    @property
    def empty(self):
        return len(self.loop_total) == 0


def _cyclic(loop_start, loop_total, step):
    """For every corner, the index of the corner ``step`` places after it in its own polygon."""
    result = np.empty(int(loop_total.sum()), dtype=np.int64)
    for size in np.unique(loop_total):
        rows = np.nonzero(loop_total == size)[0]
        base = loop_start[rows][:, None] + np.arange(size)[None, :]
        result[base] = np.roll(base, -step, axis=1)
    return result


def _clip(polygon, axis, side):
    """One Sutherland-Hodgman pass: keep the part of ``polygon`` (rows: x, y, z, b0, b1, b2) where
    side * x[axis] <= UNIT."""
    out = []
    count = len(polygon)
    for i in range(count):
        a, b = polygon[i], polygon[(i + 1) % count]
        da, db = side * a[axis] - UNIT, side * b[axis] - UNIT
        if da <= 0.0:
            out.append(a)
        if (da <= 0.0) != (db <= 0.0):
            t = da / (da - db)
            out.append(a + (b - a) * t)
    return out


def _box_space(world_to_box, points):
    return points @ world_to_box[:3, :3].T + world_to_box[:3, 3]


_UV_PLANES = ((0, -1.0), (0, 1.0), (1, -1.0), (1, 1.0))


def _split_sharp_creases(surface, normals, face_triangle, corner_vertex, corner_face, uv,
                         vertex_triangle, vertex_bary, corner_bary, corner_uv=None):
    """Split welded vertices spanning >120 deg creases so opposing thin-blade faces never cancel lift."""
    lengths = np.linalg.norm(normals, axis=1)
    fn = normals[face_triangle] / np.maximum(lengths[face_triangle, None], 1e-30)
    v_nrm = np.zeros_like(surface)
    np.add.at(v_nrm, corner_vertex, fn[corner_face])
    v_len = np.linalg.norm(v_nrm, axis=1)
    v_unit = v_nrm / np.maximum(v_len, 1e-30)[:, None]
    c_dot = np.einsum("ij,ij->i", v_unit[corner_vertex], fn[corner_face])
    v_min = np.ones(len(surface), dtype=np.float64)
    np.minimum.at(v_min, corner_vertex, c_dot)
    # Any welded vertex whose average normal tilts >60 deg from an incident face (dihedral >120 deg) is split.
    sharp = (v_len < 1e-6) | (v_min < 0.5)
    if not np.any(sharp):
        return surface, corner_vertex, uv, vertex_triangle, vertex_bary

    corner_sharp = sharp[corner_vertex]
    split_corners = np.nonzero(corner_sharp)[0]
    new_v_ids = np.arange(len(surface), len(surface) + len(split_corners), dtype=np.int64)
    new_cv = corner_vertex.copy()
    new_cv[split_corners] = new_v_ids
    old_v = corner_vertex[split_corners]
    new_surface = np.concatenate((surface, surface[old_v]), axis=0)
    split_uv = corner_uv[split_corners] if corner_uv is not None else uv[old_v]
    new_uv = np.concatenate((uv, split_uv), axis=0)
    new_vt = np.concatenate((vertex_triangle, face_triangle[corner_face[split_corners]]), axis=0)
    # Pair each split vertex with its own corner's barycentric weights on that corner's triangle!
    new_vb = np.concatenate((vertex_bary, corner_bary[split_corners]), axis=0)
    # Compact unused original sharp vertex slots so every vertex is referenced by at least one corner.
    used, new_cv = np.unique(new_cv, return_inverse=True)
    new_cv = new_cv.reshape(-1)
    return new_surface[used], new_cv, new_uv[used], new_vt[used], new_vb[used]


def _lift_patch(surface, normals, face_triangle, loop_start, loop_total, corner_vertex, corner_face, offset):
    """Lift ``surface`` vertices along angle-weighted face normals, watertight over creases."""
    lengths = np.linalg.norm(normals, axis=1)
    face_normals = normals[face_triangle] / np.maximum(lengths[face_triangle, None], 1e-30)
    lift = np.zeros_like(surface)
    world_corner = surface[corner_vertex]
    nxt, prv = _cyclic(loop_start, loop_total, 1), _cyclic(loop_start, loop_total, -1)
    e1 = world_corner[nxt] - world_corner
    e2 = world_corner[prv] - world_corner
    n1, n2 = np.linalg.norm(e1, axis=1), np.linalg.norm(e2, axis=1)
    cosine = np.einsum("ij,ij->i", e1, e2) / np.maximum(n1 * n2, 1e-30)
    angle = np.arccos(np.clip(cosine, -1.0, 1.0))
    np.add.at(lift, corner_vertex, face_normals[corner_face] * angle[:, None])
    norm = np.linalg.norm(lift, axis=1)
    lift /= np.maximum(norm, 1e-30)[:, None]
    lean = np.ones(len(surface))
    np.minimum.at(lean, corner_vertex, np.einsum("ij,ij->i", lift[corner_vertex], face_normals[corner_face]))
    return surface + lift * (offset / np.clip(lean, 0.5, 1.0))[:, None]


def project_conform(triangles, box_to_world, offset, max_angle=math.pi, crease_angle=math.radians(75.0),
                    adjacency=None, tri_vertices=None, seed_hint=None, chart=None, force_python=False,
                    chart_exact=False, relax=True, bounds=None):
    """Project a decal using isometric surface unfolding (CONFORM mode).

    Unfolds triangles around the seed point into a 2D chart, clips in chart UV space against
    ``[-0.5, 0.5]^2``, reconstructs exact 3D surface positions via barycentric interpolation
    (never inverting through the box transform), welds 3D vertices for watertight normal lifting,
    and preserves per-corner UVs (``patch.corner_uv``) so 180°-360° cut-locus seams never tear.
    """
    from . import decal_unfold as unfold

    triangles = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    box_to_world = np.asarray(box_to_world, dtype=np.float64)
    if len(triangles) == 0:
        return _empty()
    width = float(np.linalg.norm(box_to_world[:3, 0]))
    height = float(np.linalg.norm(box_to_world[:3, 1]))
    if width <= 1e-12 or height <= 1e-12:
        return _empty()

    report = None
    built_chart = None
    if chart is not None and chart_exact:
        if len(chart.tri_indices) == 0:
            return _empty()
        tri_indices, chart_uv_m = chart.tri_indices, chart.tri_uv
        report = dict(chart.report, cache_hit=False)
        built_chart = chart
    else:
        reframed = unfold.reframe_chart(chart, triangles, box_to_world) if chart is not None else None
        if reframed is not None:
            tri_indices, chart_uv_m = reframed
            report = dict(chart.report, cache_hit=True)
            built_chart = chart
        else:
            built = unfold.unfold_chart(
                triangles, box_to_world, max_angle=max_angle, crease_angle=crease_angle,
                margin=unfold.CACHE_MARGIN if chart is not None else unfold.DEFAULT_MARGIN,
                adjacency=adjacency, tri_vertices=tri_vertices, seed_hint=seed_hint,
                force_python=force_python, relax=relax, bounds=bounds,
            )
            if built is None or len(built.tri_indices) == 0:
                return _empty()
            tri_indices, chart_uv_m = built.tri_indices, built.tri_uv
            report = dict(built.report, cache_hit=False)
            built_chart = built

    # Normalize unfolded chart coordinates (metres) to box-space [-0.5, 0.5]^2.
    uv_box = np.empty_like(chart_uv_m)
    uv_box[..., 0] = chart_uv_m[..., 0] / width
    uv_box[..., 1] = chart_uv_m[..., 1] / height

    low = uv_box.min(axis=1)
    high = uv_box.max(axis=1)
    near = np.all((low <= UNIT) & (high >= -UNIT), axis=1)
    picked_local = np.nonzero(near)[0]
    if len(picked_local) == 0:
        return _empty()

    inside = np.all(np.abs(uv_box[picked_local]) <= UNIT, axis=(1, 2))
    eye = np.eye(3)
    whole_local = picked_local[inside]
    polygons, sources = [], []
    for loc_idx in picked_local[~inside]:
        # Row layout: (u_box, v_box, 0.0, b0, b1, b2) so existing `_clip` works unchanged.
        uv_t = uv_box[loc_idx]
        polygon = [np.array((uv_t[k, 0], uv_t[k, 1], 0.0, eye[k, 0], eye[k, 1], eye[k, 2])) for k in range(3)]
        for axis, side in _UV_PLANES:
            polygon = _clip(polygon, axis, side)
            if len(polygon) < 3:
                break
        if len(polygon) >= 3:
            polygons.append(np.array(polygon))
            sources.append(int(tri_indices[loc_idx]))

    sizes = [3] * len(whole_local) + [len(p) for p in polygons]
    if not sizes:
        return _empty()

    whole_tris = tri_indices[whole_local]
    rows = []
    if len(whole_local):
        w_uv = uv_box[whole_local].reshape(-1, 2)
        w_z = np.zeros((len(w_uv), 1), dtype=np.float64)
        rows.append(np.concatenate((w_uv, w_z, np.tile(eye, (len(whole_local), 1))), axis=1))
    rows += polygons
    corners = np.concatenate(rows, axis=0)
    face_triangle = np.concatenate((whole_tris, np.array(sources, dtype=np.int64))).astype(np.int64)
    loop_total = np.array(sizes, dtype=np.int64)
    loop_start = np.concatenate(([0], np.cumsum(loop_total)[:-1])).astype(np.int64)
    corner_face = np.repeat(np.arange(len(sizes)), loop_total)

    # Reconstruct exact 3D world surface positions from barycentrics BEFORE welding!
    corner_bary_raw = corners[:, 3:]
    corner_world = interpolate(triangles, face_triangle[corner_face], corner_bary_raw)
    safe_cw = np.clip(np.where(np.isfinite(corner_world), corner_world, 0.0) / WELD, -1e15, 1e15)
    keys = np.ascontiguousarray(np.round(safe_cw).astype(np.int64))
    kview = keys.view(np.dtype([("x", np.int64), ("y", np.int64), ("z", np.int64)])).ravel()
    _, corner_vertex = np.unique(kview, return_inverse=True)
    corner_vertex = corner_vertex.reshape(-1)

    following = _cyclic(loop_start, loop_total, 1)
    keep = corner_vertex != corner_vertex[following]
    kept = np.add.reduceat(keep.astype(np.int64), loop_start) if len(loop_start) else loop_total
    distinct = kept.copy()
    for face in range(len(whole_local), len(loop_total)):
        start, total = loop_start[face], loop_total[face]
        distinct[face] = len(np.unique(corner_vertex[start:start + total][keep[start:start + total]]))
    good_face = (kept >= 3) & (distinct == kept)
    keep &= np.repeat(good_face, loop_total)
    corners = corners[keep]
    corner_world = corner_world[keep]
    corner_vertex = corner_vertex[keep]
    face_triangle, loop_total = face_triangle[good_face], kept[good_face]
    if not len(loop_total):
        return _empty()

    loop_start = np.concatenate(([0], np.cumsum(loop_total)[:-1])).astype(np.int64)
    corner_face = np.repeat(np.arange(len(loop_total)), loop_total)
    used, corner_vertex = np.unique(corner_vertex, return_inverse=True)
    corner_vertex = corner_vertex.reshape(-1)
    first = np.zeros(len(used), dtype=np.int64)
    first[corner_vertex[::-1]] = np.arange(len(corner_vertex))[::-1]

    surface = corner_world[first]
    corner_uv = corners[:, :2] + UNIT
    uv = corner_uv[first]
    vertex_triangle = face_triangle[corner_face[first]]
    vertex_bary = corners[first, 3:]

    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    corner_bary = corners[:, 3:]
    surface, corner_vertex, uv, vertex_triangle, vertex_bary = _split_sharp_creases(
        surface, normals, face_triangle, corner_vertex, corner_face, uv, vertex_triangle, vertex_bary,
        corner_bary, corner_uv,
    )
    positions = _lift_patch(surface, normals, face_triangle, loop_start, loop_total, corner_vertex, corner_face, offset)

    xy = corners[:, :2]
    area = 0.0
    for size_n in np.unique(loop_total):
        rows_ = np.nonzero(loop_total == size_n)[0]
        base = loop_start[rows_][:, None] + np.arange(size_n)[None, :]
        x, y = xy[base, 0], xy[base, 1]
        area += float(np.abs(0.5 * np.sum(x * np.roll(y, -1, axis=1) - np.roll(x, -1, axis=1) * y, axis=1)).sum())

    return Patch(
        positions=positions, surface=surface, uv=uv, corner_uv=corner_uv,
        loop_start=loop_start, loop_total=loop_total, corner_vertex=corner_vertex,
        face_triangle=face_triangle, corner_bary=corners[:, 3:],
        vertex_triangle=vertex_triangle, vertex_bary=vertex_bary,
        coverage=min(area, 1.0), unfold_report=report, built_chart=built_chart,
    )


def project(triangles, box_to_world, offset, max_angle=DEFAULT_MAX_ANGLE, bounds=None,
            projection="PLANAR", crease_angle=math.radians(75.0), adjacency=None,
            tri_vertices=None, seed_hint=None, chart=None, force_python=False, chart_exact=False,
            relax=True):
    """The patch of ``triangles`` ((T, 3, 3) world positions) inside the box ``box_to_world`` (4x4), lifted
    ``offset`` metres.

    In ``PLANAR`` mode (default), behaves identically to Angelo 2.2+: triangles whose normal makes more than
    ``max_angle`` with the box's +Z are left out and UVs are planar box X/Y.
    In ``CONFORM`` mode, unfolds connected host triangles isometrically from the seed point up to ``max_angle``
    (up to 180 degrees) and stops at sharp edges steeper than ``crease_angle``."""
    if str(projection or "PLANAR").upper() == "CONFORM":
        return project_conform(
            triangles, box_to_world, offset, max_angle=max_angle, crease_angle=crease_angle,
            adjacency=adjacency, tri_vertices=tri_vertices, seed_hint=seed_hint,
            chart=chart, force_python=force_python, chart_exact=chart_exact, relax=relax, bounds=bounds,
        )
    triangles = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    box_to_world = np.asarray(box_to_world, dtype=np.float64)
    if bounds is not None:
        reach = np.abs(box_to_world[:3, :3]).sum(axis=1) * UNIT
        low, high = box_to_world[:3, 3] - reach, box_to_world[:3, 3] + reach
        nearby = np.nonzero(np.all(bounds[0] <= high, axis=1) & np.all(bounds[1] >= low, axis=1))[0]
        patch = project(triangles[nearby], box_to_world, offset, max_angle)
        patch.face_triangle = nearby[patch.face_triangle]
        patch.vertex_triangle = nearby[patch.vertex_triangle]
        return patch
    world_to_box = np.linalg.inv(box_to_world)
    local = _box_space(world_to_box, triangles.reshape(-1, 3)).reshape(-1, 3, 3)

    low, high = local.min(axis=1), local.max(axis=1)
    near = np.all((low <= UNIT) & (high >= -UNIT), axis=1)
    facing = np.asarray(box_to_world[:3, 2], dtype=np.float64)
    facing = facing / max(np.linalg.norm(facing), 1e-30)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    usable = near & (lengths > 1e-20)
    usable[usable] &= (normals[usable] @ facing) >= math.cos(max_angle) * lengths[usable]
    picked = np.nonzero(usable)[0]
    inside = np.all(np.abs(local[picked]) <= UNIT, axis=(1, 2))

    polygons, sources = [], []
    eye = np.eye(3)
    whole = picked[inside]
    for index in picked[~inside]:
        polygon = [np.concatenate((local[index, k], eye[k])) for k in range(3)]
        for axis, side in _PLANES:
            polygon = _clip(polygon, axis, side)
            if len(polygon) < 3:
                break
        if len(polygon) >= 3:
            polygons.append(np.array(polygon))
            sources.append(index)

    sizes = [3] * len(whole) + [len(p) for p in polygons]
    if not sizes:
        return _empty()
    rows = [np.concatenate((local[whole].reshape(-1, 3), np.tile(eye, (len(whole), 1))), axis=1)] if len(whole) else []
    rows += polygons
    corners = np.concatenate(rows, axis=0)                 # (C, 6): box-space position, barycentric weights.
    face_triangle = np.concatenate((whole, np.array(sources, dtype=np.int64))).astype(np.int64)
    loop_total = np.array(sizes, dtype=np.int64)
    loop_start = np.concatenate(([0], np.cumsum(loop_total)[:-1])).astype(np.int64)
    corner_face = np.repeat(np.arange(len(sizes)), loop_total)

    keys = np.round(corners[:, :3] / WELD).astype(np.int64)
    _, corner_vertex = np.unique(keys, axis=0, return_inverse=True)
    corner_vertex = corner_vertex.reshape(-1)

    # A corner on a box plane is kept and also cut there (Sutherland-Hodgman), so a polygon can repeat a vertex:
    # drop each corner that welds to the one after it, then faces left with fewer than three distinct corners.
    following = _cyclic(loop_start, loop_total, 1)
    keep = corner_vertex != corner_vertex[following]
    kept = np.add.reduceat(keep.astype(np.int64), loop_start) if len(loop_start) else loop_total
    distinct = kept.copy()
    for face in range(len(whole), len(loop_total)):   # Only clipped faces can repeat a vertex out of turn.
        start, total = loop_start[face], loop_total[face]
        distinct[face] = len(np.unique(corner_vertex[start:start + total][keep[start:start + total]]))
    good_face = (kept >= 3) & (distinct == kept)
    keep &= np.repeat(good_face, loop_total)
    corners, corner_vertex = corners[keep], corner_vertex[keep]
    face_triangle, loop_total = face_triangle[good_face], kept[good_face]
    if not len(loop_total):
        return _empty()
    loop_start = np.concatenate(([0], np.cumsum(loop_total)[:-1])).astype(np.int64)
    corner_face = np.repeat(np.arange(len(loop_total)), loop_total)
    used, corner_vertex = np.unique(corner_vertex, return_inverse=True)   # Renumber the vertices still used.
    corner_vertex = corner_vertex.reshape(-1)
    first = np.zeros(len(used), dtype=np.int64)
    first[corner_vertex[::-1]] = np.arange(len(corner_vertex))[::-1]
    box_points = corners[first, :3]
    uv = box_points[:, :2] + UNIT
    surface = _box_space(box_to_world, box_points)
    vertex_triangle = face_triangle[corner_face[first]]
    vertex_bary = corners[first, 3:]

    # Lift: each vertex along its faces' angle-weighted normal, lengthened so the face that leans most still sits
    # ``offset`` off its triangle (1 / cos, capped at 2: a crease sharper than 120 degrees is lifted less).
    face_normals = normals[face_triangle] / lengths[face_triangle, None]
    lift = np.zeros_like(surface)
    world_corner = surface[corner_vertex]
    nxt, prv = _cyclic(loop_start, loop_total, 1), _cyclic(loop_start, loop_total, -1)
    e1 = world_corner[nxt] - world_corner
    e2 = world_corner[prv] - world_corner
    n1, n2 = np.linalg.norm(e1, axis=1), np.linalg.norm(e2, axis=1)
    cosine = np.einsum("ij,ij->i", e1, e2) / np.maximum(n1 * n2, 1e-30)
    angle = np.arccos(np.clip(cosine, -1.0, 1.0))
    np.add.at(lift, corner_vertex, face_normals[corner_face] * angle[:, None])
    norm = np.linalg.norm(lift, axis=1)
    lift /= np.maximum(norm, 1e-30)[:, None]
    lean = np.ones(len(surface))
    np.minimum.at(lean, corner_vertex, np.einsum("ij,ij->i", lift[corner_vertex], face_normals[corner_face]))
    positions = surface + lift * (offset / np.clip(lean, 0.5, 1.0))[:, None]

    # Coverage: the patch's area in the box's X-Y square (the square's area is 1 in box space).
    xy = corners[:, :2]
    area = 0.0
    for size in np.unique(loop_total):
        rows_ = np.nonzero(loop_total == size)[0]
        base = loop_start[rows_][:, None] + np.arange(size)[None, :]
        x, y = xy[base, 0], xy[base, 1]
        area += float(np.abs(0.5 * np.sum(x * np.roll(y, -1, axis=1) - np.roll(x, -1, axis=1) * y, axis=1)).sum())

    return Patch(positions=positions, surface=surface, uv=uv, loop_start=loop_start, loop_total=loop_total,
                 corner_vertex=corner_vertex, face_triangle=face_triangle, corner_bary=corners[:, 3:],
                 vertex_triangle=vertex_triangle, vertex_bary=vertex_bary, coverage=min(area, 1.0))


def _empty():
    i, f = np.zeros(0, dtype=np.int64), np.zeros((0, 3))
    return Patch(positions=f, surface=f, uv=np.zeros((0, 2)), loop_start=i, loop_total=i, corner_vertex=i,
                 face_triangle=i, corner_bary=f, vertex_triangle=i, vertex_bary=f, coverage=0.0)


def interpolate(values, triangle, bary):
    """Per-triangle-corner ``values`` ((T, 3, K)) at ``triangle`` ((N,)) with weights ``bary`` ((N, 3)): (N, K)."""
    return np.einsum("nk,nkj->nj", bary, np.asarray(values)[triangle])


def frame(point, normal, up_hint=(0.0, 0.0, 1.0), angle=0.0):
    """A rotation (3x3, columns X, Y, Z) whose Z is ``normal``, X level (perpendicular to ``up_hint``, or world X
    when the normal is parallel to it), turned ``angle`` radians about Z. ``point`` is unused; kept for symmetry."""
    z = np.asarray(normal, dtype=np.float64)
    z = z / max(np.linalg.norm(z), 1e-30)
    up = np.asarray(up_hint, dtype=np.float64)
    x = np.cross(up, z)
    if np.linalg.norm(x) < 1e-6:
        x = np.cross((0.0, 1.0, 0.0), z) if abs(z[1]) < 0.9 else np.cross((1.0, 0.0, 0.0), z)
        x = -x if x[0] < 0 else x
    x = x / np.linalg.norm(x)
    y = np.cross(z, x)
    c, s = math.cos(angle), math.sin(angle)
    return np.stack((c * x + s * y, -s * x + c * y, z), axis=1)


def box_matrix(center, rotation, size):
    """The decal box's 4x4: ``rotation`` (3x3 columns), ``size`` (width, height, depth) metres, at ``center``."""
    matrix = np.eye(4)
    matrix[:3, :3] = np.asarray(rotation, dtype=np.float64) * np.asarray(size, dtype=np.float64)[None, :]
    matrix[:3, 3] = center
    return matrix


def default_offset(size, host_diagonal):
    """How far a decal sits off its host: 0.02% of the host's diagonal, at least 0.5% of the decal's smallest side's
    thousandth and at least 10 micrometres, so depth buffers separate it at any scale (EEVEE's 24-bit depth at a
    clip start of 1 cm keeps about 1 um at 1 m)."""
    return max(2e-4 * float(host_diagonal), 5e-6 * float(min(size[0], size[1])), 1e-5)
