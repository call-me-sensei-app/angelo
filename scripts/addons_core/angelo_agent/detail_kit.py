# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit: Angelo's own node groups, added to the open file as assets (doc/angelo/detail_kit.rst).

``add_kit`` builds each kit group the file does not hold yet (a group is the kit's when its ``KIT_PROPERTY`` names
it), marks it as an asset with a description and the ``Angelo`` and ``Detail Kit`` tags, and flags the geometry ones
as modifiers, so they appear in Add Modifier and in the Geometry Nodes editor's Add menu. Groups already there are
left as they are (a person may have edited them). Written from scratch in-house:

* ``Angelo Panels``, ``Angelo Cables``, ``Angelo Pipes`` (two anchors): the groups the Panels and Cables tools use.
* ``Angelo Falloff`` (a field): 1 within ``Radius`` of an object, easing to 0 over the last ``Softness`` share.
* ``Angelo Grow Curves``: trims every curve to ``Factor`` of its length, each curve starting later by up to
  ``Stagger`` (seeded), for growth and tracer animations.
* ``Angelo Edge Wires``: a wire of ``Radius`` along every edge sharper than ``Angle``, lifted ``Offset`` along the
  surface, joined to the mesh: trims and piping on hard edges.
* ``Angelo Fasteners``, ``Angelo Grilles``, ``Angelo Cloth``: the groups the Pieces tool uses
  (``detail_pieces_nodes``). Like Panels, they start at unit axes when added from here.
"""

import math

import bpy

from . import detail_cable_nodes, detail_nodes, detail_pieces_nodes, detail_templates
from .detail_nodes import interface, vmath
from .scatter_nodes import _Tree as Tree

KIT_PROPERTY = "angelo_detail_kit"
TAGS = ("Angelo", "Detail Kit")
GEOMETRY = ("NodeSocketGeometry", None, None, None, None)


def _falloff(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    interface(tree, {"Object": ("NodeSocketObject", None, None, None, None),
                     "Radius": ("NodeSocketFloat", 1.0, 0.0, 1e6, "DISTANCE"),
                     "Softness": ("NodeSocketFloat", 0.5, 0.0, 1.0, "FACTOR"),
                     "Invert": ("NodeSocketBool", False, None, None, None)},
              outputs=(("Factor", "NodeSocketFloat"),))
    t = Tree(tree)
    inputs = t.node("NodeGroupInput")
    centre = t.out(t.node("GeometryNodeObjectInfo", {"Object": t.out(inputs, "Object")}, transform_space="RELATIVE"),
                   "Location")
    distance = vmath(t, "DISTANCE", t.out(t.node("GeometryNodeInputPosition")), centre)
    radius = t.out(inputs, "Radius")
    inner = t.math("MULTIPLY", radius, t.math("SUBTRACT", 1.0, t.out(inputs, "Softness")))
    factor = t.smoothstep(distance, inner, t.math("MAXIMUM", radius, t.math("ADD", inner, 1e-6)), 1.0, 0.0)
    flipped = t.math("SUBTRACT", 1.0, factor)
    out = t.out(t.node("GeometryNodeSwitch", {"Switch": t.out(inputs, "Invert"), "False": factor, "True": flipped},
                       input_type="FLOAT"))
    tree.links.new(out, t.node("NodeGroupOutput").inputs[0])
    return tree


def _grow(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    interface(tree, {"Geometry": GEOMETRY, "Factor": ("NodeSocketFloat", 1.0, 0.0, 1.0, "FACTOR"),
                     "Stagger": ("NodeSocketFloat", 0.0, 0.0, 0.99, "FACTOR"),
                     "Seed": ("NodeSocketInt", 0, 0, 2 ** 31 - 1, None)})
    t = Tree(tree)
    inputs = t.node("NodeGroupInput")
    stagger = t.out(inputs, "Stagger")
    delay = t.math("MULTIPLY", stagger, detail_nodes.random_float(t, 0.0, 1.0, t.out(inputs, "Seed")))
    end = t.math("DIVIDE", t.math("SUBTRACT", t.out(inputs, "Factor"), delay), t.math("SUBTRACT", 1.0, stagger))
    end = t.math("MINIMUM", t.math("MAXIMUM", end, 0.0), 1.0)
    trimmed = t.out(t.node("GeometryNodeTrimCurve", {"Curve": t.out(inputs, "Geometry"), "Start": 0.0, "End": end},
                           mode="FACTOR"))
    tree.links.new(trimmed, t.node("NodeGroupOutput").inputs[0])
    return tree


def _edge_wires(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    interface(tree, {"Geometry": GEOMETRY, "Angle": ("NodeSocketFloat", math.radians(40.0), 0.0, math.pi, "ANGLE"),
                     "Radius": ("NodeSocketFloat", 0.01, 1e-5, 1e3, "DISTANCE"),
                     "Offset": ("NodeSocketFloat", 0.0, -1e3, 1e3, "DISTANCE"),
                     "Sides": ("NodeSocketInt", 6, 3, 64, None)})
    t = Tree(tree)
    inputs = t.node("NodeGroupInput")
    mesh = t.out(inputs, "Geometry")
    capture = t.node("GeometryNodeCaptureAttribute", domain="POINT")
    capture.capture_items.new("VECTOR", "Normal")
    t.set(capture, "Geometry", mesh)
    t.set(capture, "Normal", t.out(t.node("GeometryNodeInputNormal"), "Normal"))
    sharp = t.compare("GREATER_THAN", t.out(t.node("GeometryNodeInputMeshEdgeAngle"), "Unsigned Angle"),
                      t.out(inputs, "Angle"))
    curves = t.out(t.node("GeometryNodeMeshToCurve", {"Mesh": t.out(capture, "Geometry"), "Selection": sharp}))
    curves = t.out(t.node("GeometryNodeSetPosition", {"Geometry": curves, "Offset": vmath(
        t, "SCALE", t.out(capture, "Normal"), scale=t.out(inputs, "Offset"))}))
    wires = detail_cable_nodes._to_mesh(t, curves, inputs, t.out(inputs, "Radius"))
    join = t.node("GeometryNodeJoinGeometry")
    for geometry in (mesh, wires):
        tree.links.new(geometry, t.socket(join, "Geometry"))
    tree.links.new(t.out(join), t.node("NodeGroupOutput").inputs[0])
    return tree


# id: (group name, builder, modifier, description). Descriptions are asset metadata, English like Blender's own.
# The grids' stated limit (doc/angelo/detail_kit.rst, "Limits"), where a person picking the asset reads it.
_LATER = (" Added from here, the group blends the mesh's point and edge attributes along the replaced border; add the "
          "detail with Pieces Add (Fasteners, Grilles and Cloth) to keep them exactly as they are at Add. An attribute "
          "added to the mesh after Pieces Add is blended there too: add the detail again to include it")

KIT = {
    "panels": ("Angelo Panels", detail_nodes.build_panels, True,
               "Splits chosen faces into seeded panels, insets, raises or recesses them and adds greebles"),
    "cables": ("Angelo Cables", lambda name: detail_cable_nodes.build_cables(2, name), True,
               "Catenary cables between two anchor objects, spread, varied, free, draped or hugging a surface"),
    "pipes": ("Angelo Pipes", lambda name: detail_cable_nodes.build_pipes(2, name), True,
              "Parallel pipes between two anchor objects, direct or bridged, with filleted bends and couplings"),
    "falloff": ("Angelo Falloff", _falloff, False,
                "A 0-1 field: 1 within a radius of an object, easing out over its softness"),
    "grow": ("Angelo Grow Curves", _grow, True,
             "Trims curves to a factor of their length, staggered per curve, for growth and tracers"),
    "edge_wires": ("Angelo Edge Wires", _edge_wires, True,
                   "Wires along every edge sharper than an angle, lifted along the surface"),
    "fasteners": ("Angelo Fasteners", detail_pieces_nodes.build_fasteners, True,
                  "Seeded rivets, screws and bolts at the corners or in rows along chosen faces' edges"),
    "grilles": ("Angelo Grilles", detail_pieces_nodes.build_grilles, True,
                "A grid of round holes, square holes or slots on chosen faces, with a border and depth." + _LATER),
    "cloth": ("Angelo Cloth", detail_pieces_nodes.build_cloth, True,
              "Quilted cloth on chosen faces: puffed squares, channels or diamonds with stitches." + _LATER),
}


def kit_groups():
    """The file's kit groups by kit id."""
    found = {}
    for group in bpy.data.node_groups:
        kit_id = group.get(KIT_PROPERTY)
        if kit_id in KIT and kit_id not in found:
            found[kit_id] = group
    return found


def add_kit():
    """Every kit group the file lacks, built and marked; returns ``{"added": [names], "present": [names]}``."""
    found = kit_groups()
    added = []
    for kit_id, (name, build, modifier, description) in KIT.items():
        if kit_id in found:
            continue
        group = detail_templates.new_group("kit " + kit_id, build, name)
        group[KIT_PROPERTY] = kit_id
        group.description = description
        group.is_modifier = modifier
        group.asset_mark()
        group.asset_data.description = description
        for tag in TAGS:
            group.asset_data.tags.new(tag, skip_if_exists=True)
        added.append(group.name)
    return {"added": added, "present": [group.name for kit_id, group in found.items()]}
