# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The native FBX importer's bone orientation changes how bones point, never what anything looks like: for every
corpus file with an armature, import it with ``bone_orientation`` NODE and CHILDREN and compare, at five points of
the clips' range, the evaluated (skinned, posed) world position of every mesh vertex, every posed bone's head and
every object's origin (objects parented to bones included). Writes one JSON object per file.

    angelo -b --factory-startup --python check_bone_orientation.py -- CORPUS_DIR OUT.jsonl
"""

import json
import math
import os
import sys

import bpy

FRAMES = 5
VERTEX_SAMPLE = 20000


def clear():
    for name in ("objects", "meshes", "armatures", "materials", "images", "actions", "cameras", "lights", "curves",
                 "collections"):
        items = list(getattr(bpy.data, name))
        if items:
            bpy.data.batch_remove(items)


def frames():
    ranges = [a.frame_range for a in bpy.data.actions]
    if not ranges:
        return [1.0]
    low, high = min(r[0] for r in ranges), max(r[1] for r in ranges)
    return [low + (high - low) * i / (FRAMES - 1) for i in range(FRAMES)]


def state(at):
    """{frame: {object: [positions...]}} of meshes (evaluated vertices), bones (pose heads) and object origins."""
    scene = bpy.context.scene
    out = {}
    for frame in at:
        scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
        depsgraph = bpy.context.evaluated_depsgraph_get()
        here = {}
        for obj in scene.objects:
            here["@" + obj.name] = [list(obj.matrix_world.translation)]
            if obj.type == "MESH":
                ev = obj.evaluated_get(depsgraph)
                mesh = ev.to_mesh()
                step = max(1, len(mesh.vertices) // VERTEX_SAMPLE)
                here[obj.name] = [list(obj.matrix_world @ mesh.vertices[i].co) for i in range(0, len(mesh.vertices), step)]
                ev.to_mesh_clear()
            elif obj.type == "ARMATURE":
                here[obj.name] = [list(obj.matrix_world @ pb.head) for pb in obj.pose.bones]
        out[str(round(frame, 3))] = here
    return out


def largest_gap(a, b):
    worst, where = 0.0, None
    for frame, objs in a.items():
        for name, points in objs.items():
            other = b.get(frame, {}).get(name)
            if other is None or len(other) != len(points):
                return math.inf, (frame, name, "missing")
            for p, q in zip(points, other):
                gap = math.dist(p, q)
                if gap > worst:
                    worst, where = gap, (frame, name)
    return worst, where


def size():
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for obj in bpy.context.scene.objects:
        p = obj.matrix_world.translation
        for i in range(3):
            lo[i], hi[i] = min(lo[i], p[i]), max(hi[i], p[i])
    return max(max(h - l for l, h in zip(lo, hi)), 1e-3) if lo[0] != math.inf else 1.0


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    corpus, out_path = argv[0], argv[1]
    with open(out_path, "w", encoding="utf-8") as handle:
        for name in sorted(n for n in os.listdir(corpus) if n.lower().endswith(".fbx") and not n.startswith(".")):
            path = os.path.join(corpus, name)
            clear()
            bpy.ops.wm.fbx_import(filepath=path, bone_orientation="NODE")
            if not any(obj.type == "ARMATURE" for obj in bpy.context.scene.objects):
                continue
            at = frames()
            node, extent = state(at), size()
            turned_bones = 0
            clear()
            bpy.ops.wm.fbx_import(filepath=path, bone_orientation="CHILDREN")
            children = state(at)
            for obj in bpy.context.scene.objects:
                if obj.type == "ARMATURE":
                    turned_bones += len(obj.data.bones)
            gap, where = largest_gap(node, children)
            row = {"file": name, "frames": len(at), "extent": round(extent, 4), "largest_gap": gap,
                   "relative": gap / extent if extent else gap, "where": where, "bones": turned_bones}
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            print("checked", name, gap, flush=True)


main()
