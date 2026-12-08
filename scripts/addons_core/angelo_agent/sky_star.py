# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The star that lights Sky and Sun (doc/angelo/sky_atmosphere.rst, "The star"), pure Python: no Blender.

A star is stated by its colour temperature (K) and the irradiance it gives at the top of the atmosphere (W/m^2). A
blackbody's surface radiance depends on its temperature alone, so the two fix its apparent size too: irradiance is
``sigma T^4 sin^2(a)`` for the disc's angular radius ``a``, hence ``sin(a) = sin(a_sun) sqrt(E / E_sun) (T_sun / T)^2``
(``angle``; exact for a sphere at any size, not only a small disc). The Sun gives
1361 W/m^2 (IAU 2015 nominal solar irradiance) at 5772 K (IAU 2015 nominal effective temperature) and Blender draws its
disc 0.545 degrees across.

What the sky does with it (``sky_nodes``): the World's strength scales with ``E / E_sun``; the Sky Texture takes the
temperature (Angelo's ``sun_temperature``: intern/sky scales the sun's spectrum per wavelength by the ratio of two
blackbodies at the sun's luminance, so the sky and the disc are the star's exactly) and the disc's linear
limb-darkening coefficient (``limb_darkening``, at the disc's flux at the sun's 0.6); the disc takes the size above and
keeps the irradiance (Blender divides the sun's irradiance by the disc's solid angle, ``sky_multiple_scattering.cpp``,
so its disc gives the same light at any size).

Other stars are presets at the Sun's irradiance (a planet in its star's habitable zone), so the exposure stays and
only the colour, the disc's size and its limb change. Their limb-darkening coefficients are rounded values in the
range published V-band tables give for main-sequence stars of that temperature (cooler stars darken more).
"""

import math

from . import read_only

SUN_TEMPERATURE = 5772.0     # K: IAU 2015 nominal effective temperature of the Sun.
SOLAR_IRRADIANCE = 1361.0    # W/m^2: IAU 2015 nominal total solar irradiance at 1 au.
SUN_ANGLE = 0.545            # Degrees: the disc Blender's Sky Texture draws by default.
# The smallest disc both engines draw: Cycles' get_sun_size() and EEVEE's node clamp sun_size to 0.0005 rad
# (intern/cycles/scene/shader_nodes.h, nodes/shader/nodes/node_shader_tex_sky.cc). A smaller star is drawn at this
# size, and the limb, EEVEE's sun angle and the keys use the size drawn.
MIN_ANGLE = math.degrees(0.0005)
SUN_LIMB = 0.6               # Blender's fixed linear limb-darkening coefficient for its disc.
# A request's range: the main-sequence stars a scene is lit by (cooler is a brown dwarf; a hotter star's sky only gets
# bluer). The Sky Texture itself takes 800 to 40,000 K (intern/sky sky_nishita.h).
RANGES = {"sun_temperature": (1500.0, 12000.0), "sun_irradiance": (1.0, 100000.0), "limb_darkening": (0.0, 1.0)}
# name: (temperature K, linear limb-darkening coefficient in V). Spectral class in the comment.
STARS = {
    "SUN": (SUN_TEMPERATURE, SUN_LIMB),   # G2 V.
    "BLUE_STAR": (12000.0, 0.40),         # Late B: blue-white, a disc a quarter of the Sun's across.
    "WHITE_STAR": (9500.0, 0.47),         # A0: white.
    "YELLOW_WHITE_STAR": (6500.0, 0.55),  # F5: yellow-white, a little smaller than the Sun.
    "ORANGE_DWARF": (4500.0, 0.72),       # K4: orange, a disc 1.6 times the Sun's.
    "RED_DWARF": (3200.0, 0.80),          # M4: deep orange-red, a disc 3.3 times the Sun's.
}
STAR_ORDER = ("SUN", "BLUE_STAR", "WHITE_STAR", "YELLOW_WHITE_STAR", "ORANGE_DWARF", "RED_DWARF")


def _check(name, value, error):
    low, high = RANGES[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise error("%s is a number from %g to %g" % (name, low, high))
    return float(value)


def default_limb(temperature):
    """A linear limb-darkening coefficient for a temperature: the presets' values, linear between them."""
    points = sorted(STARS.values())
    if temperature <= points[0][0]:
        return points[0][1]
    for (t0, u0), (t1, u1) in zip(points, points[1:]):
        if temperature <= t1:
            return u0 + (u1 - u0) * (temperature - t0) / (t1 - t0)
    return points[-1][1]


def angle(temperature, irradiance):
    """The disc's angular diameter in degrees for a spherical blackbody of ``temperature`` giving ``irradiance``:
    irradiance is ``sigma T^4 sin^2(a)`` for an angular radius ``a`` (exact for a sphere, not only for small discs), so
    ``sin(a)`` is the sun's times ``sqrt(E / E_sun) (T_sun / T)^2``. Within the ranges ``sin(a)`` stays below 0.61
    (1500 K at 100,000 W/m^2: 74 degrees across, under the Sky Texture's 90)."""
    sine = math.sin(math.radians(SUN_ANGLE / 2.0)) * math.sqrt(irradiance / SOLAR_IRRADIANCE) \
        * (SUN_TEMPERATURE / temperature) ** 2
    return 2.0 * math.degrees(math.asin(min(sine, 1.0)))


def solid_angle(diameter):
    """Steradians of a disc ``diameter`` degrees across: 4 pi sin^2(d / 4), equal to 2 pi (1 - cos(d / 2)) without its
    cancellation at small diameters (the engines' own disc, intern/sky, takes the same form; audit #306)."""
    return 4.0 * math.pi * math.sin(math.radians(diameter) / 4.0) ** 2


def resolve(request, error):
    """``{"star", "temperature", "irradiance", "limb_darkening", "angle", "disc_intensity", "strength_scale"}`` from a
    request's ``star``, ``sun_temperature``, ``sun_irradiance`` and ``limb_darkening`` (each optional; stated values
    win over the preset's) and its ``sun_intensity`` (the disc's own multiplier, 1 by default). ``error`` is the
    refusal class (``sky_spec.SkyError``)."""
    star = request.get("star", "SUN")
    if not isinstance(star, str) or star not in STARS:
        raise error("star is one of %s" % ", ".join(STAR_ORDER))
    temperature, limb = STARS[star]
    if "sun_temperature" in request:
        temperature = _check("sun_temperature", request["sun_temperature"], error)
        limb = default_limb(temperature)   # A stated temperature is a star of that temperature.
    irradiance = _check("sun_irradiance", request.get("sun_irradiance", SOLAR_IRRADIANCE), error)
    if "limb_darkening" in request:
        limb = _check("limb_darkening", request["limb_darkening"], error)
    physical = angle(temperature, irradiance)
    diameter = max(physical, MIN_ANGLE)   # As the engines draw it.
    intensity = request.get("sun_intensity", 1.0)   # Blender's disc keeps its irradiance at any size.
    return {"star": star if "sun_temperature" not in request else "CUSTOM", "temperature": temperature,
            "irradiance": irradiance, "limb_darkening": limb, "angle": diameter, "physical_angle": physical,
            "disc_intensity": intensity,
            "strength_scale": irradiance / SOLAR_IRRADIANCE}


def is_sun(star):
    """Whether a resolved star draws exactly as Blender's own sun (no tint or limb nodes needed)."""
    return star["temperature"] == SUN_TEMPERATURE and star["limb_darkening"] == SUN_LIMB


def limb_ratio(mu, limb):
    """The factor the disc's point at ``mu`` is multiplied by for coefficient ``limb`` over Blender's 0.6, at equal
    flux. Both engines take ``mu = sqrt(1 - r^2)`` with ``r`` the angle from the disc's centre over its angular radius
    (Cycles svm/sky.h), and so does the correction."""
    ours = (1.0 - limb * (1.0 - mu)) / (1.0 - limb / 3.0)
    blender = (1.0 - SUN_LIMB * (1.0 - mu)) / (1.0 - SUN_LIMB / 3.0)
    return ours / blender


read_only.seal(globals(), "STARS", "RANGES")
