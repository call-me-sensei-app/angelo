# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The temporary Emit graph one texture-set bake adds to a material, and its removal.

Contract: doc/angelo/long_jobs.rst, "Texture sets". What a channel is comes from
``bake_maps_graph``; this module wires it into an Emission shader on a Material
Output for Cycles only. Every bake is a Cycles session of its own (scene sync, BVH,
kernels: about 0.3 s each at 2K on an M4 Pro, plus its texels' own setup), so
scalar channels are packed three to a bake (``PACK``: one in each of R, G and B),
and ambient occlusion is read in the same bake through Cycles' Ambient Occlusion
node (``AO``) instead of an AO bake of its own. Main thread only.
"""

from collections import defaultdict
from functools import partial

import bpy

from . import bake_maps_held
from .bake_maps_graph import BLACK, Const, Graph, cycles_output  # noqa: F401
from .bake_maps_nodes import EMITS as NODE, OUTPUTS_CHANGED, bound_output
from .job_spec import JobRequestError

PACK = "PACK"
COVERAGE = "COVERAGE"   # bake_maps_atlas: 1 wherever the target's faces are.
# Curvature (``_curvature``): a 90-degree edge's bevelled normal leans 45 degrees, |n_bevel - n| = 2 sin(22.5), which
# is full strength; a concave edge is told from a convex one by local occlusion within twice the bevel radius (a
# convex edge sees open space, a concave crease is occluded about half), mapped from AO 0.75 (concave) to 1 (convex).
FULL_EDGE = 0.7653668647
CONCAVE_AO, CONVEX_AO = 0.75, 1.0
BEVEL_SAMPLES = 16


def node_outputs(channel, mesh):
    """The outputs a single or packed Emit step reads, including each packed node map independently."""
    if isinstance(channel, tuple) and channel[0] == NODE:
        return (channel[1],)
    if isinstance(channel, tuple) and channel[0] == PACK:
        nodes = (mesh or {}).get("nodes", {})
        return tuple(nodes[key][1] for key in channel[1] if key in nodes)
    return ()


def _ao_node(graph, tree, distance, samples, inside=False, local=False):
    node = graph._new(tree, "ShaderNodeAmbientOcclusion")
    node.samples, node.inside, node.only_local = samples, inside, local
    node.inputs["Distance"].default_value = distance
    return node.outputs["AO"]


def _maths(graph, tree, operation, a, b, clamp=False):
    node = graph._new(tree, "ShaderNodeMath")
    node.operation, node.use_clamp = operation, clamp
    graph._link(tree, a, node.inputs[0])
    graph._link(tree, b, node.inputs[1])
    return node.outputs[0]


def _curvature(graph, tree, mesh, ao):
    """Signed curvature, 0.5 on flat surface, towards 1 on convex and 0 on concave edges, across ``radius`` (scene
    units, from the texel size: ``bake_maps_plan.mesh_settings``) at every texel, whatever the mesh's density."""
    radius = mesh["curvature_radius"]
    bevel = graph._new(tree, "ShaderNodeBevel")
    bevel.samples = BEVEL_SAMPLES
    bevel.inputs["Radius"].default_value = radius
    normal = graph._new(tree, "ShaderNodeNewGeometry").outputs["Normal"]
    difference = graph._new(tree, "ShaderNodeVectorMath")
    difference.operation = 'DISTANCE'
    tree.links.new(bevel.outputs["Normal"], difference.inputs[0])
    tree.links.new(normal, difference.inputs[1])
    edge = _maths(graph, tree, 'DIVIDE', difference.outputs["Value"], Const((FULL_EDGE,) * 3), clamp=True)
    occlusion = _ao_node(graph, tree, 2.0 * radius, ao[1], local=True)
    side = graph._new(tree, "ShaderNodeMapRange")
    side.clamp = True
    graph._link(tree, occlusion, side.inputs["Value"])
    for name, value in (("From Min", CONCAVE_AO), ("From Max", CONVEX_AO), ("To Min", -1.0), ("To Max", 1.0)):
        side.inputs[name].default_value = value
    signed = _maths(graph, tree, 'MULTIPLY', edge, side.outputs["Result"])
    node = graph._new(tree, "ShaderNodeMath")
    node.operation = 'MULTIPLY_ADD'
    graph._link(tree, signed, node.inputs[0])
    node.inputs[1].default_value, node.inputs[2].default_value = 0.5, 0.5
    return node.outputs[0]


def _scalar(graph, tree, key, ao, mesh=None):
    """One packed component: a scalar sum, ``AO``, a mesh map (``CURVATURE``, ``THICKNESS``) or None (zero)."""
    if key is None:
        return Const(BLACK)
    if key == "CURVATURE":
        return _curvature(graph, tree, mesh, ao)
    if key == "THICKNESS":   # Unoccluded share of rays cast inside the mesh: 0 where thin, 1 where thick.
        return _ao_node(graph, tree, mesh["thickness_distance"], ao[1], inside=True, local=True)
    if key == "AO":
        node = graph._new(tree, "ShaderNodeAmbientOcclusion")
        distance, samples = ao
        node.samples = samples
        node.inputs["Distance"].default_value = distance
        return node.outputs["AO"]
    if key == "HEIGHT":
        value = graph.height()
        return Const(BLACK) if value is None else value
    if isinstance(key, str) and key.startswith(NODE + ":"):   # A value node map (bake_maps_plan: mesh["nodes"]).
        return _value(graph, tree, mesh["nodes"][key], ao, mesh)
    return graph.surface(key)


def _value(graph, tree, channel, ao, mesh=None):
    if channel == COVERAGE:
        return Const((1.0, 1.0, 1.0))
    if isinstance(channel, tuple) and channel[0] == NODE:   # A node map (bake_maps_nodes): its own material only.
        _kind, choice = channel
        if graph.material.session_uid != choice.material_uid:
            return Const(BLACK)
        return bound_output(graph.material, choice)[1]
    if channel == "MATERIAL_ID":
        return Const(mesh["ids"][graph.material.session_uid])
    if isinstance(channel, tuple) and channel[0] == PACK:
        parts = [_scalar(graph, tree, key, ao, mesh) for key in channel[1]]
        if all(isinstance(part, Const) for part in parts):
            return Const(tuple(part.rgb[0] for part in parts))
        combine = graph._new(tree, "ShaderNodeCombineColor")
        for socket, part in zip(combine.inputs, parts):
            graph._link(tree, part, socket)   # A colour into a float input: its value (the sums are grey).
        return combine.outputs[0]
    if isinstance(channel, tuple):
        return graph._new(tree, "ShaderNodeNewGeometry").outputs[channel[1]]
    return _scalar(graph, tree, channel, ao, mesh)


def new_record(material, scene=None):
    """The material's identity and the nodes and group IDs its Emit graph will record."""
    return {"material": bake_maps_held.hold(material, scene), "nodes": [], "groups": [], "active": []}


def emit(material, channel, record, ao=(1.0, 16), mesh=None, *, scene=None):
    """Add the temporary graph that makes Cycles emit ``channel`` (a material channel, a sum, "HEIGHT", "AO", a
    ``("GEOMETRY", output)`` reading Cycles' Geometry node, or ``(PACK, (key, key, key))``: three scalars in R, G
    and B, None for zero) and make its output the one Cycles renders. ``ao``: the AO node's distance and samples;
    ``mesh``: the mesh maps' settings (``bake_maps_plan.mesh_settings``). The changes go into ``record`` before each
    is made, so ``restore`` undoes a partial one."""
    tree = material.node_tree
    graph = Graph(material, build=True, record=record, keep_group=partial(bake_maps_held.hold, scene=scene))
    record["active"] = [node.angelo_identifier for node in tree.nodes
                        if node.bl_idname == "ShaderNodeOutputMaterial" and node.is_active_output]
    value = _value(graph, tree, channel, ao, mesh)
    emission = graph._new(tree, "ShaderNodeEmission")
    graph._link(tree, value, emission.inputs["Color"])
    emission.inputs["Strength"].default_value = 1.0
    output = graph._new(tree, "ShaderNodeOutputMaterial")
    output.target = 'CYCLES'
    tree.links.new(emission.outputs[0], output.inputs["Surface"])
    output.is_active_output = True
    if node_outputs(channel, mesh):
        record["wiring"] = _wiring(output, channel[0] == PACK)
    return record


def emit_multi(material, primary_channel, aov_channels, record, ao=(1.0, 16), mesh=None, *, scene=None):
    """Add a single-session multi-AOV graph to ``material``: each ``(aov_name, channel)`` pair drives a temporary
    ``ShaderNodeOutputAOV`` node, and when ``primary_channel`` is not None it also drives a temporary Cycles
    ``Emission`` output (when None, the material's existing Cycles output stays active so pass 0 bakes NORMAL).
    Every channel value is resolved before replacing the active output so ``Graph`` walks the original tree."""
    tree = material.node_tree
    graph = Graph(material, build=True, record=record, keep_group=partial(bake_maps_held.hold, scene=scene))
    primary_value = None
    if primary_channel is not None:
        record["active"] = [node.angelo_identifier for node in tree.nodes
                            if node.bl_idname == "ShaderNodeOutputMaterial" and node.is_active_output]
        primary_value = _value(graph, tree, primary_channel, ao, mesh)
    for aov_name, channel in aov_channels:
        aov_value = _value(graph, tree, channel, ao, mesh)
        aov = graph._new(tree, "ShaderNodeOutputAOV")
        aov.aov_name = aov_name
        graph._link(tree, aov_value, aov.inputs["Color"])
    if primary_value is not None:
        emission = graph._new(tree, "ShaderNodeEmission")
        graph._link(tree, primary_value, emission.inputs["Color"])
        emission.inputs["Strength"].default_value = 1.0
        output = graph._new(tree, "ShaderNodeOutputMaterial")
        output.target = 'CYCLES'
        tree.links.new(emission.outputs[0], output.inputs["Surface"])
        output.is_active_output = True
    return record


def _stale_wiring():
    return JobRequestError(OUTPUTS_CHANGED, code="STALE_REVISION")


def _incoming(incoming, socket):
    links = incoming.get(socket.as_pointer(), ())
    if not links:
        return None
    if len(links) != 1 or not links[0].is_valid or links[0].is_muted:
        raise _stale_wiring()
    return links[0].from_socket


def _input_value(socket, source):
    if source is not None:
        return source.node.angelo_identifier, source.identifier
    value = socket.default_value
    return value if isinstance(value, (float, int)) else tuple(value)


def _wiring(output, packed):
    """Identity and inputs of the staged wrapper, including constants for an atlas target without the socket."""
    if output is None:
        raise _stale_wiring()
    incoming = defaultdict(list)
    for link in output.id_data.links:
        if (socket := link.to_socket) is not None:
            incoming[socket.as_pointer()].append(link)
    surface = _incoming(incoming, output.inputs["Surface"])
    if surface is None or surface.node.bl_idname != "ShaderNodeEmission":
        raise _stale_wiring()
    emission = surface.node
    color, strength = emission.inputs["Color"], emission.inputs["Strength"]
    source = _incoming(incoming, color)
    components = ()
    if packed and source is not None:
        combine = source.node
        if combine.bl_idname != "ShaderNodeCombineColor":
            raise _stale_wiring()
        components = (combine.mode, combine.mute,
                      tuple(_input_value(socket, _incoming(incoming, socket)) for socket in combine.inputs[:3]))
    return (output.angelo_identifier, output.target, output.mute, _input_value(output.inputs["Surface"], surface),
            emission.mute, _input_value(color, source), _input_value(strength, _incoming(incoming, strength)),
            components)


def check_wiring(records, channel, mesh):
    """The Cycles output must still read the approved sockets through the graph built for this step."""
    choices = node_outputs(channel, mesh)
    if not choices:
        return
    for record in records:
        material = bake_maps_held.resolve("materials", record["material"])
        if material is None or material.node_tree is None or not material.use_nodes:
            raise _stale_wiring()
        for choice in choices:
            if choice.material_uid == material.session_uid:
                bound_output(material, choice)
        output = material.node_tree.get_output_node('CYCLES')
        if _wiring(output, channel[0] == PACK) != record["wiring"]:
            raise _stale_wiring()


def restore(record, scene=None, *, recover=False):
    """Remove the Emit graph by identity and restore the former Cycles outputs when they still exist."""
    pending = dict(record)
    identity = record["material"]
    if identity is not None:
        material = bake_maps_held.resolve("materials", identity, scene, recover=recover)
        tree = material.node_tree if material is not None else None
        if tree is not None:
            added, active = set(record["nodes"]), set(record["active"])
            for node in [node for node in tree.nodes if node.angelo_identifier in added]:
                tree.nodes.remove(node)
            for node in tree.nodes:
                if node.angelo_identifier in active:
                    node.is_active_output = True
        if (tree is not None or not recover) and bake_maps_held.release(material, identity, scene):
            pending["material"] = None

    left = record["groups"]
    while left:   # A copy used by another copy is free once that one is removed.
        kept = [identity for identity in left
                if not bake_maps_held.remove_unused("node_groups", identity, scene, recover=recover)]
        if len(kept) == len(left):
            break
        left = kept
    pending["groups"] = left
    return pending if pending["material"] is not None or left else None
