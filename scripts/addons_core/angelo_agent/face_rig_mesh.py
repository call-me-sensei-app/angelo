# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mesh measurements Face Expressions reads (doc/angelo/face_expressions.rst). numpy only, no Blender.

Loose parts (connected by triangles), a part's least-squares sphere, the open loops of a mesh (its holes: eye and
mouth openings, a cut neck) and the front-most surface near a point. Inputs are plain arrays: vertices (N, 3) and
triangles (M, 3) of vertex indices.
"""

import numpy as np

SAMPLES = 120_000   # Surface points a profile reads (about 2 ms per 10,000 on a laptop core).


WELD_SHARE = 0.02   # Of a mesh's vertices: sharing their place with another this often, the mesh is split at seams.


def weld(points, tolerance=1e-6, share=WELD_SHARE):
    """For each vertex, the first vertex at its place (within ``tolerance`` of the mesh's size), or itself. Imported
    meshes (glTF, FBX, generated characters) split their vertices along every UV and normal seam (a third to two thirds
    of them): read through their own indices, every seam is an opening and every UV island a loose part, so such a
    mesh is welded. A mesh with few shared places (under ``WELD_SHARE``) keeps them: those are authored, like lips
    split to part where they touch. Topology is read through ``same[triangles]``."""
    points = np.asarray(points, float).reshape(-1, 3)
    if not len(points):
        return np.zeros(0, dtype=np.int64)
    step = tolerance * (float(np.ptp(points, axis=0).max()) or 1.0)
    keys = np.round((points - points.min(axis=0)) / step).astype(np.int64)
    _unique, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    same = first[inverse.ravel()].astype(np.int64)
    if np.count_nonzero(same != np.arange(len(points))) < share * len(points):
        return np.arange(len(points), dtype=np.int64)
    return same


def parts(count, triangles, same=None):
    """Loose parts: a list of vertex-index arrays, largest first; vertices on no triangle are left out. With ``same``
    (``weld``), triangles are read through it and each part holds every vertex at its places."""
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not count or not len(triangles):
        return []
    if same is not None:
        triangles = same[triangles]
    used = np.zeros(count, dtype=bool)
    used[triangles.ravel()] = True
    labels = np.arange(count, dtype=np.int64)
    active = triangles
    while len(active):
        roots = labels[active]
        low = roots.min(axis=1)
        keep = roots.max(axis=1) != low
        if not np.any(keep):
            break
        active = active[keep]
        roots = roots[keep]
        low = low[keep]
        np.minimum.at(labels, roots[:, 0], low)
        np.minimum.at(labels, roots[:, 1], low)
        np.minimum.at(labels, roots[:, 2], low)
        while True:
            nxt = labels[labels]
            if np.array_equal(nxt, labels):
                break
            labels = nxt
    if same is not None:
        labels, used = labels[same], used[same]
    indices = np.flatnonzero(used)
    order = np.argsort(labels[indices], kind="stable")
    indices = indices[order]
    cuts = np.flatnonzero(np.diff(labels[indices])) + 1
    found = np.split(indices, cuts)
    found.sort(key=len, reverse=True)
    return found


def socket_rims(p, triangles, main, head, forward, a, b, c, width):
    """Paired sockets can leave a recessed, wider-than-tall silhouette where the skin turns away."""
    skin = np.zeros(len(p), dtype=bool)
    skin[main] = True
    tri = triangles[(skin & head)[triangles].all(axis=1)]
    v0, v1, v2 = p[tri].transpose(1, 0, 2)
    visible = np.cross(v1 - v0, v2 - v0) @ forward > 0.0
    rims = []
    for loop in open_loops(tri[visible]):
        span_x = np.ptp(a[loop])
        if (len(loop) >= 8 and 0.07 * width < span_x < 0.3 * width
                and 0.14 * span_x < np.ptp(b[loop]) < 0.78 * span_x and np.ptp(c[loop]) > 0.08 * span_x
                and np.linalg.norm(p[loop[0]] - p[loop[-1]]) < 0.35 * span_x):
            rims.append(loop)
    return rims


def lip_surfaces(q, triangles):
    """Two separate lip surfaces in the front of a mouth, even when joined by an internal cavity.

    Work in eye spacings relative to the mouth. Start with a narrow strip down the middle of the
    face. A mouth bag has two sheets here, each spanning the strip. Widen it until they connect at
    the corners. A continuous patch or a pair of unrelated loose sheets is insufficient evidence.
    """
    x, y, z = q.T
    near = (np.abs(x) < 0.72) & (np.abs(y) < 0.43) & (z > -0.38) & (z < 0.50)
    tri = triangles[near[triangles].all(axis=1)]
    if not len(tri):
        return None
    # Limit repeated connectivity work to this small region, even on a whole body.
    ids, inverse = np.unique(tri, return_inverse=True)
    local = inverse.reshape(-1, 3)
    extent = np.abs(x[tri]).max(axis=1)
    previous = None
    for width in np.linspace(0.16, 0.72, 15):
        sheets = [ids[p] for p in parts(len(ids), local[extent <= width])]
        centre = [p for p in sheets if x[p].min() < -0.5 * width and x[p].max() > 0.5 * width
                  and np.ptp(y[p]) > 0.11]
        if len(centre) == 1 and previous is not None:
            upper, lower = previous
            if np.isin(upper[0], centre[0]) and np.isin(lower[0], centre[0]):
                return upper, lower, float(width - 0.02)
        if len(centre) != 2:
            return None
        upper, lower = sorted(centre, key=lambda p: y[p].mean(), reverse=True)
        if y[upper].max() < 0.10 or y[lower].min() > -0.10 or y[upper].min() - y[lower].max() > 0.18:
            return None
        previous = upper, lower
    return None


def sphere(points):
    """(centre, radius, roundness): the least-squares sphere through points; roundness is the spread of their
    distances from the centre as a fraction of the radius (0 for a perfect sphere or a cap of one)."""
    points = np.asarray(points, float)
    if len(points) < 4:
        return points.mean(axis=0) if len(points) else np.zeros(3), 0.0, np.inf
    a = np.hstack([2.0 * points, np.ones((len(points), 1))])
    b = (points ** 2).sum(axis=1)
    solution, *_ = np.linalg.lstsq(a, b, rcond=None)
    centre = solution[:3]
    radius = float(np.sqrt(max(solution[3] + centre @ centre, 0.0)))
    if radius <= 0.0:
        return centre, 0.0, np.inf
    distances = np.linalg.norm(points - centre, axis=1)
    return centre, radius, float(np.std(distances - radius)) / radius


def open_loops(triangles):
    """The mesh's holes: lists of vertex indices around each loop of edges used by one triangle only."""
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not len(triangles):
        return []
    edges = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    lo = np.minimum(edges[:, 0], edges[:, 1])
    hi = np.maximum(edges[:, 0], edges[:, 1])
    if int(lo.min()) >= 0 and int(hi.max()) < (1 << 32):
        packed = (lo.astype(np.uint64) << np.uint64(32)) | hi.astype(np.uint64)
        order = np.argsort(packed, kind="stable")   # Ties ordered alike on every machine (view_outline).
        sp = packed[order]
        if len(sp) == 1:
            single_idx = order
        else:
            same_prev = np.empty(len(sp), dtype=bool)
            same_prev[0] = False
            same_prev[1:] = sp[1:] == sp[:-1]
            same_next = np.empty(len(sp), dtype=bool)
            same_next[-1] = False
            same_next[:-1] = same_prev[1:]
            single_idx = np.sort(order[~(same_prev | same_next)])
        boundary = edges[single_idx]
    else:
        keys = np.stack((lo, hi), axis=1)
        _unique, inverse, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
        boundary = edges[counts[inverse.ravel()] == 1]
    if not len(boundary):
        return []
    following = {}
    for a, b in boundary.tolist():
        following.setdefault(a, []).append(b)
    loops, seen = [], set()
    for start in list(following):
        if start in seen:
            continue
        loop, vertex = [], start
        while vertex not in seen and vertex in following:
            seen.add(vertex)
            loop.append(vertex)
            nexts = [v for v in following[vertex] if v not in seen]
            if not nexts:
                break
            vertex = nexts[0]
        if len(loop) >= 3:
            loops.append(np.array(loop, dtype=np.int64))
    return loops


def surface_samples(points, triangles, count=SAMPLES, seed=11):
    """``count`` points spread over the mesh's surface by area (deterministic), plus its vertices: what profiles read,
    so a coarse mesh's few vertices never leave a slice of its surface unseen."""
    points = np.asarray(points, float)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not len(triangles):
        return points
    v = points[triangles]
    area = 0.5 * np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1)
    total = area.sum()
    if not np.isfinite(total) or total <= 0.0:
        return points
    rng = np.random.default_rng(seed)
    pick = rng.choice(len(triangles), size=count, p=area / total)
    r1, r2 = rng.random(count), rng.random(count)
    flip = r1 + r2 > 1.0
    r1[flip], r2[flip] = 1.0 - r1[flip], 1.0 - r2[flip]
    tri = v[pick]
    samples = tri[:, 0] + r1[:, None] * (tri[:, 1] - tri[:, 0]) + r2[:, None] * (tri[:, 2] - tri[:, 0])
    return np.concatenate([points, samples])


def front_surface(points, forward, near_point, radius):
    """The front-most of ``points`` within ``radius`` of ``near_point`` across the forward axis, or None."""
    points = np.asarray(points, float)
    forward = np.asarray(forward, float)
    offset = points - near_point
    across = offset - np.outer(offset @ forward, forward)
    close = np.flatnonzero(np.einsum("ij,ij->i", across, across) <= radius * radius)
    if not len(close):
        return None
    return points[close[np.argmax(points[close] @ forward)]]


def triangulate(polygons):
    """A fan of triangles from polygons given as (loop_starts, loop_totals, corner_vertices) arrays."""
    starts, totals, corners = (np.asarray(x, dtype=np.int64) for x in polygons)
    tris = []
    for k in range(1, int(totals.max(initial=0)) - 1):
        keep = totals > k + 1
        s = starts[keep]
        tris.append(np.stack([corners[s], corners[s + k], corners[s + k + 1]], axis=1))
    return np.concatenate(tris) if tris else np.zeros((0, 3), dtype=np.int64)
