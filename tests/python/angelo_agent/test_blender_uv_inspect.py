# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV inspection (doc/angelo/uv_inspect.rst) in the compiled app, without a window.

Generic meshes whose problems are known by construction, never a production asset: an unwrapped grid (clean), quads
of two objects overlapping (checked together), a duplicated object (a stack, not an overlap), a mirrored quad
(flipped), quads outside the 0 to 1 square or in tile 1002 (bounds against the allowed tiles), two islands a known
distance apart (too close at some mip levels and not at others), other object types beside a mesh (skipped: results
identical to the mesh alone), hidden faces, an object in Edit Mode read from its
edit mesh, Select Inspected in Edit Mode, the editor's settings and their defaults, and the analysis time on a
dense grid (observed, not checked). Report: ``results.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

assert bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-uv-inspect"))
OUT.mkdir(parents=True, exist_ok=True)
report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}
checks, observed = report["checks"], report["observed"]

from bpy_extras import uv_inspect  # noqa: E402


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        observed[name] = detail


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def quads(name, rects):
    """An object whose faces are separate quads (each its own island) with the given UV rectangles."""
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")
    for index, (x0, y0, x1, y1) in enumerate(rects):
        verts = [bm.verts.new((index * 2.0 + dx, dy, 0.0)) for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))]
        face = bm.faces.new(verts)
        for loop, co in zip(face.loops, ((x0, y0), (x1, y0), (x1, y1), (x0, y1))):
            loop[uv].uv = co
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def grid(name, size, scale=0.98):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")   # Before the grid: calc_uvs fills an existing layer only.
    bmesh.ops.create_grid(bm, x_segments=size, y_segments=size, size=1.0, calc_uvs=True)
    for face in bm.faces:
        for loop in face.loops:
            loop[uv].uv = loop[uv].uv * scale + Vector((0.01, 0.01))
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def problems(result):
    return {key: (result[key]["faces"], result[key]["islands"]) for key in ("overlap", "padding", "flipped",
                                                                           "out_of_bounds")}


def clean_grid():
    reset()
    obj = grid("Grid", 8)
    spread = {tuple(round(c, 4) for c in loop.uv) for loop in obj.data.uv_layers.active.data}
    check("fixture_grid_has_uvs", len(spread) == 9 * 9, len(spread))
    result = uv_inspect.inspect([obj])
    check("clean_grid_one_island", result["islands"] == 1, result)
    check("clean_grid_no_problem", set(problems(result).values()) == {(0, 0)}, problems(result))
    check("clean_grid_faces", result["faces"] == len(obj.data.polygons))
    check("gap_px_is_the_mips_rule", result["gap_px"] == 32)


def overlap_across_objects():
    reset()
    first = quads("First", [(0.1, 0.1, 0.4, 0.4)])
    second = quads("Second", [(0.3, 0.3, 0.6, 0.6), (0.7, 0.7, 0.9, 0.9)])
    alone = uv_inspect.inspect([first])
    together = uv_inspect.inspect([first, second], face_limit=10)
    check("overlap_needs_both_objects", problems(alone)["overlap"] == (0, 0), problems(alone))
    check("overlap_across_objects", problems(together)["overlap"] == (2, 2), problems(together))
    by_name = {entry["name"]: entry for entry in together["objects"]}
    check("overlap_face_lists", by_name["First"]["overlap"] == [0] and by_name["Second"]["overlap"] == [0],
          together["objects"])


def stack_is_not_overlap():
    reset()
    obj = grid("Part", 3, scale=0.3)
    copy = obj.copy()
    copy.data = obj.data.copy()
    bpy.context.scene.collection.objects.link(copy)
    result = uv_inspect.inspect([obj, copy])
    check("stack_counted", result["stacked_islands"] == 2, result)
    check("stack_not_overlap", problems(result)["overlap"] == (0, 0), problems(result))
    check("stack_not_padding", problems(result)["padding"] == (0, 0), problems(result))
    # Shifted a little, the copy overlaps.
    for loop in copy.data.uv_layers.active.data:
        loop.uv = (loop.uv[0] + 0.05, loop.uv[1])
    shifted = uv_inspect.inspect([obj, copy])
    check("shifted_copy_overlaps", shifted["stacked_islands"] == 0 and shifted["overlap"]["islands"] == 2,
          problems(shifted))


def other_object_types_are_skipped():
    """A mesh alone and the same mesh with a camera, a light, an empty and a curve, in either order: identical results
    (no other type counted as a mesh without the UV map or listed). A mesh without the map still counts."""
    reset()
    obj = quads("Mesh", [(0.1, 0.1, 0.4, 0.4), (0.3, 0.3, 0.6, 0.6)])
    others = [bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera")),
              bpy.data.objects.new("Light", bpy.data.lights.new("Light", "POINT")),
              bpy.data.objects.new("Empty", None),
              bpy.data.objects.new("Curve", bpy.data.curves.new("Curve", "CURVE"))]
    for other in others:
        bpy.context.scene.collection.objects.link(other)

    def same(result):
        return {key: value for key, value in result.items() if key != "milliseconds"}

    alone = same(uv_inspect.inspect([obj], face_limit=10))
    mixed = same(uv_inspect.inspect(others[:2] + [obj] + others[2:], face_limit=10))
    scene = same(uv_inspect.inspect(bpy.context.scene.objects, face_limit=10))
    check("fixture_mesh_overlaps", alone["overlap"] == {"faces": 2, "islands": 2}, alone)
    check("other_types_change_nothing", mixed == alone, {"alone": alone, "mixed": mixed})
    check("scene_objects_change_nothing", scene == alone, scene)
    check("other_types_never_listed", [entry["name"] for entry in mixed["objects"]] == ["Mesh"], mixed["objects"])
    bare = bpy.data.objects.new("Bare", bpy.data.meshes.new("Bare"))
    bpy.context.scene.collection.objects.link(bare)
    missing = uv_inspect.inspect([obj, bare] + others, face_limit=10)
    check("a_mesh_without_the_map_still_counts", missing["objects_without_uv_map"] == 1
          and [entry["name"] for entry in missing["objects"]] == ["Mesh", "Bare"], missing)


def flipped_and_bounds():
    reset()
    obj = quads("Faces", [(0.1, 0.1, 0.2, 0.2),       # fine
                          (0.4, 0.1, 0.3, 0.2),       # mirrored in u
                          (0.9, 0.5, 1.1, 0.6),       # across the 1001/1002 border
                          (1.2, 0.2, 1.4, 0.4),       # in tile 1002
                          (-0.3, 0.2, -0.1, 0.4)])    # left of 1001
    result = uv_inspect.inspect([obj], mips=-1, face_limit=10)
    faces = result["objects"][0]
    check("flipped_face", faces["flipped"] == [1], faces)
    check("bounds_without_udim", faces["out_of_bounds"] == [2, 3, 4], faces)
    udim = uv_inspect.inspect([obj], mips=-1, tiles=[1001, 1002], face_limit=10)
    check("bounds_with_udim", udim["objects"][0]["out_of_bounds"] == [2, 4], udim["objects"][0])
    check("no_padding_check_with_mips_minus_one", result["gap_px"] == 0 and result["padding"]["faces"] == 0)


def padding_by_mips():
    reset()
    obj = quads("Pair", [(0.1, 0.1, 0.3, 0.3), (0.32, 0.1, 0.5, 0.3)])   # 0.02 apart: 20.48 px at 1024.
    near = uv_inspect.inspect([obj], texture_size=1024, mips=4)   # 32 px gap
    far = uv_inspect.inspect([obj], texture_size=1024, mips=3)    # 16 px gap
    check("too_close_at_4_mips", near["padding"] == {"faces": 2, "islands": 2}, near)
    check("enough_at_3_mips", far["padding"] == {"faces": 0, "islands": 0}, far)
    bigger = uv_inspect.inspect([obj], texture_size=4096, mips=4)   # 32 px at 4096 = 0.0078
    check("enough_at_4096", bigger["padding"]["faces"] == 0, bigger)


def hidden_faces():
    reset()
    obj = quads("Hidden", [(0.1, 0.1, 0.4, 0.4), (0.3, 0.3, 0.6, 0.6)])
    obj.data.polygons[1].hide = True
    with_hidden = uv_inspect.inspect([obj], mips=-1)
    without = uv_inspect.inspect([obj], mips=-1, include_hidden=False)
    check("hidden_included_by_default", with_hidden["overlap"]["faces"] == 2, with_hidden)
    check("hidden_left_out_on_request", without["faces"] == 1 and without["overlap"]["faces"] == 0, without)


def edit_mode_reads_the_edit_mesh_and_selects():
    reset()
    obj = quads("Edit", [(0.1, 0.1, 0.3, 0.3), (0.5, 0.5, 0.7, 0.7), (0.8, 0.1, 0.9, 0.2)])
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(obj.data)
    uv = bm.loops.layers.uv.active
    bm.faces.ensure_lookup_table()
    for loop in bm.faces[1].loops:   # Move face 1 onto face 0, in the edit mesh only.
        loop[uv].uv = (loop[uv].uv[0] - 0.35, loop[uv].uv[1] - 0.35)
    bmesh.update_edit_mesh(obj.data)
    result = uv_inspect.inspect([obj], mips=-1, face_limit=10)
    check("edit_mesh_read", result["objects"][0]["overlap"] == [0, 1], result["objects"][0])

    scene = bpy.context.scene
    scene.tool_settings.use_uv_select_sync = True
    bpy.ops.mesh.select_all(action='DESELECT')
    outcome = bpy.ops.uv.inspect_select(type={'OVERLAP'}, texture_size=1024, mips=4)
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    selected = [face.index for face in bm.faces if face.select]
    check("select_inspected_overlap", outcome == {'FINISHED'} and selected == [0, 1], selected)
    bpy.ops.mesh.select_all(action='DESELECT')
    bpy.ops.uv.inspect_select(type={'BOUNDS', 'FLIPPED'})
    bm = bmesh.from_edit_mesh(obj.data)
    check("select_inspected_nothing_when_clean", not any(face.select for face in bm.faces))
    bpy.ops.object.mode_set(mode='OBJECT')


def editor_settings_and_defaults():
    reset()
    spaces = [area.spaces.active for screen in bpy.data.screens for area in screen.areas
              if area.type == 'IMAGE_EDITOR']
    if not spaces:
        screen = bpy.data.screens[0]
        area = screen.areas[0]
        area.type = 'IMAGE_EDITOR'
        spaces = [area.spaces.active]
    uvedit = spaces[0].uv_editor
    check("defaults", (uvedit.show_inspect, uvedit.inspect_overlap, uvedit.inspect_padding, uvedit.inspect_flipped,
                       uvedit.inspect_bounds, uvedit.inspect_texture_size, uvedit.inspect_mips,
                       round(uvedit.inspect_opacity, 3)) == (False, True, True, True, True, 1024, 4, 0.6),
          [uvedit.show_inspect, uvedit.inspect_texture_size, uvedit.inspect_mips, uvedit.inspect_opacity])
    check("counts_zero_before_drawing", uvedit.inspect_overlap_faces == 0 and not uvedit.inspect_is_current)
    uvedit.show_inspect = True
    uvedit.inspect_texture_size = 2048
    uvedit.inspect_mips = 2
    check("settings_write", (uvedit.show_inspect, uvedit.inspect_texture_size, uvedit.inspect_mips)
          == (True, 2048, 2))


def timings():
    reset()
    obj = grid("Dense", 512)
    samples = []
    for _ in range(3):
        started = time.perf_counter()
        result = uv_inspect.inspect([obj])
        samples.append(time.perf_counter() - started)
    observed["dense_grid"] = {"faces": result["faces"], "best_ms": round(1000 * min(samples), 1),
                              "reported_ms": round(result["milliseconds"], 1)}
    check("dense_grid_clean", result["islands"] == 1 and result["overlap"]["faces"] == 0, result)


try:
    for case in (clean_grid, overlap_across_objects, other_object_types_are_skipped, stack_is_not_overlap,
                 flipped_and_bounds, padding_by_mips,
                 hidden_faces, edit_mode_reads_the_edit_mesh_and_selects, editor_settings_and_defaults, timings):
        try:
            case()
        except Exception:
            checks[case.__name__ + "_ran"] = False
            observed[case.__name__ + "_error"] = traceback.format_exc()
    report["success"] = bool(checks) and all(checks.values())
except Exception:
    report["error"] = traceback.format_exc()
(OUT / "results.json").write_text(json.dumps(report, indent=2))
print("ANGELO_UV_INSPECT", json.dumps({"success": report["success"],
                                        "failed": [k for k, v in checks.items() if not v]}), flush=True)
