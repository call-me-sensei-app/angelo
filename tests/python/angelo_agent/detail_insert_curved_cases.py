# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail on curved targets, as a script makes them: objects built and placed through their properties and
inserted at once, with no evaluation in between (their matrix_world is still the identity until something evaluates).

The release film's cases (a box sunk 2 cm into the top of a cylinder lying along Y, with n-gon, fan or open caps, smooth
or not, and into a UV sphere) are the development set; a cylinder on a diagonal axis, an icosphere, a subdivided
(rounded) cube, a boolean-made surface and an upright cylinder's side are held out. Each detail stands on the surface
along the local normal there, its base 2 cm below it, and must join it in one shell with every vertex following it."""

import math

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

SIZE = (0.2, 0.2, 0.06)
SINK = 0.02


def _seam_measurements(target, material, original, intended):
    """Measure the finished join in world space against the target before insertion."""
    bm = bmesh.new()
    try:
        bm.from_mesh(target.data)
        slot = target.data.materials.find(material.name)
        if slot < 0:
            return [], []
        part = {vert for face in bm.faces if face.material_index == slot for vert in face.verts}
        seam = [edge for edge in bm.edges if {face.material_index for face in edge.link_faces} == {0, slot}]
        # The seam's vertices (an edge's midpoint across a warped quad is off both of its triangulations).
        points = [target.matrix_world @ vert.co for vert in {vert for edge in seam for vert in edge.verts}]
        errors = [original.find_nearest(point)[3] for point in points]
        return errors, [(target.matrix_world @ vert.co - intended).length for vert in part]
    finally:
        bm.free()


def _object(name, bm, location=(0.0, 0.0, 0.0), rotation=(0.0, 0.0, 0.0), smooth=False):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    if smooth:
        for polygon in mesh.polygons:
            polygon.use_smooth = True
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location            # Through properties, as a script does: matrix_world is not evaluated yet.
    obj.rotation_euler = rotation
    return obj


def _cylinder(caps='NGON', radius=0.52, depth=1.5):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=caps != 'OPEN', cap_tris=caps == 'FAN', segments=96, radius1=radius,
                          radius2=radius, depth=depth)
    return bm


def _uv_sphere():
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=64, v_segments=32, radius=0.52)
    return bm


def _icosphere():
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=4, radius=0.6)
    return bm


def _rounded_cube():
    """A cube subdivided with smoothing: a subdivision-made curved surface."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.2)
    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=6, smooth=1.0, use_grid_fill=True)
    return bm


def _boolean_surface():
    """A sphere unioned with a lying cylinder by the Exact Boolean, applied: a boolean-made curved surface."""
    sphere = _object("Boolean base", _uv_sphere())
    tube = _object("Boolean tool", _cylinder(radius=0.25, depth=1.6), rotation=(math.radians(90), 0.0, 0.0))
    modifier = sphere.modifiers.new("Union", 'BOOLEAN')
    modifier.operation, modifier.solver, modifier.object = 'UNION', 'EXACT', tube
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(sphere.evaluated_get(depsgraph), depsgraph=depsgraph)
    for obj in (sphere, tube):
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(data)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bpy.data.meshes.remove(mesh)
    return bm


def _place(target, matrix, direction, aim=(0.05, 0.03)):
    """Stand the box on the target where a ray along -direction meets it near the axis, along the normal there."""
    mesh = target.data
    bvh = BVHTree.FromPolygons([matrix @ v.co for v in mesh.vertices], [p.vertices[:] for p in mesh.polygons])
    direction = Vector(direction).normalized()
    side = direction.orthogonal().normalized()
    other = direction.cross(side)
    start = direction * 10.0 + side * aim[0] + other * aim[1]
    hit, normal, _index, _distance = bvh.ray_cast(start, -direction)
    assert hit is not None, "the fixture's ray missed its target"
    if normal.dot(direction) < 0.0:
        normal = -normal
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((*SIZE, 1.0)))
    box = _object("Curved detail", bm)
    box.rotation_mode = 'QUATERNION'
    box.rotation_quaternion = normal.to_track_quat('Z', 'Y')
    box.location = hit + normal * (SIZE[2] / 2 - SINK)
    return box


def curved_targets(check, run, fresh):
    lying = Euler((math.radians(90), 0.0, 0.0))
    diagonal = Euler((0.0, math.radians(45), math.radians(30)))
    cases = (
        ("cylinder_lying_ngon", lambda: _cylinder('NGON'), lying, False, (0, 0, 1)),
        ("cylinder_lying_fan", lambda: _cylinder('FAN'), lying, False, (0, 0, 1)),
        ("cylinder_lying_open", lambda: _cylinder('OPEN'), lying, False, (0, 0, 1)),
        ("cylinder_lying_smooth", lambda: _cylinder('NGON'), lying, True, (0, 0, 1)),
        ("uv_sphere_top", _uv_sphere, Euler(), False, (0, 0, 1)),
        # Held out.
        ("cylinder_diagonal_side", lambda: _cylinder('NGON'), diagonal, False, None),
        ("icosphere_oblique", _icosphere, Euler(), False, (1, 1, 1)),
        ("rounded_cube_corner", _rounded_cube, Euler(), True, (1, 0.6, 0.8)),
        ("boolean_surface_shoulder", _boolean_surface, Euler(), False, (0.3, -1, 0.5)),
        ("cylinder_upright_side", lambda: _cylinder('NGON'), Euler(), False, (1, 0, 0)),
    )
    for name, make, rotation, smooth, direction in cases:
        fresh()
        target = _object("Curved target", make(), rotation=rotation, smooth=smooth)
        matrix = rotation.to_matrix().to_4x4()
        if direction is None:   # Square to the cylinder's axis: its side, whatever way the axis points.
            direction = (matrix.to_3x3() @ Vector((0.0, 0.0, 1.0))).orthogonal()
        detail = _place(target, matrix, direction)
        stale = target.matrix_world == Matrix.Identity(4) and detail.matrix_world == Matrix.Identity(4)
        intended = detail.location.copy()
        material = bpy.data.materials.new("Curved detail marker")
        detail.data.materials.append(material)
        detail_name = detail.name
        # Both triangulations of every quad: Exact cuts a warped quad along its own diagonal, so a seam point on the
        # surface can be a quad's warp away from the other diagonal's triangles.
        triangles = []
        for face in target.data.polygons:
            v = face.vertices[:]
            triangles += [v] if len(v) != 4 else [(v[0], v[1], v[2]), (v[0], v[2], v[3]), (v[0], v[1], v[3]),
                                                  (v[1], v[2], v[3])]
        old = BVHTree.FromPolygons([matrix @ vert.co for vert in target.data.vertices], triangles)
        status, facts = run(target, detail)
        errors, distances = _seam_measurements(target, material, old, intended)
        seam_ok = bool(errors) and max(errors) < 1e-5
        placement_ok = bool(distances) and max(distances) < Vector(SIZE).length
        joined = (status == {'FINISHED'} and facts.get("shells_after") == facts.get("shells_before") and
                  stale and seam_ok and placement_ok and detail_name not in bpy.data.objects)
        check(f"curved_{name}_joins_following_the_surface", joined,
              expected="stale original placement, seam on opening surface, insert close to authored placement",
              status=sorted(status), facts=facts, unevaluated_placement=stale, intended=list(intended),
              seam_count=len(errors), max_seam_distance=max(errors, default=None),
              max_insert_distance=max(distances, default=None))
