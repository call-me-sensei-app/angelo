# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The conservative element bound of a ``geometry_nodes`` operation's graph, before Blender evaluates any node
(``action_catalog.estimated_work`` and the kernels' budgets read it; moved out of ``action_catalog`` unchanged).

Pure Python; no Blender access.
"""

from .action_node_types import GEOMETRY_NODE_TYPES


def geometry_node_work(parameters, shape):
    """Conservative acyclic graph bound, before Blender evaluates any nodes."""
    nodes = {node['id']: node for node in parameters['nodes']}
    incoming = {identifier: [] for identifier in nodes}
    for link in parameters['links']:
        if link['to_socket'] in {'Mesh', 'Geometry'}:
            incoming[link['to_node']].append(link['from_node'])
    memo = {}

    def bound(identifier):
        if identifier in memo:
            return memo[identifier]
        node = nodes[identifier]
        kind, inputs = node['type'], node['inputs']
        parents = [bound(parent) for parent in incoming[identifier]]
        if kind not in GEOMETRY_NODE_TYPES:  # Generic: the kernel bounds the built nodes (node_generic.tree_bound).
            memo[identifier] = max(parents, default=0)
            return memo[identifier]
        count = sum(parents) if kind == 'JOIN_GEOMETRY' else (max(parents) if parents else 0)
        if kind == 'GROUP_INPUT':
            count = max(shape['vertices'], shape['faces'] * 4, shape['edges'] * 2)
        elif kind == 'MESH_CUBE':
            x, y, z = (inputs['Vertices ' + axis] for axis in 'XYZ')
            count = 2 * (x * y + y * z + z * x)
        elif kind == 'MESH_GRID':
            count = inputs['Vertices X'] * inputs['Vertices Y']
        elif kind == 'SUBDIVIDE_MESH':
            count *= 4 ** inputs['Level']
        elif kind == 'EXTRUDE_MESH':
            count *= 6
        memo[identifier] = count
        return count

    # Bound disconnected nodes as well: lazy evaluation is not a safety promise.
    values = [bound(identifier) for identifier in nodes]
    return max(values, default=0)
