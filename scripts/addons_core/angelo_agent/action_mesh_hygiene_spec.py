# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schemas, validation and work bounds for mesh_cleanup and mesh_bridge_fill (no bpy).

Defines two deferred mesh-mutating action kinds:
- ``mesh_cleanup``: whole-mesh hygiene, outward winding repair, symmetrize, pure-BMesh auto-smooth
- ``mesh_bridge_fill``: semantic bridge edge loops, quad grid fill, cap holes, solidify shell, poke
"""

from types import MappingProxyType

from .action_schema_types import (
    INDICES, boolean, enum, integer, nullable, number, obj,
)
from .action_selectors import EDGE_SELECTOR, FACE_SELECTOR
from .v330_selector_handles_spec import (
    EXPECT_COUNT_SCHEMA, OPTIONAL_SELECTOR_V2, OUT_SCHEMA, validate_bridge_selector_and_out,
)

SYMMETRIZE_MODES = (
    'NEG_X_TO_POS_X', 'POS_X_TO_NEG_X',
    'NEG_Y_TO_POS_Y', 'POS_Y_TO_NEG_Y',
    'NEG_Z_TO_POS_Z', 'POS_Z_TO_NEG_Z',
)
SHADE_MODES = ('KEEP', 'SMOOTH', 'FLAT', 'AUTO_SMOOTH')
BRIDGE_FILL_OPERATIONS = ('BRIDGE_LOOPS', 'GRID_FILL', 'CAP_HOLES', 'SOLIDIFY_SHELL', 'POKE')

_EDGE_BRIDGE_OPS = frozenset({'BRIDGE_LOOPS', 'GRID_FILL', 'CAP_HOLES'})
_FACE_BRIDGE_OPS = frozenset({'SOLIDIFY_SHELL', 'POKE'})

MESH_CLEANUP_SCHEMA = obj({
    # Omit merge_distance / degenerate_dist for scale-adaptive defaults (up to 0.0001); explicit values are verbatim.
    # Omit delete_loose to remove loose geometry on face meshes while preserving wire-only meshes; explicit is verbatim.
    'merge_distance': {'oneOf': [number(0, 1), {'type': 'null'}]},
    'delete_loose': {'type': 'boolean'},
    'dissolve_degenerate': boolean(True),
    'degenerate_dist': number(0, 1),
    'recalculate_normals': boolean(True),
    'clear_custom_normals': boolean(False),
    'symmetrize': nullable(enum(SYMMETRIZE_MODES)),
    'shade_mode': enum(SHADE_MODES, 'KEEP'),
    'smooth_angle_deg': number(0, 180, 35.0),
    'add_weighted_normal': boolean(False),
})

MESH_BRIDGE_FILL_SCHEMA = obj({
    'operation': enum(BRIDGE_FILL_OPERATIONS),
    'edge_indices': nullable(dict(INDICES, minItems=0)),
    'edge_selector': EDGE_SELECTOR,
    'face_indices': nullable(dict(INDICES, minItems=0)),
    'face_selector': FACE_SELECTOR,
    'selector': OPTIONAL_SELECTOR_V2,
    'expect_count': EXPECT_COUNT_SCHEMA,
    'out': OUT_SCHEMA,
    'auto_boundary_loops': boolean(True),
    'cuts': integer(0, 32, 0),
    'smoothness': number(0, 2, 0.0),
    'twist_offset': integer(-16, 16, 0),
    'profile_factor': number(-1, 1, 0.0),
    'max_hole_sides': integer(3, 256, 64),
    'span': nullable(integer(1, 64)),
    'offset': integer(-64, 64, 0),
    'thickness': number(-100, 100, 0.05),
    'recalculate_normals': boolean(True),
}, ['operation'])

HYGIENE_SCHEMAS = {
    'mesh_cleanup': MESH_CLEANUP_SCHEMA,
    'mesh_bridge_fill': MESH_BRIDGE_FILL_SCHEMA,
}

HYGIENE_INDEXED_KINDS = frozenset({'mesh_bridge_fill'})
HYGIENE_TOPOLOGY_KINDS = frozenset({'mesh_cleanup', 'mesh_bridge_fill'})

HYGIENE_MUTATIONS = {
    'mesh_cleanup': ('object', 'mesh', 'modifiers'),
    'mesh_bridge_fill': ('object', 'mesh'),
}

HYGIENE_NOTES = {
    'mesh_cleanup': (
        "mesh_cleanup: pure-BMesh whole-mesh hygiene in one call (no vertex indices needed): omit merge_distance or "
        "degenerate_dist for mesh-local-scale-adaptive defaults (up to 0.0001 local units, scaled down when the "
        "mesh-local bounding diagonal is under 1.0 unit; pass null "
        "to skip merge_distance or an explicit number to apply verbatim); omit delete_loose to delete loose elements "
        "on face meshes while preserving wire-only meshes (explicit true/false is honored verbatim); "
        "dissolve_degenerate, recalculate_normals with nesting-aware closed-shell winding repair (bounded containment "
        "pairs/triangle work; deeply nested stacks or dense outer shells with many cavities refuse with LIMIT_EXCEEDED), "
        "clear_custom_normals, optional "
        "symmetrize, pure-BMesh AUTO_SMOOTH sharp-edge marking, and optional WEIGHTED_NORMAL modifier (keep_sharp=True)."
    ),
    'mesh_bridge_fill': (
        "mesh_bridge_fill: pure-BMesh topology completion: BRIDGE_LOOPS (auto-pairs 2 closest open boundary loops when "
        "auto_boundary_loops=True, supports cuts/smoothness/twist_offset/profile_factor), GRID_FILL (quad grid for "
        "even boundary loops with optional span/offset), CAP_HOLES (holes_fill up to max_hole_sides), SOLIDIFY_SHELL "
        "(destructive thickness shell), and POKE (fan-triangulate faces). Accepts edge_selector/face_selector shortcuts; "
        "closed-shell nesting repair enforces bounded containment/triangle work on deeply nested stacks or dense shells "
        "with many cavities (LIMIT_EXCEEDED)."
    ),
}


_MODE_FIELDS = MappingProxyType({
    'BRIDGE_LOOPS': frozenset({'cuts', 'smoothness', 'twist_offset', 'profile_factor'}),
    'GRID_FILL': frozenset({'span', 'offset'}),
    'CAP_HOLES': frozenset({'max_hole_sides'}),
    'SOLIDIFY_SHELL': frozenset({'thickness'}),
    'POKE': frozenset(),
})
_FIELD_DEFAULTS = MappingProxyType({
    'cuts': 0,
    'smoothness': 0.0,
    'twist_offset': 0,
    'profile_factor': 0.0,
    'max_hole_sides': 64,
    'span': None,
    'offset': 0,
    'thickness': 0.05,
})


def canonical_mesh_cleanup(_result, _raw):
    """Cross-field validation for mesh_cleanup."""


def canonical_mesh_bridge_fill(result, _raw):
    """Cross-field validation for mesh_bridge_fill."""
    params = result['parameters']
    op = params['operation']
    edge_indices = params['edge_indices']
    face_indices = params['face_indices']
    if edge_indices is not None and len(edge_indices) == 0:
        raise ValueError(
            f'mesh_bridge_fill {op} edge_indices cannot be empty; omit edge_indices for auto_boundary_loops '
            f'or provide non-empty indices'
        )
    if face_indices is not None and len(face_indices) == 0:
        raise ValueError(
            f'mesh_bridge_fill {op} face_indices cannot be empty; omit face_indices to operate on all faces '
            f'or provide non-empty indices'
        )
    has_sel = validate_bridge_selector_and_out(params, op, op in _EDGE_BRIDGE_OPS)
    has_edges = edge_indices is not None or params['edge_selector'] is not None or (has_sel and op in _EDGE_BRIDGE_OPS)
    has_faces = face_indices is not None or params['face_selector'] is not None or (has_sel and op in _FACE_BRIDGE_OPS)
    if op in _EDGE_BRIDGE_OPS and has_faces:
        raise ValueError(f'mesh_bridge_fill {op} operates on edges; do not pass face_indices or face_selector')
    if op in _FACE_BRIDGE_OPS and has_edges:
        raise ValueError(f'mesh_bridge_fill {op} operates on faces; do not pass edge_indices or edge_selector')
    if op in _EDGE_BRIDGE_OPS and not has_edges and not params['auto_boundary_loops']:
        raise ValueError(
            f'mesh_bridge_fill {op} requires edge_indices, edge_selector, or auto_boundary_loops=True'
        )
    allowed_fields = _MODE_FIELDS[op]
    for field, default in _FIELD_DEFAULTS.items():
        if field in allowed_fields:
            continue
        val = params[field]
        differs = (
            abs(float(val) - float(default)) > 1e-9
            if isinstance(default, float) and val is not None
            else val != default
        )
        if differs:
            raise ValueError(f'mesh_bridge_fill {op} does not accept {field}')
    if op == 'SOLIDIFY_SHELL' and abs(params['thickness']) < 1e-7:
        raise ValueError('mesh_bridge_fill SOLIDIFY_SHELL thickness must be nonzero')


def hygiene_spec_rules():
    return {
        'mesh_cleanup': canonical_mesh_cleanup,
        'mesh_bridge_fill': canonical_mesh_bridge_fill,
    }


def hygiene_resource_overrides(kind, params):
    """Narrow mesh_cleanup mutations so modifiers stay untouched unless add_weighted_normal is True."""
    if kind == 'mesh_cleanup' and not params['add_weighted_normal']:
        return ['object', 'mesh'], []
    return None, None


def hygiene_counts(kind, params, vertices, edges, faces):
    """Conservative upper-bound (vertices, edges, faces) estimate for preflight work budgeting."""
    if kind == 'mesh_cleanup':
        if params['symmetrize'] is not None:
            return vertices * 2, edges * 2, faces * 2
        return vertices, edges, faces
    op = params['operation']
    if op == 'BRIDGE_LOOPS':
        ring = len(params['edge_indices']) if params['edge_indices'] is not None else edges
        growth = max(1, ring) * (params['cuts'] + 1)
        return vertices + growth, edges + growth * 2, faces + growth
    if op == 'GRID_FILL':
        loop_len = len(params['edge_indices']) if params['edge_indices'] is not None else min(edges, 1024)
        span = params['span'] if params['span'] is not None else max(16, loop_len // 4)
        cross = max(span, max(1, loop_len // 2 - span))
        growth = span * cross
        return vertices + growth, edges + growth * 2, faces + growth
    if op == 'CAP_HOLES':
        return vertices, edges + max(1, edges // 4), faces + max(1, edges // 3)
    if op == 'SOLIDIFY_SHELL':
        return vertices * 2 + 16, edges * 3 + 32, faces * 2 + max(edges, 16)
    # POKE: total face corners can reach 2 * edges on high-valence n-gons
    corners = max(faces * 4, edges * 2)
    return vertices + faces, edges + corners, faces + corners
