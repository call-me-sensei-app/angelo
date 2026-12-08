# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test fixture: rig any standing humanoid mesh, so the flesh tests run on varied bodies (doc/angelo/flesh.rst).

Test code only, never shipped. Nothing here knows a particular body: the limb tips are the five geodesic extremes
from the body's centre (head, hands, feet), each limb's root is where its cross-section ring merges into the torso,
and joints sit at the centroids of the rings at anatomical fractions of the limb's length (Drillis and Contini's
segment proportions). Weights are Blender's bone heat (Automatic Weights); where it finds no solution for a bone (a
dense mesh), on a decimated copy carried over by Data Transfer. Works for A- and T-poses, Z up, facing -Y.

``rig_body(obj)`` returns the armature; ``bend(armature, bone, degrees, toward)`` turns a bone about the axis that
swings its tail toward a world direction, so tests pose by intent ("knee forward 100 degrees"), never by roll.
"""

import heapq
import math

import bpy
import numpy as np
from mathutils import Matrix, Vector

# Fractions of a limb's geodesic length from its root (shoulder, hip) to its tip (fingertip, toe tip).
ARM = {"elbow": 0.42, "wrist": 0.75}
LEG = {"knee": 0.38, "ankle": 0.77}


def _graph(mesh):
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int64)
    mesh.edges.foreach_get("vertices", edges)
    edges = edges.reshape(-1, 2)
    lengths = np.linalg.norm(co[edges[:, 0]] - co[edges[:, 1]], axis=1)
    neighbours = [[] for _ in range(len(co))]
    for (a, b), length in zip(edges.tolist(), lengths.tolist()):
        neighbours[a].append((b, length))
        neighbours[b].append((a, length))
    return co, neighbours


def _dijkstra(neighbours, source):
    distance = np.full(len(neighbours), np.inf)
    previous = np.full(len(neighbours), -1, dtype=np.int64)
    distance[source] = 0.0
    heap = [(0.0, source)]
    while heap:
        d, v = heapq.heappop(heap)
        if d > distance[v]:
            continue
        for w, length in neighbours[v]:
            nd = d + length
            if nd < distance[w]:
                distance[w], previous[w] = nd, v
                heapq.heappush(heap, (nd, w))
    return distance, previous


def _path(previous, tip):
    path = [tip]
    while previous[path[-1]] >= 0:
        path.append(int(previous[path[-1]]))
    return path   # tip ... source


def _ring(co, neighbours, geodesic, seed, band):
    """The connected band of vertices around ``seed`` whose geodesic distance is within ``band`` of seed's."""
    level = geodesic[seed]
    seen, stack = {seed}, [seed]
    while stack:
        v = stack.pop()
        for w, _ in neighbours[v]:
            if w not in seen and abs(geodesic[w] - level) <= band:
                seen.add(w)
                stack.append(w)
    return np.array(sorted(seen))


def _local_maxima(co, neighbours, values, radius):
    """Vertices whose value is the largest among the vertices connected to them within ``radius``."""
    found = np.zeros(len(co), dtype=bool)
    for v in np.argsort(-values)[: max(64, len(co) // 3)]:
        seen, stack, best = {int(v)}, [int(v)], True
        while stack and best:
            u = stack.pop()
            for w, _ in neighbours[u]:
                if w in seen or np.linalg.norm(co[w] - co[v]) > radius:
                    continue
                if values[w] > values[v]:
                    best = False
                    break
                seen.add(w)
                stack.append(w)
        found[v] = best
    return found


def landmarks(obj):
    """Joint positions (object space) of a standing humanoid mesh, found from its shape alone.

    Geodesic distance from the top of the head makes rings that run across the torso and across each limb: a limb's
    ring is small until, walking from its tip toward the head, it joins the torso's (the shoulder, the crotch)."""
    co, neighbours = _graph(obj.data)
    height = co[:, 2].max() - co[:, 2].min()
    top = int(np.argmax(co[:, 2]))
    geodesic, previous = _dijkstra(neighbours, top)
    geodesic[~np.isfinite(geodesic)] = -1.0          # Loose parts (eyes in the same mesh) never become tips.
    # The four limb tips: extremities (no vertex within a small radius is farther from the head), sampled farthest
    # first along the surface (two feet side by side are close in space but far apart through the body).
    extreme = _local_maxima(co, neighbours, geodesic, 0.06 * height)
    tips, apart = [], np.full(len(co), np.inf)
    for _ in range(4):
        score = np.where(extreme & (apart > 0.4 * height), geodesic, -1.0)
        tip = int(np.argmax(score))
        tips.append(tip)
        apart = np.minimum(apart, _dijkstra(neighbours, tip)[0])
    feet = sorted(sorted(tips, key=lambda t: co[t, 2])[:2], key=lambda t: co[t, 0])
    hands = sorted([t for t in tips if t not in feet], key=lambda t: co[t, 0])
    band = 0.012 * height
    normals = np.empty(len(co) * 3)
    obj.data.vertices.foreach_get("normal", normals)
    normals = normals.reshape(-1, 3)
    from mathutils.bvhtree import BVHTree
    tree = BVHTree.FromPolygons(co.tolist(), [tuple(p.vertices) for p in obj.data.polygons], all_triangles=False)

    def inside(v):
        """The limb's centre under surface vertex ``v``: half way to the far side along its inward normal."""
        direction = -normals[v]
        hit = tree.ray_cast(tuple(co[v] + direction * 1e-4 * height), tuple(direction))
        depth = hit[3] if hit[0] is not None else 0.05 * height
        return co[v] + direction * depth * 0.5

    def limb(tip, fractions):
        path = _path(previous, tip)   # tip ... head top
        rings = [_ring(co, neighbours, geodesic, v, band) for v in path]
        sizes = [len(r) for r in rings]
        root = next((i for i, size in enumerate(sizes)
                     if i > len(sizes) * 0.3 and size > 1.7 * np.median(sizes[max(0, i - 6):i])), len(path) - 1)
        root_vertex = path[max(root - 2, 0)]
        length = geodesic[tip] - geodesic[root_vertex]
        joints = {"root": inside(root_vertex)}
        for name, fraction in fractions.items():
            target = geodesic[root_vertex] + fraction * length
            joints[name] = inside(min(path, key=lambda k: abs(geodesic[k] - target)))
        joints["tip"] = co[tip]
        return joints

    found = {"head_top": co[top]}
    for side, tip in (("R", hands[0]), ("L", hands[1])):   # -X is the character's right (facing -Y).
        found["arm." + side] = limb(tip, ARM)
    for side, tip in (("R", feet[0]), ("L", feet[1])):
        found["leg." + side] = limb(tip, LEG)
    crotch = (found["leg.L"]["root"] + found["leg.R"]["root"]) / 2
    shoulders = (found["arm.L"]["root"] + found["arm.R"]["root"]) / 2
    for side in ("L", "R"):   # The hip joint sits inside the thigh, a little below and outside the crotch's ring.
        leg = found["leg." + side]
        leg["root"] = leg["root"] + (leg["knee"] - leg["root"]) * 0.08
    found["hips"] = np.array([0.0, crotch[1], crotch[2] + 0.05 * height])
    found["neck"] = np.array([0.0, shoulders[1], shoulders[2] + 0.03 * height])
    found["height"] = height
    return found


def rig_body(obj, name=None):
    """An armature fitted to ``obj`` and bound to it with Automatic Weights. Returns the armature object."""
    marks = landmarks(obj)
    world = obj.matrix_world
    arm_data = bpy.data.armatures.new((name or obj.name) + " Rig")
    rig = bpy.data.objects.new(arm_data.name, arm_data)
    for collection in obj.users_collection:
        collection.objects.link(rig)
    rig.matrix_world = world.copy()
    view_layer = bpy.context.view_layer
    for selected in list(bpy.context.selected_objects):
        selected.select_set(False)
    view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    bones = arm_data.edit_bones
    height = marks["height"]

    def bone(bone_name, head, tail, parent=None, connect=False):
        b = bones.new(bone_name)
        b.head, b.tail = Vector(head), Vector(tail)
        if parent is not None:
            b.parent = bones[parent]
            b.use_connect = connect
        return b

    hips, neck, top = marks["hips"], marks["neck"], marks["head_top"]
    chest = hips + (neck - hips) * 0.62
    spine = hips + (neck - hips) * 0.3
    head_base = neck + (np.array([0, neck[1], top[2]]) - neck) * 0.25
    bone("hips", hips - np.array([0, 0, 0.06 * height]), hips)
    bone("spine", hips, spine, "hips", True)
    bone("chest", spine, chest, "spine", True)
    bone("upper_chest", chest, neck, "chest", True)
    bone("neck", neck, head_base, "upper_chest", True)
    bone("head", head_base, [0, head_base[1], top[2]], "neck", True)
    for side in ("L", "R"):
        a = marks["arm." + side]
        bone("shoulder." + side, neck + np.array([0, 0, -0.03 * height]), a["root"], "upper_chest")
        bone("upper_arm." + side, a["root"], a["elbow"], "shoulder." + side, True)
        bone("forearm." + side, a["elbow"], a["wrist"], "upper_arm." + side, True)
        bone("hand." + side, a["wrist"], a["tip"], "forearm." + side, True)
        g = marks["leg." + side]
        bone("thigh." + side, g["root"], g["knee"], "hips")
        bone("shin." + side, g["knee"], g["ankle"], "thigh." + side, True)
        bone("foot." + side, g["ankle"], g["tip"], "shin." + side, True)
    bpy.ops.object.mode_set(mode='OBJECT')
    obj.select_set(True)
    rig.select_set(True)
    view_layer.objects.active = rig
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    if not _every_bone_weighted(obj, rig):
        _weights_from_proxy(obj, rig)
    return rig


def _every_bone_weighted(obj, rig):
    """Whether bone heat gave every deforming bone some vertices (on a dense mesh it can find no solution)."""
    wanted = {bone.name for bone in rig.data.bones if bone.use_deform}
    groups = {group.index: group.name for group in obj.vertex_groups if group.name in wanted}
    used = {groups[g.group] for v in obj.data.vertices for g in v.groups if g.group in groups and g.weight > 1e-4}
    return used >= wanted


def _weights_from_proxy(obj, rig, faces=12000):
    """The fixture's fallback when bone heat fails: weight a decimated copy (where it solves) and carry its weights to
    every vertex of ``obj`` by nearest-face interpolation, as a person would with Data Transfer."""
    view_layer = bpy.context.view_layer
    proxy = obj.copy()
    proxy.data = obj.data.copy()
    for collection in obj.users_collection:
        collection.objects.link(proxy)
    proxy.parent = None
    proxy.matrix_world = obj.matrix_world.copy()
    proxy.vertex_groups.clear()
    for modifier in list(proxy.modifiers):
        proxy.modifiers.remove(modifier)
    decimate = proxy.modifiers.new("Proxy", 'DECIMATE')
    decimate.ratio = min(1.0, faces / max(len(proxy.data.polygons), 1))
    with bpy.context.temp_override(object=proxy, active_object=proxy):
        bpy.ops.object.modifier_apply(modifier=decimate.name)
    for selected in list(bpy.context.selected_objects):
        selected.select_set(False)
    proxy.select_set(True)
    rig.select_set(True)
    view_layer.objects.active = rig
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    obj.vertex_groups.clear()
    transfer = obj.modifiers.new("Weights", 'DATA_TRANSFER')
    transfer.object = proxy
    transfer.use_vert_data = True
    transfer.data_types_verts = {'VGROUP_WEIGHTS'}
    transfer.vert_mapping = 'POLYINTERP_NEAREST'
    transfer.layers_vgroup_select_src = 'ALL'
    transfer.layers_vgroup_select_dst = 'NAME'
    obj.modifiers.move(obj.modifiers.find(transfer.name), 0)
    with bpy.context.temp_override(object=obj, active_object=obj):
        bpy.ops.object.datalayout_transfer(modifier=transfer.name)
        bpy.ops.object.modifier_apply(modifier=transfer.name)
    bpy.data.objects.remove(proxy)


def bend(rig, bone_name, degrees, toward):
    """Turn ``bone_name`` (in its parent's current pose) by ``degrees`` about the axis that swings its tail toward the
    world direction ``toward``. Keys nothing."""
    bpy.context.view_layer.update()
    pose_bone = rig.pose.bones[bone_name]
    world = rig.matrix_world
    head = world @ pose_bone.head
    direction = (world @ pose_bone.tail - head).normalized()
    axis = direction.cross(Vector(toward).normalized())
    if axis.length < 1e-6:
        return
    turn = Matrix.Rotation(math.radians(degrees), 4, axis.normalized())
    armature_space = world.inverted() @ Matrix.Translation(head) @ turn @ Matrix.Translation(-head) @ world \
        @ pose_bone.matrix
    pose_bone.matrix = armature_space
    bpy.context.view_layer.update()
