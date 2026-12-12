# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flat-disk regression for stretch, spread and sensitivity to triangulation."""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import numpy as np

from angelo_agent.cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth
from angelo_agent.cloth_refit_query import make_fast_body_query


def _disk(sectors):
    # A 300 mm disk with approximately uniform 6 mm spacing, no preformed folds.
    verts = [(0., 0., .159)]
    faces = []
    for k in range(1, 26):
        start, n, m = len(verts), sectors * k, sectors * (k - 1)
        a = 2 * np.pi * np.arange(n) / n
        verts.extend(zip(.006 * k * np.cos(a), .006 * k * np.sin(a), np.full(n, .159)))
        if not m:
            faces.extend((0, start + i, start + (i + 1) % n) for i in range(n))
            continue
        i = j = 0
        while i < n or j < m:
            if (i + 1) * m <= (j + 1) * n:
                faces.append((start - m + j % m, start + i % n, start + (i + 1) % n))
                i += 1
            else:
                faces.append((start - m + j % m, start + i % n, start - m + (j + 1) % m))
                j += 1
    tri = np.asarray(faces, dtype=np.int32)
    pairs = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    return np.asarray(verts), tri, np.unique(np.sort(pairs, axis=1), axis=0)


def _support():
    # A closed 180 mm pedestal with a 1 mm bevel.
    n = 120
    a = 2 * np.pi * np.arange(n) / n
    verts, faces = [], []
    for radius, z in ((.09, 0.), (.09, .156), (.089, .157)):
        verts.extend(zip(radius * np.cos(a), radius * np.sin(a), np.full(n, z)))
    verts.extend([(0., 0., 0.), (0., 0., .157)])
    for i in range(n):
        j = (i + 1) % n
        for base in (0, n):
            p, q = base + i, base + j
            faces.extend([(p, q, q + n), (p, q + n, p + n)])
        faces.extend([(3*n, j, i), (3*n+1, 2*n+i, 2*n+j)])
    return make_fast_body_query(np.asarray(verts), np.asarray(faces, dtype=np.int32))


def _drape_coefficient(xy, tri):
    # Orthographic triangle union, including any overlaps exactly once.
    pitch = .0005
    points = (xy - xy.min(axis=0)) / pitch
    grid = np.zeros(np.ceil(points.max(axis=0)).astype(int) + 1, bool)
    for p in points[tri]:
        x0, y0 = np.floor(p.min(axis=0)).astype(int)
        x1, y1 = np.ceil(p.max(axis=0)).astype(int)
        x, y = np.ogrid[x0:x1+1, y0:y1+1]
        sides = [(b[0]-a[0]) * (y+.5-a[1]) - (b[1]-a[1]) * (x+.5-a[0])
                 for a, b in zip(p, p[[1, 2, 0]])]
        grid[x0:x1+1, y0:y1+1] |= (np.minimum.reduce(sides) >= 0) | (np.maximum.reduce(sides) <= 0)
    return float((grid.sum() * pitch**2 - np.pi * .09**2) / (np.pi * (.15**2 - .09**2)))


def check_swatch():
    """Kuijpers 2017, S2, Table 5.1. 31% is a calibration target, not independent validation."""
    query = _support()
    samples = []
    try:
        for sectors in (6, 7):
            pos, tri, edges = _disk(sectors)
            pins = np.linalg.norm(pos[:, :2], axis=1) <= .09000001
            cloth = ClothLayerInput("S2", pos.copy(), edges, tri, layer_order=1, fabric_preset="SILK_SATIN_88",
                                    pin_weights=pins.astype(float), clearance_mm=2., uv_coords=pos[:, :2]+.15,
                                    pattern_verts=pos.copy())
            (x,), info = solve_multilayer_cloth([cloth], query, substeps=60, self_collision=True)
            assert info["solver_backend"] in {"NATIVE_CPU_XPBD", "METAL_GPU_XPBD"}
            drop = float((pos - x)[-sectors * 25:, 2].mean() * 1000)
            strain = info["layers"][0]["edge_strain_mean"]
            dc = _drape_coefficient(x[:, :2], tri)
            # Guard against rubber-like stretching and a rigid disk. A frozen silhouette
            # or exact fold count would overfit the tessellation and transient fold phase.
            assert 35. < drop < 61. and strain < .02 and abs(dc - .31) < .08, (sectors, drop, strain, dc)
            samples.append(dict(sectors=sectors, backend=info["solver_backend"], drop_mm=drop,
                                edge_strain=strain, coefficient=dc, converged=info["converged"]))
    finally:
        query.close()
    return samples
