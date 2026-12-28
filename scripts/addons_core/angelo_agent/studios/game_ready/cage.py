# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy self-intersection-free auto-extruded baking cage solver (zero bpy)."""

from __future__ import annotations

import numpy as np


def compute_safe_cage_vertices(
    verts_n3,
    normals_n3,
    faces_tri,
    *,
    desired_dists=None,
    self_hit_dists=None,
    base_margin=0.03,
    smooth_iters=3,
    max_flip_iters=8,
):
    """Compute non-flipping extruded cage vertices capped at ``0.45 * outward_self_hit_distance``.

    1. Start from per-vertex ray distances (or ``base_margin``).
    2. Cap every vertex at ``0.45 * self_hit_dist`` so tight folds/armpits never self-intersect.
    3. Smooth distances across mesh adjacency.
    4. Iteratively halve offsets on vertices belonging to any triangle whose normal flips relative to base mesh.
    """
    V = np.asarray(verts_n3, dtype=np.float64)
    N = np.asarray(normals_n3, dtype=np.float64)
    F = np.asarray(faces_tri, dtype=np.int32)
    n_v = len(V)
    if n_v == 0:
        return V.copy(), {
            "vertices": 0, "mean_offset": 0.0, "min_offset": 0.0, "max_offset": 0.0,
            "clamped_vertices": 0, "halve_passes": 0, "flipped_tris_remaining": 0,
        }

    n_lens = np.maximum(1e-8, np.linalg.norm(N, axis=1, keepdims=True))
    N_u = N / n_lens

    d = np.full(n_v, max(1e-5, float(base_margin)), dtype=np.float64) if desired_dists is None else np.maximum(1e-5, np.asarray(desired_dists, dtype=np.float64))
    cap = None
    clamped = 0
    if self_hit_dists is not None:
        cap = 0.45 * np.maximum(1e-5, np.asarray(self_hit_dists, dtype=np.float64))
        clamped = int(np.sum(d > cap))
        d = np.minimum(d, cap)

    # Build vertex adjacency from triangles for Laplacian smoothing
    adj = [set() for _ in range(n_v)]
    for tri in F:
        a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
        adj[a].add(b); adj[a].add(c)
        adj[b].add(a); adj[b].add(c)
        adj[c].add(a); adj[c].add(b)

    for _ in range(max(0, int(smooth_iters))):
        d_next = d.copy()
        for vi in range(n_v):
            nbs = adj[vi]
            if nbs:
                d_next[vi] = 0.5 * d[vi] + 0.5 * float(np.mean([d[j] for j in nbs]))
        # Re-clamp strictly to 0.45 * self_hit AFTER smoothing so no vertex ever violates the safety cap!
        if cap is not None:
            d_next = np.minimum(d_next, cap)
        d = d_next

    if cap is not None:
        clamped = int(np.sum(d >= cap - 1e-9))

    # Compute base triangle normals and mask out degenerate zero-area triangles so they never collapse neighbors
    base_fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]) if len(F) else np.zeros((0, 3))
    valid_tri = (np.linalg.norm(base_fn, axis=1) > 1e-12) if len(F) else np.zeros((0,), dtype=bool)
    flipped_count = 0
    halve_passes = 0

    for _ in range(max(1, int(max_flip_iters))):
        cage_V = V + N_u * d[:, None]
        if len(F) == 0:
            break
        cage_fn = np.cross(cage_V[F[:, 1]] - cage_V[F[:, 0]], cage_V[F[:, 2]] - cage_V[F[:, 0]])
        dots = np.sum(base_fn * cage_fn, axis=1)
        flipped = valid_tri & (dots <= 0.0)
        flipped_count = int(np.sum(flipped))
        if flipped_count == 0:
            break
        bad_verts = np.unique(F[flipped].ravel())
        d[bad_verts] *= 0.5
        halve_passes += 1

    # Always synchronize final vertices with the post-halving offsets d!
    cage_V = V + N_u * d[:, None]
    if len(F):
        cage_fn = np.cross(cage_V[F[:, 1]] - cage_V[F[:, 0]], cage_V[F[:, 2]] - cage_V[F[:, 0]])
        flipped_count = int(np.sum(valid_tri & (np.sum(base_fn * cage_fn, axis=1) <= 0.0)))

    return cage_V.astype(np.float32), {
        "vertices": int(n_v),
        "mean_offset": round(float(np.mean(d)), 5),
        "min_offset": round(float(np.min(d)), 5),
        "max_offset": round(float(np.max(d)), 5),
        "clamped_vertices": clamped,
        "halve_passes": halve_passes,
        "flipped_tris_remaining": flipped_count,
    }
