# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixtures and measurements for program_commit_waves_cases.py (test_blender_program_commit_effects).

Every fixture is built at a known size, place and rotation, so each case can state exactly what its operation must
leave: world-space vertex sets, loose parts, bounds, volume, facing, sampled animation.
"""

import math

import bpy
from mathutils import Matrix, Vector

from qa_humanoid import FRAMES, humanoid, walk
from wrapped_ops_qa import ROLES  # The humanoid roles the wrapped-operation suites rig.

HEIGHT = 1.8
SAMPLE_FRAMES = tuple(sorted(set(tuple(FRAMES)[::4]) | {FRAMES[0], FRAMES[-1]}))   # Both ends of the clip.


class Fixtures:
    def __init__(self, suite):
        self.s = suite

    def window(self):
        return bpy.context.window_manager.windows[0]

    def objects(self):
        return self.window().scene.objects

    def settle(self):
        self.window().view_layer.update()
        self.s.queries.invalidate()

    # Meshes ---------------------------------------------------------------------------------------------------------
    def mesh(self, name, vertices, faces, location=(0, 0, 0), rotation_z=0.0, edges=()):
        """A mesh object linked to the scene, at ``location``, turned ``rotation_z`` radians about Z, scale 1."""
        data = bpy.data.meshes.new(name)
        data.from_pydata([tuple(map(float, v)) for v in vertices], list(edges), faces)
        data.update()
        obj = bpy.data.objects.new(name, data)
        obj.location = location
        obj.rotation_euler = (0.0, 0.0, rotation_z)
        self.window().scene.collection.objects.link(obj)
        self.settle()
        return obj

    @staticmethod
    def box_geometry(size=(2.0, 2.0, 2.0), center=(0.0, 0.0, 0.0)):
        """Eight corners and six outward-wound quads of an axis-aligned box."""
        hx, hy, hz = (s / 2 for s in size)
        cx, cy, cz = center
        vertices = [(cx + x, cy + y, cz + z) for z in (-hz, hz) for y in (-hy, hy) for x in (-hx, hx)]
        faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (1, 3, 7, 5), (0, 4, 6, 2)]
        return vertices, faces

    def box(self, name, size=(2.0, 2.0, 2.0), location=(0, 0, 0), rotation_z=0.0, center=(0.0, 0.0, 0.0)):
        vertices, faces = self.box_geometry(size, center)
        return self.mesh(name, vertices, faces, location, rotation_z)

    def open_tube(self, name, location, segments=8, radius=1.0, depth=2.0):
        """A tube open at both ends: ``segments`` side quads, two boundary loops of ``segments`` edges."""
        ring = [(radius * math.cos(2 * math.pi * i / segments), radius * math.sin(2 * math.pi * i / segments))
                for i in range(segments)]
        vertices = [(x, y, -depth / 2) for x, y in ring] + [(x, y, depth / 2) for x, y in ring]
        faces = [(i, (i + 1) % segments, segments + (i + 1) % segments, segments + i) for i in range(segments)]
        return self.mesh(name, vertices, faces, location)

    # Measurements ---------------------------------------------------------------------------------------------------
    @staticmethod
    def world_points(obj):
        return [obj.matrix_world @ v.co for v in obj.data.vertices]

    @staticmethod
    def key(points, digits=4):
        return sorted(tuple(round(c, digits) + 0.0 for c in p) for p in points)

    @staticmethod
    def boundary_edges(obj):
        count = {}
        for face in obj.data.polygons:
            for edge in face.edge_keys:
                count[edge] = count.get(edge, 0) + 1
        return sum(1 for value in count.values() if value == 1)

    @staticmethod
    def volume(obj):
        """Signed volume of the mesh in object space (positive when wound outward)."""
        co = [v.co for v in obj.data.vertices]
        total = 0.0
        for face in obj.data.polygons:
            idx = list(face.vertices)
            for i in range(1, len(idx) - 1):
                total += co[idx[0]].dot(co[idx[i]].cross(co[idx[i + 1]])) / 6.0
        return total

    @staticmethod
    def bounds(points):
        return ([min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)])

    def world_bounds(self, obj):
        return self.bounds([obj.matrix_world @ Vector(c) for c in obj.bound_box])

    def parts(self, obj):
        """Loose parts as lists of world-space points (vertices joined by edges)."""
        parent = list(range(len(obj.data.vertices)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for edge in obj.data.edges:
            a, b = find(edge.vertices[0]), find(edge.vertices[1])
            parent[a] = b
        groups = {}
        for i, p in enumerate(self.world_points(obj)):
            groups.setdefault(find(i), []).append(p)
        return list(groups.values())

    @staticmethod
    def face_parts(obj):
        """How many pieces the surface is in: faces joined through shared edges (a loose edge or a single shared
        vertex joins nothing)."""
        faces = list(obj.data.polygons)
        parent = list(range(len(faces)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        by_edge = {}
        for index, face in enumerate(faces):
            for edge in face.edge_keys:
                if edge in by_edge:
                    parent[find(index)] = find(by_edge[edge])
                else:
                    by_edge[edge] = index
        return len({find(i) for i in range(len(faces))})

    def part_faces(self, obj):
        """Faces per loose part, keyed like ``parts`` (sorted world points of the part)."""
        parts = self.parts(obj)
        owner = {}
        world = self.world_points(obj)
        for index, part in enumerate(parts):
            for p in part:
                owner[tuple(round(c, 6) for c in p)] = index
        counts = [0] * len(parts)
        for face in obj.data.polygons:
            counts[owner[tuple(round(c, 6) for c in world[face.vertices[0]])]] += 1
        return counts

    def same_parts(self, obj, expected):
        """Whether ``obj``'s loose parts are exactly ``expected`` (lists of world points), in any order."""
        return sorted(self.key(part) for part in self.parts(obj)) == sorted(self.key(part) for part in expected)

    # Rigs -----------------------------------------------------------------------------------------------------------
    def rig(self, name, x, walking):
        names = {role: name + '_' + role for role in ROLES + (['Root'] if walking else [])}
        obj = humanoid(name, names, HEIGHT, 0, clavicles=True, root=walking)
        obj.location.x = x
        if walking:
            walk(obj, names)
        self.settle()
        return obj

    def sample(self, obj, read):
        """``read(obj)`` at each sample frame of the walk (the scene's frame is put back)."""
        scene = self.window().scene
        frame = scene.frame_current
        rows = []
        for f in SAMPLE_FRAMES:
            scene.frame_set(f)
            rows.append(read(obj))
        scene.frame_set(frame)
        return rows

    @staticmethod
    def hips_world(obj):
        return obj.matrix_world @ obj.pose.bones[obj.name + '_Hips'].head

    @staticmethod
    def limb_directions(obj, roles=('LeftUpperArm', 'LeftLowerArm', 'RightUpperArm', 'RightLowerArm', 'LeftUpperLeg',
                                    'LeftLowerLeg', 'RightUpperLeg', 'RightLowerLeg', 'Spine', 'Head')):
        """Each role's bone direction in armature space (the pose, independent of where the rig stands)."""
        return [(bone.tail - bone.head).normalized() for bone in (obj.pose.bones[obj.name + '_' + r] for r in roles)]

    @staticmethod
    def rotations(obj):
        """Every bone's own rotation but the Root's (which root-motion tools may take the travel into)."""
        return [bone.matrix_basis.to_quaternion() for bone in obj.pose.bones if not bone.name.endswith('_Root')]

    @staticmethod
    def root_rotation(obj):
        return obj.pose.bones[obj.name + '_Root'].matrix_basis.to_quaternion()

    @staticmethod
    def hips_rest(obj):
        return obj.matrix_world @ obj.pose.bones[obj.name + '_Hips'].bone.head_local

    @staticmethod
    def key_span(obj):
        """The first and last keyed frame over the object's action's curves."""
        frames = [k.co.x for bag_curve in Fixtures.action_curves(obj) for k in bag_curve.keyframe_points]
        return (min(frames), max(frames)) if frames else None

    @staticmethod
    def action_curves(owner):
        """The F-Curves of ``owner``'s assigned Action slot (an Object or a shape Key), not of other slots."""
        anim = owner.animation_data
        if anim is None or anim.action is None:
            return []
        slot = getattr(anim, 'action_slot', None)
        return [curve for layer in anim.action.layers for strip in layer.strips
                for bag in ([strip.channelbag(slot)] if slot is not None else []) if bag is not None
                for curve in bag.fcurves]

    # Shape keys -----------------------------------------------------------------------------------------------------
    def keyed(self, name, location, keys):
        """A box with a Basis and one key at rest (value 0) per (name, delta on the top four vertices or None)."""
        obj = self.box(name, location=location)
        obj.shape_key_add(name='Basis', from_mix=False)
        for key, delta in keys:
            block = obj.shape_key_add(name=key, from_mix=False)
            block.value = 0.0   # At rest: cleanup protects a key in use (nonzero value), by design.
            for index in (4, 5, 6, 7) if delta is not None else ():
                block.data[index].co = block.data[index].co + Vector(delta)
        self.settle()
        return obj

    @staticmethod
    def deltas(obj, name):
        keys = obj.data.shape_keys
        basis, block = keys.key_blocks['Basis'], keys.key_blocks[name]
        return [tuple(round(c, 5) for c in (p.co - b.co)) for p, b in zip(block.data, basis.data)]


def rotation_about(center, axis, angle):
    """A world-space rotation by ``angle`` about ``axis`` through ``center`` (a 4x4 matrix)."""
    return Matrix.Translation(center) @ Matrix.Rotation(angle, 4, axis) @ Matrix.Translation(-Vector(center))
