# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python jewelry CAD math: ring charts, shank profiles, carat<->mm, pave spacing & alloy weight (NO_NUMPY_OK)."""

import math
import re

from .jewelry_spec import ALLOY_SPECS, GEM_SPECIES_SPECS

# BS 6820:1987 UK/AU ring letters (A..Z, Z+1..Z+6): A = 37.50 mm circ, +1.25 mm/letter, +0.625 mm/half-size.
_UK_LETTERS = [chr(c) for c in range(ord("A"), ord("Z") + 1)] + [f"Z+{i}" for i in range(1, 7)]
UK_HALF_STEP_MM = 0.625 / math.pi
UK_DIAMETER_MM = {lbl: round((37.50 + idx * 1.25) / math.pi, 4) for idx, lbl in enumerate(_UK_LETTERS)}
_UK_ALL_SIZES = []
for _lbl in _UK_LETTERS:
    _UK_ALL_SIZES.append((_lbl, UK_DIAMETER_MM[_lbl]))
    _UK_ALL_SIZES.append((f"{_lbl} 1/2", round(UK_DIAMETER_MM[_lbl] + UK_HALF_STEP_MM, 4)))

# Cut aspect ratios (length / width), depth / width ratios, and GIA carat volume coefficients (ct = W*L*D*SG*k).
GEM_CUT_PROPORTIONS = {
    "ROUND_BRILLIANT": {"aspect": 1.00, "depth": 0.615, "k": 0.00174},
    "PRINCESS": {"aspect": 1.00, "depth": 0.72, "k": 0.00236},
    "OVAL": {"aspect": 1.40, "depth": 0.62, "k": 0.00180},
    "EMERALD": {"aspect": 1.38, "depth": 0.65, "k": 0.00248},
    "CUSHION": {"aspect": 1.06, "depth": 0.65, "k": 0.00215},
    "PEAR": {"aspect": 1.50, "depth": 0.62, "k": 0.00175},
    "MARQUISE": {"aspect": 1.95, "depth": 0.61, "k": 0.00165},
    "ASSCHER": {"aspect": 1.00, "depth": 0.70, "k": 0.00245},
    "BAGUETTE": {"aspect": 1.65, "depth": 0.62, "k": 0.00255},
    "CABOCHON": {"aspect": 1.25, "depth": 0.48, "k": 0.00270},
}

_FRAC_RE = re.compile(r"^(\d+(?:\.\d+)?)\s+(\d+)/(\d+)$")
_SIMPLE_FRAC_RE = re.compile(r"^(\d+)/(\d+)$")


def mm_to_bu_scale(scale_length=1.0):
    """Return Blender-unit multiplier per millimeter for a scene with ``unit_settings.scale_length``."""
    sl = float(scale_length) if scale_length else 1.0
    return 0.001 / max(1e-6, sl)


def _parse_numeric_size(raw):
    s = str(raw).strip().replace("½", " 1/2").replace("¼", " 1/4").replace("¾", " 3/4")
    m = _FRAC_RE.match(s)
    if m and int(m.group(3)) > 0:
        return float(m.group(1)) + float(m.group(2)) / float(m.group(3))
    m2 = _SIMPLE_FRAC_RE.match(s)
    if m2 and int(m2.group(2)) > 0:
        return float(m2.group(1)) / float(m2.group(2))
    return float(s)


def ring_inner_diameter_mm(system, size_value):
    """Convert US, EU/ISO, UK/AU (BS 6820), JP (JIS), or direct DIAMETER_MM ring size to inner diameter in mm."""
    sys_u = str(system or "US").upper()
    raw_str = str(size_value if size_value is not None else "7").strip()
    if not raw_str:
        raise ValueError("Ring size value cannot be empty")
    if sys_u == "DIAMETER_MM":
        val = _parse_numeric_size(raw_str)
    elif sys_u == "US":
        val = 11.63 + 0.8128 * _parse_numeric_size(raw_str)
    elif sys_u == "EU":
        val = _parse_numeric_size(raw_str) / math.pi
    elif sys_u == "JP":
        val = 13.0 + (_parse_numeric_size(raw_str) - 1.0) / 3.0
    elif sys_u == "UK":
        compact = raw_str.upper().replace("½", "1/2").replace(" ", "")
        half = False
        base = compact
        if base.endswith("1/2"):
            half, base = True, base[:-3]
        elif base.endswith(".5"):
            half, base = True, base[:-2]
        if base not in UK_DIAMETER_MM:
            raise ValueError(f"Unknown UK ring size: {size_value!r}")
        val = UK_DIAMETER_MM[base] + (UK_HALF_STEP_MM if half else 0.0)
    else:
        raise ValueError(f"Unsupported ring size system: {system!r}")
    if not math.isfinite(val) or not (8.0 <= val <= 32.0):
        raise ValueError(f"Ring inner diameter {val:.2f} mm out of valid range [8.0, 32.0]")
    return round(val, 4)


def ring_size_equivalents(inner_diameter_mm):
    """Return equivalent US, EU/ISO, JP (JIS), and nearest UK BS 6820 (incl. half sizes) for an inner diameter (mm)."""
    d = float(inner_diameter_mm)
    us = round((d - 11.63) / 0.8128 * 4.0) / 4.0
    eu = round(d * math.pi, 1)
    jp = round(1.0 + (d - 13.0) * 3.0, 1)
    nearest_uk = min(_UK_ALL_SIZES, key=lambda kv: abs(kv[1] - d))[0]
    return {
        "diameter_mm": round(d, 3), "circumference_mm": round(d * math.pi, 2),
        "US": us, "EU": eu, "JP": jp, "UK": nearest_uk,
    }


def ring_crown_metrics(inner_diameter_mm, profile="COMFORT_FIT", thickness_top_mm=2.2,
                       thickness_bottom_mm=1.6, cathedral_rise_mm=2.0):
    """Return exact crown & palm Z heights (mm) for an upright XZ-plane ring centered at origin."""
    r_in = 0.5 * float(inner_diameter_mm)
    t_top = float(thickness_top_mm)
    t_bot = float(thickness_bottom_mm)
    prof_u = str(profile or "COMFORT_FIT").upper()
    peak = r_in + t_top + (float(cathedral_rise_mm) if prof_u == "CATHEDRAL" else 0.0)
    return {
        "ring_plane": "XZ",
        "bore_axis": "Y",
        "crown_axis": "+Z",
        "crown_inner_z_mm": round(r_in, 4),
        "crown_outer_z_mm": round(r_in + t_top, 4),
        "shoulder_peak_z_mm": round(peak, 4),
        "palm_outer_z_mm": round(-(r_in + t_bot), 4),
    }


def gem_dimensions_and_carat(cut, species="DIAMOND", size_mm=None, length_mm=None, carat=None):
    """Resolve (width_mm, length_mm, depth_mm, carat) for a calibrated gemstone cut & species.

    Precedence: explicit ``size_mm`` takes priority over ``carat``; if only ``carat`` is provided
    (with optional ``length_mm`` scaling aspect), dimensions are solved analytically from GIA SG & k.
    """
    cut_u = str(cut or "ROUND_BRILLIANT").upper()
    sp_u = str(species or "DIAMOND").upper()
    prop = GEM_CUT_PROPORTIONS[cut_u]
    sg = GEM_SPECIES_SPECS[sp_u]["sg"]
    aspect, depth_r, k = prop["aspect"], prop["depth"], prop["k"]

    if carat is not None and size_mm is None:
        ct = max(0.005, float(carat))
        if length_mm is not None:
            l = max(0.5, float(length_mm))
            w = max(0.5, (ct / (l * depth_r * sg * k)) ** 0.5)
        else:
            w = (ct / (aspect * depth_r * sg * k)) ** (1.0 / 3.0)
            l = w * aspect
    else:
        w = max(0.5, float(size_mm if size_mm is not None else 6.5))
        l = max(0.5, float(length_mm)) if length_mm is not None else (w * aspect)
        ct = w * l * (w * depth_r) * sg * k
    d = w * depth_r
    return {
        "cut": cut_u, "species": sp_u, "sg": sg,
        "width_mm": round(w, 4), "length_mm": round(l, 4), "depth_mm": round(d, 4),
        "carat": round(ct, 4),
    }


def shrinkage_linear_scale(shrinkage_pct=0.0):
    """Exact linear scale compensation ``1 / (1 - s)`` so post-casting shrinkage yields exact target mm."""
    s = max(0.0, min(0.25, float(shrinkage_pct) / 100.0))
    return 1.0 / (1.0 - s)


def estimate_alloy_weights(volume_mm3, shrinkage_pct=0.0):
    """Compute metal/casting weights (g) across all alloys from watertight volume (mm^3)."""
    vol_mm3 = max(0.0, float(volume_mm3))
    vol_cm3 = vol_mm3 / 1000.0
    lin = shrinkage_linear_scale(shrinkage_pct)
    weights = {
        key: round(vol_cm3 * spec["density"], 3)
        for key, spec in ALLOY_SPECS.items()
    }
    return {
        "volume_mm3": round(vol_mm3, 3),
        "volume_cm3": round(vol_cm3, 5),
        "shrinkage_pct": round(float(shrinkage_pct), 2),
        "shrinkage_linear_scale": round(lin, 6),
        "wax_print_volume_mm3": round(vol_mm3 * (lin ** 3), 3),
        "weights_g": weights,
    }


def shank_profile_2d(profile_type, width_mm, thickness_mm, segments=24):
    """Return closed 2D cross-section loop [(radial_mm >= 0, axial_mm), ...] with r=0 on finger surface."""
    p = str(profile_type or "COMFORT_FIT").upper()
    w = max(0.6, float(width_mm))
    t = max(0.6, float(thickness_mm))
    hw = 0.5 * w
    n = max(12, int(segments))
    pts = []

    for i in range(n):
        ang = 2.0 * math.pi * i / float(n)
        ca, sa = math.cos(ang), math.sin(ang)
        if p == "FLAT":
            sx = math.copysign(abs(ca) ** 0.32, ca)
            sy = math.copysign(abs(sa) ** 0.32, sa)
            r = 0.5 * t * (1.0 + sx)
            z = hw * sy
        elif p == "D_SHAPE":
            # Castable D-shape: subtle comfort inner base meeting a vertical >=0.38*t gallery edge into domed crown.
            edge_r = min(0.45 * t, max(0.38 * t, 0.45))
            if ca >= 0.0:
                r = edge_r + (t - edge_r) * (ca ** 0.78)
                z = hw * (math.copysign(abs(sa) ** 0.85, sa))
            else:
                # Smooth flat finger interior curving cleanly up to edge_r at |sa| = 1 (zero concave pinch!).
                u = abs(sa)
                r = edge_r * (u ** 3.0)
                z = hw * math.copysign(u ** 0.85, sa)
        elif p == "KNIFE_EDGE":
            # Castable knife-edge: sturdy gallery side walls (>=0.50*t), crisp-yet-castable ridge apex at r = t.
            side_r = min(0.56 * t, max(0.50 * t, 0.72))
            if ca >= 0.0:
                s = abs(sa)
                peak = (1.0 - s) ** 0.95
                r = min(t, side_r + (t - side_r) * peak)
                z = hw * math.copysign(s ** 0.86, sa)
            else:
                u = abs(sa)
                r = side_r * (u ** 2.6)
                z = hw * math.copysign(u ** 0.86, sa)
        else:
            # COMFORT_FIT / EURO_SHANK / CATHEDRAL: court-profile domed outside & gentle interior dome.
            if ca >= 0.0:
                r = 0.28 * t + 0.72 * t * (ca ** 0.82)
                z = hw * sa
            else:
                r = 0.28 * t * (1.0 + ca)
                z = hw * sa
        pts.append((max(0.0, r), z))

    min_r = min(pt[0] for pt in pts)
    return [(pt[0] - min_r, pt[1]) for pt in pts]


def build_ring_shank_geometry(
    inner_diameter_mm,
    profile="COMFORT_FIT",
    width_top_mm=2.8,
    width_bottom_mm=2.2,
    thickness_top_mm=2.2,
    thickness_bottom_mm=1.6,
    cathedral_rise_mm=2.0,
    ring_segments=96,
    profile_segments=24,
    unit_scale_m=0.001,
):
    """Build watertight ring shank (verts, quad_faces) in XZ ring plane (finger hole along Y, crown at +Z)."""
    r_in = 0.5 * float(inner_diameter_mm)
    nu = max(24, int(ring_segments))
    nv = max(12, int(profile_segments))
    prof_u = str(profile or "COMFORT_FIT").upper()
    sc = float(unit_scale_m)

    verts = []
    for iu in range(nu):
        # theta = 0 at top (+Z crown), pi at bottom (-Z palm base).
        theta = 2.0 * math.pi * iu / float(nu)
        st, ct = math.sin(theta), math.cos(theta)
        top_w = 0.5 * (1.0 + ct)
        w_cur = width_bottom_mm + (width_top_mm - width_bottom_mm) * (top_w ** 1.2)
        t_cur = thickness_bottom_mm + (thickness_top_mm - thickness_bottom_mm) * (top_w ** 1.15)

        extra_outer = 0.0
        if prof_u == "EURO_SHANK":
            # True anti-spin flat palm plane z = -(r_in + t_bot) with smooth L_4 squared lower corners.
            r_palm = r_in + thickness_bottom_mm
            if ct < -0.15:
                # L_4 superellipse flat bottom radius transitioning smoothly from circular sides to flat palm.
                abs_st, abs_ct = abs(st), abs(ct)
                lp_r = r_palm / ((abs_st ** 4 + abs_ct ** 4) ** 0.25)
                # Blend smoothly from sides (-0.15) into full flat palm (-0.55.. -1.0).
                blend = min(1.0, max(0.0, (-ct - 0.15) / 0.45))
                blend = blend * blend * (3.0 - 2.0 * blend)
                target_t = max(t_cur, lp_r - r_in)
                extra_outer = (target_t - t_cur) * blend
        elif prof_u == "CATHEDRAL":
            # Slender rising Gothic shoulders peaking near +/-26 deg with exact 0 bump at crown (theta=0) so head seats cleanly.
            a_deg = abs(math.degrees(math.atan2(abs(st), ct)))
            if 2.0 < a_deg < 78.0:
                # Smooth asymmetrical arch: zero at 0 deg, peaks at ~26 deg, blends smoothly to 0 at 78 deg.
                u = (a_deg - 2.0) / 76.0
                arch = (u ** 0.85) * ((1.0 - u) ** 2.1) * 4.95
                extra_outer = float(cathedral_rise_mm) * min(1.0, arch)
                # Taper width slightly along cathedral arch for graceful goldsmith proportions.
                w_cur = max(1.2, w_cur * (1.0 - 0.12 * min(1.0, arch)))

        sec = shank_profile_2d(prof_u, w_cur, t_cur + extra_outer, segments=nv)
        for r_off, axial in sec:
            rad = r_in + r_off
            verts.append((rad * st * sc, axial * sc, rad * ct * sc))

    faces = []
    for iu in range(nu):
        niu = (iu + 1) % nu
        b0, b1 = iu * nv, niu * nv
        for iv in range(nv):
            niv = (iv + 1) % nv
            faces.append([b0 + iv, b1 + iv, b1 + niv, b0 + niv])
    return verts, faces


def distribute_pave_along_polyline(points_bu, start_dia_mm, end_dia_mm, gap_mm, closed=False, unit_scale_m=0.001):
    """Distribute stone placements along a 3D polyline by exact edge-to-edge girdle gap (mm).

    Returns ``(stones, shared_prongs)`` where each stone is ``{pos_m, tangent, diameter_mm, t}``
    and each shared prong carries ``{pos_m, tangent, diameter_mm, lateral_offset_bu}`` (paired lateral castable beads >= 0.60 mm).
    """
    pts = [tuple(float(c) for c in p) for p in points_bu]
    if len(pts) < 2:
        return [], []
    work = list(pts) + ([pts[0]] if closed else [])
    cum = [0.0]
    for i in range(1, len(work)):
        cum.append(cum[-1] + math.dist(work[i - 1], work[i]))
    total_bu = cum[-1]
    if total_bu < 1e-6:
        return [], []

    def _sample(s_bu):
        s_clamped = max(0.0, min(total_bu, s_bu))
        lo, hi = 0, len(cum) - 2
        while lo < hi:
            mid = (lo + hi) // 2
            if cum[mid + 1] < s_clamped:
                lo = mid + 1
            else:
                hi = mid
        seg_l = max(1e-9, cum[lo + 1] - cum[lo])
        u = max(0.0, min(1.0, (s_clamped - cum[lo]) / seg_l))
        p0, p1 = work[lo], work[lo + 1]
        pos = (p0[0] + (p1[0] - p0[0]) * u, p0[1] + (p1[1] - p0[1]) * u, p0[2] + (p1[2] - p0[2]) * u)
        dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        nrm = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
        return pos, (dx / nrm, dy / nrm, dz / nrm)

    sc = float(unit_scale_m)
    d0 = max(0.4, float(start_dia_mm)) * sc
    d1 = max(0.4, float(end_dia_mm)) * sc
    gap_bu = max(0.02, float(gap_mm)) * sc

    centers_s = []
    dias_bu = []
    s = 0.0 if closed else 0.5 * d0
    while True:
        t = max(0.0, min(1.0, s / total_bu))
        d_cur = d0 + (d1 - d0) * t
        if not closed and s + 0.5 * d_cur > total_bu + 1e-9:
            break
        if closed and centers_s:
            rem = total_bu - (s + 0.5 * d_cur)
            if rem < gap_bu + 0.5 * dias_bu[0] - 1e-9:
                break
        centers_s.append(s)
        dias_bu.append(d_cur)
        t_next = max(0.0, min(1.0, (s + d_cur + gap_bu) / total_bu))
        d_next = d0 + (d1 - d0) * t_next
        s += 0.5 * (d_cur + d_next) + gap_bu
        if len(centers_s) >= 512:
            break

    if closed and len(centers_s) >= 2:
        # Distribute closed-loop residual uniformly across every gap so graduated stones keep identical edge gaps.
        n_st = len(centers_s)
        sum_dias = sum(dias_bu)
        adj_gap = max(gap_bu * 0.5, (total_bu - sum_dias) / float(n_st))
        new_centers = [0.0]
        cur_s = 0.0
        for i in range(n_st - 1):
            cur_s += 0.5 * (dias_bu[i] + dias_bu[i + 1]) + adj_gap
            new_centers.append(cur_s)
        centers_s = new_centers

    stones = []
    for cs, db in zip(centers_s, dias_bu):
        pos, tang = _sample(cs % total_bu if closed else cs)
        stones.append({"pos_m": pos, "tangent": tang, "diameter_mm": round(db / sc, 4), "t": round(cs / total_bu, 5)})

    shared_prongs = []
    n_s = len(stones)
    pair_count = n_s if (closed and n_s >= 2) else max(0, n_s - 1)
    for i in range(pair_count):
        j = (i + 1) % n_s
        s_a, s_b = centers_s[i], centers_s[j]
        if closed and j == 0:
            s_b = total_bu
        s_mid = s_a + 0.5 * dias_bu[i] + 0.5 * ((s_b - 0.5 * dias_bu[j]) - (s_a + 0.5 * dias_bu[i]))
        pos, tang = _sample(s_mid % total_bu if closed else s_mid)
        min_d_mm = min(stones[i]["diameter_mm"], stones[j]["diameter_mm"])
        # Castable shared prong diameter >= 0.62 mm placed as paired lateral beads flanking the girdle gap.
        pr_dia_mm = max(0.62, min(1.1, min_d_mm * 0.45))
        lat_mm = max(0.32, min_d_mm * 0.40)
        shared_prongs.append({
            "pos_m": pos,
            "tangent": tang,
            "diameter_mm": round(pr_dia_mm, 4),
            "lateral_offset_mm": round(lat_mm, 4),
        })
    return stones, shared_prongs
