# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python OKLCh palette derivation, LOD math & Cycles bounce estimation (NO_NUMPY_OK)."""

import math

from .presets import resolve_palette_preset
from .spec import CARD_VERTICES, MAX_CARDS_CEILING


def srgb_to_linear_channel(c):
    c = max(0.0, min(1.0, float(c)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb_channel(c):
    c = max(0.0, min(1.0, float(c)))
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055


def srgb_to_linear(rgb):
    return (
        srgb_to_linear_channel(rgb[0]),
        srgb_to_linear_channel(rgb[1]),
        srgb_to_linear_channel(rgb[2]),
    )


def linear_to_srgb(rgb):
    return (
        linear_to_srgb_channel(rgb[0]),
        linear_to_srgb_channel(rgb[1]),
        linear_to_srgb_channel(rgb[2]),
    )


def linear_rgb_to_oklab(rgb):
    """Bjorn Ottosson's exact linear-sRGB -> OKLab transform."""
    r, g, b = max(0.0, float(rgb[0])), max(0.0, float(rgb[1])), max(0.0, float(rgb[2]))
    l_ = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m_ = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s_ = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    lc = l_ ** (1.0 / 3.0) if l_ > 0.0 else 0.0
    mc = m_ ** (1.0 / 3.0) if m_ > 0.0 else 0.0
    sc = s_ ** (1.0 / 3.0) if s_ > 0.0 else 0.0
    L = 0.2104542553 * lc + 0.7936177850 * mc - 0.0040720468 * sc
    a = 1.9779984951 * lc - 2.4285922050 * mc + 0.4505937099 * sc
    b_ = 0.0259040371 * lc + 0.7827717662 * mc - 0.8086757660 * sc
    return (L, a, b_)


def oklab_to_linear_rgb(lab):
    """Exact OKLab -> linear-sRGB transform with soft gamut clamp to [0, 1]."""
    L, a, b = float(lab[0]), float(lab[1]), float(lab[2])
    lc = L + 0.3963377774 * a + 0.2158037573 * b
    mc = L - 0.1055613458 * a - 0.0638541728 * b
    sc = L - 0.0894841775 * a - 1.2914855480 * b
    l_ = lc * lc * lc
    m_ = mc * mc * mc
    s_ = sc * sc * sc
    r = +4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_
    g = -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_
    b_ = -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_
    return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b_)))


def linear_rgb_to_oklch(rgb):
    """Return ``(L, C, h_deg)`` in OKLCh with ``h_deg in [0, 360)``."""
    L, a, b = linear_rgb_to_oklab(rgb)
    C = math.hypot(a, b)
    h = math.degrees(math.atan2(b, a)) % 360.0 if C > 1e-8 else 0.0
    return (L, C, h)


def oklch_to_linear_rgb(lch):
    """Convert ``(L, C, h_deg)`` to gamut-clamped linear sRGB (chroma-reduced if out of gamut)."""
    L = max(0.0, min(1.0, float(lch[0])))
    C = max(0.0, float(lch[1]))
    rad = math.radians(float(lch[2]))
    ca, cb = math.cos(rad), math.sin(rad)

    def _raw(ch):
        lc = L + 0.3963377774 * (ch * ca) + 0.2158037573 * (ch * cb)
        mc = L - 0.1055613458 * (ch * ca) - 0.0638541728 * (ch * cb)
        sc = L - 0.0894841775 * (ch * ca) - 1.2914855480 * (ch * cb)
        l_, m_, s_ = lc ** 3, mc ** 3, sc ** 3
        return (
            +4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
            -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
            -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_,
        )

    raw = _raw(C)
    if all(0.0 <= c <= 1.0 for c in raw):
        return raw
    lo, hi = 0.0, C
    for _ in range(14):
        mid = 0.5 * (lo + hi)
        cand = _raw(mid)
        if all(0.0 <= c <= 1.0 for c in cand):
            lo = mid
        else:
            hi = mid
    r, g, b = _raw(lo)
    return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b)))


def hue_delta_deg(h_from, h_to):
    """Signed shortest angular difference ``h_to - h_from`` in ``[-180, +180]`` degrees."""
    return ((float(h_to) - float(h_from) + 180.0) % 360.0) - 180.0


def oklch_distance(rgb_a, rgb_b):
    """Perceptual Euclidean OKLab distance ``ΔE_OK`` between two linear RGB colors."""
    la, aa, ba = linear_rgb_to_oklab(rgb_a)
    lb, ab, bb = linear_rgb_to_oklab(rgb_b)
    return math.sqrt((la - lb) ** 2 + (aa - ab) ** 2 + (ba - bb) ** 2)


def derive_painterly_ramp(
    *,
    palette="SUMMER_MEADOW",
    base_color=None,
    lit_color=None,
    mid_color=None,
    shadow_color=None,
    rim_color=None,
    bark_color=None,
):
    """Resolve sunlit, midtone, shadow, rim and bark linear RGBA colors with anime warm-lit/cool-shadow shift.

    When ``base_color`` (sRGB 3-tuple) is supplied without explicit ``lit_color``/``shadow_color``, derives a
    painterly OKLCh ramp: sunlit shifts toward warm yellow (h - 14°, L + 0.13), midtone stays rich (C + 0.03),
    and shadow shifts cool toward teal/indigo (h + 46°, L - 0.25, C * 0.90) so shadows stay luminous instead
    of turning into desaturated grey mud.
    """
    pal = resolve_palette_preset(palette)
    cloud_mode = bool(pal.get("cloud_mode", False))

    if base_color is not None:
        base_lin = srgb_to_linear(base_color)
        L, C, h = linear_rgb_to_oklch(base_lin)
        if cloud_mode or C < 0.03:
            lit_lin = oklch_to_linear_rgb((min(0.98, L + 0.08), max(0.01, C * 0.8), 95.0))
            mid_lin = base_lin
            sh_lin = oklch_to_linear_rgb((max(0.45, L - 0.28), max(0.08, C + 0.06), 255.0))
            rim_lin = oklch_to_linear_rgb((min(0.99, L + 0.12), 0.02, 95.0))
        else:
            # Shift sunlit toward warm golden hue (~110 deg) and shadow toward cool teal-indigo (+46 deg).
            warm_shift = -14.0 if (105.0 <= h <= 240.0) else (+12.0 if h < 105.0 else -16.0)
            cool_shift = +46.0 if (95.0 <= h <= 220.0) else (-42.0 if h > 250.0 else +52.0)
            lit_lin = oklch_to_linear_rgb((min(0.92, L + 0.13), min(0.26, C * 1.08 + 0.015), (h + warm_shift) % 360.0))
            mid_lin = oklch_to_linear_rgb((L, min(0.28, C + 0.025), h))
            sh_lin = oklch_to_linear_rgb((max(0.26, L - 0.25), max(0.05, C * 0.90), (h + cool_shift) % 360.0))
            rim_lin = oklch_to_linear_rgb((min(0.96, L + 0.22), min(0.22, C * 0.92), (h + warm_shift * 1.2) % 360.0))
    else:
        lit_lin = srgb_to_linear(pal["lit_srgb"])
        mid_lin = srgb_to_linear(pal["mid_srgb"])
        sh_lin = srgb_to_linear(pal["shadow_srgb"])
        rim_lin = srgb_to_linear(pal["rim_srgb"])

    if lit_color is not None:
        lit_lin = srgb_to_linear(lit_color)
    if mid_color is not None:
        mid_lin = srgb_to_linear(mid_color)
    if shadow_color is not None:
        sh_lin = srgb_to_linear(shadow_color)
    if rim_color is not None:
        rim_lin = srgb_to_linear(rim_color)

    if bark_color is not None:
        bark_lin = srgb_to_linear(bark_color)
        bL, bC, bh = linear_rgb_to_oklch(bark_lin)
        bark_sh_lin = oklch_to_linear_rgb((max(0.18, bL - 0.20), max(0.02, bC * 0.85), (bh + 32.0) % 360.0))
    else:
        bark_lin = srgb_to_linear(pal["bark_srgb"])
        bark_sh_lin = srgb_to_linear(pal["bark_shadow_srgb"])

    return {
        "lit": (*lit_lin, 1.0),
        "mid": (*mid_lin, 1.0),
        "shadow": (*sh_lin, 1.0),
        "rim": (*rim_lin, 1.0),
        "bark": (*bark_lin, 1.0),
        "bark_shadow": (*bark_sh_lin, 1.0),
        "cloud_mode": cloud_mode,
    }


def estimate_card_count(surface_area_m2, card_density, max_cards=8000):
    """Conservative upper-bound estimate of distributed cards on a canopy proxy."""
    area = max(0.0, float(surface_area_m2))
    dens = max(0.0, float(card_density))
    cap = max(1, min(int(max_cards), MAX_CARDS_CEILING))
    return min(cap, max(1, int(math.ceil(area * dens))))


def effective_density_for_budget(surface_area_m2, requested_density, max_cards=8000):
    """Clamp Poisson density so ``area * density <= max_cards`` without breaking static GN bounds."""
    area = max(1e-3, float(surface_area_m2))
    cap = max(1, min(int(max_cards), MAX_CARDS_CEILING))
    req = max(0.5, float(requested_density))
    max_dens = cap / area
    return min(req, max_dens)


def estimate_evaluated_vertices(card_count, *, live_mode="REALIZED"):
    """Predict evaluated vertex count (9 vertices per chamfered octagon card)."""
    n = max(0, int(card_count))
    if str(live_mode).upper() == "INSTANCED":
        return CARD_VERTICES
    return n * CARD_VERTICES


def estimate_transparent_crossings(card_count, card_size_m, canopy_radius_m, *, card_opacity_coverage=0.45):
    """Estimate worst-case Cycles transparent ray crossings through an overlapping card canopy."""
    n = max(1, int(card_count))
    r = max(0.15, float(canopy_radius_m))
    s = max(0.02, float(card_size_m))
    # Inscribed chamfered octagon area ≈ 0.80 * s^2; transparent fraction ≈ (1 - coverage).
    card_area = 0.80 * s * s
    cross_section = math.pi * r * r
    avg_hits = (n * card_area * 0.5) / max(cross_section, 0.05)
    # Worst-case chord sees ~2.5x average hits, mostly empty alpha borders.
    empty_hits = avg_hits * 2.5 * max(0.2, 1.0 - float(card_opacity_coverage) * 0.5)
    return max(6, int(math.ceil(empty_hits)))


def recommended_transparent_bounces(crossings):
    """Return Cycles ``transparent_max_bounces`` target (>= 32, <= 128, >= 2x crossings)."""
    return max(32, min(128, int(2 * max(1, int(crossings)))))


def lod_level_params(level):
    """Return ``(keep_ratio, scale_multiplier)`` for nested card LODs (LOD0..LOD2)."""
    lv = int(level)
    if lv <= 0:
        return (1.0, 1.0)
    if lv == 1:
        keep = 0.50
    else:
        keep = 0.22
    return (keep, round(1.0 / math.sqrt(keep), 4))


def chamfer_octagon_uvs():
    """Return canonical 9-vertex (3x3 grid) inscribed-octagon XY coordinates in [-0.5, 0.5] and [0, 1] UVs."""
    # Order matches Blender MeshGrid 3x3: row-major y in (-0.5, 0, 0.5), x in (-0.5, 0, 0.5).
    pts = []
    uvs = []
    for y in (-0.5, 0.0, 0.5):
        for x in (-0.5, 0.0, 0.5):
            # Pull the 4 corners inward to 0.72 so empty square corners are clipped cleanly.
            k = 1.0 - 0.28 * (4.0 * abs(x) * abs(y))
            cx, cy = x * k, y * k
            pts.append((cx, cy))
            uvs.append((cx + 0.5, cy + 0.5))
    return pts, uvs
