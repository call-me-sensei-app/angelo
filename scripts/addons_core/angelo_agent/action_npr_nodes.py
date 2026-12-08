# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 NPR, ColorRamp and stylized shader node specs (pure Python, no bpy).

Extends ``action_node_types.SHADER_NODE_TYPES`` with typed ColorRamp
(``VAL_TO_RGB``), cel/toon shading (``SHADER_TO_RGB``, ``BSDF_TOON``,
``BSDF_DIFFUSE``, ``LAYER_WEIGHT``, ``EMISSION``, ``GEOMETRY``) and Blender 5.3
native per-light NPR & raycast nodes (``LIGHT_INFO``, ``LIGHT_EVALUATION``,
``LIGHT_ACCUMULATION``, ``RAYCAST``, ``SHADOW_RAYCAST``, ``OUTPUT_AOV``).
"""

import math

from .action_schema_types import (
    COLOR, array, boolean, enum, integer, number, text, vector,
)

COLOR_RAMP_INTERPOLATIONS = ('CONSTANT', 'LINEAR', 'EASE', 'B_SPLINE', 'CARDINAL')
COLOR_RAMP_COLOR_MODES = ('RGB', 'HSV', 'HSL')

# Each stop is [pos, [r, g, b, a]] where pos in [0, 1] and rgba components in [0, 1].
COLOR_RAMP_STOP = array({'oneOf': [number(0, 1), array(number(0, 1), 4, 4)]}, 2, 2)
DEFAULT_COLOR_RAMP_STOPS = [[0.0, [0.0, 0.0, 0.0, 1.0]], [1.0, [1.0, 1.0, 1.0, 1.0]]]
COLOR_RAMP_STOPS = array(COLOR_RAMP_STOP, 2, 16, DEFAULT_COLOR_RAMP_STOPS)

# Shader-typed sockets (for strict typed shader link checks in node_graph_rules).
SHADER_OUT_SOCKETS = frozenset({'BSDF', 'Emission', 'Shader'})
SHADER_IN_SOCKETS = frozenset({'Surface', 'Shader'})

# Pure Blender 5.3 NPR & stylized shader nodes merged into SHADER_NODE_TYPES.
NPR_SHADER_NODE_TYPES = {
    'VAL_TO_RGB': (
        'ShaderNodeValToRGB',
        {'Fac': number(0, 1, 0.5)},
        {
            'interpolation': enum(COLOR_RAMP_INTERPOLATIONS, 'LINEAR'),
            'color_mode': enum(COLOR_RAMP_COLOR_MODES, 'RGB'),
            'stops': COLOR_RAMP_STOPS,
        },
        ['Color', 'Alpha'],
    ),
    'SHADER_TO_RGB': ('ShaderNodeShaderToRGB', {}, {}, ['Color', 'Alpha']),
    'BSDF_TOON': (
        'ShaderNodeBsdfToon',
        {'Color': COLOR, 'Size': number(0, 1, 0.5), 'Smooth': number(0, 1, 0.0)},
        {'component': enum(['DIFFUSE', 'GLOSSY'], 'DIFFUSE')},
        ['BSDF'],
    ),
    'BSDF_DIFFUSE': (
        'ShaderNodeBsdfDiffuse',
        {'Color': COLOR, 'Roughness': number(0, 1, 0.0)},
        {},
        ['BSDF'],
    ),
    'LAYER_WEIGHT': (
        'ShaderNodeLayerWeight',
        {'Blend': number(0, 1, 0.5)},
        {},
        ['Fresnel', 'Facing'],
    ),
    'EMISSION': (
        'ShaderNodeEmission',
        {'Color': array(number(0, 1), 4, 4, [1.0, 1.0, 1.0, 1.0]), 'Strength': number(0, 1000, 1.0)},
        {},
        ['Emission'],
    ),
    'GEOMETRY': (
        'ShaderNodeNewGeometry',
        {},
        {},
        ['Position', 'Normal', 'Tangent', 'True Normal', 'Incoming', 'Parametric',
         'Backfacing', 'Pointiness', 'Random Per Island'],
    ),
    'LIGHT_INFO': (
        'ShaderNodeLightInfo',
        {},
        {},
        ['Color', 'Power', 'Position'],
    ),
    'LIGHT_EVALUATION': (
        'ShaderNodeLightEvaluation',
        {'Roughness': number(0, 1, 0.5)},
        {'mode': enum(['DIFFUSE', 'GLOSSY'], 'DIFFUSE')},
        ['Factor', 'Mask', 'Direction', 'Distance'],
    ),
    'LIGHT_ACCUMULATION': (
        'ShaderNodeLightAccumulation',
        {
            'Diffuse Light': array(number(0, 1), 4, 4, [0.0, 0.0, 0.0, 1.0]),
            'Diffuse Color': array(number(0, 1), 4, 4, [1.0, 1.0, 1.0, 1.0]),
            'Glossy Light': array(number(0, 1), 4, 4, [0.0, 0.0, 0.0, 1.0]),
            'Glossy Color': array(number(0, 1), 4, 4, [1.0, 1.0, 1.0, 1.0]),
            'Transmission Light': array(number(0, 1), 4, 4, [0.0, 0.0, 0.0, 1.0]),
            'Transmission Color': array(number(0, 1), 4, 4, [1.0, 1.0, 1.0, 1.0]),
        },
        {},
        ['Shader'],
    ),
    'RAYCAST': (
        'ShaderNodeRaycast',
        {'Direction': vector([0.0, 0.0, -1.0]), 'Length': number(0, 10000, 1.0)},
        {'only_local': boolean(False)},
        ['Is Hit', 'Self Hit', 'Hit Distance', 'Hit Position', 'Hit Normal'],
    ),
    'SHADOW_RAYCAST': (
        'ShaderNodeShadowRaycast',
        {'Softness': number(0, 1, 1.0)},
        {},
        ['Color'],
    ),
    'OUTPUT_AOV': (
        'ShaderNodeOutputAOV',
        {'Color': array(number(0, 1), 4, 4, [0.0, 0.0, 0.0, 1.0]), 'Value': number(-10000, 10000, 0.0)},
        {'aov_name': text(64, default='AOV')},
        [],
    ),
}

# Link-only vector/shader sockets that keep Blender's implicit shading defaults when unlinked.
NPR_EXTRA_SHADER_INPUTS = {
    'SHADER_TO_RGB': ['Shader'],
    'BSDF_TOON': ['Normal'],
    'BSDF_DIFFUSE': ['Normal'],
    'LAYER_WEIGHT': ['Normal'],
    'LIGHT_EVALUATION': ['Position', 'Normal'],
    'RAYCAST': ['Position'],
    'SHADOW_RAYCAST': ['Position'],
}


def validate_color_ramp_stops(stops):
    """Validate and normalize ColorRamp stops [[pos, [r, g, b, a]], ...] (2..16 stops)."""
    if type(stops) is not list or not 2 <= len(stops) <= 16:
        raise ValueError('VAL_TO_RGB stops requires 2 to 16 [position, [r, g, b, a]] entries')
    normalized = []
    for index, entry in enumerate(stops):
        if type(entry) is not list or len(entry) != 2:
            raise ValueError(f'VAL_TO_RGB stops[{index}] must be [position, [r, g, b, a]]')
        pos, rgba = entry
        if type(pos) not in (int, float) or not math.isfinite(pos) or not 0.0 <= pos <= 1.0:
            raise ValueError(f'VAL_TO_RGB stops[{index}][0] position must be a finite number in [0, 1]')
        if type(rgba) is not list or len(rgba) != 4 or any(
                type(c) not in (int, float) or not math.isfinite(c) or not 0.0 <= c <= 1.0 for c in rgba):
            raise ValueError(f'VAL_TO_RGB stops[{index}][1] must be an RGBA list of 4 numbers in [0, 1]')
        normalized.append([float(pos), [float(c) for c in rgba]])
    return normalized


def validate_npr_nodes(nodes):
    """Cross-field validation for typed NPR shader nodes (e.g. VAL_TO_RGB stops)."""
    for node in nodes:
        if node.get('type') == 'VAL_TO_RGB':
            settings = node.get('settings') or {}
            settings['stops'] = validate_color_ramp_stops(settings.get('stops', DEFAULT_COLOR_RAMP_STOPS))
