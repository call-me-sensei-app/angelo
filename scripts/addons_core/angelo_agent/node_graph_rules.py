# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Structural rules of a typed node graph (shader_nodes, geometry_nodes), before anything is built.

Unique node IDs, exactly one typed output, links between nodes of this graph on
sockets the capability map allows (generic endpoints are checked against the
built nodes instead), single links per input except Join Geometry, no cycles.
Moved from ``action_catalog`` unchanged.
"""

from .action_npr_nodes import SHADER_IN_SOCKETS, SHADER_OUT_SOCKETS, validate_npr_nodes
from .action_schemas import GEOMETRY_NODE_TYPES, SHADER_NODE_TYPES, _extra_inputs

_LIGHTING_TYPES = frozenset({
    'LIGHT_ACCUMULATION', 'LIGHT_INFO', 'LIGHT_EVALUATION', 'SHADOW_RAYCAST',
    'ShaderNodeLightAccumulation', 'ShaderNodeLightInfo', 'ShaderNodeLightEvaluation', 'ShaderNodeShadowRaycast',
})
_LIGHT_ACCUM_TYPES = frozenset({'LIGHT_ACCUMULATION', 'ShaderNodeLightAccumulation'})
_SHADER_TO_RGB_TYPES = frozenset({'SHADER_TO_RGB', 'ShaderNodeShaderToRGB'})
_OUTPUT_MATERIAL_TYPES = frozenset({'OUTPUT_MATERIAL', 'ShaderNodeOutputMaterial'})
_OTHER_OUTPUT_TYPES = frozenset({'OUTPUT_AOV', 'ShaderNodeOutputAOV', 'ShaderNodeOutputWorld', 'ShaderNodeOutputLight'})
_LIGHT_ACCUM_COLOR_SOCKETS = frozenset({'Diffuse Color', 'Glossy Color', 'Transmission Color'})

_FLAG_MAT_SURFACE = 1
_FLAG_OTHER_OUT = 2
_FLAG_SHADER_TO_RGB = 4
_FLAG_ACCUM_COLOR = 8


def _is_lighting_node(node):
    kind = node['type']
    if kind in _LIGHTING_TYPES:
        return True
    settings = node.get('settings') or {}
    if kind == 'ShaderNodeAttribute':
        return settings.get('attribute_type') == 'LIGHT'
    if kind == 'ShaderNodeVectorTransform':
        return 'LIGHT' in (settings.get('convert_from'), settings.get('convert_to'))
    return False


def _validate_shader_lighting_links(nodes, links, postorder):
    """Port Blender 5.3 ``shader_tree_tag_inputs_by_ancestor`` + ``shader_tree_link_error`` rules."""
    outgoing = {identifier: [] for identifier in nodes}
    incoming_sockets = {identifier: set() for identifier in nodes}
    for link in links:
        outgoing[link['from_node']].append((link['to_node'], link['to_socket']))
        incoming_sockets[link['to_node']].add(link['to_socket'])

    input_flags = {}
    for identifier in postorder:
        node = nodes[identifier]
        kind = node['type']
        if kind in _OUTPUT_MATERIAL_TYPES:
            for sock in incoming_sockets[identifier] | {'Surface'}:
                input_flags[(identifier, sock)] = _FLAG_MAT_SURFACE if sock == 'Surface' else _FLAG_OTHER_OUT
            continue
        if kind in _OTHER_OUTPUT_TYPES:
            for sock in incoming_sockets[identifier]:
                input_flags[(identifier, sock)] = _FLAG_OTHER_OUT
            continue
        node_flags = 0
        for dst, dst_sock in outgoing[identifier]:
            node_flags |= input_flags.get((dst, dst_sock), 0)
        if kind in _SHADER_TO_RGB_TYPES:
            node_flags |= _FLAG_SHADER_TO_RGB
        elif kind in _LIGHT_ACCUM_TYPES:
            node_flags = 0
        for sock in incoming_sockets[identifier]:
            flags = node_flags
            if kind in _LIGHT_ACCUM_TYPES and sock in _LIGHT_ACCUM_COLOR_SOCKETS:
                flags |= _FLAG_ACCUM_COLOR
            input_flags[(identifier, sock)] = flags

    for link in links:
        src = nodes[link['from_node']]
        if not _is_lighting_node(src):
            continue
        to_flags = input_flags.get((link['to_node'], link['to_socket']), 0)
        if to_flags & _FLAG_SHADER_TO_RGB:
            raise ValueError("Shader To RGB can't evaluate Lighting nodes")
        if src['type'] in _LIGHT_ACCUM_TYPES:
            if to_flags & _FLAG_OTHER_OUT:
                raise ValueError('Light Accumulation can only be used for the Material Output Surface')
        else:
            if to_flags & (_FLAG_MAT_SURFACE | _FLAG_OTHER_OUT):
                raise ValueError('Lighting nodes must be connected to the Light sockets of a Light Accumulation '
                                 'node before reaching an output')
            if to_flags & _FLAG_ACCUM_COLOR:
                raise ValueError("Lighting nodes can't be connected to the Color sockets of a Light Accumulation node")


def validate_graph(params, family):
    from . import node_generic
    types = SHADER_NODE_TYPES if family == 'SHADER' else GEOMETRY_NODE_TYPES
    nodes = {node['id']: node for node in params['nodes']}
    if len(nodes) != len(params['nodes']):
        raise ValueError('Node IDs must be unique')
    for node in nodes.values():
        if node['type'] not in types:
            node_generic.screen_definition(node, family)
    if family == 'SHADER':
        validate_npr_nodes(params['nodes'])
    output_type = _OUTPUT_MATERIAL_TYPES if family == 'SHADER' else {'GROUP_OUTPUT', 'NodeGroupOutput'}
    outputs = [node for node in nodes.values() if node['type'] in output_type]
    if len(outputs) != 1:
        raise ValueError('A graph requires exactly one typed output node')
    used = set()
    adjacency = {identifier: [] for identifier in nodes}
    for link in params['links']:
        source, destination = nodes.get(link['from_node']), nodes.get(link['to_node'])
        if source is None or destination is None:
            raise ValueError('Links must reference nodes in this graph')
        if source['type'] not in types or destination['type'] not in types:
            # A generic endpoint: socket names and types are checked against the built nodes.
            used.add((link['to_node'], link['to_socket']))
            adjacency[link['from_node']].append(link['to_node'])
            continue
        out_names = types[source['type']][3]
        in_names = list(types[destination['type']][1]) + _extra_inputs[family].get(destination['type'], [])
        if link['from_socket'] not in out_names or link['to_socket'] not in in_names:
            raise ValueError('Link socket is outside the typed capability map')
        source_geometry = link['from_socket'] in {'Mesh', 'Geometry'}
        destination_geometry = link['to_socket'] in {'Mesh', 'Geometry'}
        if family == 'GEOMETRY' and source_geometry != destination_geometry:
            raise ValueError('Geometry sockets require geometry links')
        if family == 'SHADER' and ((link['from_socket'] in SHADER_OUT_SOCKETS) != (link['to_socket'] in SHADER_IN_SOCKETS)):
            raise ValueError('Shader Surface requires a BSDF link')
        key = (link['to_node'], link['to_socket'])
        multi = family == 'GEOMETRY' and destination['type'] == 'JOIN_GEOMETRY'
        if key in used and not multi:
            raise ValueError('Only Join Geometry permits multiple links to one socket')
        used.add(key)
        adjacency[link['from_node']].append(link['to_node'])
    if (outputs[0]['id'], 'Surface' if family == 'SHADER' else 'Geometry') not in used:
        raise ValueError('Graph output must be connected')
    visiting, done, postorder = set(), set(), []

    def visit(identifier):
        if identifier in visiting:
            raise ValueError('Node graphs must be acyclic')
        if identifier in done:
            return
        visiting.add(identifier)
        for destination in adjacency[identifier]:
            visit(destination)
        visiting.remove(identifier)
        done.add(identifier)
        postorder.append(identifier)

    for identifier in nodes:
        visit(identifier)
    if family == 'SHADER':
        _validate_shader_lighting_links(nodes, params['links'], postorder)
