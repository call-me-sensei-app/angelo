# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Render the not-connected chat's showcase still: the ramen stall from the "Sketch to Set" showcase film.

Run in Angelo (Blender 5.3) on the showcase's project file, which stays with the showcase films (it is not in this
repository: about 235 MB packed):

    Angelo --background --factory-startup sketch_to_set.blend --python release/branding/angelo/hero_still.py \\
        -- [--device METAL|OPTIX|CUDA|CPU] [--png PATH] [--from-png PATH]

It renders the film's last frame (scene ``Set``, frame 288) with the scene's own lights, world, colour management
and compositor grade, at the film still's recipe (384 samples, denoised), as a 16:9 frame at 3200x1800 (2x for a
full-width 3D view on a Retina display). Nothing is saved to the project. Two changes are made in memory only:

* The pencil reveal leaves the compositor, as the film does for its photographic frames: it is fully open from
  frame 105, so the picture is unchanged and the sketch scene is not rendered.
* The film camera is 2.4:1. A 16:9 frame from the same lens adds sky and street above and below; ``LENS_FACTOR``
  narrows it halfway (in log scale) toward cropping the sides instead, which keeps the stall large and leaves the
  wet street calm at the bottom, where the showcase draws its caption band.

It writes ``scripts/addons_core/angelo_agent/assets/hero-ramen-alley.webp`` at the highest quality that stays under
the add-on's budget (``BUDGET``; ``connect_hero.MEDIA``), and the full-depth render to ``--png`` when given.
``--from-png`` skips the render and encodes an earlier ``--png`` output. Text-free: the app draws the caption live,
so it is translated.
"""

import argparse
import math
import os
import sys
import tempfile
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
TARGET = HERE.parents[2] / "scripts/addons_core/angelo_agent/assets/hero-ramen-alley.webp"
SIZE = (3200, 1800)
SAMPLES = 384
FRAME = 288
LENS_FACTOR = math.sqrt(2.4 / (16 / 9))  # Halfway between keeping the 2.4:1 frame's width (1) and its height.
BUDGET = 400_000  # Bytes: "a few hundred KB at most" in the add-on (test_native_connect_hero).
QUALITIES = range(92, 49, -2)


def arguments():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", default="METAL" if sys.platform == "darwin" else "OPTIX")
    parser.add_argument("--png")
    parser.add_argument("--from-png")
    return parser.parse_args(argv)


def use_device(device):
    if device == "CPU":
        return "CPU"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = device
    prefs.get_devices()
    for entry in prefs.devices:
        entry.use = entry.type == device
    if not any(entry.use for entry in prefs.devices):
        raise SystemExit(f"No {device} device")
    return "GPU"


def reveal_off(scene):
    """Take the pencil reveal out of the compositor and feed the beauty pass straight to the grade's output."""
    tree = scene.compositing_node_group
    reveal = tree.nodes.get("Sk_Reveal") if tree else None
    if reveal is None:
        return
    beauty = reveal.inputs[7].links[0].from_socket
    if tree.animation_data:
        for curve in list(tree.animation_data.drivers):
            if "Sk_" in curve.data_path:
                tree.animation_data.drivers.remove(curve)
    for node in [node for node in tree.nodes if node.name.startswith("Sk_")]:
        tree.nodes.remove(node)
    output = next(node for node in tree.nodes if node.bl_idname == "NodeGroupOutput")
    tree.links.new(beauty, output.inputs[0])


def render(scene, device, png):
    reveal_off(scene)
    scene.frame_set(FRAME)
    scene.camera.data.lens *= LENS_FACTOR
    settings = scene.render
    settings.resolution_x, settings.resolution_y, settings.resolution_percentage = *SIZE, 100
    scene.cycles.device, scene.cycles.samples = device, SAMPLES
    settings.image_settings.file_format, settings.image_settings.color_depth = 'PNG', '16'
    settings.filepath = png
    bpy.ops.render.render(write_still=True, scene=scene.name)
    print("Rendered", png)


def encode(png):
    """The highest WebP quality under ``BUDGET``, from the display-referred PNG with no second view transform."""
    image = bpy.data.images.load(png)
    image.colorspace_settings.name = "sRGB"
    scene = bpy.data.scenes.new("Encode")
    scene.view_settings.view_transform, scene.view_settings.look = "Standard", "None"
    scene.view_settings.exposure, scene.view_settings.gamma = 0, 1
    options = scene.render.image_settings
    options.file_format, options.color_mode, options.color_depth = "WEBP", "RGB", "8"
    for quality in QUALITIES:
        options.quality = quality
        image.save_render(str(TARGET), scene=scene)
        size = TARGET.stat().st_size
        if size < BUDGET:
            print(f"Wrote {TARGET.name}: {image.size[0]}x{image.size[1]}, quality {quality}, {size} bytes")
            return
    raise SystemExit(f"Even quality {QUALITIES[-1]} is {size} bytes: over the {BUDGET}-byte budget")


def main():
    args = arguments()
    png = args.from_png
    if png is None:
        png = args.png or os.path.join(tempfile.mkdtemp(), "hero.png")
        render(bpy.data.scenes["Set"], use_device(args.device), png)
    encode(png)


main()
