# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky Texture's star in EEVEE against Cycles (doc/angelo/sky_atmosphere.rst, "The star"). Needs a GPU: EEVEE's
first render on a machine without OpenGL ends Blender.

Angelo's ``sun_temperature`` and ``limb_darkening`` are evaluated by Cycles' kernel (SVM) and by EEVEE's shader from
the same intern/sky tables. Rendered by both engines, the same skies agree: the sky away from the sun reddens by the
same factor (red over blue) for a red dwarf, and its brightness is the sun's at the same luminance; a disc seen
through a long lens darkens to its edge by the same profile (edge over centre) for two coefficients. A node made in
this build reads the sun's 5772 K and 0.6. A bare Sky Texture (no Sky and Sun) in both scattering models, rendered by
Cycles' SVM kernel, its OSL shader and EEVEE: the same reddening, the same sky at the coolest temperature channel by
channel, the disc alone (with it less without it) drawn, doubling with its intensity below EEVEE's radiance cap and
keeping its light at limb coefficients 0 and 1, and each renderer's own output sign (EEVEE and OSL signed, SVM
clamped) through a Less Than before the Background. Needs Cycles built with OSL. (Cycles on a GPU is not run here: the
lane machines have none; the GPU kernel is the SVM source compiled for it.) The disc's whole light is the same at
every diameter, the smallest Sky and Sun draws included, and EEVEE's sun light extracted from its world probe lights
the ground as Cycles does for a star smaller than a probe texel. The bands are fixed here, before any run, for every case;
every number is reported (sky-star-eevee.json under ANGELO_QA_DIR).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import traceback

import bpy
import numpy as np
from mathutils import Vector

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import sky_spec, sky_system  # noqa: E402

REPORT = sl.Report("sky-star-eevee.json")
REDDEN_BAND = 0.10       # EEVEE's sky reddening (red/blue of the star over the sun's) within 10 % of Cycles'.
LUMINANCE_BAND = 0.15    # The star's sky luminance over the sun's, within 0.15 of Cycles' ratio.
LIMB_BAND = 0.08         # The disc's edge-over-centre within 0.08 of Cycles'.
SUN = {"elevation": 28.0, "azimuth": 150.0}


def sky_colour(engine, request):
    """Mean RGB of the sky looking away from the sun (north-east, 20 degrees up), linear."""
    scene = sl.empty_scene(engine, size=(48, 48), samples=16)
    sl.camera(scene, (0.0, 0.0, 0.0), tuple(Vector(sky_spec.sun_direction(20.0, 30.0)) * 10.0), lens=35.0)
    sky_system.apply(scene, dict(request, sun=SUN))
    return sl.render(scene, "star-sky-%s-%s" % (engine, request.get("star", "SUN")))[..., :3].reshape(-1, 3).mean(0)


def disc_profile(engine, limb):
    """(edge over centre) of the disc's luminance through a long lens, above the sky behind it."""
    scene = sl.empty_scene(engine, size=(96, 96), samples=16)
    lens = 1600.0
    sl.camera(scene, (0.0, 0.0, 0.0), tuple(Vector(sky_spec.sun_direction(SUN["elevation"], SUN["azimuth"])) * 10.0),
              lens=lens)
    scene.camera.data.sensor_fit, scene.camera.data.sensor_width = "HORIZONTAL", 36.0
    sky_system.apply(scene, {"sun": SUN, "limb_darkening": limb})
    pixels = sl.luminance(sl.render(scene, "star-disc-%s-%s" % (engine, limb))[..., :3])
    disc = np.clip(pixels - float(np.median(pixels)), 0.0, None)
    rows, cols = np.indices(disc.shape)
    weight = disc / max(float(disc.sum()), 1e-12)
    cy, cx = float((rows * weight).sum()), float((cols * weight).sum())
    half_px = np.radians(sky_spec.sky_star.SUN_ANGLE) / 2.0 / (36.0 / lens / 96.0)
    r = np.hypot(rows - cy, cols - cx) / half_px
    return float(disc[(r > 0.7) & (r < 0.85)].mean() / max(float(disc[r < 0.25].mean()), 1e-12))


ENGINES = ("CYCLES", "CYCLES_OSL", "EEVEE")
OSL_BAND = 0.02          # Cycles' OSL shader against its SVM kernel: the same code, within 2 %.


def raw_sky(engine, model, temperature, limb=0.6, at_sun=False, intensity=1.0, disc=True, air=None, sign=False,
            elevation=None, profile=False):
    """(mean RGB, brightest channel) of a bare Sky Texture World (no Sky and Sun): the sky away from the sun, or the
    disc through a long lens. ``CYCLES_OSL`` renders Cycles with its OSL shading system. ``air``: (air, aerosol,
    ozone) densities. ``sign``: the World shows 1 where the texture's green is below zero and 0 elsewhere (Separate
    Color, Less Than before the Background, so the World output's own handling of negatives cannot hide it).
    ``profile``: instead, (the disc's edge over its centre, the limb coefficient the node stored after assignment)."""
    scene = sl.empty_scene("EEVEE" if engine == "EEVEE" else "CYCLES", size=(48, 48), samples=16)
    if engine == "CYCLES_OSL":
        scene.cycles.shading_system = True
    nodes, links = scene.world.node_tree.nodes, scene.world.node_tree.links
    sky = nodes.new("ShaderNodeTexSky")
    up = SUN["elevation"] if elevation is None else elevation
    sky.sky_type, sky.sun_elevation, sky.sun_rotation = model, np.radians(up), 0.0
    sky.sun_temperature, sky.limb_darkening, sky.sun_intensity = temperature, limb, intensity
    sky.sun_disc = disc
    stored = float(sky.limb_darkening)
    if air is not None:
        sky.air_density, sky.aerosol_density, sky.ozone_density = air
    if sign:
        split = nodes.new("ShaderNodeSeparateColor")
        below = nodes.new("ShaderNodeMath")
        below.operation, below.inputs[1].default_value = "LESS_THAN", 0.0
        links.new(sky.outputs["Color"], split.inputs["Color"])
        links.new(split.outputs["Green"], below.inputs[0])
        links.new(below.outputs["Value"], nodes["Background"].inputs["Color"])
    else:
        links.new(sky.outputs["Color"], nodes["Background"].inputs["Color"])
    # The node's sun at rotation 0 is azimuth 0 (sky_spec.sky_rotation); the sky looked at is behind, 20 degrees up.
    sun = Vector(sky_spec.sun_direction(up, 0.0))
    away = Vector(sky_spec.sun_direction(20.0, 150.0))
    target = sun if at_sun else away
    sl.camera(scene, (0.0, 0.0, 0.0), tuple(target * 10.0), lens=1600.0 if at_sun else 35.0)
    name = "raw-%s-%s-%d-%s-%g%s%s%s" % (engine, model, temperature, limb, intensity, "-sun" if at_sun else "",
                                       "" if disc else "-nodisc", "-sign" if sign else "")
    pixels = sl.render(scene, name)[..., :3]
    if profile:   # (the disc's edge over its centre, the value the node stored): the limb law's own shape.
        size = pixels.shape[0]
        lum = sl.luminance(pixels)
        disc_only = np.clip(lum - float(np.median(lum)), 0.0, None)
        rows, cols = np.indices(disc_only.shape)
        half_px = np.radians(sky_spec.sky_star.SUN_ANGLE) / 2.0 / (36.0 / 1600.0 / size)
        r = np.hypot(rows - (size - 1) / 2.0, cols - (size - 1) / 2.0) / half_px
        edge, centre = disc_only[(r > 0.7) & (r < 0.85)].mean(), disc_only[r < 0.25].mean()
        return float(edge / max(float(centre), 1e-12)), stored
    rgb = pixels.reshape(-1, 3)
    return rgb.mean(0), float(rgb.max())


def raw_checks():
    """Both scattering models in each renderer: a red dwarf's reddening (red over blue against the sun's) agrees, the
    OSL shader matches the SVM kernel, and at the node's coolest temperature (800 K) every renderer draws the same sky,
    channel by channel; the disc alone (a render with it less one without) is there, scales with its intensity below
    EEVEE's radiance cap, and keeps the sun's flux at limb coefficients 0 and 1; each renderer keeps Blender's own
    output sign (EEVEE and OSL signed, SVM clamped: a sun through dense ozone gives the disc a negative green). The
    OSL renders count only in a build with OSL (else Cycles falls back to SVM)."""
    import _cycles
    REPORT.check("osl_is_built", bool(getattr(_cycles, "with_osl", False)), "Cycles built without OSL")
    for model in ("MULTIPLE_SCATTERING", "SINGLE_SCATTERING"):
        colour = {(engine, t): raw_sky(engine, model, t)[0] for engine in ENGINES for t in (5772.0, 3200.0, 800.0)}
        redden = {engine: (colour[engine, 3200.0][0] / colour[engine, 3200.0][2])
                  / (colour[engine, 5772.0][0] / colour[engine, 5772.0][2]) for engine in ENGINES}
        REPORT.fact("raw_redden_%s" % model, redden)
        REPORT.check("raw_%s_redden_eevee" % model.lower(), abs(redden["EEVEE"] / redden["CYCLES"] - 1) < REDDEN_BAND,
                     str(redden))
        REPORT.check("raw_%s_redden_osl" % model.lower(), abs(redden["CYCLES_OSL"] / redden["CYCLES"] - 1) < OSL_BAND,
                     str(redden))
        cool = {engine: colour[engine, 800.0].tolist() for engine in ENGINES}
        REPORT.fact("raw_800k_sky_%s" % model, cool)
        scale = max(abs(v) for v in colour["CYCLES", 800.0])
        REPORT.check("raw_%s_800k_sky_agrees" % model.lower(), all(
            abs(a - b) <= LUMINANCE_BAND * scale for e in ENGINES
            for a, b in zip(colour[e, 800.0], colour["CYCLES", 800.0])), str(cool))
    for model in ("MULTIPLE_SCATTERING", "SINGLE_SCATTERING"):
        # The disc dimmed (sun_intensity) so it stays below EEVEE's radiance cap (65,504), and measured alone: the
        # render with it less the same render without it. A capped disc would read as the same flux whatever its
        # limb, and a missing one as a ratio of one.
        def disc_alone(engine, limb, intensity):
            shot = raw_sky(engine, model, 5772.0, limb, at_sun=True, intensity=intensity)
            bare = raw_sky(engine, model, 5772.0, limb, at_sun=True, intensity=intensity, disc=False)
            return float(sl.luminance(shot[0]) - sl.luminance(bare[0])), float(sl.luminance(bare[0])), shot[1]
        shots = {(engine, limb, i): disc_alone(engine, limb, i) for engine in ENGINES
                 for limb, i in ((0.0, 1e-3), (0.6, 1e-3), (1.0, 1e-3), (0.6, 2e-3))}
        REPORT.fact("raw_%s_disc_alone" % model, {"%s %s %g" % k: v[0] for k, v in shots.items()})
        REPORT.check("raw_%s_disc_is_drawn" % model.lower(), all(
            shots[e, 0.6, 1e-3][0] > shots[e, 0.6, 1e-3][1] for e in ENGINES), str(shots))
        doubled = {e: shots[e, 0.6, 2e-3][0] / max(shots[e, 0.6, 1e-3][0], 1e-12) for e in ENGINES}
        REPORT.fact("raw_%s_disc_doubles" % model, doubled)
        REPORT.check("raw_%s_disc_below_the_cap" % model.lower(),
                     all(abs(v - 2.0) < 0.1 for v in doubled.values()), str(doubled))
        for limb in (0.0, 1.0):
            # The disc's light is the sun's at any coefficient: its light through the lens barely moves.
            kept = {e: shots[e, limb, 1e-3][0] / max(shots[e, 0.6, 1e-3][0], 1e-12) for e in ENGINES}
            REPORT.fact("raw_%s_limb_%s_flux_kept" % (model, limb), kept)
            REPORT.check("raw_%s_limb_%s_flux_kept" % (model.lower(), limb),
                         all(abs(v - 1.0) < 0.05 for v in kept.values()), str(kept))
    # Raw limb coefficients (review of 43ea7b2302c): one that is not a number draws as the sun's 0.6, a subnormal one
    # as 0 (a thread that flushes denormals must not read it as not finite), in every renderer.
    # The disc's edge over its centre (the limb law's shape, which the whole disc's light deliberately hides): 0 and
    # 0.6 must differ, a NaN must draw as 0.6 and a subnormal as 0. Python assigns through float32 and may flush a
    # subnormal to zero there: what the node stored is reported, and the subnormal case counts only when it reached it.
    raw, stored = {}, {}
    for engine in ENGINES:
        raw[engine], stored[engine] = {}, {}
        for name, limb in (("nan", float("nan")), ("sun", 0.6), ("subnormal", 1e-40), ("zero", 0.0)):
            raw[engine][name], stored[engine][name] = raw_sky(engine, "MULTIPLE_SCATTERING", 5772.0, limb,
                                                              at_sun=True, intensity=1e-3, profile=True)
    REPORT.fact("raw_limb_profiles", raw)
    REPORT.fact("raw_limb_stored", {e: {k: repr(v) for k, v in values.items()} for e, values in stored.items()})
    REPORT.check("raw_limb_profiles_separate_0_from_0_6", all(
        v["zero"] - v["sun"] > 0.1 for v in raw.values()), str(raw))
    REPORT.check("raw_limb_not_a_number_is_the_suns", all(
        abs(v["nan"] - v["sun"]) < 0.01 for v in raw.values()), str(raw))
    # A subnormal counts only where it reached the node (Python assigns through float32 and may flush it): where it
    # did not, the case is reported as not exercised here; the bit-level rule is the native test's
    # (intern/cycles/test/scene_sky_limb_test.cpp, under flush-to-zero).
    reached = [e for e in ENGINES if stored[e]["subnormal"] != 0.0]
    REPORT.fact("raw_limb_subnormal_exercised_in", reached)
    if reached:
        REPORT.check("raw_limb_subnormal_is_zero", all(
            abs(raw[e]["subnormal"] - raw[e]["zero"]) < 0.01 for e in reached), str(raw))
    # The output's sign (review of 1d5888af02f): a sun 60 degrees up through dense ozone and no air or aerosols leaves
    # the disc a negative green in Linear Rec.709; EEVEE and OSL keep it, SVM clamps it (Blender's own behaviour).
    negative = {engine: raw_sky(engine, "MULTIPLE_SCATTERING", 5772.0, at_sun=True, air=(0.0, 0.0, 200.0),
                                sign=True, elevation=60.0)[1] for engine in ENGINES}
    REPORT.fact("raw_negative_green_seen", negative)
    REPORT.check("each_renderer_keeps_blenders_sign", negative["EEVEE"] == 1.0 and negative["CYCLES_OSL"] == 1.0
                 and negative["CYCLES"] == 0.0, str(negative))


def disc_frame(engine, model, temperature, diameter, disc=True, samples=16, lens=6400.0):
    """Scene-linear RGB of the Environment pass (the World as each renderer accumulates it, before EEVEE's
    brightness-weighted resolve of the Combined image) of a bare Sky Texture's disc through a 6,400 mm lens: a
    0.0056 rad frame holding a 0.002 rad disc whole and a 0.0005 rad one about four pixels across."""
    import OpenImageIO as oiio
    scene = sl.empty_scene("EEVEE" if engine == "EEVEE" else "CYCLES", size=(48, 48), samples=samples)
    if engine == "CYCLES_OSL":
        scene.cycles.shading_system = True
    scene.view_layers[0].use_pass_environment = True
    nodes, links = scene.world.node_tree.nodes, scene.world.node_tree.links
    sky = nodes.new("ShaderNodeTexSky")
    sky.sky_type, sky.sun_elevation, sky.sun_rotation = model, np.radians(SUN["elevation"]), 0.0
    sky.sun_temperature, sky.sun_intensity, sky.sun_size, sky.sun_disc = temperature, 1e-6, diameter, disc
    links.new(sky.outputs["Color"], nodes["Background"].inputs["Color"])
    sun = Vector(sky_spec.sun_direction(SUN["elevation"], 0.0))
    sl.camera(scene, (0.0, 0.0, 0.0), tuple(sun * 10.0), lens=lens)
    suffix = "" if lens == 6400.0 else "-l%d" % int(lens)
    path = str(sl.OUT / ("disc-%s-%s-%d-%g-%s-%d%s.exr" % (engine, model, temperature, diameter, int(disc), samples,
                                                           suffix)))
    scene.render.filepath = path
    scene.render.image_settings.media_type = "MULTI_LAYER_IMAGE"   # Blender 5: every pass in one OpenEXR.
    scene.render.image_settings.color_depth = "32"
    bpy.ops.render.render(write_still=True)
    return environment_rgb(oiio, path)


def environment_rgb(oiio, path):
    """The Environment pass's R, G and B from a multilayer OpenEXR: in whichever part holds it (Blender writes a
    part per pass unless interleaved), by its full channel names (``<layer>.Environment.<channel>``)."""
    parts = oiio.ImageBuf(path).nsubimages
    for part in range(max(parts, 1)):
        image = oiio.ImageBuf(path, part, 0)
        names = [str(name).split(".") for name in image.spec().channelnames]
        found = {c: next((i for i, n in enumerate(names) if n[-2:] == ["Environment", c]), None) for c in "RGB"}
        if None not in found.values():
            pixels = image.get_pixels(oiio.FLOAT)
            return np.stack([pixels[..., found[c]] for c in "RGB"], -1)
    raise RuntimeError("no Environment pass in %s (%d parts)" % (path, parts))


def disc_energy_checks():
    """Audit #306: the disc's whole light (the Environment pass with it less one without, summed over a frame that
    holds it) is the same at the smallest diameter Sky and Sun draws (0.0005 rad) as at twice and four times it, in
    both scattering models, for the sun and a hot star, in Cycles' SVM kernel (the CPU path; its GPU kernel is the same
    source), its OSL shader and EEVEE (the GPU path). A 1 - cos solid angle in float gave the smallest disc about half
    its light. Each renderer must draw the size asked for (the footprint grows with the diameter, about 16 times in
    area from 0.0005 to 0.002 rad, and stays inside the frame), and one-sample renders show no sample at EEVEE's
    radiance cap (65,504) in any of R, G or B (EEVEE clamps by the strongest channel), which averaging could hide."""
    energy, area, edge, peak, finite, spread = {}, {}, {}, {}, {}, {}
    for model in ("MULTIPLE_SCATTERING", "SINGLE_SCATTERING"):
        for temperature in (5772.0, 12000.0):
            for engine in ENGINES:
                for diameter in (0.0005, 0.001, 0.002):
                    key = "%s %s %d %g" % (engine, model, temperature, diameter)
                    alone = sl.luminance(disc_frame(engine, model, temperature, diameter)
                                         - disc_frame(engine, model, temperature, diameter, disc=False))
                    energy[key] = float(alone.sum())
                    lit = alone > 0.01 * float(alone.max())
                    area[key] = int(lit.sum())
                    weight = np.clip(alone, 0.0, None)
                    ys, xs = np.indices(weight.shape)
                    total = max(float(weight.sum()), 1e-12)
                    cy, cx = float((weight * ys).sum()) / total, float((weight * xs).sum()) / total
                    spread[key] = float(np.sqrt((weight * ((ys - cy) ** 2 + (xs - cx) ** 2)).sum() / total))
                    edge[key] = bool(lit[0].any() or lit[-1].any() or lit[:, 0].any() or lit[:, -1].any())
                one = disc_frame(engine, model, temperature, 0.0005, samples=1)   # RGB, never a luminance.
                finite["%s %s %d" % (engine, model, temperature)] = bool(np.isfinite(one).all())
                peak["%s %s %d" % (engine, model, temperature)] = float(np.nan_to_num(one, nan=np.inf).max())
    REPORT.fact("disc_energy", energy)
    REPORT.fact("disc_footprint_pixels", area)
    REPORT.fact("disc_one_sample_peak", peak)
    REPORT.check("disc_one_sample_finite", all(finite.values()), str([k for k, v in finite.items() if not v]))
    REPORT.check("disc_one_sample_below_the_cap", max(peak.values()) < 65504.0, str(max(peak.values())))
    REPORT.check("disc_inside_the_frame", not any(edge.values()), str([k for k, v in edge.items() if v]))
    # The size drawn is the disc's light-weighted RMS radius, whatever its antialiasing: a disc filtered to the pixel it
    # is sampled in (EEVEE, r8 of 27860b63ab8) spreads a faint skirt the count of pixels above 1% of the peak read as
    # size (a 2-pixel disc counted 52 pixels to Cycles' 27), as Cycles' own pixel filter does at a smaller scale. A
    # uniform disc's RMS radius is its radius over sqrt(2), so doubling the diameter about doubles it (less at the
    # smallest, where the pixel's own width adds): a renderer drawing 0.001 rad as either neighbour leaves a step near 1.
    REPORT.fact("disc_rms_radius_pixels", {key: round(value, 3) for key, value in spread.items()})
    grows = {key[:-len(" 0.0005")]: spread[key.replace(" 0.0005", " 0.002")] / max(spread[key], 1e-6)
             for key in spread if key.endswith(" 0.0005")}
    REPORT.fact("disc_rms_0.002_over_smallest", grows)
    REPORT.check("disc_drawn_at_the_size_asked", all(2.5 < v < 5.5 for v in grows.values()), str(grows))
    steps = {"%s %s" % (key[:-len(" 0.0005")], step): spread[key.replace(" 0.0005", " %g" % big)]
             / max(spread[key.replace(" 0.0005", " %g" % small)], 1e-6)
             for key in spread if key.endswith(" 0.0005") for step, small, big in (("0.001/0.0005", 0.0005, 0.001),
                                                                                    ("0.002/0.001", 0.001, 0.002))}
    REPORT.fact("disc_rms_each_doubling", steps)
    REPORT.check("disc_each_diameter_drawn_at_its_size", all(1.3 < v < 2.8 for v in steps.values()), str(steps))
    ratios = {key[:-len(" 0.0005")]: energy[key] / max(energy[key.replace(" 0.0005", " 0.002")], 1e-12)
              for key in energy if key.endswith(" 0.0005")}
    middle = {key: energy[key + " 0.001"] / max(energy[key + " 0.002"], 1e-12) for key in ratios}
    REPORT.fact("disc_energy_smallest_over_0.002", ratios)
    REPORT.fact("disc_energy_0.001_over_0.002", middle)
    REPORT.check("disc_energy_conserved_across_diameters", all(
        abs(v - 1.0) < 0.05 for v in list(ratios.values()) + list(middle.values())), str(ratios))
    # A disc smaller than a pixel (0.0001 rad, under half a pixel across its radius) keeps its light in EEVEE (r8 SHOULD:
    # the smallest camera disc was four pixels across). Cycles finds it with too few camera samples to compare at 16.
    sub = {}
    for temperature in (5772.0, 12000.0):
        key = "EEVEE MULTIPLE_SCATTERING %d" % temperature
        alone = sl.luminance(disc_frame("EEVEE", "MULTIPLE_SCATTERING", temperature, 0.0001)
                             - disc_frame("EEVEE", "MULTIPLE_SCATTERING", temperature, 0.0001, disc=False))
        sub[key] = float(alone.sum()) / max(energy[key + " 0.002"], 1e-12)
    REPORT.fact("disc_energy_subpixel_over_0.002", sub)
    REPORT.check("disc_energy_kept_below_a_pixel", all(abs(v - 1.0) < 0.05 for v in sub.values()), str(sub))


def disc_handover_checks():
    """The camera view's sub-pixel Gaussian and hard disc hand over continuously across 1 to 2 pixels in radius at
    constant unobscured flux: no energy jump, no abrupt image step across the transition, and just above 2 pixels the
    disc is resolved at its hard-disc footprint rather than widened by a Gaussian."""
    lens = 1600.0
    pixel = 36.0 / lens / 48.0
    radii = (0.75, 0.95, 1.05, 1.25, 1.5, 1.75, 1.95, 2.05, 2.25)
    bare = disc_frame("EEVEE", "MULTIPLE_SCATTERING", 5772.0, 2.0 * radii[-1] * pixel, disc=False, lens=lens)
    frames = {r: sl.luminance(disc_frame("EEVEE", "MULTIPLE_SCATTERING", 5772.0, 2.0 * r * pixel, lens=lens) - bare)
              for r in radii}
    ref = max(float(frames[radii[-1]].sum()), 1e-12)
    energy = {str(r): float(frames[r].sum()) / ref for r in radii}
    steps = {"%g->%g" % (a, b): float(np.abs(frames[b] - frames[a]).sum()) / max(float(frames[a].sum()), 1e-12)
             for a, b in zip(radii, radii[1:])}
    r_res = radii[-1]
    eevee_area = int((frames[r_res] > 0.01 * float(frames[r_res].max())).sum())
    cycles_bare = disc_frame("CYCLES", "MULTIPLE_SCATTERING", 5772.0, 2.0 * r_res * pixel, disc=False, lens=lens)
    cycles_disc = sl.luminance(
        disc_frame("CYCLES", "MULTIPLE_SCATTERING", 5772.0, 2.0 * r_res * pixel, lens=lens) - cycles_bare)
    cycles_area = int((cycles_disc > 0.01 * float(cycles_disc.max())).sum())
    area_ratio = eevee_area / max(cycles_area, 1)
    lum_ratio = float(frames[r_res].sum()) / max(float(cycles_disc.sum()), 1e-12)
    REPORT.fact("eevee_disc_handover_energy", energy)
    REPORT.fact("eevee_disc_handover_steps", steps)
    REPORT.fact("eevee_disc_handover_resolved_area",
                {"r_px": r_res, "eevee": eevee_area, "cycles": cycles_area, "ratio": area_ratio,
                 "luminance_ratio": lum_ratio})
    REPORT.check("eevee_disc_handover_conserves_energy", all(abs(v - 1.0) < 0.05 for v in energy.values()),
                 str(energy))
    REPORT.check("eevee_disc_handover_continuous", all(v < 0.30 for v in steps.values()), str(steps))
    REPORT.check("eevee_disc_handover_resolved_footprint",
                 eevee_area > 0 and cycles_area > 0 and 0.75 < area_ratio < 1.35,
                 "EEVEE %d px vs Cycles %d px (ratio %.3f)" % (eevee_area, cycles_area, area_ratio))
    REPORT.check("eevee_disc_handover_resolved_luminance", abs(lum_ratio - 1.0) < 0.05,
                 "EEVEE/Cycles %.4f" % lum_ratio)


def orange_dwarf_elevation_checks():
    """Orange Dwarf crosses ~2.08 texels near 15.4 deg at azimuth 0/90 and ~3.0 cubemap texels near 23 deg at
    azimuth 38 on EEVEE's default 512-pixel world probe face. Evaluating probe texel size once at sun_dir (covering
    both cubemap and octahedral grids) with a smooth hand-over keeps extracted sunlight smooth across all azimuths
    without the ~5-6% jumps of a hard or per-fragment cutoff (reviews of b94a8b151af and ddf5238e253)."""
    def ground_at(elevation, azimuth):
        scene = sl.pole_scene(engine="EEVEE", size=(32, 32), samples=8)
        sky_system.apply(scene, {"sun": {"elevation": elevation, "azimuth": azimuth}, "star": "ORANGE_DWARF",
                                 "clouds": "CLEAR"})
        pixels = sl.render(scene, "od-elev-%.2f-%g" % (elevation, azimuth))
        return float(np.mean(sl.luminance(pixels[:6, :, :3])))

    dense_specs = (
        (0.0, [round(14.8 + 0.05 * i, 2) for i in range(29)]),     # 14.80..16.20 deg across 15.4 deg.
        (38.0, [round(21.0 + 0.1 * i, 2) for i in range(41)]),     # 21.00..25.00 deg across 23 deg off-axis.
        (90.0, [round(14.8 + 0.05 * i, 2) for i in range(29)]),    # 14.80..16.20 deg on orthogonal face.
    )
    dense_report = {}
    for azimuth, elevs in dense_specs:
        vals = [ground_at(e, azimuth) for e in elevs]
        norms = [v / float(np.sin(np.radians(e))) for e, v in zip(elevs, vals)]
        rel_steps = [(b - a) / max(a, 1e-12) for a, b in zip(vals, vals[1:])]
        norm_steps = [(b - a) / max(a, 1e-12) for a, b in zip(norms, norms[1:])]
        max_rel = max(abs(s) for s in rel_steps)
        max_norm = max(abs(s) for s in norm_steps)
        min_rel = min(rel_steps)
        dense_report["az_%g" % azimuth] = {
            "elevations": elevs, "ground": [round(v, 6) for v in vals],
            "max_rel_step": round(max_rel, 5), "min_rel_step": round(min_rel, 5),
            "max_norm_step": round(max_norm, 5),
        }
        REPORT.check("eevee_orange_dwarf_elevation_smooth_az_%g" % azimuth,
                     max_rel < 0.01 and max_norm < 0.01 and min_rel > 0.0,
                     "max_rel=%.4f min_rel=%.4f max_norm=%.4f" % (max_rel, min_rel, max_norm))

    broad_elevs = (2.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0)
    broad_report = {}
    for azimuth in (0.0, 38.0, 90.0):
        broad_vals = [ground_at(e, azimuth) for e in broad_elevs]
        broad_report["az_%g" % azimuth] = {str(e): round(v, 6) for e, v in zip(broad_elevs, broad_vals)}
        REPORT.check("eevee_orange_dwarf_broad_elevation_monotonic_az_%g" % azimuth,
                     all(b > a for a, b in zip(broad_vals, broad_vals[1:])), str(broad_vals))

    REPORT.fact("orange_dwarf_dense_elevation", dense_report)
    REPORT.fact("orange_dwarf_broad_elevation", broad_report)


# Three bearings, and the first swept across a probe texel (about 0.18 degrees at 512-pixel faces) in thirds: a disc
# smaller than a texel must give the same light wherever it falls between the probe's samples (review r7); and the
# probe cube's seams (r8): the edge of a side face and the top one, the edge of two side faces, a three-face corner.
BEARINGS = ((28.0, 0.0), (28.0, 0.06), (28.0, 0.12), (32.0, 140.0), (45.0, 73.0), (45.0, 0.0), (28.0, 45.0),
            (35.26, 45.0))
SIZES = (0.09, 0.18, 0.36, 0.54, 0.72, 1.08, 1.44)   # Degrees across: a half to four probe texels in radius.


def ground_light_checks():
    """EEVEE extracts the sun's light from the world probe it captures the sky into: a disc smaller than a probe texel
    fell between its samples and lit the ground at a fifth of Cycles' (review r6 of ff52fc73036: the Blue Star, about
    0.13 degrees across, at 512-pixel probe faces). Each star's EEVEE light on a grey card, over Cycles', matches the
    Sun's at the same bearing, at three bearings (the texel grid falls differently under each)."""
    ground = {}
    for engine in ("BLENDER_EEVEE", "CYCLES"):
        for star in ("SUN", "BLUE_STAR", "RED_DWARF"):
            for elevation, azimuth in BEARINGS:
                scene = sl.pole_scene(size=(48, 48), samples=16)
                scene.render.engine = engine
                if engine == "CYCLES":
                    scene.cycles.device, scene.cycles.samples = "CPU", 32
                sky_system.apply(scene, {"sun": {"elevation": elevation, "azimuth": azimuth}, "star": star,
                                         "clouds": "CLEAR"})
                pixels = sl.render(scene, "ground-%s-%s-%g-%g" % (engine, star, elevation, azimuth))
                ground[engine, star, elevation, azimuth] = float(np.mean(sl.luminance(pixels[:8, :, :3])))
    REPORT.fact("ground_light", {"%s %s %g %g" % key: round(value, 5) for key, value in ground.items()})
    size_sweep_checks(ground)
    for elevation, azimuth in BEARINGS:   # Keyed by both angles: two bearings share an azimuth.
        sun = ground["BLENDER_EEVEE", "SUN", elevation, azimuth] / ground["CYCLES", "SUN", elevation, azimuth]
        REPORT.check("eevee_ground_light_sun_%g_%g_near_cycles" % (elevation, azimuth), abs(sun - 1.0) < 0.12,
                     "%.3f of Cycles'" % sun)   # The probe's extraction, the stock sun included (r8: 1.18 at a corner).
        for star in ("BLUE_STAR", "RED_DWARF"):
            ratio = ground["BLENDER_EEVEE", star, elevation, azimuth] / ground["CYCLES", star, elevation, azimuth]
            REPORT.check("eevee_ground_light_%s_%g_%g_as_the_suns" % (star.lower(), elevation, azimuth),
                         abs(ratio - sun) < 0.12, "%.3f vs the Sun's %.3f" % (ratio, sun))


def size_sweep_checks(ground):
    """r8 of 27860b63ab8: EEVEE's sun light extracted from the probe is the same light at every disc size, across the
    sizes where the disc goes from a filtered spot to a drawn disc (``SIZES``: half a texel to four in radius), at two
    bearings; Blender's disc keeps its light at any size, so Cycles' ground is constant and EEVEE's must be too."""
    light = {}
    for elevation, azimuth in ((28.0, 0.06), (35.26, 45.0)):
        for size in SIZES:
            scene = sl.pole_scene(size=(48, 48), samples=16)
            scene.render.engine = "BLENDER_EEVEE"
            sky_system.apply(scene, {"sun": {"elevation": elevation, "azimuth": azimuth}, "clouds": "CLEAR"})
            for node in scene.world.node_tree.nodes:
                if node.type == "TEX_SKY":
                    node.sun_size = np.radians(size)
            pixels = sl.render(scene, "sweep-%g-%g-%g" % (elevation, azimuth, size))
            light[elevation, azimuth, size] = float(np.mean(sl.luminance(pixels[:8, :, :3])))
    REPORT.fact("eevee_ground_by_disc_size", {"%g %g %g" % key: round(value, 5) for key, value in light.items()})
    for elevation, azimuth in ((28.0, 0.06), (35.26, 45.0)):
        values = [light[elevation, azimuth, size] for size in SIZES]
        spread = max(values) / max(min(values), 1e-12) - 1.0
        REPORT.check("eevee_ground_light_one_at_every_disc_size_%g_%g" % (elevation, azimuth), spread < 0.05,
                     "%.3f spread over %s" % (spread, ", ".join("%.4f" % v for v in values)))
    # The probe's three-face corner reads the sun as every other bearing does (decision #5: the stock one-sample
    # extraction gave 0.755 to 1.182 of Cycles' across these sizes; the footprint mean 1.051 to 1.094, against 1.067
    # away from the corner): each size's EEVEE light over Cycles' (whose disc keeps its light at any size) is within
    # 0.05 of the off-corner bearing's.
    away = {size: light[28.0, 0.06, size] / ground["CYCLES", "SUN", 28.0, 0.06] for size in SIZES}
    corner = {size: light[35.26, 45.0, size] / ground["CYCLES", "SUN", 35.26, 45.0] for size in SIZES}
    REPORT.fact("eevee_over_cycles_by_disc_size_corner_and_away",
                {"%g" % size: (round(corner[size], 3), round(away[size], 3)) for size in SIZES})
    REPORT.check("eevee_ground_light_at_the_probe_corner_as_away_from_it",
                 all(abs(corner[size] - away[size]) < 0.05 for size in SIZES),
                 "corner %s vs away %s" % (", ".join("%.3f" % corner[s] for s in SIZES),
                                           ", ".join("%.3f" % away[s] for s in SIZES)))


def main():
    try:
        world = bpy.data.worlds.new("Defaults")
        world.use_nodes = True
        made = world.node_tree.nodes.new("ShaderNodeTexSky")
        REPORT.check("a_new_sky_node_is_the_sun", abs(made.sun_temperature - 5772.0) < 1e-3
                     and abs(made.limb_darkening - 0.6) < 1e-6, "%s %s" % (made.sun_temperature, made.limb_darkening))
        colours = {(engine, star): sky_colour(engine, {"star": star} if star != "SUN" else {})
                   for engine in ("CYCLES", "EEVEE") for star in ("SUN", "RED_DWARF", "BLUE_STAR")}
        REPORT.fact("sky_colours", {"%s %s" % key: value.tolist() for key, value in colours.items()})
        for star in ("RED_DWARF", "BLUE_STAR"):
            redden = {engine: (colours[engine, star][0] / colours[engine, star][2])
                      / (colours[engine, "SUN"][0] / colours[engine, "SUN"][2]) for engine in ("CYCLES", "EEVEE")}
            bright = {engine: float(sl.luminance(colours[engine, star]) / sl.luminance(colours[engine, "SUN"]))
                      for engine in ("CYCLES", "EEVEE")}
            REPORT.fact("redden_%s" % star, redden)
            REPORT.fact("luminance_%s" % star, bright)
            REPORT.check("%s_sky_colour_engines_agree" % star.lower(),
                         abs(redden["EEVEE"] / redden["CYCLES"] - 1.0) < REDDEN_BAND, str(redden))
            REPORT.check("%s_sky_brightness_engines_agree" % star.lower(),
                         abs(bright["EEVEE"] - bright["CYCLES"]) < LUMINANCE_BAND, str(bright))
        REPORT.check("red_dwarf_reddens_and_blue_star_blues",
                     colours["CYCLES", "RED_DWARF"][0] / colours["CYCLES", "RED_DWARF"][2]
                     > colours["CYCLES", "SUN"][0] / colours["CYCLES", "SUN"][2]
                     > colours["CYCLES", "BLUE_STAR"][0] / colours["CYCLES", "BLUE_STAR"][2])
        for limb in (0.2, 0.9):
            profile = {engine: disc_profile(engine, limb) for engine in ("CYCLES", "EEVEE")}
            REPORT.fact("limb_%s" % limb, profile)
            REPORT.check("limb_%s_engines_agree" % limb, abs(profile["EEVEE"] - profile["CYCLES"]) < LIMB_BAND,
                         str(profile))
        raw_checks()
        disc_energy_checks()
        disc_handover_checks()
        orange_dwarf_elevation_checks()
        ground_light_checks()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
        REPORT.check("fixture_ran_to_the_end", False, REPORT.data["error"][-2000:])   # The receipt fails too.
    success = REPORT.finish()
    print("ANGELO_SKY_STAR_EEVEE", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
