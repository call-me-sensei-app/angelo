# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, pure validation and disjoint-cutter batching for mesh_boolean (no bpy)."""

from .action_schema_types import (MAX_EDGES, MAX_FACES, MAX_VERTICES, NULLABLE_POINTER, POINTER, array, boolean, enum,
                                  nullable, obj)

MAX_BOOLEAN_CUTTERS = 16
MAX_BOOLEAN_CORNERS = MAX_FACES * 8
BOOLEAN_OPERATIONS = ('DIFFERENCE', 'UNION', 'INTERSECT')
BOOLEAN_SOLVERS = ('MANIFOLD', 'EXACT', 'FLOAT')

MESH_BOOLEAN_SCHEMA = obj({
    'operation': enum(BOOLEAN_OPERATIONS, 'DIFFERENCE'),
    'cutter': NULLABLE_POINTER,
    'cutters': dict(array(POINTER, 0, MAX_BOOLEAN_CUTTERS, []), uniqueItems=True),
    'solver': nullable(enum(BOOLEAN_SOLVERS)),
    'cleanup_coplanar': boolean(False),
    'strict_manifold': boolean(True),
})


def cutter_references(params):
    """Ordered cutter object references from a canonical mesh_boolean parameter dict."""
    if params.get('cutter') is not None:
        return [params['cutter']]
    return list(params.get('cutters') or ())


def canonical_mesh_boolean(result, _raw):
    """Cross-field validation for mesh_boolean."""
    params = result['parameters']
    has_single = params['cutter'] is not None
    has_multi = bool(params['cutters'])
    if has_single == has_multi:
        raise ValueError('mesh_boolean requires either cutter or non-empty cutters, not both')
    refs = cutter_references(params)
    if result['target'] in refs:
        raise ValueError('mesh_boolean cutter cannot be the target itself')


def aabbs_overlap(box_a, box_b, margin=1e-5):
    """Whether two 3D axis-aligned boxes ((min_xyz), (max_xyz)) overlap within ``margin``."""
    lo_a, hi_a = box_a
    lo_b, hi_b = box_b
    return all(lo_a[i] - margin <= hi_b[i] and lo_b[i] - margin <= hi_a[i] for i in range(3))


def group_disjoint_cutters(aabbs, operation='DIFFERENCE', margin=1e-5, *, batchable=None, counts=None, limits=None):
    """Greedily partition cutter indices into batches of pairwise AABB-disjoint solid cutters within capacity.

    Valid for DIFFERENCE (T \\ A \\ B == T \\ (A u B)) and UNION (T u A u B == T u (A u B))
    when cutters in a batch are pairwise disjoint solids. INTERSECT and non-batchable operands
    (e.g. single-plane TrimByPlane or non-manifold cutters) stay in individual ordered passes.
    """
    n = len(aabbs)
    if n <= 1 or operation == 'INTERSECT':
        return [[i] for i in range(n)]
    cap = limits or (MAX_VERTICES, MAX_EDGES, MAX_FACES, MAX_BOOLEAN_CORNERS)
    batches, totals = [], []
    for idx in range(n):
        can_batch = True if batchable is None else bool(batchable[idx])
        cnt = counts[idx] if counts is not None else (0, 0, 0, 0)
        if not can_batch:
            batches.append([idx])
            totals.append(None)  # Sentinel: never accept additional cutters into this single-pass batch.
            continue
        box = aabbs[idx]
        placed = False
        for bi, batch in enumerate(batches):
            tot = totals[bi]
            if tot is None:
                continue
            if any(tot[k] + cnt[k] > cap[k] for k in range(4)):
                continue
            if all(not aabbs_overlap(box, aabbs[member], margin=margin) for member in batch):
                batch.append(idx)
                totals[bi] = tuple(tot[k] + cnt[k] for k in range(4))
                placed = True
                break
        if not placed:
            batches.append([idx])
            totals.append(tuple(cnt))
    return batches
