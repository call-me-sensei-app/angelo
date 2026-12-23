# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real packed images, two overlapping-UV locks and a native scene-program round trip."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import time

import bpy
import numpy as np

from angelo_agent import hair_texture_ops as paint, native_programs, scene_queries, tool_specs
from program_qa_helpers import commit_fixture_job

OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(exist_ok=True, parents=True)
checks = []


def check(message, passed):
    assert passed, message
    checks.append(message)


def atlas(obj):
    tex = next(n for n in obj.active_material.node_tree.nodes if n.get(paint.TEXTURE))
    assert tex.image.packed_file
    return tex.image


def pixels(obj):
    image = atlas(obj)
    data = np.empty((image.size[1], image.size[0], 4), dtype=np.float32)
    image.pixels.foreach_get(data.ravel())
    return data


def two_locks():
    mesh = bpy.data.meshes.new("TwoLocks")
    mesh.from_pydata([(x + dx, 0, z) for x in (-1.2, 0.2)
                      for dx, z in ((0, 1), (1, 1), (0.7, -1), (0.25, -1))], [], [(0, 1, 2, 3), (4, 5, 6, 7)])
    uv = mesh.uv_layers.new(name="Original")
    for loop, value in zip(uv.uv, [(0, 0), (1, 0), (1, 1), (0, 1)] * 2):
        loop.vector = value
    obj = bpy.data.objects.new("TwoLocks", mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    mat = bpy.data.materials.new("Source shader")
    mesh.materials.append(mat)
    mesh.materials.append(bpy.data.materials.new("Outline ink"))
    obj.modifiers.new("Outline", "SOLIDIFY").material_offset = 1
    other = obj.copy()
    other.data = obj.data.copy()
    other.location.x = 4
    bpy.context.scene.collection.objects.link(other)
    bpy.context.view_layer.update()
    return obj, other


def prepare(window, canonical):
    approved = native_programs.precondition(window, "angelo_scene_program", canonical)
    job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
    for _ in range(4096):
        result = job.poll()
        if result.get("ready_to_commit") or result.get("final"):
            break
    assert result.get("ready_to_commit"), result
    return job


def staged_texture():
    # Test the real model-visible action, including an earlier operation's newly created mesh.
    window = bpy.context.window
    scene_queries.invalidate()
    canonical = tool_specs.validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [], "operations": [
            {"kind": "stylized_hair_wall", "target": None, "parameters": {
                "name": "StagedWall", "alias": "lock", "extrude_thickness": 0,
                "guide_points": [[[-1, 0, 1], [-0.1, 0, -1]], [[1, 0, 1], [0.1, 0, -1]]]}},
            {"kind": "stylized_hair_texture", "target": "$lock", "parameters": {
                "operation": "STROKE", "resolution": 256,
                "stroke": {"points": [[0.2, 0.5], [0.7, 0.4]], "color": [1, 0, 0, 1]}}},
        ]})
    job = prepare(window, canonical)
    check("no live object before commit", "StagedWall" not in bpy.context.scene.objects)
    commit_fixture_job(job)
    assert job.result.get("status") == "committed", job.result
    check("staged pixels committed", pixels(bpy.data.objects["StagedWall"])[224, 90, 0] > 0.95)

    scene_queries.invalidate()
    obs = scene_queries.execute(window, "angelo_scene_search", {"limit": 50})
    handle = next(item["object"] for item in obs["objects"] if item["name"] == "StagedWall")
    detail = scene_queries.execute(window, "angelo_scene_object", {"object": handle})
    image = atlas(bpy.data.objects["StagedWall"])
    assert detail["object_revision"], (detail.get("revision_limitations"), detail.get("uncertain_reason"),
                                       image.source, image.type, image.get(paint.TEXTURE), image.is_dirty,
                                       image.has_data, image.channels, image.alpha_mode)
    binding = {"handle": detail["object"], "revision": detail["object_revision"]}
    job = prepare(window, tool_specs.validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [binding], "operations": [
            {"kind": "stylized_hair_texture", "target": handle, "parameters": {"operation": "FLIP_LAST"}}]}))
    check("staged edit leaves original intact", pixels(bpy.context.scene.objects["StagedWall"])[224, 90, 0] > 0.95)
    commit_fixture_job(job)
    assert job.result.get("status") == "committed", job.result
    edited = pixels(bpy.context.scene.objects["StagedWall"])
    check("staged edit persists on existing material", edited[20, 90, 0] > 0.95 and not edited[224, 90].any())
    obj = bpy.context.scene.objects["StagedWall"]
    image = atlas(obj)
    scene_queries.invalidate()
    revision = scene_queries.object_revision(window, obj)
    mat = obj.active_material
    raw = mat[paint.STACK]
    mat[paint.STACK] = raw + " "
    check("revision includes editing history", scene_queries.object_revision(window, obj) != revision)
    mat[paint.STACK] = raw
    del image[paint.TEXTURE]
    check("ordinary textures remain guarded", "image_pixel_dependency" in scene_queries.execute(
        window, "angelo_scene_object", {"object": scene_queries.object_handle(obj)})["revision_limitations"])
    image[paint.TEXTURE] = True
    image.pixels[0] = 0.5
    image.update()
    changed = scene_queries.execute(window, "angelo_scene_object", {"object": scene_queries.object_handle(obj)})
    check("external pixel edits invalidate revision", changed["object_revision"] != revision)


def anime_cut():
    """An actual generated hairstyle has a scalp, capped volumes, and a pre-existing highlight shader."""
    window = bpy.context.window
    scene_queries.invalidate()
    job = prepare(window, tool_specs.validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [], "operations": [
            {"kind": "anime_character_base", "target": None, "parameters": {
                "name": "HairTestHead", "part": "HEAD_ONLY", "alias": "head"}},
            {"kind": "anime_hair_style", "target": "$head", "parameters": {
                "name": "LayeredCut", "back_style": "MEDIUM_LAYERED", "alias": "hair"}},
            {"kind": "stylized_hair_texture", "target": "$hair", "parameters": {
                "operation": "ADD", "layer": "Tint", "resolution": 512, "settings": {
                    "layer_type": "GRADIENT", "variation": 0.3, "opacity": 0.4}}},
            {"kind": "stylized_hair_texture", "target": "$hair", "parameters": {
                "operation": "STROKE", "stroke": {"strand": 2, "mode": "ROOT",
                                                  "points": [[0.3, 0.2], [0.8, 0.3]]}}},
        ]}))
    commit_fixture_job(job)
    assert job.result.get("status") == "committed", job.result
    obj = bpy.context.scene.objects["LayeredCut"]
    mat, stack, _, _, count = paint.layout(obj, 0)
    check("generated volume strands retain highlights", count > 8 and mat.get("angelo_hair_highlight")
          and len(stack["layers"]) == 2 and stack["layers"][1]["marks"][0]["strand"] == 2)
    check("generated cut preserves source UVs", len(obj.data.uv_layers) == 2 and
          obj.data.uv_layers.active.name == stack["source_uv"] and atlas(obj).size[0] == 512)


def main():
    assert bpy.app.background and "--factory-startup" in sys.argv
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.ed.undo_push(message="before texture")
    staged_texture()
    anime_cut()
    obj, other = two_locks()
    start = time.perf_counter()
    receipt = paint.apply_texture(obj, {"operation": "STROKE", "resolution": 1024, "stroke": {
        "points": [[0.18, 0.6], [0.55, 0.35], [0.93, 0.4]], "color": [1, 0, 0, 1]}})
    apply_ms = (time.perf_counter() - start) * 1000
    check("two strand atlas", receipt["strands"] == 2 and receipt["marks"] == 1)
    check("UV and outline intact", obj.data.uv_layers.active.name == "Original"
          and obj.data.uv_layers["Original"].active_render and obj.data.materials[1].name == "Outline ink")
    check("other user unchanged", paint.STACK not in other.active_material and len(other.data.uv_layers) == 1)
    check("original shader connected", any(n.type == "BSDF_PRINCIPLED" and n.outputs[0].is_linked
                                            for n in obj.active_material.node_tree.nodes))
    before = pixels(obj)
    check("fills to edge only on first strand", before[930, 2, 0] > 0.99 and not before[:, 512:].any()
          and not before[5].any())
    bpy.ops.ed.undo_push(message="red fill")
    paint.apply_texture(obj, {"operation": "ADD", "layer": "Brush", "settings": {"anchor": "Marks"}})
    paint.apply_texture(obj, {"operation": "STROKE", "layer": "Brush", "stroke": {
        "mode": "LINE", "radius": 0.1, "points": [[0.5, 0.1], [0.5, 0.9]], "color": [0, 0, 1, 1]}})
    after = pixels(obj)
    check("clipped paint", after[730, 256, 2] > 0.99 and not after[210, 256].any())
    bpy.ops.ed.undo_push(message="anchored blue")
    bpy.ops.ed.undo()
    obj = bpy.data.objects["TwoLocks"]
    check("undo restores packed pixels", np.array_equal(pixels(obj), before))
    bpy.ops.ed.redo()
    obj = bpy.data.objects["TwoLocks"]
    check("redo restores anchor", np.array_equal(pixels(obj), after))
    path = str(OUT / "painted.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    obj = bpy.data.objects["TwoLocks"]
    check("reload restores packed pixels", np.allclose(pixels(obj), after, atol=1 / 255))
    paint.apply_texture(obj, {"operation": "FLIP_LAST"})
    check("reload restores editable anchor", pixels(obj)[210, 256, 2] > 0.99)
    paint.apply_texture(obj, {"operation": "ADD", "layer": "Height", "resolution": 256,
                              "settings": {"layer_type": "GRADIENT", "axis": "HEIGHT",
                                           "color": [1, 0, 0, 1], "end_color": [0, 0, 1, 1]}})
    height = pixels(obj)
    check("height uses actual mesh Z", height[2, 32, 0] > 0.99 and height[-3, 182, 2] > 0.99)
    previous = (obj.active_material, len(bpy.data.images), len(bpy.data.materials))
    obj.data.uv_layers["Original"].uv[2].vector.x = 0.6
    try:
        paint.apply_texture(obj, {"operation": "FLIP_LAST"})
    except ValueError as error:
        assert "topology" in str(error), error
    else:
        raise AssertionError("accepted stale UV layout")
    check("stale layout refuses before mutation", previous == (obj.active_material, len(bpy.data.images),
                                                               len(bpy.data.materials)))
    (OUT / "hair-texture.json").write_text(json.dumps({"success": True, "checks": checks,
                                                        "apply_1024_ms": apply_ms}, indent=2))
    print("ANGELO_HAIR_TEXTURE_TEST_OK", checks)


main()
