# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scenes and measurements shared by test_blender_sky_light (Cycles) and test_blender_sky_light_eevee (EEVEE against
Cycles): a grey ground with a pole, cards near and far, a mirror-like plate, a sphere; renders read back as linear
EXR pixels (rows bottom-up, as Blender stores them). Built from primitives in code: no file is loaded."""

import json
import math
import os
import tempfile
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-sky-light"))
OUT.mkdir(parents=True, exist_ok=True)


class Report:
    def __init__(self, name):
        self.name = name
        self.data = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}

    def check(self, name, passed, detail=""):
        self.data["checks"][name] = bool(passed)
        self.data["details"][name] = detail

    def fact(self, name, value):
        self.data["facts"][name] = value

    def finish(self):
        failed = [name for name, passed in self.data["checks"].items() if not passed]
        self.data.update(failed_checks=failed, success=bool(self.data["checks"]) and not failed)
        (OUT / self.name).write_text(json.dumps(self.data, indent=1, default=float), encoding="utf-8")
        return self.data["success"]


def empty_scene(engine="CYCLES", size=(96, 96), samples=32):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES" if engine == "CYCLES" else "BLENDER_EEVEE"
    if engine == "CYCLES":
        scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", samples, False
        scene.cycles.seed = 1
    else:
        scene.eevee.taa_render_samples = samples
    scene.render.resolution_x, scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "Standard"
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    scene.world = world
    return scene


def material(name, colour=(0.5, 0.5, 0.5), roughness=1.0, metallic=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = tuple(colour) + (1.0,)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Specular IOR Level" in bsdf.inputs and roughness >= 1.0:
        bsdf.inputs["Specular IOR Level"].default_value = 0.0   # A pure diffuse card measures irradiance.
    return mat


def mesh_object(scene, name, verts, faces, mat):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.data.materials.append(mat)
    scene.collection.objects.link(obj)
    return obj


def plane(scene, name, size, mat, z=0.0, centre=(0.0, 0.0)):
    h = size / 2.0
    cx, cy = centre
    corners = [(cx - h, cy - h, z), (cx + h, cy - h, z), (cx + h, cy + h, z), (cx - h, cy + h, z)]
    return mesh_object(scene, name, corners, [(0, 1, 2, 3)], mat)


def box(scene, name, low, high, mat):
    (x0, y0, z0), (x1, y1, z1) = low, high
    verts = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return mesh_object(scene, name, verts, faces, mat)


def sphere(scene, name, radius, mat, centre=(0.0, 0.0, 0.0), segments=48, rings=24):
    verts, faces = [], []
    for ring in range(rings + 1):
        theta = math.pi * ring / rings
        for seg in range(segments):
            phi = 2 * math.pi * seg / segments
            verts.append((centre[0] + radius * math.sin(theta) * math.cos(phi),
                          centre[1] + radius * math.sin(theta) * math.sin(phi), centre[2] + radius * math.cos(theta)))
    for ring in range(rings):
        for seg in range(segments):
            a, b = ring * segments + seg, ring * segments + (seg + 1) % segments
            faces.append((a, b, b + segments, a + segments))
    obj = mesh_object(scene, name, verts, faces, mat)
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


def camera(scene, location, target, lens=50.0, ortho=None):
    data = bpy.data.cameras.new("Camera")
    if ortho:
        data.type, data.ortho_scale = "ORTHO", ortho
    data.lens, data.clip_end = lens, 5000.0
    obj = bpy.data.objects.new("Camera", data)
    scene.collection.objects.link(obj)
    obj.location = location
    obj.rotation_euler = (Vector(target) - Vector(location)).to_track_quat("-Z", "Y").to_euler()
    scene.camera = obj
    bpy.context.view_layer.update()   # Its world matrix, for projecting points (objects made by data have none).
    return obj


def render(scene, name):
    path = str(OUT / ("%s.exr" % name))
    scene.render.filepath = path
    scene.render.image_settings.file_format, scene.render.image_settings.color_depth = "OPEN_EXR", "32"
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(path, check_existing=False)
    pixels = np.array(image.pixels[:], dtype=np.float32).reshape(image.size[1], image.size[0], 4)
    bpy.data.images.remove(image)
    return pixels


def luminance(pixels):
    return 0.2126 * pixels[..., 0] + 0.7152 * pixels[..., 1] + 0.0722 * pixels[..., 2]


def pixel_of(scene, point):
    """(column, row) of a world point in the render, rows bottom-up like the pixel arrays."""
    ndc = world_to_camera_view(scene, scene.camera, Vector(point))
    return ndc.x * scene.render.resolution_x, ndc.y * scene.render.resolution_y


# -- scenes --------------------------------------------------------------------------------------------------------
def spot_scene(engine="CYCLES", size=(96, 96), samples=32):
    """A spot light 4 m above a grey ground, pointing straight down, seen from above (orthographic, 6 m across).
    Returns (scene, light)."""
    from angelo_agent import light_system
    scene = empty_scene(engine, size, samples)
    plane(scene, "Ground", 20.0, material("Grey"))
    camera(scene, (0.0, 0.0, 12.0), (0.0, 0.0, 0.0), ortho=6.0)
    light = light_system.new_light(scene, "SPOT", "Spot")
    light.data.energy, light.data.spot_size, light.data.spot_blend = 2000.0, math.radians(60.0), 0.05
    light.data.shadow_soft_size = 0.0
    light_system.aim(light, (0.0, 0.0, 4.0), (0.0, 0.0, 0.0))
    return scene, light


def stripes(scene, pixels, half=0.9):
    """Coefficient of variation (spread over mean) of the ground's luminance along Y through the beam's middle,
    ``half`` metres either side: near 0 for an even beam, large for a patterned one."""
    values = []
    for y in np.linspace(-half, half, 60):
        col, row = pixel_of(scene, (0.0, y, 0.0))
        values.append(float(luminance(pixels)[int(row), int(col)]))
    values = np.array(values)
    return float(values.std() / max(values.mean(), 1e-9))


def at_angle(scene, pixels, degrees, height=4.0):
    """Ground luminance at ``degrees`` off the spot's axis (along +X)."""
    col, row = pixel_of(scene, (height * math.tan(math.radians(degrees)), 0.0, 0.0))
    return float(luminance(pixels)[int(row) - 1:int(row) + 2, int(col) - 1:int(col) + 2].mean())



def pole_scene(engine="CYCLES", size=(96, 96), samples=32):
    """A 20 m grey ground with a 0.4 m pole 3 m tall at the origin, seen straight down (orthographic, 20 m across)."""
    scene = empty_scene(engine, size, samples)
    plane(scene, "Ground", 20.0, material("Grey"))
    box(scene, "Pole", (-0.2, -0.2, 0.0), (0.2, 0.2, 3.0), material("Pole"))
    camera(scene, (0.0, 0.0, 30.0), (0.0, 0.0, 0.0), ortho=20.0)
    return scene


def shadow_strip(scene, pixels, direction, start=1.0, end=4.0):
    """Mean luminance of the ground along ``direction`` (unit xy) from the pole, ``start`` to ``end`` metres."""
    values = []
    for step in np.linspace(start, end, 12):
        col, row = pixel_of(scene, (direction[0] * step, direction[1] * step, 0.0))
        values.append(float(luminance(pixels)[int(row), int(col)]))
    return float(np.mean(values))


def cards_scene(engine="CYCLES", size=(128, 64), samples=32, far=250.0):
    """Two black cards, 2 m and ``far`` m in front of a camera 1.5 m up looking along +Y, each filling the same
    angle; a grey ground."""
    scene = empty_scene(engine, size, samples)
    plane(scene, "Ground", 4 * far, material("Grey"), centre=(0.0, far / 2))
    black = material("Black", (0.0, 0.0, 0.0))
    for name, distance, x in (("Near", 2.0, -1.0), ("Far", far, 1.0)):
        half = 0.15 * distance / 2.0
        box(scene, name, (x * distance * 0.25 - half, distance, 1.5 - half),
            (x * distance * 0.25 + half, distance + 0.01, 1.5 + half), black)
    camera(scene, (0.0, 0.0, 1.5), (0.0, 10.0, 1.5), lens=24.0)
    return scene


def card_brightness(scene, pixels, name):
    """A 3 x 3 patch halfway up the card's upper half: the camera is level with the card's middle, so below it the
    ground in front of a far card hides the card."""
    obj = scene.objects[name]
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    centre = sum(corners, Vector()) / 8.0
    top = max(c.z for c in corners)
    col, row = pixel_of(scene, (centre.x, centre.y, (centre.z + top) / 2.0))
    patch = luminance(pixels)[int(row) - 1:int(row) + 2, int(col) - 1:int(col) + 2]
    return float(patch.mean())
