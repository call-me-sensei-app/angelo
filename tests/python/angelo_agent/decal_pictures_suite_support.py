# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decal pictures background suite's helpers (test_blender_decal_pictures.py, decal_pictures_suite_cases.py): its
pictures saved as files, a plate with UVs and a material, placement as the agent runs it, a clean file that keeps the
pictures. Imported after the suite has set its environment and registered the decal properties. Split from the suite
for the repo's 500 lines."""

import json
import os
from pathlib import Path

import bmesh
import bpy
import numpy as np

from angelo_agent import decal, decal_props
from decals_suite_support import mesh_object

OUT = Path(os.environ["ANGELO_QA_DIR"])
PICTURES = OUT / "pictures"


def _save(name, rgba, file_format, float_buffer=False):
    height, width = rgba.shape[:2]
    image = bpy.data.images.new("draw " + name, width, height, alpha=True, float_buffer=float_buffer)
    if float_buffer:
        image.colorspace_settings.name = "Linear Rec.709" if "Linear Rec.709" in [
            c.name for c in type(image.colorspace_settings).bl_rna.properties["name"].enum_items] else \
            image.colorspace_settings.name
    image.pixels.foreach_set(np.ascontiguousarray(rgba, dtype=np.float32).ravel())
    image.filepath_raw = str(PICTURES / name)
    image.file_format = file_format
    if file_format == 'PNG':
        image.alpha_mode = 'STRAIGHT'
    image.save()
    bpy.data.images.remove(image)


def _cancelled(call):
    try:
        return call() == {'CANCELLED'}
    except RuntimeError:   # A refusal reported as an error.
        return True


def _plate(name, size=1.0, colour=(0.05, 0.1, 0.6)):
    """A flat square ``size`` metres across facing +Z, its UVs the square, with a coloured material."""
    def build(bm):
        bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=1.0)
        half = max(abs(v.co.x) for v in bm.verts)
        bmesh.ops.scale(bm, vec=(size / 2 / half,) * 3, verts=bm.verts)
    plate = mesh_object(name, build)
    uv = plate.data.uv_layers.new(name="UVMap")
    for loop in plate.data.loops:
        co = plate.data.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = (co.x / size + 0.5, co.y / size + 0.5)
    material = bpy.data.materials.new(name + " Paint")
    material.use_nodes = True
    bsdf = material.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*colour, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.6
    plate.data.materials.append(material)
    return plate


def _place(host, **parameters):
    """``angelo.decal_place`` run as the agent runs it; (result, new decals, their stored checks)."""
    before = {obj.name for obj in bpy.data.objects}
    if "images" in parameters:
        parameters["images"] = [{"name": n} for n in parameters["images"]]
    with bpy.context.temp_override(active_object=host, object=host, selected_objects=[host]):
        try:
            result = bpy.ops.angelo.decal_place(**parameters)
        except RuntimeError as error:
            result = {"error": str(error)}
    bpy.context.view_layer.update()
    made = [obj for obj in bpy.data.objects if obj.name not in before]
    checks = [c for obj in made for c in json.loads(obj.angelo_decal.facts or "{}").get("checks", [])]
    return result, made, checks


def fresh_keep_images():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    decal.forget()
    decal_props.stale()


def _ids():
    return {name: {b.session_uid for b in getattr(bpy.data, name)} for name in ("objects", "meshes", "materials",
                                                                                 "images")}


def _DEFAULTS():
    from angelo_agent import decal_ops
    return decal_ops.PARAMETERS_DEFAULTS


def _save_to(folder, name, rgba):
    height, width = rgba.shape[:2]
    image = bpy.data.images.new("draw " + name, width, height, alpha=True)
    image.pixels.foreach_set(np.ascontiguousarray(rgba, dtype=np.float32).ravel())
    image.filepath_raw, image.file_format = str(folder / name), 'PNG'
    image.save()
    bpy.data.images.remove(image)
