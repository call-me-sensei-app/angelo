# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy watertight ISO metric threads (M2-M20) & heat-set brass insert pocket geometry (zero bpy)."""

from __future__ import annotations

import math
import numpy as np

# ISO 261/262 coarse metric fastener dimensions (mm): (major_d, pitch, hex_af, head_h, nut_h)
ISO_METRIC_TABLE = {
    "M2": (2.0, 0.40, 4.0, 1.4, 1.6),
    "M2.5": (2.5, 0.45, 5.0, 1.7, 2.0),
    "M3": (3.0, 0.50, 5.5, 2.0, 2.4),
    "M4": (4.0, 0.70, 7.0, 2.8, 3.2),
    "M5": (5.0, 0.80, 8.0, 3.5, 4.0),
    "M6": (6.0, 1.00, 10.0, 4.0, 5.0),
    "M8": (8.0, 1.25, 13.0, 5.3, 6.5),
    "M10": (10.0, 1.50, 16.0, 6.4, 8.0),
    "M12": (12.0, 1.75, 18.0, 7.5, 10.0),
    "M16": (16.0, 2.00, 24.0, 10.0, 13.0),
    "M20": (20.0, 2.50, 30.0, 12.5, 16.0),
}

PROCESS_CLEARANCE_MM = {
    "FDM": 0.25,
    "SLA": 0.12,
    "SLS": 0.15,
    "CNC": 0.05,
}

# Standard heat-set brass insert pocket specs (CNC Kitchen / Ruthex / McMaster compatible, mm)
HEAT_SET_INSERT_TABLE = {
    "M2": {"bore_mm": 3.2, "depth_mm": 4.2, "chamfer_mm": 0.4, "boss_min_od_mm": 6.4, "vendor": "CNC_KITCHEN_STD"},
    "M2.5": {"bore_mm": 4.0, "depth_mm": 5.0, "chamfer_mm": 0.45, "boss_min_od_mm": 7.6, "vendor": "CNC_KITCHEN_STD"},
    "M3": {"bore_mm": 4.0, "depth_mm": 6.5, "chamfer_mm": 0.5, "boss_min_od_mm": 8.0, "vendor": "CNC_KITCHEN_STD"},
    "M4": {"bore_mm": 5.6, "depth_mm": 9.0, "chamfer_mm": 0.6, "boss_min_od_mm": 10.6, "vendor": "CNC_KITCHEN_STD"},
    "M5": {"bore_mm": 6.4, "depth_mm": 10.5, "chamfer_mm": 0.7, "boss_min_od_mm": 12.2, "vendor": "CNC_KITCHEN_STD"},
    "M6": {"bore_mm": 8.0, "depth_mm": 13.5, "chamfer_mm": 0.8, "boss_min_od_mm": 15.0, "vendor": "CNC_KITCHEN_STD"},
    "M8": {"bore_mm": 9.6, "depth_mm": 14.5, "chamfer_mm": 1.0, "boss_min_od_mm": 18.0, "vendor": "CNC_KITCHEN_STD"},
}

# Exact ISO 68-1 engagement thread depth = (5/8) * (sqrt(3)/2) * P -> 60.0 deg included flank angle
_ISO_ENGAGEMENT_DEPTH_FACTOR = (5.0 / 8.0) * (math.sqrt(3.0) / 2.0)  # 0.5412658773652741


def get_fastener_spec(size="M6", process="FDM", clearance_mm=None):
    """Return full ISO metric thread + printability warning spec for ``size`` and ``process``."""
    sz = str(size or "M6").upper()
    if sz not in ISO_METRIC_TABLE:
        raise ValueError(f"Unsupported metric size {sz!r}; expected one of {tuple(ISO_METRIC_TABLE.keys())}")
    proc = str(process or "FDM").upper()
    major, pitch, hex_af, head_h, nut_h = ISO_METRIC_TABLE[sz]
    clr = float(clearance_mm) if clearance_mm is not None else float(PROCESS_CLEARANCE_MM.get(proc, 0.25))
    h_tri = (math.sqrt(3.0) / 2.0) * pitch
    minor_ext = major - 1.226869 * pitch
    minor_int = major - 2.0 * _ISO_ENGAGEMENT_DEPTH_FACTOR * pitch
    warnings = []
    if proc == "FDM" and major < 5.0:
        warnings.append({
            "code": "FDM_SMALL_THREAD_WARN",
            "hint": f"{sz} printed threads (pitch {pitch} mm) are fragile on FDM 0.4 mm nozzles; consider INSERT_POCKET heat-set brass inserts.",
        })
    return {
        "size": sz,
        "process": proc,
        "major_diameter_mm": major,
        "pitch_mm": pitch,
        "thread_height_h_mm": round(h_tri, 4),
        "external_minor_mm": round(minor_ext, 4),
        "internal_minor_mm": round(minor_int, 4),
        "diametral_clearance_mm": round(clr, 4),
        "radial_clearance_mm": round(0.5 * clr, 4),
        "per_part_radial_offset_mm": round(0.25 * clr, 4),
        "flank_angle_deg": 60.0,
        "hex_af_mm": hex_af,
        "head_height_mm": head_h,
        "nut_height_mm": nut_h,
        "insert_spec": HEAT_SET_INSERT_TABLE.get(sz),
        "warnings": warnings,
    }


def _iso_thread_profile_fraction(phase_01):
    """ISO 60-deg metric trapezoidal thread height factor in [0, 1] over pitch phase u in [0, 1).

    With radial thread depth ``(5/8) * H = (5*sqrt(3)/16) * P`` and symmetric flank widths ``(5/16) * P``
    (crest ``1/8 P``, down-flank ``5/16 P``, root ``1/4 P``, up-flank ``5/16 P``), the flank slope is
    ``dr/dz = sqrt(3)``, yielding an exact 60.0-deg included thread angle.
    """
    u = phase_01 % 1.0
    out = np.zeros_like(u, dtype=np.float64)
    m1 = u < 0.125
    m2 = (u >= 0.125) & (u < 0.4375)
    m3 = (u >= 0.4375) & (u < 0.6875)
    m4 = u >= 0.6875
    out[m1] = 1.0
    out[m2] = 1.0 - (u[m2] - 0.125) / 0.3125
    out[m3] = 0.0
    out[m4] = (u[m4] - 0.6875) / 0.3125
    return out


def build_threaded_bolt_mesh_data(
    size="M6",
    length_mm=20.0,
    *,
    process="FDM",
    clearance_mm=None,
    radial_segs=36,
    steps_per_pitch=6,
    mm_to_bu=1e-3,
):
    """Build watertight manifold hex-head ISO metric bolt ``(verts, faces, spec)`` with exact 60-deg flanks."""
    spec = get_fastener_spec(size, process=process, clearance_mm=clearance_mm)
    d_maj = spec["major_diameter_mm"]
    pitch = spec["pitch_mm"]
    # Split total radial clearance equally between bolt (-0.25*clr) and nut (+0.25*clr)
    # so mating bolt+nut radial gap equals exact radial_clearance_mm (0.5*clr) and diametral gap equals clr.
    r_part_clr = 0.5 * spec["radial_clearance_mm"]
    thread_depth = _ISO_ENGAGEMENT_DEPTH_FACTOR * pitch
    r_maj = max(0.3, 0.5 * d_maj - r_part_clr)
    r_min = max(0.2, r_maj - thread_depth)
    shank_len = max(2.0 * pitch, float(length_mm))
    head_h = spec["head_height_mm"]

    n_th = max(18, int(radial_segs))
    n_z = max(8, int(round((shank_len / pitch) * max(4, int(steps_per_pitch)))))
    thetas = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False)
    zs = np.linspace(0.0, shank_len, n_z + 1)

    verts = [[0.0, 0.0, 0.0]]  # Bottom center cap vertex (index 0)

    # Continuous cylindrical height-field rings from z=0 (tip) to z=shank_len (under head)
    taper_len = min(0.75 * pitch, 0.15 * shank_len)
    for z in zs:
        env = min(1.0, z / max(1e-5, taper_len), (shank_len - z) / max(1e-5, taper_len))
        phase = (z / pitch) - (thetas / (2.0 * math.pi))
        prof = _iso_thread_profile_fraction(phase)
        r_ring = r_min + (r_maj - r_min) * prof * env
        for ti, th in enumerate(thetas):
            verts.append([float(r_ring[ti] * math.cos(th)), float(r_ring[ti] * math.sin(th)), float(z)])

    # Hex head joined seamlessly as two rings sampling regular hexagon at n_th
    def _hex_radius(theta):
        sector = ((theta + math.pi / 6.0) % (math.pi / 3.0)) - (math.pi / 6.0)
        return (0.5 * spec["hex_af_mm"]) / max(1e-6, math.cos(sector))

    for z_head in (shank_len, shank_len + head_h):
        for th in thetas:
            rh = _hex_radius(th)
            verts.append([float(rh * math.cos(th)), float(rh * math.sin(th)), float(z_head)])

    top_center_idx = len(verts)
    verts.append([0.0, 0.0, float(shank_len + head_h)])

    faces = []
    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((0, 1 + tn, 1 + ti))

    total_rings = (n_z + 1) + 2
    for ri in range(total_rings - 1):
        base0 = 1 + ri * n_th
        base1 = 1 + (ri + 1) * n_th
        for ti in range(n_th):
            tn = (ti + 1) % n_th
            faces.append((base0 + ti, base0 + tn, base1 + tn, base1 + ti))

    last_base = 1 + (total_rings - 1) * n_th
    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((top_center_idx, last_base + ti, last_base + tn))

    s = float(mm_to_bu)
    verts_bu = [[round(c * s, 7) for c in v] for v in verts]
    return verts_bu, faces, spec


def build_threaded_nut_mesh_data(
    size="M6",
    *,
    process="FDM",
    clearance_mm=None,
    radial_segs=36,
    steps_per_pitch=6,
    mm_to_bu=1e-3,
):
    """Build watertight manifold hex nut with outward-flared lead-in entry & exact 60-deg internal thread."""
    spec = get_fastener_spec(size, process=process, clearance_mm=clearance_mm)
    d_maj = spec["major_diameter_mm"]
    pitch = spec["pitch_mm"]
    r_part_clr = 0.5 * spec["radial_clearance_mm"]
    thread_depth = _ISO_ENGAGEMENT_DEPTH_FACTOR * pitch
    # Internal bore expands by +r_part_clr so printed bolt (-r_part_clr) achieves exact radial_clearance_mm
    r_in_maj = 0.5 * d_maj + r_part_clr
    r_in_min = max(0.2, r_in_maj - thread_depth)
    nut_h = spec["nut_height_mm"]

    n_th = max(18, int(radial_segs))
    n_z = max(6, int(round((nut_h / pitch) * max(4, int(steps_per_pitch)))))
    thetas = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False)
    zs = np.linspace(0.0, nut_h, n_z + 1)
    taper_len = min(0.5 * pitch, 0.18 * nut_h)

    def _hex_radius(theta):
        sector = ((theta + math.pi / 6.0) % (math.pi / 3.0)) - (math.pi / 6.0)
        return (0.5 * spec["hex_af_mm"]) / max(1e-6, math.cos(sector))

    verts = []
    # Inner bore rings: flare OUTWARD toward r_in_maj at z=0 and z=nut_h so bolt enters freely!
    for z in zs:
        env = min(1.0, z / max(1e-5, taper_len), (nut_h - z) / max(1e-5, taper_len))
        phase = (z / pitch) - (thetas / (2.0 * math.pi))
        prof = _iso_thread_profile_fraction(phase)
        r_ring = r_in_maj - (r_in_maj - r_in_min) * (1.0 - prof) * env
        for ti, th in enumerate(thetas):
            verts.append([float(r_ring[ti] * math.cos(th)), float(r_ring[ti] * math.sin(th)), float(z)])

    outer_bot = len(verts)
    for th in thetas:
        rh = _hex_radius(th)
        verts.append([float(rh * math.cos(th)), float(rh * math.sin(th)), 0.0])
    outer_top = len(verts)
    for th in thetas:
        rh = _hex_radius(th)
        verts.append([float(rh * math.cos(th)), float(rh * math.sin(th)), float(nut_h)])

    faces = []
    for ri in range(n_z):
        b0 = ri * n_th
        b1 = (ri + 1) * n_th
        for ti in range(n_th):
            tn = (ti + 1) % n_th
            faces.append((b0 + ti, b1 + ti, b1 + tn, b0 + tn))
    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((outer_bot + ti, outer_bot + tn, outer_top + tn, outer_top + ti))
    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((outer_bot + ti, ti, tn, outer_bot + tn))
    inner_top = n_z * n_th
    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((outer_top + ti, outer_top + tn, inner_top + tn, inner_top + ti))

    s = float(mm_to_bu)
    verts_bu = [[round(c * s, 7) for c in v] for v in verts]
    return verts_bu, faces, spec


def build_insert_pocket_mesh_data(
    size="M3",
    *,
    bore_mm=None,
    depth_mm=None,
    chamfer_mm=None,
    radial_segs=32,
    mm_to_bu=1e-3,
):
    """Build watertight heat-set brass insert pocket cutter (lead-in chamfer + overcut + main bore)."""
    sz = str(size or "M3").upper()
    base = HEAT_SET_INSERT_TABLE.get(sz)
    if base is None:
        if bore_mm is None or depth_mm is None:
            raise ValueError(
                f"No standard heat-set brass insert spec for {sz!r} (built-in table covers "
                f"{', '.join(HEAT_SET_INSERT_TABLE.keys())}); pass explicit bore_mm and depth_mm."
            )
        bore = float(bore_mm)
        depth = float(depth_mm)
        chamfer = float(chamfer_mm) if chamfer_mm is not None else 0.5
        boss_od = round(bore * 1.9, 2)
        vendor = "CUSTOM"
    else:
        bore = float(bore_mm) if bore_mm is not None else float(base["bore_mm"])
        depth = float(depth_mm) if depth_mm is not None else float(base["depth_mm"])
        chamfer = float(chamfer_mm) if chamfer_mm is not None else float(base["chamfer_mm"])
        boss_od = float(base["boss_min_od_mm"])
        vendor = base["vendor"]

    if bore <= 0.1 or depth <= 0.2:
        raise ValueError(f"Invalid insert pocket dimensions: bore_mm={bore}, depth_mm={depth}")
    chamfer = max(0.0, min(chamfer, 0.5 * depth))
    r_bore = 0.5 * bore
    r_top = r_bore + chamfer
    overcut = 0.2  # Extends slightly above surface plane to prevent coplanar Boolean artifacts

    n_th = max(16, int(radial_segs))
    thetas = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False)
    if chamfer > 1e-4:
        rings = [
            (0.0, r_bore),
            (max(0.2, depth - chamfer), r_bore),
            (depth, r_top),
            (depth + overcut, r_top),
        ]
    else:
        rings = [
            (0.0, r_bore),
            (depth + overcut, r_bore),
        ]
    top_z = rings[-1][0]
    verts = [[0.0, 0.0, 0.0]]
    for z, r in rings:
        for th in thetas:
            verts.append([float(r * math.cos(th)), float(r * math.sin(th)), float(z)])
    top_idx = len(verts)
    verts.append([0.0, 0.0, float(top_z)])

    faces = []
    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((0, 1 + tn, 1 + ti))
    for ri in range(len(rings) - 1):
        b0 = 1 + ri * n_th
        b1 = 1 + (ri + 1) * n_th
        for ti in range(n_th):
            tn = (ti + 1) % n_th
            faces.append((b0 + ti, b0 + tn, b1 + tn, b1 + ti))
    last_b = 1 + (len(rings) - 1) * n_th
    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((top_idx, last_b + ti, last_b + tn))

    s = float(mm_to_bu)
    verts_bu = [[round(c * s, 7) for c in v] for v in verts]
    info = {
        "size": sz,
        "bore_mm": round(bore, 3),
        "depth_mm": round(depth, 3),
        "chamfer_mm": round(chamfer, 3),
        "overcut_mm": overcut,
        "recommended_boss_od_mm": round(boss_od, 2),
        "vendor_standard": vendor,
    }
    return verts_bu, faces, info
