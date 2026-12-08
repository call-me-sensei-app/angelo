# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh scenes for the suites, the live eval set and the benchmark (doc/angelo/flesh.rst): a bundled body loaded as one
mesh, a 48-frame animation bending knees, hips and elbows, a seat under the thighs and a hand-sized ellipsoid on the
right thigh. Test code only, never shipped; it renders nothing (``flesh_bench`` times renders of these scenes).
"""

import os
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flesh_fixture_rig as rigging  # noqa: E402

BODY = "body_male_stylized.blend"


def load_body(body=BODY):
    """The bundled body file's largest mesh, alone in the scene, its transform applied, no modifiers."""
    from angelo_agent import human_base_meshes
    folder = bpy.utils.system_resource('SCRIPTS', path=human_base_meshes.RELATIVE)
    with bpy.data.libraries.load(os.path.join(folder, body)) as (source, target):
        target.objects = source.objects
    meshes = [o for o in target.objects if o is not None and o.type == 'MESH']
    body = max(meshes, key=lambda o: len(o.data.vertices))
    bpy.context.scene.collection.objects.link(body)
    body.parent = None
    for other in meshes:
        if other is not body:
            bpy.data.objects.remove(other)
    body.data = body.data.copy()
    body.data.transform(body.matrix_world)
    body.matrix_world.identity()
    for modifier in list(body.modifiers):
        body.modifiers.remove(modifier)
    for polygon in body.data.polygons:
        polygon.use_smooth = True
    return body


def subdivide(body, levels):
    """Apply a Subdivision Surface below the Armature: the mesh and its vertex weights become denser together."""
    if levels <= 0:
        return
    modifier = body.modifiers.new("Dense", 'SUBSURF')
    modifier.levels = levels
    body.modifiers.move(body.modifiers.find(modifier.name), 0)
    with bpy.context.temp_override(object=body, active_object=body):
        bpy.ops.object.modifier_apply(modifier=modifier.name)


def animate(rig, frames=48):
    """Knees, hips and elbows bend and straighten over ``frames`` (keyed every 12 frames)."""
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, frames
    poses = (0, 1, 0.4, 1, 0)
    for index, amount in enumerate(poses):
        frame = 1 + index * (frames // (len(poses) - 1))
        for bone in rig.pose.bones:
            bone.matrix_basis.identity()
        bpy.context.view_layer.update()
        rigging.bend(rig, "thigh.L", 80 * amount, (0, -1, 0))
        rigging.bend(rig, "thigh.R", 80 * amount, (0, -1, 0))
        rigging.bend(rig, "shin.L", 90 * amount, (0, 0, -1))
        rigging.bend(rig, "shin.R", 90 * amount, (0, 0, -1))
        rigging.bend(rig, "forearm.L", 120 * amount, (0, -1, 0))
        rigging.bend(rig, "forearm.R", 90 * amount, (0, -1, 0))
        for bone in rig.pose.bones:
            bone.keyframe_insert("rotation_quaternion", frame=frame)
            bone.keyframe_insert("location", frame=frame)


def colliders(body, rig):
    """A seat under the thighs and a hand-sized ellipsoid on the right thigh, at the bent pose."""
    from mathutils.bvhtree import BVHTree
    scene = bpy.context.scene
    scene.frame_set(13)   # The first fully bent pose.
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = body.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    polygons = [tuple(p.vertices) for p in mesh.polygons]
    body.evaluated_get(depsgraph).to_mesh_clear()
    height = body.dimensions.z
    world = rig.matrix_world
    hip, knee = world @ rig.pose.bones["thigh.L"].head, world @ rig.pose.bones["shin.L"].head
    y0, y1 = knee.y + 0.12 * height, hip.y + 0.14 * height   # The front edge behind the calves, as a chair's.
    # The seat's top: 2.5% of the height above the lowest point over its own footprint (thighs and buttocks).
    under = ((np.abs(co[:, 0]) < 0.25 * height) & (co[:, 1] > y0) & (co[:, 1] < y1)
             & (co[:, 2] > knee.z - 0.12 * height) & (co[:, 2] < hip.z + 0.05 * height))
    seat_top = float(co[under, 2].min()) + 0.025 * height
    bpy.ops.mesh.primitive_cube_add(size=1)
    seat = bpy.context.object
    seat.name = "Seat"
    seat.scale = (0.55 * height, y1 - y0, 0.05 * height)
    seat.location = (0, (y0 + y1) / 2, seat_top - 0.025 * height)
    hip_r, knee_r = world @ rig.pose.bones["thigh.R"].head, world @ rig.pose.bones["shin.R"].head
    middle = (hip_r + knee_r) / 2
    tree = BVHTree.FromPolygons(co.tolist(), polygons, all_triangles=False)
    top = tree.ray_cast((middle.x, middle.y, hip_r.z + 0.1 * height), (0, 0, -1))[0].z
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1, segments=48, ring_count=24)
    hand = bpy.context.object
    hand.name = "Hand"
    hand.scale = (0.05 * height, 0.06 * height, 0.02 * height)
    hand.location = (middle.x, middle.y, top + 0.002 * height)
    for obj in (seat, hand):
        with bpy.context.temp_override(object=obj, active_object=obj, selected_editable_objects=[obj]):
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    scene.frame_set(1)
    return [seat, hand]
