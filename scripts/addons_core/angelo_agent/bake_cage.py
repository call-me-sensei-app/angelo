# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A high-to-low bake's extrusion and ray distance, measured from the meshes. No Blender dependency.

Contract: doc/angelo/long_jobs.rst, "High to low". Blender casts each texel's ray from the target's surface pushed
out by the extrusion, back along its normal, at most the maximum ray distance, and bakes the first source surface the
ray meets. Left at Blender's defaults (0 and 0) a source surface outside the target is never baked, and a person
otherwise guesses both numbers. ``separation`` measures them at area-weighted points of the target
(``game_ready_metrics.Samples``, fixed seed), along each point's face normal:

* **Inside the sources** (a closed piece crossed an odd number of times on the ray outward): the point's surface is where the ray has left
  every source volume it was in, so parts that overlap or sink into each other count as one, and a separate part
  beyond open space (the other side of a crevice) is never reached. That distance is the point's *outward* need.
* **Outside them**: the first source surface inward is its *inward* need.
* Neither (not inside, and no source surface within ``REACH`` of the target's size inward): the point is not
  covered. ``REACH`` bounds only that search for a surface outside the point; a point inside the sources is covered
  however far their outer surface lies (a thick shell, a part rising from the surface), and the gap rule, not a
  distance, keeps a separate part from being reached.

The extrusion is the ``QUANTILE`` of the outward needs times ``MARGIN``; the ray distance adds the inward needs'
quantile times ``MARGIN``. A quantile rather than the largest need keeps one stray part from pushing every ray past
the surfaces it should meet; the points it leaves out are reported (``missed_share``) with the share not covered, so
the agent and the person can see when a cage is needed. ``hits(origin, direction, reach)`` is the host's ray query:
every source hit within ``reach`` (``None``: to the end of the sources), sorted, as ``(distance, piece)``
(``piece``: the closed piece the surface belongs to, ``crossing_pieces``; ``None`` for an open piece); host tests pass a NumPy caster. The
cast outward runs to the end, because whether a point is inside the sources depends on every surface ahead of it.

Inside and outside are a closed piece's (``closed_triangles``: every edge of the piece, its vertices welded by
position, joins exactly two of its triangles), read with its faces as Blender draws them (a mirrored object's winding
turned). An open piece (a sheet, a leaf card) bounds no volume and Blender's bake ray meets it from either side, so it
is two-sided: it never changes whether a point is inside, and a point outside every closed piece whose first surface
ahead is an open piece takes it, or the first surface inward when that is nearer.

The extrusion is in the target's units, exact under a similarity (``uniform_scale``: a uniform scale with any rotation
or mirror); under a non-uniform scale or a shear nothing is measured (``{"refused": NON_UNIFORM}``) and the caller
refuses the bake with what to do. Stated limits (doc/angelo/long_jobs.rst): needs along face normals where Blender
pushes along smooth faces' vertex normals, the viewport's evaluation, a separate surface within the margin.
"""

import numpy as np

SAMPLES = 4096       # Area-weighted points (plus every vertex of the target).
QUANTILE = 0.995     # Of the points' needs: a need rarer than half a percent of the surface is reported, not followed.
MARGIN = 1.1         # On each distance: rays start clear of the surface they should meet.
REACH = 0.25         # Of the target's bounding-box diagonal: a source farther inward from a point outside every
                     # source is not this surface. Never bounds the walk out of a point inside them.
FLOOR = 1e-3         # Of the diagonal: the least ray distance, since Blender reads 0 as no limit.
DIGITS = 6


def wanted(request, cage, scene_extrusion, scene_ray):
    """Whether a high-to-low bake measures its distances: none in the request, no cage, and the scene's bake settings
    still at Blender's defaults (0, 0). Settings a person changed stay theirs."""
    return ("extrusion" not in request and "ray_distance" not in request and cage is None
            and scene_extrusion == 0.0 and scene_ray == 0.0)


def _normals(geometry, tri):
    corners = geometry.corners().astype(np.float64)[tri]
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    length = np.linalg.norm(normal, axis=1)
    return normal / np.where(length > 0.0, length, 1.0)[:, None], length > 0.0


def closed_triangles(positions, tris):
    """``pieces``' closed flags."""
    return pieces(positions, tris)[0]


_EDGE_PACK_LIMIT = 1 << 31   # Two int64 vertex ids < 2^31 pack as e0 * n_verts + e1 < 2^62 < 2^63 - 1.
_FACE_PACK_LIMIT = 1 << 21   # Three int64 vertex ids < 2^21 pack into 63 unsigned bits (fits signed int64).


def _weld_vertices(positions):
    """Welded vertex index per row of ``positions`` (equal ``(x, y, z)`` rows share one id, ``-0.0 == +0.0``)."""
    pos = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    if not len(pos):
        return np.zeros(0, dtype=np.int64)
    if np.isnan(pos).any():
        _unique, weld = np.unique(pos, axis=0, return_inverse=True)
        return weld.reshape(-1).astype(np.int64, copy=False)
    pos0 = pos + 0.0   # Canonicalize -0.0 to +0.0 so lexsort groups equal coordinates identically to np.unique.
    order = np.lexsort((pos0[:, 2], pos0[:, 1], pos0[:, 0]))
    sorted_pos = pos0[order]
    changed = np.any(sorted_pos[1:] != sorted_pos[:-1], axis=1)
    weld = np.empty(len(pos0), dtype=np.int64)
    weld[order] = np.concatenate((np.zeros(1, dtype=np.int64), np.cumsum(changed, dtype=np.int64)))
    return weld


def _unique_edges(corners, n_verts):
    """``(edge_id, counts)`` per triangle-edge slot of ``corners`` (3 per triangle, sorted endpoint pairs)."""
    raw = corners[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    e0 = np.minimum(raw[:, 0], raw[:, 1]).astype(np.int64, copy=False)
    e1 = np.maximum(raw[:, 0], raw[:, 1]).astype(np.int64, copy=False)
    if n_verts < _EDGE_PACK_LIMIT:
        _pairs, edge_id, counts = np.unique(e0 * np.int64(n_verts) + e1, return_inverse=True, return_counts=True)
        return edge_id, counts
    _pairs, edge_id, counts = np.unique(np.stack((e0, e1), axis=1), axis=0, return_inverse=True, return_counts=True)
    return edge_id.reshape(-1), counts


def _unique_faces(corners, n_verts):
    """``(face_id, counts)`` per triangle of ``corners`` (sorted triple of welded corner ids)."""
    sorted_corners = np.sort(corners, axis=1).astype(np.int64, copy=False)
    if n_verts < _FACE_PACK_LIMIT:
        keys = (sorted_corners[:, 0] << np.int64(42)) | (sorted_corners[:, 1] << np.int64(21)) | sorted_corners[:, 2]
        _faces, face_id, counts = np.unique(keys, return_inverse=True, return_counts=True)
        return face_id, counts
    _faces, face_id, counts = np.unique(sorted_corners, axis=0, return_inverse=True, return_counts=True)
    return face_id.reshape(-1), counts


def pieces(positions, tris):
    """``(closed, label)`` per triangle of one source mesh: whether its piece is closed, and its piece (the least
    triangle of it). A piece is closed when every edge of the piece joins exactly two of its
    triangles, with vertices at the same position taken as one (a model split along its UV seams is still closed), and
    no two of its triangles lie on the same three corners (a doubled card is open).
    Triangles are one piece only through a shared edge, so parts touching at a point stay apart; call it per source,
    so another object touching this one never opens it."""
    tris = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    if not len(tris):
        return np.zeros(0, dtype=bool), np.zeros(0, dtype=np.int64)
    weld = _weld_vertices(positions)
    n_verts = int(weld.max()) + 1 if len(weld) else 0
    corners = weld[tris]
    edge_id, counts = _unique_edges(corners, n_verts)
    owner = np.repeat(np.arange(len(tris)), 3)
    order = np.argsort(edge_id, kind="stable")   # Triangles sharing an edge, next to each other.
    ordered_edges, ordered_owner = edge_id[order], owner[order]
    shared = ordered_edges[1:] == ordered_edges[:-1]
    links = np.stack([ordered_owner[:-1][shared], ordered_owner[1:][shared]], axis=1)
    label = _pieces(len(tris), links)
    open_piece = np.zeros(len(tris), dtype=bool)
    open_piece[label[owner[counts[edge_id] != 2]]] = True
    # Two triangles on the same three welded corners (a card doubled, either winding) pass the edge count but enclose
    # nothing, and a ray meets both copies as one crossing: their piece is open, so it is two-sided.
    face_id, face_counts = _unique_faces(corners, n_verts)
    open_piece[label[face_counts[face_id] > 1]] = True
    return ~open_piece[label], label


def _pieces(count, edges):
    """A label per node (``edges``: pairs joined): the least node of its piece (vectorised hooking with pointer
    jumping)."""
    label = np.arange(count)
    while True:
        low = np.minimum(label[edges[:, 0]], label[edges[:, 1]])
        hooked = label.copy()
        np.minimum.at(hooked, label[edges[:, 0]], low)   # Each root takes the least label across its edges.
        np.minimum.at(hooked, label[edges[:, 1]], low)
        while True:   # Every vertex points at its root.
            jumped = hooked[hooked]
            if np.array_equal(jumped, hooked):
                break
            hooked = jumped
        if np.array_equal(hooked, label):
            return label
        label = hooked


def _need(hits, point, normal, reach):
    """``(outward, inward)`` for one point, or None when it is outside every source and none lies within ``reach``
    inward. Every hit ahead is counted: a truncated list would misjudge whether the point is inside. Inside and outside
    are by parity, per closed piece (``hits`` names each crossing's piece, None for an open piece): a point is inside a
    piece its ray ahead crosses an odd number of times, whichever way the piece's faces are wound (an inside-out piece
    holds what it encloses). An open piece's hit is two-sided: it never counts towards inside."""
    ahead = hits(point, normal, None)
    inside = set()
    for hit in ahead:
        if hit[1] is not None:
            inside ^= {hit[1]}
    if inside:   # Inside: walk out until no closed piece holds the point (each piece's crossings left are even).
        for hit in ahead:
            if hit[1] is None:
                continue
            inside ^= {hit[1]}
            if not inside:
                return hit[0], 0.0
        return None
    sheet = ahead[0] if ahead and ahead[0][1] is None else None   # An open piece first ahead, nothing between.
    for hit in hits(point, -normal, reach if sheet is None else min(reach, sheet[0])):
        # Outside every closed piece, the first surface met inward is its front, whatever its winding.
        if sheet is not None and not hit[0] < sheet[0]:   # The open piece ahead is nearer: it is the surface.
            break
        return 0.0, hit[0]
    return None if sheet is None else (sheet[0], 0.0)


def crossing_pieces(meshes):
    """For ``hits``: per triangle of ``meshes`` (``(positions, tris)`` each, in turn; each source alone), the number
    of its closed piece across them all, or None for an open piece's triangle."""
    out, offset = [], 0
    for positions, tris in meshes:
        closed, label = pieces(positions, tris)
        out.extend(int(piece) + offset if whole else None for whole, piece in zip(closed.tolist(), label.tolist()))
        offset += len(closed)
    return out


SIMILAR = 1e-4   # A matrix whose axes' scales differ by at most this share counts as uniformly scaled.
NON_UNIFORM = "NON_UNIFORM_SCALE"
UNMEASURABLE = "UNMEASURABLE"   # More crossings on one ray than the walk counts: no point's need can be trusted.
BELOW_RESOLUTION = "BELOW_RESOLUTION"   # A distance too small for single precision where the scene lies.
# A measured distance (world units) under this many single-precision steps at the scene's largest coordinate is one
# Blender's BVH (and Cycles' bake ray) can't tell from rounding there: automatic distances are refused, never baked.
RESOLVE = 64


def below_resolution(distances, largest):
    """Whether any of ``distances`` (world units; 0: no push needed) is under ``RESOLVE`` single-precision steps at
    ``largest`` (the largest absolute world coordinate where the measured distances came from: the bake's ray origins
    and the source triangles its measuring rays met)."""
    step = float(np.spacing(np.float32(abs(largest))))
    return any(0.0 < float(distance) < RESOLVE * step for distance in distances)


class TooManyCrossings(Exception):
    """A caster's walk stopped at its cap before the end of the sources: whether a point is inside is unknown."""


def shown(measured):
    """``measured`` as the facts show it: every distance rounded to ``DIGITS``. What Blender is given keeps every
    digit (a tiny extrusion in a large target's units would round to 0, Blender's "no push")."""
    if isinstance(measured, dict):
        return {key: shown(value) for key, value in measured.items()}
    return _round(measured) if isinstance(measured, float) else measured


def uniform_scale(basis):
    """The scale of ``basis`` (a 3x3 world matrix) when it is a similarity (a uniform scale with any rotation or mirror,
    a parent chain's included): its singular values agree within ``SIMILAR`` of the largest. None for a non-uniform
    scale or a shear, under which Blender's push along a texel's local normal goes sideways in the world by an amount
    no single extrusion can match, or for a collapsed matrix."""
    basis = np.asarray(basis, dtype=np.float64)
    if not np.isfinite(basis).all():   # A NaN or infinite scale: no similarity (svd raises on a non-finite matrix).
        return None
    values = np.linalg.svd(basis, compute_uv=False)
    if not np.isfinite(values).all() or values[0] <= 0.0 or values[-1] <= 0.0:
        return None
    return float(values.mean()) if values[0] - values[-1] <= SIMILAR * values[0] else None


def _round(value):
    return round(float(value), DIGITS)


def separation(target, hits, samples=SAMPLES, basis=None, faces=None):
    """The measured distances for baking onto ``target`` (``game_ready_metrics.Geometry``, world space, scene units)
    from the sources ``hits`` casts against: ``{covered_share}`` alone when no point is covered, else also
    ``extrusion``, ``ray_distance``, the quantiles they came from (``outward``, ``inward``) and ``missed_share``.
    A point is covered when it is inside the sources, has an open piece first ahead, or has one within ``REACH``
    inward; ``missed_share`` is the share of covered points the distances leave out.

    ``basis``: the target's 3x3 world matrix. Blender pushes a texel out by the extrusion along its normal in the
    target's own space and casts in the scene's: under a uniform scale ``s`` (any rotation or mirror) one unit of
    extrusion moves the ray's start ``s`` along the world normal, so the extrusion is the world need divided by ``s``
    (the target's units) and the ray distance stays in the scene's. Under a non-uniform scale or a shear there is no
    such single extrusion: ``{"refused": NON_UNIFORM}`` (the caller asks the person to apply the scale, or to set the
    distances or a cage), never a number that is wrong. ``faces``: each triangle's polygon normal (world, unit): a
    flat polygon is pushed along it however it is triangulated, so points are probed along it (else the triangle's).
    A walk the caster could not finish (``TooManyCrossings``) gives ``{"refused": UNMEASURABLE}``. The extrusion and
    ray distance keep every digit; ``shown`` rounds them for the facts."""
    scale = 1.0 if basis is None else uniform_scale(basis)
    if scale is None:
        return {"refused": NON_UNIFORM}
    low, high = target.bounds()
    diagonal = float(np.linalg.norm(high - low))
    reach = REACH * diagonal
    from .game_ready_metrics import Samples   # Loaded with the first bake that measures (nothing at load).
    points = Samples(target, count=samples)
    normals, valid = _normals(target, points.tri)
    if faces is not None:   # Blender's normal for a flat polygon, on every one of its triangles.
        normals = np.asarray(faces, dtype=np.float64)[points.tri]
        valid = valid & (np.linalg.norm(normals, axis=1) > 0.5)
    outward, inward = [], []
    total = 0
    for point, normal, ok in zip(points.points.astype(np.float64), normals, valid):
        if not ok:
            continue
        total += 1
        try:
            need = _need(hits, point, normal, reach)
        except TooManyCrossings:
            return {"refused": UNMEASURABLE}
        if need is not None:
            outward.append(need[0])
            inward.append(need[1])
    covered = len(outward)
    result = {"covered_share": _round(covered / total if total else 0.0)}
    if not covered:
        return result
    outward, inward = np.asarray(outward), np.asarray(inward)
    out_q = float(np.quantile(outward, QUANTILE))
    in_q = float(np.quantile(inward, QUANTILE))
    pushed = out_q * MARGIN   # In the world, along the normal.
    ray = max(pushed + in_q * MARGIN, pushed + FLOOR * diagonal)
    missed = int(np.count_nonzero((outward > pushed) | (inward > ray - pushed)))
    result.update(extrusion=pushed / scale, ray_distance=ray, outward=_round(out_q), inward=_round(in_q),
                  missed_share=_round(missed / covered))
    return result


def vertex_cage(target, vertex_normals, hits, samples=SAMPLES, faces=None, single=None):
    """``_vertex_cage``; ``(None, {"refused": UNMEASURABLE})`` when a walk could not be finished (no cage then)."""
    try:
        return _vertex_cage(target, vertex_normals, hits, samples, faces, single)
    except TooManyCrossings:
        return None, {"refused": UNMEASURABLE, "covered_vertex_share": 0.0}


def _vertex_cage(target, vertex_normals, hits, samples=SAMPLES, faces=None, single=None):
    """A cage for baking onto ``target`` where one extrusion leaves points out (doc/angelo/long_jobs.rst, "Automatic
    cage"): each vertex pushed out along its averaged normal (``vertex_normals``, unit, world space: the direction
    Blender's cage rays take) by the largest outward need of the vertex and its neighbours, times ``MARGIN``. A
    vertex no source covers takes its covered neighbours' offset. The ray distance follows the per-vertex reach.
    Checked at ``samples`` area-weighted points of the target, each cast as Blender casts from a cage (from the cage
    point towards the surface point, as far as the ray distance): ``missed_share`` is the share of covered points
    whose cage ray meets no source. A point is covered as ``separation`` judges it (along ``faces``, each triangle's
    polygon normal, when given). ``single``: the single extrusion's ``(world push, ray distance)``; its misses are
    counted over the very same points, and the cage is kept only when it misses fewer. Returns ``(offsets (V,),
    facts)``; ``offsets`` None when no vertex is covered, or the cage misses no fewer points than ``single``."""
    positions = target.positions.astype(np.float64)
    normals = np.asarray(vertex_normals, dtype=np.float64).reshape(-1, 3)
    low, high = target.bounds()
    diagonal = float(np.linalg.norm(high - low))
    reach = REACH * diagonal
    count = len(positions)
    outward, inward = np.full(count, np.nan), np.zeros(count)
    used = np.zeros(count, dtype=bool)
    used[np.unique(target.tris.reshape(-1))] = True
    for vertex in np.flatnonzero(used):
        normal = normals[vertex]
        if not np.isfinite(normal).all() or np.linalg.norm(normal) < 0.5:
            continue
        need = _need(hits, positions[vertex], normal, reach)
        if need is not None:
            outward[vertex], inward[vertex] = need
    covered = np.isfinite(outward)
    if not covered.any():
        return None, {"covered_vertex_share": 0.0}
    edges = target.tris.astype(np.int64)[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    ring = np.where(covered, outward, -np.inf)
    spread = ring.copy()
    np.maximum.at(spread, edges[:, 0], ring[edges[:, 1]])   # The largest need of each vertex and its neighbours.
    np.maximum.at(spread, edges[:, 1], ring[edges[:, 0]])
    for _step in range(8):   # Uncovered vertices take their covered neighbours' offset, a ring at a time.
        missing = ~np.isfinite(spread) & used
        if not missing.any():
            break
        grown = spread.copy()
        np.maximum.at(grown, edges[:, 0], spread[edges[:, 1]])
        np.maximum.at(grown, edges[:, 1], spread[edges[:, 0]])
        spread = np.where(missing, grown, spread)
    spread = np.where(np.isfinite(spread), spread, 0.0)
    offsets = spread * MARGIN + FLOOR * diagonal
    reach_needed = offsets + np.where(covered, inward, 0.0) * MARGIN
    ray = max(float(np.quantile(reach_needed[used], QUANTILE)) * MARGIN, float(offsets.max()) + FLOOR * diagonal)
    from .game_ready_metrics import Samples
    points = Samples(target, count=samples)
    area = slice(points.vertex_count, None)
    tri, bary = points.tri[area], points.bary[area]
    surface = points.points[area].astype(np.float64)
    face_normals, valid = _normals(target, tri)
    if faces is not None:   # As ``separation`` probes: a flat polygon's own normal on each of its triangles.
        face_normals = np.asarray(faces, dtype=np.float64)[tri]
        valid = valid & (np.linalg.norm(face_normals, axis=1) > 0.5)
    corners = target.tris.astype(np.int64)[tri]
    cage_points = np.einsum("nk,nkd->nd", bary, positions[corners] + offsets[corners][..., None] * normals[corners])
    reached = total = single_missed = 0
    for point, normal, ok, start in zip(surface, face_normals, valid, cage_points):
        need = _need(hits, point, normal, reach) if ok else None
        if need is None:
            continue   # Not covered by any source: no cage can bake it.
        total += 1
        if single is not None and (need[0] > single[0] or need[1] > single[1] - single[0]):
            single_missed += 1
        way = point - start
        length = float(np.linalg.norm(way))
        if length <= 0.0:
            continue
        if hits(start, way / length, ray):
            reached += 1
    facts = {"covered_vertex_share": _round(float(covered[used].mean())), "ray_distance": ray,
             "largest_offset": _round(float(offsets.max())), "missed_share": _round(1.0 - reached / total if total
                                                                                  else 0.0)}
    if single is not None and total - reached >= single_missed:   # No better than one extrusion here.
        return None, facts
    return offsets, facts
