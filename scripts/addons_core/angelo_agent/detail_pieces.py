# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The greeble pieces, built in nodes (doc/angelo/detail_kit.rst): a unit footprint (-0.5 to 0.5 in X and Y) standing
on Z = 0 and 1 tall, so an instance's scale is its width, depth and height. Five shapes, as one instance each, in
this order: a box, a cylinder, a vent (five slats on a plate), a dome and a stepped block. Every face is tagged
``greeble`` (``detail_spec.ROLES``)."""

from . import detail_spec

COUNT = 5


def _moved(t, geometry, translation=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0)):
    return t.out(t.node("GeometryNodeTransform", {"Geometry": geometry, "Translation": translation, "Scale": scale}))


def _cube(t, size, z):
    cube = t.out(t.node("GeometryNodeMeshCube", {"Size": size, "Vertices X": 2, "Vertices Y": 2, "Vertices Z": 2}),
                 "Mesh")
    return _moved(t, cube, (0.0, 0.0, z))


def _joined(t, geometries):
    join = t.node("GeometryNodeJoinGeometry")
    for geometry in geometries:
        t.tree.links.new(geometry, t.socket(join, "Geometry"))
    return t.out(join)


def _vent(t):
    plate = _cube(t, (1.0, 1.0, 0.3), 0.15)
    line = t.out(t.node("GeometryNodeMeshLine", {"Count": 5, "Start Location": (-0.36, 0.0, 0.0),
                                                 "Offset": (0.18, 0.0, 0.0)}, mode="OFFSET"), "Mesh")
    slat = t.out(t.node("GeometryNodeMeshCube", {"Size": (0.09, 0.84, 0.7)}), "Mesh")
    slats = t.out(t.node("GeometryNodeInstanceOnPoints", {"Points": line, "Instance": slat}))
    slats = _moved(t, t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": slats})), (0.0, 0.0, 0.65))
    return _joined(t, (plate, slats))


def _dome(t):
    sphere = t.out(t.node("GeometryNodeMeshUVSphere", {"Segments": 16, "Rings": 8, "Radius": 0.5}), "Mesh")
    z = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": t.out(t.node("GeometryNodeInputPosition"))}), "Z")
    upper = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": sphere, "Selection": t.compare("LESS_THAN", z,
                                                                                                -1e-4)},
                         domain="POINT"))
    disc = t.out(t.node("GeometryNodeMeshCircle", {"Vertices": 16, "Radius": 0.5}, fill_type="NGON"), "Mesh")
    return _moved(t, _joined(t, (upper, disc)), scale=(1.0, 1.0, 2.0))


def _cylinder(t):
    cylinder = t.out(t.node("GeometryNodeMeshCylinder", {"Vertices": 16, "Radius": 0.5, "Depth": 1.0},
                            fill_type="NGON"), "Mesh")
    return _moved(t, cylinder, (0.0, 0.0, 0.5))


def _stepped(t):
    return _joined(t, (_cube(t, (1.0, 1.0, 0.55), 0.275), _cube(t, (0.6, 0.6, 0.45), 0.775)))


def library(t):
    """The five pieces as instances (index 0 to COUNT - 1), each tagged ``greeble``."""
    t.next_column()
    pieces = (_cube(t, (1.0, 1.0, 1.0), 0.5), _cylinder(t), _vent(t), _dome(t), _stepped(t))
    node = t.node("GeometryNodeGeometryToInstance")
    for geometry in pieces:
        tagged = t.out(t.node("GeometryNodeStoreNamedAttribute", {
            "Geometry": geometry, "Name": detail_spec.ROLE_ATTRIBUTE, "Value": detail_spec.ROLES["greeble"]},
            data_type="INT", domain="FACE"))
        t.tree.links.new(tagged, t.socket(node, "Geometry"))
    return t.out(node)
