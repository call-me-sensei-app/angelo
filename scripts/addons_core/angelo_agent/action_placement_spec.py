# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schemas and pure validation/math for ``object_place_on_surface`` and ``object_arrange`` (no bpy)."""

import math

from . import batch_spec
from .action_schema_types import (
    NULLABLE_POINTER, POINTER, array, boolean, enum, integer, nullable, number, obj, vector,
)

CONTACT_MODES = ('CENTER', 'MIN_FOOTPRINT', 'MAX_FOOTPRINT', 'AVERAGE')
UP_AXES = ('Z', 'Y', 'X', '-Z', '-Y', '-X')
ARRANGE_MODES = ('MIRROR_GEOMETRY', 'RING', 'ARC', 'STACK')
ARRANGE_AXES = ('X', 'Y', 'Z')
ORIENT_MODES = ('TANGENT', 'INWARD', 'OUTWARD', 'KEEP')
STACK_ALIGNS = ('CENTER', 'MIN', 'MAX')

OBJECT_PLACE_ON_SURFACE_SCHEMA = obj({
    'surface': POINTER,
    'direction': vector([0, 0, -1]),
    'contact_mode': enum(CONTACT_MODES, 'MIN_FOOTPRINT'),
    'align_normal': boolean(False),
    'normal_blend': number(0, 1, 1.0),
    'up_axis': enum(UP_AXES, 'Z'),
    'offset': number(-100, 100, 0.0),
    'ray_start_offset': number(0, 1000, 0.5),
}, ['surface'])

OBJECT_ARRANGE_SCHEMA = obj({
    'sources': dict(array(POINTER, 1, batch_spec.MAX_BATCH_PARTS), uniqueItems=True),
    'mode': enum(ARRANGE_MODES),
    'linked': nullable({'type': 'boolean'}),
    'axis': nullable(enum(ARRANGE_AXES)),
    'plane_coord': number(-100000, 100000, 0.0),
    'pivot_object': NULLABLE_POINTER,
    'merge_into_target': boolean(False),
    'count': nullable(integer(2, 64)),
    'center': vector([0, 0, 0]),
    'radius': nullable(number(0, 10000)),
    'start_angle_deg': number(-3600, 3600, 0.0),
    'sweep_angle_deg': nullable(number(-3600, 3600)),
    'orient': enum(ORIENT_MODES, 'OUTWARD'),
    'gap': number(-1000, 1000, 0.0),
    'align': enum(STACK_ALIGNS, 'CENTER'),
}, ['sources', 'mode'])

PLACEMENT_SCHEMAS = {
    'object_place_on_surface': OBJECT_PLACE_ON_SURFACE_SCHEMA,
    'object_arrange': OBJECT_ARRANGE_SCHEMA,
}
PLACEMENT_CREATE_KINDS = frozenset({'object_arrange'})
PLACEMENT_MUTATIONS = {
    'object_place_on_surface': ('object', 'transforms'),
    'object_arrange': ('object', 'transforms'),
}
PLACEMENT_CREATES = {
    'object_arrange': ['object', 'data_if_full'],
}
PLACEMENT_NOTES = {
    'object_place_on_surface': (
        "object_place_on_surface: BVH raycasts target onto read-only surface along direction (default [0,0,-1]). "
        "MIN_FOOTPRINT casts center + 4 footprint corners so bases never float on slopes; ray_start_offset lifts "
        "sunk objects; align_normal aligns up_axis to surface normal by normal_blend. Fails cleanly (NO_SURFACE_HIT) on miss."
    ),
    'object_arrange': (
        "object_arrange: MIRROR_GEOMETRY bakes reflection into mesh vertices with flipped winding (positive [1,1,1] scale, "
        "outward normals; merge_into_target joins & welds centerline). RING/ARC arrange count copies around center/axis "
        "with OUTWARD/INWARD/TANGENT/KEEP orientation. STACK stacks count copies flush along axis using evaluated world bounds + gap."
    ),
}


def canonical_object_place_on_surface(result, _raw):
    """Cross-field validation for ``object_place_on_surface``."""
    params = result['parameters']
    if params['surface'] == result['target']:
        raise ValueError('object_place_on_surface surface cannot be the target itself')
    d = params['direction']
    if math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) < 1e-6:
        raise ValueError('object_place_on_surface direction must be a nonzero vector')
    return params


def arrange_instance_count(params):
    """Total instances (including source unit) for a canonical ``object_arrange``."""
    mode = params['mode']
    if mode == 'MIRROR_GEOMETRY':
        return 1 if params['merge_into_target'] else 2
    return int(params['count'])


def arrange_copies(params):
    """Number of new object copies created by a canonical ``object_arrange``."""
    return (arrange_instance_count(params) - 1) * len(params['sources'])


def arrange_moves_sources(params):
    """Whether ``object_arrange`` mutates its source objects' transforms or mesh data."""
    mode = params['mode']
    if mode == 'MIRROR_GEOMETRY':
        return bool(params['merge_into_target'])
    if mode in ('RING', 'ARC'):
        return (params['radius'] is not None or abs(float(params['start_angle_deg'])) > 1e-6
                or params['orient'] != 'KEEP')
    return False


def arrange_written_sources(params):
    """Source references whose existing objects ``object_arrange`` modifies."""
    return list(params['sources']) if arrange_moves_sources(params) else []


def arrange_resource_overrides(params):
    """Dynamic ``(mutates, creates)`` overrides for ``object_arrange``."""
    if params['mode'] == 'MIRROR_GEOMETRY' and params['merge_into_target']:
        return ['object', 'mesh'], []
    return ['object', 'transforms'], ['object', 'data_if_full']


def canonical_object_arrange(result, _raw):
    """Cross-field validation and mode-dependent defaults for ``object_arrange``."""
    params = result['parameters']
    mode = params['mode']
    if params['linked'] is None:
        params['linked'] = False if mode == 'MIRROR_GEOMETRY' else True
    if params['axis'] is None:
        params['axis'] = 'X' if mode == 'MIRROR_GEOMETRY' else 'Z'

    if mode == 'MIRROR_GEOMETRY':
        if params['linked']:
            raise ValueError('object_arrange MIRROR_GEOMETRY requires linked=false because reflection is baked into mesh vertices')
        if params['count'] is not None:
            raise ValueError('object_arrange MIRROR_GEOMETRY does not accept count')
        if params['radius'] is not None:
            raise ValueError('object_arrange MIRROR_GEOMETRY does not accept radius')
        if params['sweep_angle_deg'] is not None:
            raise ValueError('object_arrange MIRROR_GEOMETRY does not accept sweep_angle_deg')
    elif mode in ('RING', 'ARC'):
        if params['count'] is None:
            raise ValueError(f'object_arrange {mode} requires count (2..64)')
        if params['merge_into_target']:
            raise ValueError(f'object_arrange {mode} does not accept merge_into_target')
        if params['pivot_object'] is not None:
            raise ValueError(f'object_arrange {mode} does not accept pivot_object')
        if params['sweep_angle_deg'] is None:
            params['sweep_angle_deg'] = 360.0 if mode == 'RING' else 180.0
        if abs(float(params['sweep_angle_deg'])) < 1e-6:
            raise ValueError(f'object_arrange {mode} sweep_angle_deg must be nonzero')
    else:  # STACK
        if params['count'] is None:
            raise ValueError('object_arrange STACK requires count (2..64)')
        if params['merge_into_target']:
            raise ValueError('object_arrange STACK does not accept merge_into_target')
        if params['pivot_object'] is not None:
            raise ValueError('object_arrange STACK does not accept pivot_object')
        if params['radius'] is not None:
            raise ValueError('object_arrange STACK does not accept radius')
        if params['sweep_angle_deg'] is not None:
            raise ValueError('object_arrange STACK does not accept sweep_angle_deg')

    total = arrange_instance_count(params)
    created = arrange_copies(params)
    if created > batch_spec.MAX_BATCH_COPIES:
        raise ValueError(
            f'object_arrange BATCH_TOO_LARGE: {total} instances of {len(params["sources"])} source(s) '
            f'create {created} new objects (limit {batch_spec.MAX_BATCH_COPIES})'
        )
    if total > 1:
        for source in params['sources']:
            if source.startswith('$') and len(source) + len(str(total)) > 32:
                raise ValueError(
                    f'object_arrange: shorten alias {source} so copy aliases ({source}_2, ...) stay within 32 chars'
                )
    return params


def placement_references(kind, params):
    """Additional object references (read or write) for placement ops."""
    if kind == 'object_place_on_surface':
        return [params['surface']]
    if kind == 'object_arrange':
        refs = list(params['sources'])
        if params.get('pivot_object') is not None:
            refs.append(params['pivot_object'])
        return refs
    return []


def arrange_program_aliases(operation, state):
    """Copy aliases added by a canonical ``object_arrange`` (shares batch copy budget)."""
    params = operation['parameters']
    total = arrange_instance_count(params)
    if total <= 1:
        return []
    state['batches'] = state.get('batches', 0) + 1
    state['copies'] = state.get('copies', 0) + arrange_copies(params)
    if state['copies'] > batch_spec.MAX_PROGRAM_COPIES:
        raise ValueError(
            f'object_arrange PROGRAM_TOO_LARGE: program batches/arranges would create {state["copies"]} objects '
            f'(limit {batch_spec.MAX_PROGRAM_COPIES})'
        )
    ordinal = state['batches']
    return [
        alias
        for part, source in enumerate(params['sources'])
        for alias in batch_spec.copy_aliases(source, ordinal, part, total)
    ]


def arrange_angles_deg(mode, count, start_deg, sweep_deg):
    """Deterministic per-instance angles in degrees for ``RING`` and ``ARC``."""
    start = float(start_deg)
    sweep = float(sweep_deg)
    if mode == 'RING' and abs(abs(sweep) - 360.0) <= 1e-4:
        return [start + sweep * (i / count) for i in range(count)]
    return [start + sweep * (i / (count - 1)) for i in range(count)]
