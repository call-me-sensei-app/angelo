# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A star's disc through Cycles' denoiser (doc/angelo/sky_atmosphere.rst, "The star").

Background, Cycles on the CPU. A blue star (12,000 K) with limb darkening 0.6 is seen through a long lens: a small
disc (about 3 pixels across, under half of a 5x5 box) and a large one (about 14 pixels, held out). Each is rendered
with few samples and Denoise off, with few samples and Denoise on (OpenImageDenoise), and with many samples and Denoise
off as the reference. For each, the report records the disc's light, its colour (red over blue of the light above the
sky) and, for the large disc, its edge over centre, each as a ratio to the reference. Coordinated with light-sky's
background bypass (the denoiser leaves the directly seen background's fine detail out): its proof runs this case with
both merged and requires the small disc's colour and limb closer to the reference than without the bypass; here, on
the star alone, the checks are only that the denoised disc keeps its light and its colour within loose bounds, so the
numbers are the baseline. Writes sky-star-denoise.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import math
import traceback

import bpy
import numpy as np
from mathutils import Vector

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import sky_spec, sky_system  # noqa: E402

REPORT = sl.Report("sky-star-denoise.json")
SUN = {"elevation": 32.0, "azimuth": 140.0}
STAR = {"star": "BLUE_STAR", "limb_darkening": 0.6}
SIZE = 96
SENSOR = 36.0


def shot(lens, samples, denoise, label):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine, scene.cycles.device = "CYCLES", "CPU"
    scene.cycles.samples, scene.cycles.seed, scene.cycles.use_adaptive_sampling = samples, 3, False
    scene.cycles.use_denoising = denoise
    if denoise:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.render.resolution_x = scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "Standard"
    direction = sky_spec.sun_direction(SUN["elevation"], SUN["azimuth"])
    cam = sl.camera(scene, (0.0, 0.0, 0.0), tuple(Vector(direction) * 10.0), lens=lens)
    cam.data.sensor_fit, cam.data.sensor_width = "HORIZONTAL", SENSOR
    sky_system.apply(scene, dict(STAR, sun=SUN, clouds="CLEAR"))
    return sl.render(scene, "denoise-%s" % label)[..., :3]


def disc_of(pixels, radius_px):
    """The disc's light above the sky around it: its total, its colour (red over blue) and edge over centre."""
    lum = sl.luminance(pixels)
    sky = np.median(pixels.reshape(-1, 3), axis=0)
    excess = np.clip(pixels - sky, 0.0, None)
    light = sl.luminance(excess)
    rows, cols = np.indices(light.shape)
    weight = light / max(float(light.sum()), 1e-12)
    cy, cx = float((rows * weight).sum()), float((cols * weight).sum())
    near = np.hypot(rows - cy, cols - cx) <= radius_px + 1.5
    rgb = excess[near].sum(axis=0)
    facts = {"light": float(light[near].sum()), "red_over_blue": float(rgb[0] / max(rgb[2], 1e-12)),
             "peak": float(lum.max())}
    if radius_px >= 4.0:   # Resolved: the limb, as the star suite measures it.
        distance = np.hypot(rows - cy, cols - cx) / radius_px
        centre, edge = float(light[distance < 0.25].mean()), float(light[(distance > 0.75) & (distance < 0.88)].mean())
        facts["edge_over_centre"] = edge / max(centre, 1e-12)
    return facts


def disc_phase():
    angle = math.radians(sky_spec.resolve(dict(STAR, sun=SUN))["star"]["angle"])
    results = {}
    for size, lens in (("small", 475.0), ("large", 2200.0)):
        radius_px = angle / 2.0 / (SENSOR / lens / SIZE)
        found = {label: disc_of(shot(lens, samples, denoise, "%s-%s" % (size, label)), radius_px)
                 for label, samples, denoise in (("reference", 1024, False), ("noisy", 16, False),
                                                 ("denoised", 16, True))}
        ref = found["reference"]
        for label in ("noisy", "denoised"):
            found[label]["to_reference"] = {key: found[label][key] / max(ref[key], 1e-12)
                                            for key in ("light", "red_over_blue", "edge_over_centre") if key in ref}
        found["radius_px"] = radius_px
        results[size] = found
    REPORT.fact("discs", results)
    import _cycles   # The capability Cycles' own denoiser menu reads.
    REPORT.fact("denoiser_built", bool(getattr(_cycles, "with_openimagedenoise", False)))
    small, large = results["small"], results["large"]
    REPORT.check("small_disc_is_under_half_a_5x5_box", math.pi * small["radius_px"] ** 2 < 12.5, str(small["radius_px"]))
    REPORT.check("large_disc_is_resolved", large["radius_px"] > 5.0, str(large["radius_px"]))
    REPORT.check("reference_disc_is_blue", small["reference"]["red_over_blue"] < 1.0
                 and large["reference"]["red_over_blue"] < 1.0, str(results))
    REPORT.check("reference_limb_darkens_the_edge", large["reference"]["edge_over_centre"] < 0.85, str(large))
    for size in ("small", "large"):
        kept = results[size]["denoised"]["to_reference"]
        REPORT.check("denoised_%s_disc_keeps_its_light" % size, 0.6 < kept["light"] < 1.4, str(kept))
        REPORT.check("denoised_%s_disc_stays_blue" % size, results[size]["denoised"]["red_over_blue"] < 1.0, str(kept))


def main():
    try:
        disc_phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_STAR_DENOISE", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
