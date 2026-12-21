# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schemas and pure validation for object_align and spatial checks (no bpy)."""

from .action_schema_types import NULLABLE_POINTER, POINTER, enum, nullable, number, obj

ALIGN_MODES = ('ON', 'MIN', 'CENTER', 'MAX')
ALIGN_EDGES = ('MIN', 'CENTER', 'MAX')
ALIGN_XY = ('KEEP', 'CENTER', 'MIN', 'MAX')
AXES = ('X', 'Y', 'Z')

OBJECT_ALIGN_SCHEMA = obj({
    'mode': enum(ALIGN_MODES),
    'reference': NULLABLE_POINTER,
    'axis': nullable(enum(AXES)),
    'reference_edge': nullable(enum(ALIGN_EDGES)),
    'value': nullable(number(-100000, 100000)),
    'gap': number(-100000, 100000, 0),
    'align_x': enum(ALIGN_XY, 'KEEP'),
    'align_y': enum(ALIGN_XY, 'KEEP'),
}, ['mode'])


def canonical_object_align(result, _raw):
    """Cross-field validation and default reference_edge completion for object_align."""
    params = result['parameters']
    target = result['target']
    mode = params['mode']
    ref, axis, ref_edge, val = params['reference'], params['axis'], params['reference_edge'], params['value']
    if mode == 'ON':
        if ref is None:
            raise ValueError('object_align ON requires a reference object')
        if ref == target:
            raise ValueError('object_align reference cannot be the target itself')
        if val is not None:
            raise ValueError('object_align ON takes a reference object, not a numeric value')
        if axis not in (None, 'Z'):
            raise ValueError('object_align ON stacks along Z')
        if ref_edge is not None:
            raise ValueError('object_align ON aligns target.min.z to reference.max.z + gap; omit reference_edge')
        params['axis'] = 'Z'
        return
    if axis is None:
        raise ValueError('object_align %s requires an axis (X, Y or Z)' % mode)
    if (ref is None) == (val is None):
        raise ValueError('object_align %s requires either reference or value, not both' % mode)
    if params['align_x'] != 'KEEP' or params['align_y'] != 'KEEP':
        raise ValueError('object_align align_x and align_y apply only to ON stacking mode')
    if ref is not None:
        if ref == target:
            raise ValueError('object_align reference cannot be the target itself')
        if ref_edge is None:
            params['reference_edge'] = mode
    elif ref_edge is not None:
        raise ValueError('object_align reference_edge applies only when aligning to a reference object')


def align_references(params):
    return [params['reference']] if params.get('reference') is not None else []


def spatial_check_variants(target_schema, number_schema, tolerance_schema, bool_schema):
    """Deferred read-only verification checks for mesh_section and mesh_clearance."""
    axis_enum = {'type': 'string', 'enum': list(AXES)}
    section = {
        'type': 'object',
        'properties': {
            'kind': {'const': 'mesh_section'},
            'target': target_schema,
            'axis': axis_enum,
            'coord': number_schema,
            'expected_area': {'type': 'number', 'minimum': 0, 'maximum': 100000000},
            'expected_loops': {'type': 'integer', 'minimum': 0, 'maximum': 1024},
            'tolerance': tolerance_schema,
        },
        'required': ['kind', 'target', 'axis', 'coord'],
        'additionalProperties': False,
    }
    clearance = {
        'type': 'object',
        'properties': {
            'kind': {'const': 'mesh_clearance'},
            'target': target_schema,
            'other': POINTER,
            'min_gap': {'type': 'number', 'minimum': 0, 'maximum': 100000},
            'allow_intersecting': bool_schema,
            'tolerance': tolerance_schema,
            'contact_mm': {'type': 'number', 'minimum': 0, 'maximum': 1000},
            'near_gap_mm': {'type': 'number', 'minimum': 0, 'maximum': 10000},
            'frames': {
                'type': 'array',
                'items': {'type': 'integer', 'minimum': -1048574, 'maximum': 1048574},
                'minItems': 1,
                'maxItems': 64,
            },
            'fail_on_states': {
                'type': 'array',
                'items': {'type': 'string', 'enum': ['INTERSECTING', 'CONTACT', 'NEAR_GAP', 'DISJOINT']},
                'minItems': 1,
                'maxItems': 4,
            },
        },
        'required': ['kind', 'target', 'other'],
        'additionalProperties': False,
    }
    return [section, clearance]
