# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Probe every corpus FBX in a background Angelo: what each importer makes of it, and what survives an engine
export and a re-import. Writes one JSON object per file (JSON Lines). Measures; changes nothing outside Blender.

    angelo -b --factory-startup --python probe_corpus.py -- CORPUS_DIR OUT.jsonl [--only NAME...]

Per file:
* ``import``: for the C++ importer (``wm.fbx_import``, File > Import) and the Python one (``import_scene.fbx``):
  result, time, objects by kind, bones, leaf bones, how well bones point at their children, meshes (custom normals,
  sharp edges, UV maps, shape keys, colours), materials and images (missing files), actions and frame ranges, the
  world box.
* ``round_trip``: from the C++ import, Angelo's engine export (``engine_export.export``) for Unity, Unreal and
  Godot as FBX: the preset, the preflight findings and the read-back comparison's findings, with times.
"""

import json
import math
import os
import sys
import tempfile
import time
import traceback

import bpy
from mathutils import Vector

ENGINES = ("UNITY", "UNREAL", "GODOT")


def clear():
    for name in ("objects", "meshes", "armatures", "materials", "images", "actions", "cameras", "lights", "curves",
                 "node_groups", "textures", "collections"):
        items = list(getattr(bpy.data, name))
        if items:
            bpy.data.batch_remove(items)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 250
    bpy.context.scene.frame_set(1)


def ensure_python_importer():
    if not hasattr(bpy.types, "IMPORT_SCENE_OT_fbx"):
        import addon_utils
        addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)


def run_import(path, which):
    clear()
    started = time.perf_counter()
    try:
        if which == "cpp":
            result = bpy.ops.wm.fbx_import(filepath=path)
        else:
            ensure_python_importer()
            result = bpy.ops.import_scene.fbx(filepath=path)
        ok = "FINISHED" in result
        error = None if ok else "cancelled"
    except Exception as exc:  # noqa: BLE001 - a failed import is a result
        ok, error = False, "%s: %s" % (type(exc).__name__, str(exc).strip().splitlines()[-1][:200] if str(exc) else "")
    return ok, error, round((time.perf_counter() - started) * 1000.0, 1)


def world_box(objects):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for obj in objects:
        if obj.type not in {"MESH", "CURVE", "SURFACE", "FONT"}:
            continue
        ev = obj.evaluated_get(depsgraph)
        for corner in ev.bound_box:
            p = ev.matrix_world @ Vector(corner)
            for i in range(3):
                lo[i], hi[i] = min(lo[i], p[i]), max(hi[i], p[i])
    return None if lo[0] == math.inf else [[round(v, 5) for v in lo], [round(v, 5) for v in hi]]


def bone_pointing(arm):
    """(bones with children elsewhere, how many point within 25 degrees of their children's mean head)."""
    total = good = 0
    for bone in arm.data.bones:
        heads = [child.head_local for child in bone.children if (child.head_local - bone.head_local).length > 1e-6]
        if not heads:
            continue
        target = sum(heads, Vector()) / len(heads) - bone.head_local
        axis = bone.tail_local - bone.head_local
        if target.length < 1e-6 or axis.length < 1e-9:
            continue
        total += 1
        good += axis.normalized().dot(target.normalized()) > math.cos(math.radians(25))
    return total, good


def import_facts():
    objects = list(bpy.context.scene.objects)
    kinds = {}
    for obj in objects:
        kinds[obj.type] = kinds.get(obj.type, 0) + 1
    out = {"kinds": kinds, "box": world_box(objects), "armatures": [], "meshes": [], "actions": [],
           "materials": len(bpy.data.materials),
           "images": len(bpy.data.images),
           "images_missing": sorted(img.name for img in bpy.data.images if img.source == "FILE" and not img.packed_file
                                    and not os.path.isfile(bpy.path.abspath(img.filepath)))[:8]}
    for obj in objects:
        if obj.type == "ARMATURE":
            total, good = bone_pointing(obj)
            out["armatures"].append({
                "name": obj.name, "bones": len(obj.data.bones),
                "leaf_end": sum(1 for b in obj.data.bones if b.name.endswith("_end") or b.name.endswith("_End")),
                "scale": [round(v, 4) for v in obj.matrix_world.to_scale()],
                "rotation_deg": [round(math.degrees(v), 1) for v in obj.matrix_world.to_euler()],
                "pointing": [good, total], "action": obj.animation_data.action.name
                if obj.animation_data and obj.animation_data.action else None})
        elif obj.type == "MESH":
            me = obj.data
            out["meshes"].append({
                "name": obj.name, "verts": len(me.vertices), "faces": len(me.polygons),
                "custom_normals": me.has_custom_normals,
                "sharp_edges": int(sum(d.value for d in me.attributes["sharp_edge"].data))
                if "sharp_edge" in me.attributes else 0,
                "sharp_faces": int(sum(d.value for d in me.attributes["sharp_face"].data))
                if "sharp_face" in me.attributes else 0,
                "uv_maps": len(me.uv_layers), "colors": len(me.color_attributes),
                "shape_keys": len(me.shape_keys.key_blocks) - 1 if me.shape_keys else 0,
                "materials": len(me.materials), "skinned": any(m.type == "ARMATURE" for m in obj.modifiers)})
    for action in bpy.data.actions:
        out["actions"].append({"name": action.name, "range": [round(v, 2) for v in action.frame_range],
                               "users": action.users})
    out["scene_range"] = [bpy.context.scene.frame_start, bpy.context.scene.frame_end]
    return out


# --- Round trip --------------------------------------------------------------------------------------------------

def round_trip(path, folder):
    """Each engine's FBX export of the scene File > Import makes, through Angelo's engine export (preset, preflight,
    write, read-back comparison)."""
    from angelo_agent import engine_export
    out = {}
    ok, error, _ms = run_import(path, "cpp")
    if not ok:
        return {"skipped": "C++ import failed: %s" % error}
    blend = os.path.join(folder, "source.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend, copy=True)
    for engine in ENGINES:
        bpy.ops.wm.open_mainfile(filepath=blend)
        target = os.path.join(folder, "%s.fbx" % engine.lower())
        try:
            report = engine_export.export(None, target, {"target": engine, "format": "FBX"})
        except Exception as exc:  # noqa: BLE001
            out[engine] = {"export_failed": "%s: %s" % (type(exc).__name__, str(exc)[:200]),
                           "trace": traceback.format_exc()[-600:]}
            continue
        out[engine] = {"verdict": report["verdict"], "export_ms": report["export_ms"],
                       "readback_ms": report["readback"]["ms"], "importer": report["readback"]["importer"],
                       "bytes": report["bytes"], "preset": report["preset"],
                       "preflight": [{"code": f["code"], "severity": f["severity"], "subject": f["subject"],
                                      "found": f["facts"]["found"]} for f in report["preflight"]["findings"]],
                       "readback": [{"code": f["code"], "severity": f["severity"], "subject": f["subject"],
                                     "message": f["message"][:160]} for f in report["readback"]["findings"]]}
    return out


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    corpus, out_path = argv[0], argv[1]
    only = argv[argv.index("--only") + 1:] if "--only" in argv else None
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    names = sorted(n for n in os.listdir(corpus) if n.lower().endswith(".fbx") and not n.startswith("."))
    if only:
        names = [n for n in names if any(o in n for o in only)]
    with open(out_path, "w", encoding="utf-8") as handle:
        for name in names:
            path = os.path.join(corpus, name)
            row = {"file": name, "bytes": os.path.getsize(path), "import": {}}
            for which in ("cpp", "python"):
                try:
                    ok, error, ms = run_import(path, which)
                    row["import"][which] = {"ok": ok, "error": error, "ms": ms}
                    if ok:
                        row["import"][which].update(import_facts())
                except Exception:  # noqa: BLE001
                    row["import"][which] = {"ok": False, "error": traceback.format_exc()[-300:]}
            with tempfile.TemporaryDirectory() as folder:
                try:
                    row["round_trip"] = round_trip(path, folder)
                except Exception:  # noqa: BLE001
                    row["round_trip"] = {"error": traceback.format_exc()[-400:]}
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            print("probed", name, flush=True)
            bpy.ops.wm.read_homefile(use_empty=True)


main()
