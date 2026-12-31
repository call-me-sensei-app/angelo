# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for simulation inputs."""

import suite_isolation  # noqa: F401

import bmesh
import bpy
import numpy as np


class _LiveCtx:
    def __init__(self, scene, view_layer):
        self.scene = scene
        self.view_layer = view_layer
        self.objects = {o.name: o for o in scene.objects}
        self.aliases = {}
        self.extras = {}
        self.is_live_card = True
        self.track_id = None

    def resolve(self, ref):
        if ref is None:
            return None
        name = str(ref).replace("obj:", "")
        return self.scene.objects.get(name)

    def assert_staged(self, obj):
        if obj is None:
            raise AssertionError("Object missing")
        return obj

    def require_owned(self, blk):
        return blk

    def require_private(self, blk):
        return blk


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _make_grid_mesh(name, nx=6, ny=6, sx=0.5, sy=0.5, z=0.4, pin_row=False):
    bm = bmesh.new()
    verts = []
    for j in range(ny):
        for i in range(nx):
            x = -0.5 * sx + sx * (i / (nx - 1))
            y = -0.5 * sy + sy * (j / (ny - 1))
            verts.append(bm.verts.new((x, y, z)))
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for j in range(ny - 1):
        for i in range(nx - 1):
            v0 = verts[j * nx + i]
            v1 = verts[j * nx + i + 1]
            v2 = verts[(j + 1) * nx + i + 1]
            v3 = verts[(j + 1) * nx + i]
            for tri in ((v0, v1, v2), (v0, v2, v3)):
                f = bm.faces.new(tri)
                for lp in f.loops:
                    lp[uv_layer].uv = (lp.vert.co.x + 0.5, lp.vert.co.y + 0.5)
    me = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    if pin_row:
        vg = obj.vertex_groups.new(name="angelo_pin")
        vg.add(list(range(nx)), 1.0, "REPLACE")
    return obj


def _make_closed_box(name, size=0.2, loc=(0.0, 0.0, 0.0)):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _make_hair_curves(name, n_strands=8, pts_per=6):
    cd = bpy.data.hair_curves.new(name + "_Data")
    cd.add_curves([pts_per] * n_strands)
    coords = []
    for s in range(n_strands):
        x = -0.10 + 0.20 * (s / max(1, n_strands - 1))
        for k in range(pts_per):
            coords.extend([x, 0.0, 0.50 - 0.04 * k])
    cd.points.foreach_set("position", np.asarray(coords, dtype=np.float32))
    obj = bpy.data.objects.new(name, cd)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _count_mesh_islands(me):
    adj = [set() for _ in range(len(me.vertices))]
    for p in me.polygons:
        vs = list(p.vertices)
        for i in range(len(vs)):
            a, b = vs[i], vs[(i + 1) % len(vs)]
            adj[a].add(b)
            adj[b].add(a)
    seen = set()
    islands = 0
    for i in range(len(me.vertices)):
        if i in seen or not adj[i]:
            continue
        islands += 1
        stack = [i]
        seen.add(i)
        while stack:
            cur = stack.pop()
            for nb in adj[cur]:
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
    return islands
