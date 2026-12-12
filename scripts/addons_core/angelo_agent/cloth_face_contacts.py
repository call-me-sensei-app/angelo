# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Finish residual face crossings with bounded translations of connected cloth patches."""

from itertools import product


def _tree(vertices, triangles):
    from mathutils.bvhtree import BVHTree

    return BVHTree.FromPolygons(vertices.tolist(), triangles.tolist(), all_triangles=True)


def _islands(faces):
    """Group overlapping faces by shared cloth vertices."""
    graph = {}
    for a, b, c in faces:
        graph.setdefault(a, set()).update((b, c))
        graph.setdefault(b, set()).update((a, c))
        graph.setdefault(c, set()).update((a, b))
    while graph:
        stack = [next(iter(graph))]
        island = []
        while stack:
            i = stack.pop()
            if i in graph:
                stack.extend(graph.pop(i))
                island.append(i)
        yield island


def _normals(faces):
    import numpy as np

    return np.cross(faces[..., 1, :] - faces[..., 0, :], faces[..., 2, :] - faces[..., 0, :])


def _batch_hits(coords, faces, obstacles):
    """Count all trial translations in a single native BVH query per obstacle."""
    import numpy as np

    count, size = coords.shape[:2]
    ids = faces[None] + (np.arange(count) * size)[:, None, None]
    tree = _tree(coords.reshape(-1, 3), ids.reshape(-1, 3))
    totals = np.zeros((count, 2), dtype=np.int32)
    for layer, obstacle in enumerate(obstacles):
        hits = tree.overlap(obstacle)
        if hits:
            trial = np.asarray(hits)[:, 0] // len(faces)
            totals[:, min(layer, 1)] += np.bincount(trial, minlength=count)
    return totals


def _translate_patch(x, reference, tris, obstacles, edges, mobile, core, directions, clearance):
    """Move a small contact region without introducing a body hit or reversing a face."""
    import numpy as np

    a, b = edges.T
    weights = np.zeros(len(x))
    weights[core] = 1.0
    acc = np.bincount(a, weights[b], minlength=len(x)) + np.bincount(b, weights[a], minlength=len(x))
    deg = np.bincount(edges.ravel(), minlength=len(x))
    weights = np.maximum(weights, acc / np.maximum(1, deg)) * mobile
    local = tris[np.any(weights[tris] > 0.0, axis=1)]
    if not len(local) or len(local) > 512:
        return False
    ids, index = np.unique(local, return_inverse=True)
    faces = index.reshape(-1, 3)
    base = x[ids]
    n0 = _normals(reference[local])
    score = tuple(_batch_hits(base[None], faces, obstacles)[0])
    if score == (0, 0):
        return False

    step = weights[ids, None] * directions[:, None, :]
    best = None
    radius = min(0.016, max(0.004, 4.0 * clearance))
    for distance in (0.002, 0.004, 0.006, 0.008, 0.012, 0.016):
        if distance > radius:
            break
        trial = base[None] + distance * step
        normals = _normals(trial[:, faces])
        area = np.einsum("tij,ij->ti", normals, n0)
        valid = np.all(area >= 0.08 * np.sum(n0 * n0, axis=1), axis=1)
        excursion = trial - reference[ids]
        valid &= np.all(np.sum(excursion * excursion, axis=2) <= 0.024 ** 2, axis=1)
        if not np.any(valid):
            continue
        trial = trial[valid]
        hits = _batch_hits(trial, faces, obstacles)
        for k, pair in enumerate(hits):
            if tuple(pair) < score:
                score = tuple(pair)
                best = trial[k]
        if score == (0, 0):
            break
    if best is None:
        return False
    x[ids] = best
    return True


def resolve_crossings(verts, tris, body_verts, body_tris, layers, edges, mobile, clearance):
    """Return world-space residual correction in metres, or None. Never modify input meshes."""
    import numpy as np

    if not len(verts) or not len(tris) or not len(body_tris) or not np.any(mobile):
        return None
    # Use the face pass for small residual patches on direct meshes.
    # Dense meshes continue through the normal batched distance solver.
    if len(tris) > 16000 or len(body_tris) + sum(len(t) for v, t in layers) > 60000:
        return None
    obstacles = [_tree(body_verts, body_tris)]
    obstacles.extend(_tree(v, t) for v, t in layers if len(v) and len(t))
    x = np.asarray(verts, dtype=np.float64).copy()
    directions = np.array([v for v in product((-1, 0, 1), repeat=3) if any(v)], dtype=float)
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    moved = False
    budget = 16
    for _ in range(4):
        cloth = _tree(x, tris)
        hits = {i for obstacle in obstacles for i, _j in cloth.overlap(obstacle)}
        if not hits or len(hits) > 256:
            break
        progress = False
        for core in _islands(tris[sorted(hits)]):
            if not budget:
                break
            budget -= 1
            if _translate_patch(x, verts, tris, obstacles, edges, mobile, core, directions, clearance):
                progress = True
        if not progress:
            break
        moved = True
    return x - verts if moved else None
