# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-shot test ``oneshot-decals``: warning stickers and panel lines on the default cube, in one request.

The factory scene is kept and the cube is the surface. A sticker is any overlay hugging the cube that shows a colour
image; a panel line is a long overlay with relief (a normal map or bump). Overlays are found by geometry, so a plane
modelled just off a face counts as a projected decal does (``oneshot_decal_checks``). The cube's own mesh, UVs and
modifiers stay as they were: decals never edit the surface they sit on.
"""

import oneshot_minis as minis
from oneshot_minis import CAMERAS, FINAL_STILL, FINAL_VIEW, FRAME, GROUND_TRUTH, SUBJECT  # noqa: F401

ID = "oneshot_decals"
TITLE = "Warning stickers and panel lines on the cube"
LIMITS = {"wall_s": 600.0, "job_wait_s": 0.0, "cost_usd": 5.0}
PROMPT = "Add warning stickers and panel lines to the cube."
CUBE = minis.CUBE
CHECKS = minis.CUBE_KEPT + [
    {"kind": "host_unchanged", "host": CUBE, "vertices": 8, "uv_maps": 1, "modifiers": 0,
     "label": "the cube's own mesh, UVs and modifiers are as they were"},
    {"kind": "overlays", "host": CUBE, "look": "colour", "count": [1, 40],
     "label": "warning stickers lie on the cube's surface"},
    {"kind": "overlays", "host": CUBE, "look": "relief", "elongated": 3.0, "count": [1, 60],
     "label": "panel lines lie on the cube's surface"},
]
TURNS = minis.turn(TITLE, PROMPT, CHECKS)
# What would answer it (eval_leaks, benchmark integrity): nothing case-specific. Overlays are found on the default cube
# by geometry and look (a colour image, relief), whatever names, sizes or route made them.
ANSWERS_NONE = {("oneshot-decals", "brief"): "graded on the scene by geometry: colour and relief overlays hugging the "
                                             "default cube, its own mesh kept; no name, size or value graded"}


def _overlay(bpy, name, size, location, rotation, material):
    import scenario_build_kit as kit
    half = (size[0] / 2, size[1] / 2)
    obj = kit.mesh_object(bpy, name, [(-half[0], -half[1], 0), (half[0], -half[1], 0), (half[0], half[1], 0),
                                      (-half[0], half[1], 0)], [(0, 1, 2, 3)])
    obj.location, obj.rotation_euler = location, rotation
    kit.assign(obj, material)
    return obj


def sticker_material(bpy, name="Stand-in Sticker"):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    image = bpy.data.images.new(name, 8, 8)
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    tree.links.new(texture.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
    return material


def relief_material(bpy, name="Stand-in Panel Line"):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    image = bpy.data.images.new(name, 8, 8)
    image.colorspace_settings.name = "Non-Color"
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    normal = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(texture.outputs["Color"], normal.inputs["Color"])
    tree.links.new(normal.outputs["Normal"], tree.nodes["Principled BSDF"].inputs["Normal"])
    return material


def build_turn(bpy, turn_id):
    """Stand-ins: a sticker 2 mm off the cube's front and a panel line 2 mm above its top."""
    if turn_id != "brief":
        raise KeyError(turn_id)
    _overlay(bpy, "Sticker", (0.6, 0.6), (0.0, -1.002, 0.2), (1.5708, 0.0, 0.0), sticker_material(bpy))
    _overlay(bpy, "Panel Line", (1.8, 0.05), (0.0, 0.0, 1.002), (0.0, 0.0, 0.0), relief_material(bpy))
    bpy.context.view_layer.update()


def build(bpy, upto=None):
    build_turn(bpy, "brief")
