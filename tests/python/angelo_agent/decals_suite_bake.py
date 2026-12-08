# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decals background suite's bake part (test_blender_decals.py): bake-down's images and unbake, and that a bake
leaves the scene's render engine and samples as they were, whether it finishes, is cancelled or is refused (break-it
M2, 2026-11-27: a refused bake once left an EEVEE scene on Cycles at 4 samples, with no Undo step)."""

import time

import bmesh
import bpy
import numpy as np

from angelo_agent import decal_bake, decal_spec
from decals_suite_support import check, fresh, mesh_object, place, report


def bake_down():
    fresh()
    plane = mesh_object("Hull", lambda bm: bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=1.0))
    plane.data.uv_layers.new(name="UVMap")
    # create_grid gives no UVs: a plain planar map, U = x + 0.5, V = y + 0.5.
    uv = plane.data.uv_layers["UVMap"]
    for loop in plane.data.loops:
        co = plane.data.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = (co.x + 0.5, co.y + 0.5)
    material = bpy.data.materials.new("Blue")
    material.use_nodes = True
    bsdf = material.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.05, 0.1, 0.6, 1)
    bsdf.inputs["Roughness"].default_value = 0.6
    plane.data.materials.append(material)
    bpy.context.view_layer.update()
    sticker = place(plane, decal="no_entry", size=[0.4, 0.4], offset=[-0.2, 0.0], finish="OWN")[0]
    relief = place(plane, decal="vent", size=[0.4, 0.2], offset=[0.25, 0.25])[0]
    start = time.perf_counter()
    facts = decal_bake.bake(bpy.context, plane, 512)
    report["observed"]["bake_512_s"] = round(time.perf_counter() - start, 2)
    base = bpy.data.images[facts["images"][0]]
    pixels = np.array(base.pixels[:]).reshape(512, 512, 4)
    column = int((0.5 - 0.2) * 512)                # The sticker's centre: its white bar, inside a red disc.
    bar, disc = pixels[256, column], pixels[int((0.5 + 0.13) * 512), column]
    beside = pixels[60, 460]                       # Bare host: its blue, sRGB.
    check("bake_has_the_sticker", bar[:3].min() > 0.8 and disc[0] > 0.5 and disc[1] < 0.3 and disc[2] < 0.3,
          bar=bar.tolist(), disc=disc.tolist())
    check("bake_keeps_the_host_colour", abs(beside[2] - 0.8) < 0.08 and beside[0] < 0.3, beside=beside.tolist())
    normal = np.array(bpy.data.images[facts["images"][2]].pixels[:]).reshape(512, 512, 4)
    vent_area = normal[int(0.75 * 512) - 30:int(0.75 * 512) + 30, int(0.75 * 512) - 80:int(0.75 * 512) + 80, :2]
    check("bake_has_the_relief", np.abs(vent_area - 0.5).max() > 0.1 and np.abs(normal[60, 60, :2] - 0.5).max() < 0.02)
    check("bake_hides_decals_and_swaps_material", sticker.hide_render and relief.hide_get() and
          all(slot.material.name == facts["material"] for slot in plane.material_slots))
    decal_bake.unbake(plane)
    check("unbake_restores", plane.material_slots[0].material == material and not sticker.hide_render)


def _uv_plane(name):
    plane = mesh_object(name, lambda bm: bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=1.0))
    uv = plane.data.uv_layers.new(name="UVMap")
    for loop in plane.data.loops:
        co = plane.data.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = (co.x + 0.5, co.y + 0.5)
    return plane


def bake_leaves_the_scene_as_it_was():
    """Started from Workbench at 37 samples (neither is the bake's own), the engine and samples are the person's
    again after a refused bake (a host with UVs and no material), a cancelled one and a finished one."""
    scene = bpy.context.scene
    scene.render.engine, scene.cycles.samples = 'BLENDER_WORKBENCH', 37

    def unchanged():
        return scene.render.engine == 'BLENDER_WORKBENCH' and scene.cycles.samples == 37
    fresh()
    bare = _uv_plane("Bare")   # A UV map and no material: the bake has nothing to write into.
    place(bare, decal="vent", size=[0.4, 0.2])
    try:
        decal_bake.bake(bpy.context, bare, 512)
        refused = None
    except decal_spec.Refused as error:
        refused = str(error)
    check("a_refused_bake_changes_nothing", refused is not None and unchanged(), refused=refused,
          engine=scene.render.engine, samples=scene.cycles.samples)
    fresh()
    hull = _uv_plane("Hull")
    hull.data.materials.append(bpy.data.materials.new("Paint"))
    place(hull, decal="vent", size=[0.4, 0.2])
    steps = decal_bake.bake_steps(bpy.context, hull, 512)
    next(steps)
    next(steps)   # One Cycles bake done: the scene held Cycles only during it (2.2.0 audit), never between steps.
    during = scene.render.engine
    steps.close()   # Cancel.
    check("a_cancelled_bake_puts_the_scene_back", during == 'BLENDER_WORKBENCH' and unchanged()
          and not any(slot.material.name.startswith(decal_bake.PREFIX) for slot in hull.material_slots),
          during=during, engine=scene.render.engine, samples=scene.cycles.samples)
    decal_bake.bake(bpy.context, hull, 512)
    check("a_finished_bake_puts_the_scene_back", unchanged(), engine=scene.render.engine,
          samples=scene.cycles.samples)
