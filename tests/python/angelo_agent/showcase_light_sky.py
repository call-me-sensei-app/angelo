# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Showcase renders for Sky and Sun and the light tools (doc/angelo/sky_atmosphere.rst, doc/angelo/light_tools.rst):
three shots built from primitives, each lit with the tools and graded with Camera Look, rendered in Cycles.

    angelo --background --factory-startup --python showcase_light_sky.py -- OUT_DIR [WIDTH SAMPLES [SHOTS]]

The courtyard is dressed: tiled paving inside, earth beyond, planters, benches, a lantern post and cypresses out to
250 m, which the haze fades with distance (aerial perspective, the depth cue).

* **courtyard-golden**: Lisbon, 21 June 2026, golden hour, scattered clouds and light haze (heavier haze leaves an
  11-degree sun 4 % of its light); the low sun comes from behind
  camera left, so it rakes along the colonnade and lays the columns' long shadows across the paving under a blue sky;
  a weak cool fill from camera right (Light Rig) keeps the shadow side readable; Warm Portrait look.
* **courtyard-moon**: New York, 3 March 2026 (the full moon of the eclipse night), at the first time the moon stands
  14 to 28 degrees up in a dark sky; north turns the scene so the moon hangs between the colonnades, and a shifted lens
  keeps the columns upright; stars, haze; the lantern throws a warm pool on the paving; Documentary look.
* **window-light**: a plain room; a sun-like spot outside the window through the WINDOW gobo throws the panes on the
  floor and wall; a dim bounce fill; Clean look with exposure matched.

Not a test: a reproducible way to make the pictures the release notes and docs show.
"""

import json
import math
import os
import sys

import bpy

from angelo_agent import light_shape, light_system, light_ui, look_system, sky_spec, sky_system, sky_ui

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = ARGS[0] if ARGS else "/tmp/light-sky-showcase"
WIDTH = int(ARGS[1]) if len(ARGS) > 1 else 1600
SAMPLES = int(ARGS[2]) if len(ARGS) > 2 else 192
os.makedirs(OUT, exist_ok=True)


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for module in (sky_ui, light_ui):
        try:
            module.register()
        except ValueError:
            pass
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", SAMPLES, True
    scene.render.resolution_x, scene.render.resolution_y = WIDTH, WIDTH * 9 // 16
    scene.view_settings.view_transform = "AgX"
    return scene


def material(name, colour, roughness=0.7, metallic=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = tuple(colour) + (1.0,)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return mat


def add(op, mat, name, smooth=None, **kwargs):
    op(**kwargs)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(mat)
    if obj.type == "MESH" and (smooth if smooth is not None else op is not bpy.ops.mesh.primitive_cube_add):
        for poly in obj.data.polygons:
            poly.use_smooth = True   # Round things only: a smooth-shaded box shades like a cushion.
    return obj


def tiled(name, colour, mortar, tile=0.6):
    """Stone paving: Brick texture tiles in world space (true size on a scaled plane), alternate shades."""
    mat = material(name, colour, 0.8)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    coords = nodes.new("ShaderNodeNewGeometry")
    bricks = nodes.new("ShaderNodeTexBrick")
    bricks.inputs["Scale"].default_value = 1.0 / tile
    bricks.inputs["Color1"].default_value = tuple(colour) + (1.0,)
    bricks.inputs["Color2"].default_value = tuple(c * 0.7 for c in colour) + (1.0,)
    bricks.inputs["Mortar"].default_value = tuple(mortar) + (1.0,)
    bricks.inputs["Mortar Size"].default_value = 0.03
    bricks.offset, bricks.squash = 0.5, 1.0
    links.new(coords.outputs["Position"], bricks.inputs["Vector"])
    links.new(bricks.outputs["Color"], nodes["Principled BSDF"].inputs["Base Color"])
    return mat


def mottled(name, colour, scale=0.4):
    """Earth or foliage: its colour broken up by noise, so a large surface does not read as a flat plane."""
    mat = material(name, colour, 1.0)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = scale
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = tuple(c * 0.65 for c in colour) + (1.0,)
    ramp.color_ramp.elements[1].color = tuple(min(1.0, c * 1.25) for c in colour) + (1.0,)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], nodes["Principled BSDF"].inputs["Base Color"])
    return mat


def courtyard(scene):
    stone = material("Sandstone", (0.62, 0.50, 0.38), 0.8)
    paving = tiled("Paving", (0.46, 0.41, 0.35), (0.22, 0.20, 0.18))
    bronze = material("Bronze", (0.55, 0.36, 0.20), 0.35, 1.0)
    add(bpy.ops.mesh.primitive_plane_add, mottled("Earth", (0.30, 0.25, 0.18), 0.08), "Earth", size=1200.0)
    court = add(bpy.ops.mesh.primitive_plane_add, paving, "Paving", size=1.0, location=(0.0, 12.0, 0.01))
    court.scale = (18.0, 44.0, 1.0)   # The plane operator ignores its scale argument.
    dress(scene, stone)
    for side in (-1, 1):
        for i in range(6):
            add(bpy.ops.mesh.primitive_cylinder_add, stone, "Column", radius=0.35, depth=5.0,
                location=(side * 3.2, 4.0 + i * 4.0, 2.5), vertices=32)
            add(bpy.ops.mesh.primitive_cube_add, stone, "Capital", size=1.0,
                location=(side * 3.2, 4.0 + i * 4.0, 5.2), scale=(0.9, 0.9, 0.4))
        add(bpy.ops.mesh.primitive_cube_add, stone, "Beam", size=1.0, location=(side * 3.2, 14.0, 5.7),
            scale=(0.9, 22.0, 0.6))
    add(bpy.ops.mesh.primitive_cube_add, stone, "Plinth", size=1.0, location=(0.0, 9.0, 0.6), scale=(1.4, 1.4, 1.2))
    add(bpy.ops.mesh.primitive_cylinder_add, bronze, "Statue", radius=0.35, depth=1.8, location=(0.0, 9.0, 2.1))
    add(bpy.ops.mesh.primitive_uv_sphere_add, bronze, "Statue Head", radius=0.3, location=(0.0, 9.0, 3.25))
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    camera.location = (1.2, -6.0, 1.5)
    camera.rotation_euler = (math.radians(87.0), 0.0, math.radians(-4.0))
    camera.data.lens = 32.0
    camera.data.dof.use_dof, camera.data.dof.aperture_fstop = True, 4.0
    camera.data.dof.focus_object = bpy.data.objects["Statue"]
    scene.camera = camera
    bpy.context.view_layer.update()
    return camera


def dress(scene, stone):
    """Props that make the courtyard a place: planters, benches, a lantern post, and cypresses out to 250 m (seeded,
    so every render places them alike) that the haze fades with distance."""
    import random
    terracotta = material("Terracotta", (0.55, 0.26, 0.14), 0.85)
    leaves = mottled("Foliage", (0.08, 0.16, 0.06), 3.0)
    cypress = mottled("Cypress", (0.05, 0.11, 0.05), 2.0)
    bark = material("Bark", (0.12, 0.08, 0.05), 0.9)
    iron = material("Iron", (0.05, 0.05, 0.05), 0.5, 1.0)
    for x, y in ((-1.9, 17.0), (1.9, 17.0), (-1.9, 21.0), (1.9, 21.0)):   # Beyond the statue: no near blobs.
        add(bpy.ops.mesh.primitive_cylinder_add, terracotta, "Planter", radius=0.45, depth=0.7, location=(x, y, 0.35),
            vertices=32)
        add(bpy.ops.mesh.primitive_ico_sphere_add, leaves, "Shrub", radius=0.55, location=(x, y, 0.95),
            subdivisions=3)
    for y in (6.0, 12.0):
        for side in (-1, 1):
            add(bpy.ops.mesh.primitive_cube_add, stone, "Bench", size=1.0, location=(side * 2.4, y, 0.25),
                scale=(0.5, 1.8, 0.5))
    add(bpy.ops.mesh.primitive_cylinder_add, iron, "Lantern Post", radius=0.05, depth=2.2, location=(1.3, 7.4, 1.1),
        vertices=16)
    glass = bpy.data.materials.new("Lantern Glass")
    glass.use_nodes = True
    bsdf = glass.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (1.0, 0.85, 0.6, 1.0)
    bsdf.inputs["Emission Color"].default_value = (1.0, 0.5, 0.18, 1.0)
    bsdf.inputs["Emission Strength"].default_value = 0.0   # Lit at night (moon()).
    add(bpy.ops.mesh.primitive_cube_add, glass, "Lantern", size=0.26, location=(1.3, 7.4, 2.33)).visible_shadow = False
    chance = random.Random(7)
    for _ in range(26):
        distance, bearing = chance.uniform(35.0, 250.0), math.radians(chance.uniform(-70.0, 70.0))
        x, y = distance * math.sin(bearing), 13.0 + distance * math.cos(bearing)
        height = chance.uniform(7.0, 12.0)
        add(bpy.ops.mesh.primitive_cylinder_add, bark, "Trunk", radius=0.15, depth=1.2, location=(x, y, 0.6),
            vertices=8)
        add(bpy.ops.mesh.primitive_cone_add, cypress, "Cypress", radius1=height * 0.12, radius2=0.05, depth=height,
            location=(x, y, 1.0 + height / 2.0), vertices=12)


def render(scene, name, facts):
    scene.render.filepath = os.path.join(OUT, name + ".png")
    bpy.ops.render.render(write_still=True)
    facts[name] = {"file": scene.render.filepath}


def golden(facts):
    scene = fresh()
    camera = courtyard(scene)
    # The camera looks along +Y (bearing 0). The scene's sun bearing is its azimuth plus north: 291 - 51 = 240, behind
    # camera left, so the light rakes across the aisle and the camera looks into the blue side of the sky. Facing
    # the sun (as a first pass did) only showed black silhouettes.
    receipt = sky_system.apply(scene, {"place": {"city": "Lisbon"}, "date": "2026-06-21", "time": "19:55",
                                       "clouds": "SCATTERED", "haze": "LIGHT", "north": -51.0})
    # A cool fill from the shadow side (camera right), about three stops under the sun: the shadows keep their shape.
    bpy.ops.angelo.light_rig("EXEC_DEFAULT", roles={"FILL"}, side="RIGHT", subjects=json.dumps(["Statue"]),
                             key_irradiance=0.4, temperature=8000.0)
    look_system.apply(scene, camera, "WARM_PORTRAIT", {"film": {"exposure": 1.0, "contrast": 0.25,
                                                                "saturation": 1.1, "fade": 0.0}})
    facts["golden_sky"] = {k: receipt.get(k) for k in ("time", "elevation", "azimuth", "clouds")}
    render(scene, "courtyard-golden", facts)


def moon(facts):
    scene = fresh()
    camera = courtyard(scene)
    request, when = moonrise_view()
    # The moon between the colonnades: the camera looks along +Y (bearing 0) from the aisle's centre line, so north
    # turns the moon's azimuth to a bearing just right of the statue. A shifted lens (shift_y) raises the frame
    # without tilting the camera, so the columns stay upright.
    request["north"] = MOON_BEARING - when["azimuth"]
    camera.location = (0.0, -6.0, 1.5)
    camera.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    camera.data.lens = 35.0
    half_height = camera.data.sensor_width * 9.0 / 16.0 / 2.0
    camera.data.shift_y = (camera.data.lens * math.tan(math.radians(when["elevation"])) - 0.6 * half_height) \
        / camera.data.sensor_width
    receipt = sky_system.apply(scene, request)
    lantern = light_system.new_light(scene, "POINT", "Lantern Light")
    lantern.data.energy, lantern.data.shadow_soft_size = 80.0, 0.08   # About 1.2 W/m^2 on the paving: 4x the moon.
    lantern.data.use_temperature, lantern.data.temperature = True, 2700.0
    lantern.location = (1.3, 7.4, 2.33)
    lantern.visible_camera = False   # The glass shows the flame; the light lights the court.
    glass = bpy.data.materials["Lantern Glass"].node_tree.nodes["Principled BSDF"]
    glass.inputs["Emission Strength"].default_value = 6.0
    # Day for night: white balance renders the named temperature neutral, so balancing for 3,300 K makes the moon
    # (4,100 K) read cool and leaves the lantern (2,700 K) warm amber. Needs the film contrast about middle grey (Camera
    # Look, 2.2.0): 2.1.0's contrast pivoted on 0.5 and turned this frame red.
    look_system.apply(scene, camera, "DOCUMENTARY", {"film": {"exposure": 2.0, "temperature": 3300.0,
                                                              "contrast": 0.25}, "grain": {"amount": 0.015}})
    facts["moon_sky"] = dict({k: receipt.get(k) for k in ("time", "night", "moon_light")}, moon=when,
                             shift_y=round(camera.data.shift_y, 4))
    render(scene, "courtyard-moon", facts)


MOON_BEARING = 4.0   # Degrees right of the camera's view: the moon just clear of the statue.


def moonrise_view(city="New York", date="2026-03-03"):
    """The request for the first time after dusk, in ten-minute steps, that the sun is 18 degrees down (astronomical
    night: stars) and the moon 14 to 28 degrees up (low enough to frame with the courtyard), and the moon's position."""
    for minutes in range(17 * 60, 24 * 60, 10):
        request = {"place": {"city": city}, "date": date, "time": "%02d:%02d" % divmod(minutes, 60), "haze": "HAZY"}
        sky = sky_spec.resolve(request)
        moon = sky.get("moon") or {}
        if sky["elevation"] < -18.0 and 14.0 <= moon.get("elevation", -90.0) <= 28.0:
            return request, {"time": request["time"], "elevation": round(moon["elevation"], 2),
                             "azimuth": round(moon["azimuth"], 2), "fraction": round(moon.get("fraction", 0.0), 3)}
    raise RuntimeError("the moon is not 14 to 28 degrees up at night on %s in %s" % (date, city))


def window(facts):
    scene = fresh()
    plaster = material("Plaster", (0.78, 0.74, 0.68), 0.85)
    wood = material("Oak Floor", (0.36, 0.22, 0.12), 0.45)
    add(bpy.ops.mesh.primitive_plane_add, wood, "Floor", size=8.0)
    add(bpy.ops.mesh.primitive_plane_add, plaster, "Back Wall", size=8.0, location=(0.0, 4.0, 4.0),
        rotation=(math.radians(90), 0.0, 0.0))
    add(bpy.ops.mesh.primitive_plane_add, plaster, "Side Wall", size=8.0, location=(-4.0, 0.0, 4.0),
        rotation=(0.0, math.radians(90), 0.0))
    add(bpy.ops.mesh.primitive_cube_add, material("Chair", (0.18, 0.28, 0.24), 0.85), "Chair", size=1.0,
        location=(0.6, 1.6, 0.45), scale=(0.9, 0.9, 0.9))
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    camera.location, camera.rotation_euler = (3.2, -3.8, 1.6), (math.radians(80.0), 0.0, math.radians(38.0))
    camera.data.lens = 24.0
    scene.camera = camera
    world = bpy.data.worlds.new("Dusk Room")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.05, 0.06, 0.08, 1.0)
    scene.world = world
    sun = light_system.new_light(scene, "SPOT", "Window Sun")
    sun.data.spot_size, sun.data.spot_blend, sun.data.shadow_soft_size = math.radians(60.0), 0.1, 0.02
    sun.data.use_temperature, sun.data.temperature = True, 5200.0
    light_system.aim(sun, (2.6, -5.5, 5.5), (-0.8, 1.6, 0.0))
    sun.data.energy = 9000.0
    light_shape.set_gobo(scene, sun.name, "WINDOW")
    bounce = light_system.new_light(scene, "AREA", "Bounce", size=3.0)
    bounce.data.energy, bounce.data.use_temperature, bounce.data.temperature = 120.0, True, 3200.0
    light_system.aim(bounce, (-3.0, -2.5, 2.5), (0.0, 1.0, 0.8))
    look_system.apply(scene, camera, "CLEAN", {"film": {"exposure": 0.4}, "vignette": {"amount": 0.6}})
    render(scene, "window-light", facts)


def main(shots=None):
    facts = {}
    for shot in shots or (golden, moon, window):
        shot(facts)
    with open(os.path.join(OUT, "showcase.json"), "w", encoding="utf-8") as handle:
        json.dump(facts, handle, indent=1, default=str)
    print("SHOWCASE DONE", OUT)


main([globals()[name] for name in ARGS[3].split(",")] if len(ARGS) > 3 else None)
