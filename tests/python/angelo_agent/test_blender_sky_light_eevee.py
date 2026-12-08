# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun and the light tools in EEVEE against Cycles (doc/angelo/sky_atmosphere.rst, "Engines";
doc/angelo/light_tools.rst). Needs a GPU: EEVEE's first render on a machine without OpenGL ends Blender.

The same scenes rendered by both engines: the pole's shadow falls the same way in EEVEE (its sun is extracted from
the sky with shadows), the sunlit ground's brightness and the lit-to-shadow ratio agree within the stated bands, fog
fades the far card in both, and a light set by ``energy_for`` gives EEVEE the same brightness as a sun of the same
irradiance; light haze draws no ring around a sun just out of frame. Every number is reported (sky-light-eevee.json
under ANGELO_QA_DIR); the bands are fixed here, before any run, for every scene.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import math
import traceback

import bpy
import numpy as np

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import light_spec, light_system, sky_system  # noqa: E402

REPORT = sl.Report("sky-light-eevee.json")
LIT_BAND = 0.25       # EEVEE's sunlit ground within 25 % of Cycles'.
RATIO_BAND = 0.15     # The shadow-to-lit ratio within 0.15 of Cycles'.
POWER_BAND = 0.10     # A light of energy_for within 10 % of the sun at the same irradiance.
RING_BAND = 0.01      # EEVEE's colour cast in the sky at most 0.01 (2.5 of 255 levels) above Cycles' at any place.


def sky_parity():
    for azimuth in (45.0, 250.0):
        values = {}
        for engine in ("CYCLES", "EEVEE"):
            scene = sl.pole_scene(engine, samples=32)
            sky_system.apply(scene, {"sun": {"elevation": 30.0, "azimuth": azimuth}})
            pixels = sl.render(scene, "pole-%s-%d" % (engine.lower(), azimuth))
            a = math.radians(azimuth)
            lit = sl.shadow_strip(scene, pixels, (math.sin(a), math.cos(a)))
            shadow = sl.shadow_strip(scene, pixels, (-math.sin(a), -math.cos(a)))
            values[engine] = {"lit": lit, "shadow": shadow, "ratio": shadow / lit if lit else None}
        REPORT.fact("pole_%d" % azimuth, values)
        cycles, eevee = values["CYCLES"], values["EEVEE"]
        REPORT.check("eevee_shadow_falls_away_%d" % azimuth, eevee["ratio"] is not None and eevee["ratio"] < 0.6,
                     str(eevee))
        REPORT.check("eevee_lit_matches_cycles_%d" % azimuth, abs(eevee["lit"] / cycles["lit"] - 1) < LIT_BAND,
                     "EEVEE %.4f, Cycles %.4f" % (eevee["lit"], cycles["lit"]))
        REPORT.check("eevee_ratio_matches_cycles_%d" % azimuth, abs(eevee["ratio"] - cycles["ratio"]) < RATIO_BAND,
                     "EEVEE %.3f, Cycles %.3f" % (eevee["ratio"], cycles["ratio"]))


def fog_parity():
    ratios = {}
    for engine in ("CYCLES", "EEVEE"):
        scene = sl.cards_scene(engine)
        sky_system.apply(scene, {"sun": {"elevation": 35.0, "azimuth": 120.0}, "haze": "FOG"})
        pixels = sl.render(scene, "cards-fog-%s" % engine.lower())
        near, far = sl.card_brightness(scene, pixels, "Near"), sl.card_brightness(scene, pixels, "Far")
        REPORT.fact("fog_%s" % engine.lower(), {"near": near, "far": far})
        REPORT.check("fog_fades_far_card_%s" % engine.lower(), far > 4 * near, "far %.4f near %.4f" % (far, near))
        ratios[engine] = near / far
    # Fog between the camera and a card 2 m away, as a share of the far card's: EEVEE's slices are coarser near the
    # camera, so it may show up to three times Cycles' (sky_system.HAZE_DISTRIBUTION; 10x at EEVEE's default).
    REPORT.check("eevee_near_fog_within_3x_of_cycles", ratios["EEVEE"] < 3 * ratios["CYCLES"] + 0.005, str(ratios))


def power_parity():
    scene = sl.empty_scene("EEVEE", size=(32, 32), samples=16)
    sl.plane(scene, "Card", 0.4, sl.material("White", (0.8, 0.8, 0.8)))
    sl.camera(scene, (0.0, 0.0, 10.0), (0.0, 0.0, 0.0), ortho=0.3)
    sun = light_system.new_light(scene, "SUN", "Sun")
    sun.data.energy, sun.data.angle = 3.0, 0.0
    light_system.aim(sun, (0.0, 0.0, 10.0), (0.0, 0.0, 0.0))
    reference = float(sl.luminance(sl.render(scene, "eevee-power-sun")).mean())
    sun.hide_render = True
    for kind in ("POINT", "AREA"):
        lamp = light_system.new_light(scene, kind, kind.title(), size=0.05)
        lamp.data.energy = light_spec.energy_for(kind, 3.0, 4.0)
        light_system.aim(lamp, (0.0, 0.0, 4.0), (0.0, 0.0, 0.0))
        value = float(sl.luminance(sl.render(scene, "eevee-power-" + kind.lower())).mean())
        REPORT.fact("eevee_power_" + kind.lower(), {"value": value, "sun": reference})
        REPORT.check("eevee_irradiance_as_stated_" + kind.lower(), abs(value / reference - 1) < POWER_BAND,
                     "%.4f against %.4f" % (value, reference))
        lamp.hide_render = True


def gobo_parity():
    """The gobo is geometry, so EEVEE draws its pattern as Cycles does."""
    from angelo_agent import light_shape
    for engine in ("CYCLES", "EEVEE"):
        scene, light = sl.spot_scene(engine, samples=32)
        light_shape.set_gobo(scene, light.name, "BLINDS")
        spread = sl.stripes(scene, sl.render(scene, "eevee-gobo-%s" % engine.lower()))
        REPORT.fact("gobo_%s" % engine.lower(), spread)
        REPORT.check("gobo_patterns_%s" % engine.lower(), spread > 0.3, "%.3f" % spread)


def _cast_map(scene, name, horizon_row):
    """Each sky pixel's colour cast as displayed (8-bit AgX, like the finding's frames, dither off in both engines):
    a clear sky keeps red <= green <= blue, so the cast is how far a pixel departs from that order, max(r - g, g - b,
    0): a red, green or magenta band departs by many levels, near-grey haze by a level or two. Rows at or below the
    horizon (bottom-up) are 0, so the ground never counts. Smoothed over 5 x 5 pixels: render noise averages out, a
    band several pixels wide stays."""
    scene.view_settings.view_transform = "AgX"
    scene.render.dither_intensity = 0.0
    path = str(sl.OUT / ("%s.png" % name))
    scene.render.filepath = path
    scene.render.image_settings.file_format, scene.render.image_settings.color_depth = "PNG", "8"
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(path, check_existing=False)
    pixels = np.array(image.pixels[:], dtype=np.float32).reshape(image.size[1], image.size[0], 4)[..., :3]
    bpy.data.images.remove(image)
    r, g, b = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    cast = np.maximum(np.maximum(r - g, g - b), 0.0)
    if horizon_row + 2 >= cast.shape[0]:
        return None   # No sky in the frame: nothing measured (the check fails rather than pass empty).
    cast[:max(0, horizon_row + 2)] = 0.0
    padded = np.pad(cast, 2, mode="edge")
    return sum(padded[i:i + cast.shape[0], j:j + cast.shape[1]] for i in range(5) for j in range(5)) / 25.0


def haze_ring_parity():
    """Launch-video's finding (2.2.0 trial cb29104a1f1): EEVEE drew a coloured ring around a sun just out of frame,
    through light haze. The haze's EEVEE output scatters isotropically (sky_nodes.build_haze), so at every place in the
    same frame EEVEE's colour cast stays within RING_BAND of Cycles' there (a Cycles cast elsewhere hides nothing)."""
    casts = {}
    for engine in ("CYCLES", "EEVEE"):
        scene = sl.empty_scene(engine, size=(240, 135), samples=32)
        sl.plane(scene, "Ground", 400.0, sl.material("Ground"))
        sky_system.apply(scene, {"sun": {"elevation": 55.0, "azimuth": 60.0}, "haze": "LIGHT"})
        sky = next(n for n in scene.world.node_tree.nodes if n.type == "TEX_SKY")
        yaw = math.atan2(math.sin(sky.sun_rotation), math.cos(sky.sun_rotation)) - math.radians(48.0)
        view = (math.sin(yaw) * math.cos(math.radians(20.0)), math.cos(yaw) * math.cos(math.radians(20.0)),
                math.sin(math.radians(20.0)))   # The sun about 48 degrees right of a 28 mm view: just off frame.
        sl.camera(scene, (0.0, 0.0, 1.7), (view[0], view[1], 1.7 + view[2]), lens=28.0)
        _column, horizon = sl.pixel_of(scene, (1000.0 * view[0], 1000.0 * view[1], 1.7))
        casts[engine] = _cast_map(scene, "haze-ring-%s" % engine.lower(), int(round(horizon)))
    if any(cast is None for cast in casts.values()):
        REPORT.check("eevee_haze_draws_no_ring_around_the_sun", False, "no sky rows in a frame")
        return
    excess = float((casts["EEVEE"] - casts["CYCLES"]).max())
    REPORT.fact("haze_ring_excess", {"excess": excess, "eevee_max": float(casts["EEVEE"].max()),
                                     "cycles_max": float(casts["CYCLES"].max())})
    REPORT.check("eevee_haze_draws_no_ring_around_the_sun", excess <= RING_BAND, "%.4f" % excess)

def main():
    try:
        for phase in (sky_parity, fog_parity, power_parity, gobo_parity, haze_ring_parity):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_LIGHT_EEVEE", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
