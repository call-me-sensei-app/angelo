# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Object-local, removable material overrides for one mesh slot. See doc/angelo/anime_toolkit.rst."""

import bpy

from . import surface_effect_shaders
from .detail_nodes import interface
from .scatter_nodes import _Tree

SLOT = "angelo_surface_slot"
PRESET = "angelo_surface_effect"
MAX_TUFTS = 40000
# Length and width are fractions of sqrt(selected surface area), so mesh units don't affect coverage.
COATS = {
    "SWEPT_FUR": (12000, 0.055, 0.0075, 2.2, 0.34),
    "PLUSH": (24000, 0.023, 0.0055, 0.25, 0.47),
}


def effect_for(obj):
    for mod in obj.modifiers:
        if mod.type == 'NODES' and mod.node_group and mod.node_group.get(SLOT) == obj.active_material_index:
            return mod
    return None


def _vector(t, operation, a, b):
    return t.out(t.node("ShaderNodeVectorMath", {0: a, 1: b}, operation=operation))


def _store(t, mesh, name, value, kind):
    return t.out(t.node("GeometryNodeStoreNamedAttribute", {"Geometry": mesh, "Name": name, "Value": value},
                        data_type=kind, domain="POINT"))


def _coat(t, controls, mesh, selected, slot, material):
    """Return shaded undercoat and tapered tufts. Only the selected faces feed the distributor."""
    patch = t.out(t.node("GeometryNodeSeparateGeometry", {"Geometry": mesh, "Selection": selected}, domain="FACE"))
    # Sum triangle areas, as used by Distribute Points, even for folded or concave polygons.
    triangles = t.out(t.node("GeometryNodeTriangulate", {"Mesh": patch}))
    area = t.out(t.node("GeometryNodeInputMeshFaceArea"))
    total = t.out(t.node("GeometryNodeAttributeStatistic", {"Geometry": triangles, "Attribute": area},
                         data_type="FLOAT", domain="FACE"), "Sum")
    t.next_column()
    span = t.math("SQRT", total)
    count = t.math("MINIMUM", controls["Tufts"], MAX_TUFTS)
    density = t.math("DIVIDE", count, total)  # Blender returns zero on zero area.
    position = t.out(t.node("GeometryNodeInputPosition"))
    flow = t.out(t.node("ShaderNodeVectorMath", {0: controls["Direction"]}, operation="NORMALIZE"))
    projection = _vector(t, "DOT_PRODUCT", position, flow)
    bounds = t.node("GeometryNodeAttributeStatistic", {"Geometry": patch, "Attribute": projection},
                    domain="POINT", data_type="FLOAT")
    t.next_column()
    tint = t.math("DIVIDE", t.math("SUBTRACT", projection, t.out(bounds, "Min")), t.out(bounds, "Range"))
    normal = t.out(t.node("GeometryNodeInputNormal"))
    base = _store(t, mesh, f"angelo_fur_tint_{slot}", tint, "FLOAT")
    base = _store(t, base, f"angelo_fur_normal_{slot}", normal, "FLOAT_VECTOR")
    base = t.out(t.node("GeometryNodeSetMaterial", {"Geometry": base, "Selection": selected, "Material": material}))

    t.next_column()
    dist = t.node("GeometryNodeDistributePointsOnFaces", {"Mesh": triangles, "Density": density,
                                                         "Seed": controls["Seed"]}, distribute_method="RANDOM")
    # Distribution rounds per triangle. Limit the realized geometry even for meshes with many tiny faces.
    index = t.out(t.node("GeometryNodeInputIndex"))
    overflow = t.compare("GREATER_EQUAL", index, MAX_TUFTS)
    roots = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": t.out(dist), "Selection": overflow},
                         domain="POINT"))
    n = t.out(dist, "Normal")
    roots = _store(t, roots, f"angelo_fur_normal_{slot}", n, "FLOAT_VECTOR")
    roots = _store(t, roots, f"angelo_fur_tint_{slot}", tint, "FLOAT")
    t.next_column()
    # Project the comb vector into the tangent plane. Even a strong sweep points out of the surface.
    tangent = _vector(t, "SUBTRACT", flow, _vector(t, "PROJECT", flow, n))
    sweep = _vector(t, "SCALE", tangent, controls["Sweep"])
    spread = t.out(t.node("FunctionNodeRandomValue", {"Min": (-1.0,) * 3, "Max": (1.0,) * 3,
                                                     "Seed": controls["Seed"]}, data_type="FLOAT_VECTOR"))
    jitter = _vector(t, "SCALE", spread, controls["Scatter"])
    axis = _vector(t, "ADD", _vector(t, "ADD", n, sweep), jitter)
    rotation = t.out(t.node("FunctionNodeAlignRotationToVector", {"Vector": axis}, axis="Z"))
    t.next_column()
    length = t.math("MULTIPLY", span, controls["Length"])
    radius = t.math("MULTIPLY", span, controls["Width"])
    tuft = t.out(t.node("GeometryNodeMeshCone", {"Vertices": 5, "Radius Top": 0.0,
                                                "Radius Bottom": radius, "Depth": length}))
    scale = t.out(t.node("FunctionNodeRandomValue", {"Min": 0.62, "Max": 1.22,
                                                    "Seed": controls["Seed"]}, data_type="FLOAT"))
    t.next_column()
    instances = t.out(t.node("GeometryNodeInstanceOnPoints", {"Points": roots, "Instance": tuft,
                                                             "Rotation": rotation, "Scale": scale}))
    tufts = t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": instances}))
    tufts = t.out(t.node("GeometryNodeSetMaterial", {"Geometry": tufts, "Material": material}))
    return base, tufts


def _build(group, preset, slot, material):
    sockets = {"Geometry": ("NodeSocketGeometry", None, None, None, None),
               "Material": ("NodeSocketMaterial", material, None, None, None)}
    if preset in COATS:
        count, length, width, sweep, scatter = COATS[preset]
        sockets.update({
            "Tufts": ("NodeSocketInt", count, 1, MAX_TUFTS, None),
            "Length": ("NodeSocketFloat", length, 0.001, 0.2, None),
            "Width": ("NodeSocketFloat", width, 0.0001, 0.05, None),
            "Direction": ("NodeSocketVector", (0.0, 0.0, 1.0), None, None, "DIRECTION"),
            "Sweep": ("NodeSocketFloat", sweep, 0.0, 6.0, None),
            "Scatter": ("NodeSocketFloat", scatter, 0.0, 0.55, "FACTOR"),
            "Seed": ("NodeSocketInt", 0, 0, 1000000, None),
        })
    for socket in interface(group, sockets).values():
        if hasattr(socket, "force_non_field"):
            socket.force_non_field = True
    t = _Tree(group)
    inputs = t.node("NodeGroupInput")
    controls = {name: t.out(inputs, name) for name in sockets}
    t.next_column()
    components = t.node("GeometryNodeSeparateComponents", {"Geometry": controls["Geometry"]})
    mesh = t.out(components, "Mesh")
    index = t.out(t.node("GeometryNodeInputMaterialIndex"))
    selected = t.out(t.node("FunctionNodeCompare", {"A": index, "B": slot}, operation="EQUAL", data_type="INT"))
    t.next_column()
    if preset in COATS:
        parts = _coat(t, controls, mesh, selected, slot, controls["Material"])
    else:
        parts = (t.out(t.node("GeometryNodeSetMaterial", {"Geometry": mesh, "Selection": selected,
                                                         "Material": controls["Material"]})),)
    t.next_column()
    join = t.node("GeometryNodeJoinGeometry")
    # Each new multi-input link lands first. Preserve the base mesh's material indices.
    for part in reversed((*parts, *(s for s in components.outputs if s.enabled and s.name != "Mesh"))):
        t.set(join, "Geometry", part)
    t.next_column()
    t.node("NodeGroupOutput", {"Geometry": t.out(join)})
    # Leave room for expanded vector controls and the distributor's input list.
    for node in group.nodes:
        node.location.y *= 2
    group.is_modifier = True
    group[SLOT], group[PRESET] = slot, preset


def add_effect(obj, preset, label):
    """Build all dependencies first. A failed build leaves no partial modifier, node tree or material."""
    slot = obj.active_material_index
    group = bpy.data.node_groups.new(label, "GeometryNodeTree")
    material = mod = None
    try:
        material = bpy.data.materials.new(label)
        surface_effect_shaders.shade(material, preset, slot)
        _build(group, preset, slot, material)
        mod = obj.modifiers.new(label, "NODES")
        mod.node_group = group
        return mod
    except Exception:
        if mod is not None:
            obj.modifiers.remove(mod)
        bpy.data.node_groups.remove(group)
        if material is not None:
            bpy.data.materials.remove(material)
        raise
