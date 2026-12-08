# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun, Place Light, Light Rig and Lights in the running app (doc/angelo/sky_atmosphere.rst,
doc/angelo/light_tools.rst, "Validation").

Background, Cycles on the CPU at small sizes. A pole on a grey ground seen from above: the sky's sun at a stated
azimuth throws the pole's shadow the opposite way, for four azimuths (the Sky Texture's rotation is the compass
bearing); overcast takes the hard shadow away; fog fades a far black card towards the sky while a near one stays
dark; Take Off puts the World, EEVEE's volume range and the scene's objects back; ``angelo.sky`` from its properties
alone and its refusals. A point light of ``energy_for`` renders as bright as a sun of the same irradiance; Light
Place's highlight lands on the chosen point of a mirror-like plate as the camera sees it; a rim light from camera left
brightens the subject's left edge; solo, off, stops and temperature through ``angelo.light_adjust``. Writes
sky-light.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import traceback

import bpy
import numpy as np

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import light_spec, light_system, sky_spec, sky_system  # noqa: E402

REPORT = sl.Report("sky-light.json")
SHADOW_RATIO = 0.6       # The shadowed strip is under 60 % of the lit one: a hard sun shadow (measured ~0.1-0.3).
OVERCAST_RATIO = 0.8     # Overcast: the pole's side strips within 20 % of each other.
POWER_TOLERANCE = 0.05   # Point light against sun at the same irradiance: within 5 % (32 samples, flat card).
HIGHLIGHT_PIXELS = 3.0   # The highlight's brightest pixel within 3 px of the chosen point at 128 x 128.


def sun_direction_phase():
    scene = sl.pole_scene()
    for azimuth in (0.0, 90.0, 200.0, 300.0):
        sky_system.apply(scene, {"sun": {"elevation": 30.0, "azimuth": azimuth}})
        pixels = sl.render(scene, "pole-%d" % azimuth)
        a = math.radians(azimuth)
        towards, away = (math.sin(a), math.cos(a)), (-math.sin(a), -math.cos(a))
        lit, shadow = sl.shadow_strip(scene, pixels, towards), sl.shadow_strip(scene, pixels, away)
        REPORT.fact("pole_%d" % azimuth, {"lit": lit, "shadow": shadow})
        REPORT.check("shadow_falls_away_from_sun_%d" % azimuth, shadow < SHADOW_RATIO * lit,
                     "shadow %.4f, lit %.4f" % (shadow, lit))
    sky_system.apply(scene, {"sun": {"elevation": 30.0, "azimuth": 90.0}, "clouds": "OVERCAST"})
    pixels = sl.render(scene, "pole-overcast")
    east, west = sl.shadow_strip(scene, pixels, (1, 0)), sl.shadow_strip(scene, pixels, (-1, 0))
    REPORT.fact("pole_overcast", {"east": east, "west": west})
    REPORT.check("overcast_has_no_hard_shadow", min(east, west) > OVERCAST_RATIO * max(east, west) and west > 0,
                 "east %.4f, west %.4f" % (east, west))
    facts = sky_system.facts(scene)
    REPORT.check("overcast_cloud_cover", facts["clouds"] == 1.0, str(facts["clouds"]))


def haze_phase():
    scene = sl.cards_scene()
    sky_system.apply(scene, {"sun": {"elevation": 35.0, "azimuth": 120.0}})
    clear = sl.render(scene, "cards-clear")
    sky_system.apply(scene, {"sun": {"elevation": 35.0, "azimuth": 120.0}, "haze": "FOG"})
    foggy = sl.render(scene, "cards-fog")
    near_clear, far_clear = sl.card_brightness(scene, clear, "Near"), sl.card_brightness(scene, clear, "Far")
    near_fog, far_fog = sl.card_brightness(scene, foggy, "Near"), sl.card_brightness(scene, foggy, "Far")
    REPORT.fact("cards", {"near_clear": near_clear, "far_clear": far_clear, "near_fog": near_fog,
                          "far_fog": far_fog})
    # Koschmieder: at 250 m in 300 m visibility only exp(-3.912 * 250 / 300) = 3.8 % of the card's own (black) light
    # reaches the camera, so it takes nearly the fog's colour; at 2 m, 97 % does.
    REPORT.check("fog_fades_the_far_card", far_fog > 4 * max(far_clear, 1e-4) and far_fog > 4 * near_fog,
                 "far %.4f (clear %.4f), near %.4f" % (far_fog, far_clear, near_fog))
    facts = sky_system.facts(scene)
    REPORT.check("haze_visibility_read_back", facts["haze"] and abs(facts["haze"]["visibility_km"] - 0.3) < 1e-3,
                 str(facts["haze"]))
    REPORT.check("haze_is_not_selectable", scene.objects[facts["haze"]["object"]].hide_select)


def haze_ground_phase():
    """A ground as wide as the haze (1.2 km) at the scene's lowest point, low sun, light haze: the near ground is lit
    evenly, dimmed by no more than the haze's own extinction along the sun's path. With the haze's floor on the
    ground (2.2.0 showcase) float precision put a hard-edged black region on it."""
    scene = sl.empty_scene(size=(96, 64))
    sl.plane(scene, "Ground", 1200.0, sl.material("Grey", (0.5, 0.5, 0.5)))
    sl.camera(scene, (0.0, -6.0, 1.5), (0.0, 30.0, 0.0), lens=24.0)
    sun = {"elevation": 11.0, "azimuth": 240.0}
    sky_system.apply(scene, {"sun": sun})
    clear = sl.luminance(sl.render(scene, "ground-clear"))
    sky_system.apply(scene, {"sun": sun, "haze": "LIGHT"})
    hazy = sl.luminance(sl.render(scene, "ground-haze"))
    rows = slice(0, hazy.shape[0] // 4)              # The bottom quarter: ground within a few metres of the camera.
    columns = hazy[rows].mean(axis=0)
    ratio = float(hazy[rows].mean() / max(float(clear[rows].mean()), 1e-6))
    layer = sky_spec.haze("LIGHT")
    # The sun's path through the layer, a lower bound on what reaches the ground (in-scattering only adds light).
    floor = math.exp(-layer["density"] * layer["height"] / math.sin(math.radians(sun["elevation"])))
    REPORT.fact("haze_ground", {"ratio": ratio, "transmittance": floor, "columns": [float(columns.min()),
                                                                                      float(columns.max())]})
    REPORT.check("haze_ground_lit_evenly", float(columns.min()) > 0.8 * float(columns.max()),
                 "near-ground columns %.4f .. %.4f" % (columns.min(), columns.max()))
    REPORT.check("haze_ground_dimmed_only_by_the_haze", ratio > 0.8 * floor,
                 "haze / clear %.3f, sun transmittance %.3f" % (ratio, floor))


def haze_clip_phase():
    """A camera whose clip end stops inside the haze (100 m, as Blender's default camera) sees the same moonlit mist
    along the horizon as one that sees past it: Sky and Sun extends the clip end past the haze box and Take Off puts
    it back. A ray clipped inside the haze lost its glow: a black band along the horizon (2.2.0 showcase)."""
    request = {"place": {"city": "New York"}, "date": "2026-03-03", "time": "23:00", "haze": "MIST", "north": 150.0}
    bands = {}
    for clip in (100.0, 100000.0):
        scene = sl.empty_scene(size=(64, 96))
        sl.plane(scene, "Ground", 1200.0, sl.material("Grey", (0.5, 0.5, 0.5)))
        camera = sl.camera(scene, (0.0, -6.0, 1.5), (0.0, 30.0, 4.0), lens=24.0)
        camera.data.clip_end = clip
        sky_system.apply(scene, request)
        reached = camera.data.clip_end
        haze = scene.objects[sky_system.facts(scene)["haze"]["object"]]
        far = max((haze.location + v.co - camera.location).length for v in haze.data.vertices)
        pixels = sl.luminance(sl.render(scene, "haze-clip-%d" % clip))
        h = pixels.shape[0]
        bands[clip] = [float(pixels[row].mean()) for row in range(h // 2, h)]   # The sky, horizon up.
        if clip == 100.0:
            REPORT.check("haze_clip_reaches_past_the_haze", reached >= far, "clip %.1f, farthest corner %.1f"
                         % (reached, far))
            sky_system.clear(scene)
            REPORT.check("take_off_restores_the_clip_end", camera.data.clip_end == clip, str(camera.data.clip_end))
    worst = max(abs(a - b) / max(b, 1e-6) for a, b in zip(bands[100.0], bands[100000.0]))
    REPORT.fact("haze_clip_bands", {"clip_100": bands[100.0][:6], "clip_100000": bands[100000.0][:6]})
    REPORT.check("haze_clip_horizon_unbroken", worst < 0.15, "largest row difference %.3f" % worst)


def take_off_phase():
    scene = sl.pole_scene()
    world, end = scene.world.name, scene.eevee.volumetric_end
    names = sorted(o.name for o in scene.objects)
    sky_system.apply(scene, {"place": {"city": "Lisbon"}, "date": "2026-06-21", "time": "17:40", "haze": "HAZY"})
    applied = sky_system.facts(scene)
    expected = sky_spec.resolve({"place": {"city": "Lisbon"}, "date": "2026-06-21", "time": "17:40"})
    REPORT.check("sun_at_the_resolved_elevation", abs(applied["sun_elevation"] - expected["apparent_elevation"]) < 0.01,
                 "%s vs %.3f" % (applied["sun_elevation"], expected["apparent_elevation"]))
    REPORT.check("eevee_sun_shadow_on", applied["eevee_sun_shadow"])
    REPORT.check("volume_range_reaches_haze", scene.eevee.volumetric_end > end, str(scene.eevee.volumetric_end))
    sky_system.apply(scene, {"place": {"city": "Lisbon"}, "moment": "NOON"})   # Again: one World, no haze.
    REPORT.check("reapply_keeps_one_world", sum(w.name.startswith("Angelo Sky") for w in bpy.data.worlds) == 1)
    REPORT.check("reapply_without_haze_removes_it", "Angelo Haze" not in scene.objects)
    sky_system.clear(scene)
    REPORT.check("take_off_restores", scene.world.name == world and scene.eevee.volumetric_end == end
                 and abs(scene.eevee.volumetric_sample_distribution - 0.8) < 1e-6
                 and sorted(o.name for o in scene.objects) == names and sky_system.STATE not in scene,
                 "%s %s" % (scene.world.name, scene.eevee.volumetric_end))
    REPORT.check("take_off_removes_its_world", not any(w.name.startswith("Angelo Sky") for w in bpy.data.worlds))


def sky_operator_phase():
    scene = sl.pole_scene()
    result = bpy.ops.angelo.sky("EXEC_DEFAULT", city="Tokyo", date="2026-12-21", moment="SUNRISE",
                                clouds="SCATTERED")
    facts = sky_system.facts(scene)
    REPORT.check("operator_applies", result == {"FINISHED"} and facts["applied"] and facts["clouds"] > 0,
                 str(facts))
    for name, props in {"unknown_city": dict(city="Atlantis"), "bad_time": dict(city="Rome", time="25:61"),
                        "polar_blue_hour": dict(city="", latitude=78.2, longitude=15.6, date="2026-06-21",
                                                moment="BLUE_HOUR")}.items():
        before = scene.get(sky_system.STATE)
        try:
            refused = bpy.ops.angelo.sky("EXEC_DEFAULT", **props) == {"CANCELLED"}
        except RuntimeError as error:
            refused = True
            REPORT.fact("refusal_" + name, " ".join(str(error).split())[:200])
        REPORT.check("refuses_" + name, refused and scene.get(sky_system.STATE) == before)
    REPORT.check("operator_takes_off", bpy.ops.angelo.sky("EXEC_DEFAULT", clear=True) == {"FINISHED"}
                 and not sky_system.facts(scene)["applied"])


def power_phase():
    """A diffuse card lit square on by a sun of irradiance E and by a point light of energy_for(POINT, E, d)."""
    scene = sl.empty_scene(size=(32, 32), samples=64)
    sl.plane(scene, "Card", 0.4, sl.material("White", (0.8, 0.8, 0.8)))
    sl.camera(scene, (0.0, 0.0, 10.0), (0.0, 0.0, 0.0), ortho=0.3)
    sun = light_system.new_light(scene, "SUN", "Sun")
    sun.data.energy, sun.data.angle = 3.0, 0.0
    light_system.aim(sun, (0.0, 0.0, 10.0), (0.0, 0.0, 0.0))
    reference = float(sl.luminance(sl.render(scene, "power-sun")).mean())
    sun.hide_render = True
    for kind in ("POINT", "SPOT", "AREA"):
        lamp = light_system.new_light(scene, kind, kind.title())
        if kind == "AREA":
            lamp.data.size = 0.05   # Small against the distance, as energy_for assumes.
        else:
            lamp.data.shadow_soft_size = 0.0
        lamp.data.energy = light_spec.energy_for(kind, 3.0, 4.0)
        light_system.aim(lamp, (0.0, 0.0, 4.0), (0.0, 0.0, 0.0))
        value = float(sl.luminance(sl.render(scene, "power-" + kind.lower())).mean())
        REPORT.fact("power_" + kind.lower(), {"value": value, "sun": reference})
        REPORT.check("irradiance_as_stated_" + kind.lower(), abs(value / reference - 1.0) < POWER_TOLERANCE,
                     "%.4f against the sun's %.4f" % (value, reference))
        lamp.hide_render = True


def highlight_phase():
    scene = sl.empty_scene(size=(128, 128), samples=32)
    plate = sl.plane(scene, "Plate", 6.0, sl.material("Chrome", (0.9, 0.9, 0.9), roughness=0.08, metallic=1.0))
    cam = sl.camera(scene, (0.0, -6.0, 4.0), (0.0, 0.0, 0.0), lens=35.0)
    lamp = light_system.new_light(scene, "AREA", "Lamp", size=0.3)
    lamp.data.energy = 200.0
    misses = []
    for point in ((0.6, 0.4, 0.0), (-0.8, -0.3, 0.0), (0.2, 1.1, 0.0)):
        light_system.place(lamp, "HIGHLIGHT", point, (0.0, 0.0, 1.0), 3.0, cam.matrix_world.translation, keep=False)
        pixels = sl.render(scene, "highlight-%g-%g" % point[:2])
        row, col = np.unravel_index(np.argmax(sl.luminance(pixels)), pixels.shape[:2])
        want_col, want_row = sl.pixel_of(scene, point)
        miss = math.hypot(col + 0.5 - want_col, row + 0.5 - want_row)
        misses.append(miss)
    REPORT.fact("highlight_misses_px", misses)
    REPORT.check("highlight_lands_on_the_point", max(misses) <= HIGHLIGHT_PIXELS, str(misses))
    del plate


def rig_phase():
    scene = sl.empty_scene(size=(96, 96), samples=16)
    ball = sl.sphere(scene, "Statue", 1.0, sl.material("Grey"))
    sl.camera(scene, (0.0, -8.0, 0.0), (0.0, 0.0, 0.0), lens=50.0)
    result = bpy.ops.angelo.light_rig("EXEC_DEFAULT", roles={"RIM"}, side="LEFT", subjects=json.dumps(["Statue"]))
    for obj in scene.objects:   # Measure what the light lights, never the lamp itself in frame.
        if obj.type == "LIGHT":
            obj.visible_camera = False
    lum = sl.luminance(sl.render(scene, "rim-left"))
    lit = np.argwhere(lum > 0.02)
    centre_col = float(lit[:, 1].mean()) if len(lit) else None
    REPORT.fact("rim_left_lit_pixels", int(len(lit)))
    REPORT.check("rim_light_from_camera_left_lights_the_left_edge", result == {"FINISHED"} and centre_col is not None
                 and centre_col < 0.4 * scene.render.resolution_x, "lit centroid column %s" % centre_col)
    facts = light_system.rig_facts(scene)
    REPORT.check("rig_light_aimed", facts and all(f["aim_error"] < 0.05 for f in facts), str(facts))
    again = bpy.ops.angelo.light_rig("EXEC_DEFAULT", roles={"RIM"}, side="LEFT", subjects=json.dumps(["Statue"]))
    REPORT.check("rig_role_moves_never_duplicates", again == {"FINISHED"}
                 and sum(o.type == "LIGHT" for o in scene.objects) == 1)
    bpy.ops.angelo.light_rig("EXEC_DEFAULT", roles={"KEY", "FILL", "RIM"}, side="RIGHT",
                             subjects=json.dumps(["Statue"]))
    roles = sorted(f["role"] for f in light_system.rig_facts(scene))
    REPORT.fact("rig_roles", roles)
    key = next(f for f in light_system.rig_facts(scene) if f["role"] == "KEY")
    REPORT.check("key_irradiance_as_stated", abs(key["irradiance"] - light_spec.KEY_IRRADIANCE) < 1e-3, str(key))
    del ball


def adjust_phase():
    scene = sl.empty_scene()
    lights = [light_system.new_light(scene, "POINT", name) for name in ("A", "B", "C")]
    lights[2].hide_render = lights[2].hide_viewport = True
    adjust = bpy.ops.angelo.light_adjust
    adjust("EXEC_DEFAULT", light="A", action="SOLO")
    on = {r["name"]: r["on"] for r in light_system.lights(scene) if r["type"] == "POINT"}
    REPORT.check("solo_leaves_one_on", on == {"A": True, "B": False, "C": False}, str(on))
    adjust("EXEC_DEFAULT", light="A", action="SOLO")
    on = {r["name"]: r["on"] for r in light_system.lights(scene) if r["type"] == "POINT"}
    REPORT.check("unsolo_puts_them_back", on == {"A": True, "B": True, "C": False}, str(on))
    energy = lights[1].data.energy
    adjust("EXEC_DEFAULT", light="B", action="STOPS", value=-1.0)
    REPORT.check("stops", abs(lights[1].data.energy - energy / 2) < 1e-6)
    adjust("EXEC_DEFAULT", light="B", action="TEMPERATURE", value=3200.0)
    REPORT.check("temperature", lights[1].data.use_temperature and lights[1].data.temperature == 3200.0)
    try:
        refused = adjust("EXEC_DEFAULT", light="Nope", action="OFF") == {"CANCELLED"}
    except RuntimeError:
        refused = True
    REPORT.check("refuses_unknown_light", refused)


def night_phase():
    """New York, 23:00 on 3 March 2026 (the full moon of that day's eclipse, 45 degrees up in the south-east): the
    moon's light (a Sun light) lights the grey ground at the stated moonlight level; looking at the moon shows a full
    disc; looking up shows stars; overcast hides the stars and takes 90 % of the moonlight; Take Off removes the
    moon."""
    request = {"place": {"city": "New York"}, "date": "2026-03-03", "time": "23:00"}
    scene = sl.pole_scene(samples=16)
    sky_system.apply(scene, request)
    facts = sky_system.facts(scene)
    want = sky_spec.resolve(request)["moon"]
    REPORT.fact("night", {"facts": {k: facts.get(k) for k in ("night", "moon_light")}, "moon": want})
    REPORT.check("moon_light_at_the_stated_level", facts["moon_light"] is not None
                 and abs(facts["moon_light"]["irradiance"] - want["irradiance"]) < 1e-4, str(facts["moon_light"]))
    ground = sl.shadow_strip(scene, sl.render(scene, "night-ground"), (1, 0), 6.0, 9.0)
    expected = 0.5 * want["irradiance"] * math.sin(math.radians(want["elevation"])) / math.pi   # Lambert, albedo 0.5.
    REPORT.fact("night_ground", {"measured": ground, "moonlight_alone": expected})
    REPORT.check("moonlight_lights_the_ground", expected * 0.9 < ground < expected * 1.6 + 0.01,
                 "ground %.4f, moonlight alone %.4f (plus the night sky)" % (ground, expected))
    cam = scene.camera
    moon_dir = want["direction"]
    eye = (4.0, 4.0, 1.0)   # Clear of the pole.
    target = (eye[0] + 100.0 * moon_dir[0], eye[1] + 100.0 * moon_dir[1], eye[2] + 100.0 * moon_dir[2])
    sl.camera(scene, eye, target, lens=3000.0)   # 0.69 degrees across: the 0.52-degree disc fills 3/4.
    scene.render.resolution_x = scene.render.resolution_y = 64
    disc = sl.luminance(sl.render(scene, "night-moon"))
    lit = float((disc > 0.3).mean())
    REPORT.fact("moon_disc_lit_share", lit)
    # A full disc 3/4 of the frame wide covers 44 % of it; its limb, lit at a grazing angle, falls under the threshold.
    REPORT.check("the_full_moon_shows_a_full_disc", 0.3 < lit < 0.55, "lit share of the frame %.3f" % lit)
    sl.camera(scene, (4.0, 4.0, 1.0), (4.0, 4.01, 100.0), lens=100.0)   # Straight up, clear of the pole.
    scene.render.resolution_x = scene.render.resolution_y = 256
    stars = int((sl.luminance(sl.render(scene, "night-stars")) > 0.02).sum())
    sky_system.apply(scene, dict(request, clouds="OVERCAST"))
    overcast = int((sl.luminance(sl.render(scene, "night-overcast")) > 0.02).sum())
    facts = sky_system.facts(scene)
    REPORT.fact("stars", {"clear": stars, "overcast": overcast})
    REPORT.check("stars_come_out_at_night", stars >= 10, str(stars))
    REPORT.check("overcast_hides_the_stars", overcast < stars / 10, "%d of %d" % (overcast, stars))
    REPORT.check("overcast_takes_most_moonlight", facts["moon_light"] is not None
                 and abs(facts["moon_light"]["irradiance"] - 0.1 * want["irradiance"]) < 1e-4)
    sky_system.clear(scene)
    REPORT.check("take_off_removes_the_moon", "Angelo Moon" not in scene.objects)
    del cam


def animate_phase():
    """Golden hour to blue hour in Lisbon on the solstice over frames 1 to 48: keyed, the sun lower at every later
    frame (each frame's keyed elevation matches the day's true sun within 0.02 degrees), the ground darker, the moon
    keyed in as night falls, and every rotation key within pi of the one before."""
    request = {"place": {"city": "Lisbon"}, "date": "2026-06-21", "moment": "GOLDEN_HOUR",
               "animate": {"to": "BLUE_HOUR", "frames": [1, 48]}}
    scene = sl.pole_scene(samples=8)
    receipt = sky_system.apply(scene, request)
    REPORT.fact("animate", receipt.get("animate"))
    world = scene.world
    sky = world.node_tree.nodes["Angelo Sky"]
    from angelo_agent import sky_animate
    samples = sky_animate.samples(request)
    worst, elevations = 0.0, []
    for frame, want in samples:
        if frame != int(frame):
            continue
        scene.frame_set(int(frame))
        elevations.append(math.degrees(sky.sun_elevation))
        worst = max(worst, abs(math.degrees(sky.sun_elevation) - want["apparent_elevation"]))
    REPORT.check("keyed_sun_follows_the_day", worst < 0.02 and elevations == sorted(elevations, reverse=True),
                 "worst %.4f degrees over %d keyed frames" % (worst, len(elevations)))
    brightness = []
    for frame in (1, 48):
        scene.frame_set(frame)
        brightness.append(sl.shadow_strip(scene, sl.render(scene, "animate-%d" % frame), (1, 0), 6.0, 9.0))
    REPORT.fact("animate_ground", brightness)
    REPORT.check("the_ground_darkens_into_blue_hour", brightness[1] < 0.5 * brightness[0], str(brightness))
    REPORT.check("receipt_states_the_run", receipt.get("animate", {}).get("keys", 0) >= 5
                 and sky_system.facts(scene)["animated"])


def shape_phase():
    """Gobos and IES: BLINDS in front of a spot stripes the ground (every engine: it is geometry), NONE takes it off;
    an IES profile shapes the falloff as its curve says (Cycles): NARROW's 15-degree point far dimmer than FLOOD's;
    a sun refuses a gobo; the Lights card's World switch."""
    from angelo_agent import light_shape
    scene, light = sl.spot_scene()
    plain = sl.stripes(scene, sl.render(scene, "spot-plain"))
    light_shape.set_gobo(scene, light.name, "BLINDS")
    striped = sl.stripes(scene, sl.render(scene, "spot-blinds"))
    REPORT.fact("gobo_stripes", {"plain": plain, "blinds": striped})
    REPORT.check("gobo_patterns_the_light", striped > 0.3 and plain < 0.1,
                 "spread %.3f against %.3f" % (striped, plain))
    light_shape.set_gobo(scene, light.name, "NONE")
    REPORT.check("gobo_none_takes_it_off", not any(c.get(light_shape.GOBO_PROP) for c in light.children))
    falloff = {}
    for profile in ("NARROW", "FLOOD"):
        light_shape.set_ies(scene, light.name, profile)
        pixels = sl.render(scene, "spot-ies-" + profile.lower())
        falloff[profile] = sl.at_angle(scene, pixels, 15.0) / max(sl.at_angle(scene, pixels, 0.0), 1e-9)
    REPORT.fact("ies_falloff_15deg", falloff)
    REPORT.check("ies_profile_shapes_the_beam", falloff["NARROW"] < 0.5 * falloff["FLOOD"], str(falloff))
    sun = light_system.new_light(scene, "SUN", "Sun")
    try:
        light_shape.set_gobo(scene, sun.name, "LEAVES")
        refused = False
    except light_spec.LightError:
        refused = True
    REPORT.check("sun_refuses_a_gobo", refused)
    other = bpy.data.worlds.new("Studio")
    light_system.adjust(scene, "Studio", "USE")
    REPORT.check("world_switch", scene.world == other)


def refusal_phase():
    """MUST-3 (break-it review of ab463e585ef): a refused agent light_place leaves no new light, so an agent that
    retries with the right name ends with one light, not "Light", "Light.001", ..."""
    register_operators()
    scene = sl.empty_scene(size=(64, 64), samples=1)
    sl.plane(scene, "Floor", 6.0, sl.material("Grey", (0.5, 0.5, 0.5)))
    sl.camera(scene, (0.0, -6.0, 4.0), (0.0, 0.0, 0.0), lens=35.0)
    bpy.context.view_layer.objects.active = None
    for obj in scene.objects:
        obj.select_set(False)
    before = len(bpy.data.lights)
    for arguments in ({"object": "No Such Object"}, {"point": (0.0, 0.0, 0.0)},   # No normal with a point.
                      {"object": "Floor", "mode": "SHADOW"}):   # A shadow with nothing selected to cast it.
        try:
            result = bpy.ops.angelo.light_place("EXEC_DEFAULT", **arguments)
        except RuntimeError:
            result = {"CANCELLED"}
        REPORT.check("refused_%s_leaves_no_light" % "_".join(sorted(arguments)),
                     result == {"CANCELLED"} and len(bpy.data.lights) == before, str(result))
    bpy.ops.angelo.light_place("EXEC_DEFAULT", object="Floor", mode="DIRECT")
    REPORT.check("the_retry_makes_one_light", len(bpy.data.lights) == before + 1)


def eval_cases_phase():
    """The live-eval lighting cases (eval_light_sky_tasks): each prepared scene fails its checks, a reference fix by
    Angelo's operators passes them, and a hand-made route (a plain Sun light, lights placed by data) passes too."""
    import eval_light_sky_tasks as cases
    fixes = {
        "lightsky_golden_hour": lambda: bpy.ops.angelo.sky("EXEC_DEFAULT", moment="GOLDEN_HOUR"),
        "lightsky_rim_left": lambda: bpy.ops.angelo.light_rig("EXEC_DEFAULT", roles={"RIM"}, side="LEFT",
                                                              subjects=json.dumps([cases.STATUE])),
        "lightsky_lisbon": lambda: bpy.ops.angelo.sky("EXEC_DEFAULT", city="Lisbon", date="2026-06-21", time="17:40"),
        "lightsky_nairobi": lambda: bpy.ops.angelo.sky("EXEC_DEFAULT", city="Nairobi", date="2026-03-03", time="07:15"),
        "lightsky_overcast_fog": lambda: bpy.ops.angelo.sky("EXEC_DEFAULT", moment="MORNING", clouds="OVERCAST",
                                                            haze="FOG"),
        "lightsky_key_fill": lambda: bpy.ops.angelo.light_rig("EXEC_DEFAULT", roles={"KEY", "FILL"}, side="RIGHT",
                                                              subjects=json.dumps([cases.STATUE])),
    }
    for entry in cases.CASES:
        bpy.ops.wm.read_factory_settings(use_empty=False)
        register_operators()
        cases.prepare(bpy, entry["id"])
        before, _ = cases.grade(bpy, entry["id"])
        fixes[entry["id"]]()
        after, checks = cases.grade(bpy, entry["id"])
        REPORT.check("eval_case_discriminates_" + entry["id"], not before and after, str(checks))
    # A hand-made golden hour: a low warm Sun light, no Angelo tool.
    bpy.ops.wm.read_factory_settings(use_empty=False)
    cases.prepare(bpy, "lightsky_golden_hour")
    sun = light_system.new_light(bpy.context.scene, "SUN", "Low Sun")
    light_system.aim(sun, (0.0, 30.0, 2.0), (0.0, 0.0, 0.0))   # About 4 degrees up.
    REPORT.check("eval_case_any_route_golden_hour", cases.grade(bpy, "lightsky_golden_hour")[0])


def register_operators():
    """The add-on is not enabled in a factory-startup background run: its two modules, as the add-on registers them."""
    from angelo_agent import light_ui, sky_ui
    if not hasattr(bpy.types, "ANGELO_OT_sky"):
        sky_ui.register()
    if not hasattr(bpy.types, "ANGELO_OT_light_rig"):
        light_ui.register()


def main():
    try:
        register_operators()
        for phase in (sun_direction_phase, haze_phase, haze_ground_phase, haze_clip_phase, take_off_phase,
                      sky_operator_phase, power_phase,
                      highlight_phase, rig_phase, adjust_phase, night_phase, animate_phase, shape_phase,
                      refusal_phase, eval_cases_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_LIGHT", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
