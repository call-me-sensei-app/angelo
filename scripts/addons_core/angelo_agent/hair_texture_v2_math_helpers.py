# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 3D vertex normal, soft-bake AO/lighting, and face-blush helpers for ``hair_texture_v2_math`` (NO_NUMPY_OK)."""

import math

from .hair_strand_math import v_dot, v_len, v_norm, v_sub


def _fibonacci_hemisphere_dirs(n_samples):
    """Deterministic unit directions on the +Z hemisphere via golden-angle spiral."""
    dirs = []
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(max(1, int(n_samples))):
        z = (i + 0.5) / float(n_samples)
        r = math.sqrt(max(0.0, 1.0 - z * z))
        theta = golden * i
        dirs.append((math.cos(theta) * r, math.sin(theta) * r, z))
    return dirs


def compute_vertex_normals(verts, faces):
    """Compute area-weighted unit vertex normals in pure Python."""
    accum = [[0.0, 0.0, 0.0] for _ in range(len(verts))]
    for f in faces:
        if len(f) < 3:
            continue
        p0, p1, p2 = verts[f[0]], verts[f[1]], verts[f[2]]
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        for vi in f:
            accum[vi][0] += nx
            accum[vi][1] += ny
            accum[vi][2] += nz
    return [v_norm(tuple(a), (0.0, -1.0, 0.0)) for a in accum]


def compute_vertex_soft_bake(
    verts,
    faces,
    *,
    normals=None,
    head_center=(0.0, 0.0, 0.0),
    head_radii=(0.10, 0.11, 0.12),
    light_dir=(0.35, -0.55, 0.75),
    ao_samples=12,
    ao_max_dist=0.14,
    shadow_floor=0.52,
    crown_darken=0.18,
    raycast_fn=None,
):
    """Compute separate per-vertex ``ao``, ``dir_light``, and ``crown_pos`` soft-bake arrays.

    * ``raycast_fn(origin, direction, max_dist) -> hit_dist or None`` allows Blender's C++ BVHTree
      raycaster to compute accurate inter-strand crevice AO without Python triangle loops.
    * When ``raycast_fn`` is None (pure host tests), uses deterministic radial + proximity occlusion.
    * Clamps raw AO by ``shadow_floor`` AFTER computing occlusion so real-time toon shaders stay crisp.
    """
    if normals is None:
        normals = compute_vertex_normals(verts, faces)
    ld = v_norm(light_dir, (0.0, -0.5, 0.86))
    hemi = _fibonacci_hemisphere_dirs(ao_samples)
    r_ref = max(1e-3, (head_radii[0] + head_radii[1] + head_radii[2]) / 3.0)
    ray_eps = max(1e-4, r_ref * 0.005)
    max_d = max(1e-3, float(ao_max_dist))

    zs = [p[2] for p in verts]
    z_lo, z_hi = (min(zs), max(zs)) if zs else (0.0, 1.0)
    z_span = max(1e-5, z_hi - z_lo)

    raw_ao = []
    dir_light = []
    crown_pos = []

    for vi, p in enumerate(verts):
        nrm = normals[vi]
        # 1. Directional soft wrap light (half-Lambert style, safe for toon shaders)
        ndotl = 0.5 + 0.5 * v_dot(nrm, ld)
        dir_light.append(max(0.0, min(1.0, 0.72 + 0.28 * ndotl)))

        # 2. Crown-to-tip Position gradient (subtly deepens top crown & nape crevices)
        z_norm = (p[2] - z_lo) / z_span  # 1 at crown, 0 at bottom tips
        # Darken gently near very top crown (z_norm > 0.75) per Ameli3's Position bake trick
        crown_factor = 1.0 - float(crown_darken) * (max(0.0, (z_norm - 0.55) / 0.45) ** 1.5)
        crown_pos.append(max(0.0, min(1.0, crown_factor)))

        # 3. Inter-strand Ambient Occlusion
        if raycast_fn is not None:
            # Build local tangent basis around vertex normal
            ref = (1.0, 0.0, 0.0) if abs(nrm[0]) < 0.8 else (0.0, 1.0, 0.0)
            t1 = v_norm((
                nrm[1] * ref[2] - nrm[2] * ref[1],
                nrm[2] * ref[0] - nrm[0] * ref[2],
                nrm[0] * ref[1] - nrm[1] * ref[0],
            ), (1.0, 0.0, 0.0))
            t2 = (
                nrm[1] * t1[2] - nrm[2] * t1[1],
                nrm[2] * t1[0] - nrm[0] * t1[2],
                nrm[0] * t1[1] - nrm[1] * t1[0],
            )
            orig = (p[0] + nrm[0] * ray_eps, p[1] + nrm[1] * ray_eps, p[2] + nrm[2] * ray_eps)
            occ = 0.0
            for dx, dy, dz in hemi:
                wdir = (
                    t1[0] * dx + t2[0] * dy + nrm[0] * dz,
                    t1[1] * dx + t2[1] * dy + nrm[1] * dz,
                    t1[2] * dx + t2[2] * dy + nrm[2] * dz,
                )
                hit_d = raycast_fn(orig, wdir, max_d)
                if hit_d is not None and hit_d < max_d:
                    # Smooth quadratic distance falloff
                    occ += (1.0 - hit_d / max_d) ** 1.5
            ao_val = max(0.0, 1.0 - (occ / float(len(hemi))))
        else:
            # Deterministic host fallback: inward-facing vertices close to head center are more occluded
            out_dir = v_norm(v_sub(p, head_center), (0.0, -1.0, 0.0))
            facing = 0.5 + 0.5 * v_dot(nrm, out_dir)
            rad_ratio = min(1.5, v_len(v_sub(p, head_center)) / max(1e-4, r_ref))
            ao_val = max(0.0, min(1.0, 0.35 + 0.45 * facing + 0.20 * min(1.0, rad_ratio)))
        raw_ao.append(ao_val)

    floor = max(0.0, min(0.95, float(shadow_floor)))
    clamped_ao = [floor + (1.0 - floor) * a for a in raw_ao]
    return {
        "raw_ao": raw_ao,
        "ao": clamped_ao,
        "dir_light": dir_light,
        "crown_pos": crown_pos,
    }


def compute_face_blush_weights(verts, analysis, *, strength=0.22):
    """Compute per-vertex warm face-proximity blush weights in ``[0, strength]``.

    Combines: (1) bang/side-front semantic region membership, (2) tip weighting along V,
    (3) proximity to face front (-Y), and (4) explicit zero-mask on back/nape/crown/accessory.
    """
    n_v = len(verts)
    out = [0.0] * n_v
    hc, hr = analysis.head_center, analysis.head_radii
    amp = max(0.0, min(1.0, float(strength)))
    if amp <= 1e-6:
        return out

    eligible = {"bangs", "side_l", "side_r"}
    for strand in analysis.strands:
        if strand.region not in eligible or len(strand.rings) < 2:
            continue
        tot_arc = max(1e-5, strand.length)
        for ri, ring in enumerate(strand.rings):
            v_frac = (strand.arc_lengths[ri] / tot_arc) if ri < len(strand.arc_lengths) else (ri / max(1, len(strand.rings) - 1))
            # Tip weighting: strongest on lower bangs/cheek-framing tips
            tip_w = v_frac ** 1.6
            for vi in ring:
                p = verts[vi]
                # Face-facing proximity mask: only where vertex sits in front half (-Y) near face height
                y_rel = (p[1] - hc[1]) / max(1e-3, hr[1])
                z_rel = (p[2] - hc[2]) / max(1e-3, hr[2])
                front_w = max(0.0, min(1.0, (-y_rel - 0.15) / 0.85))
                height_w = max(0.0, 1.0 - abs(z_rel + 0.15) / 1.45)
                out[vi] = max(out[vi], amp * tip_w * front_w * height_w)
        if strand.tip_kind == "APEX" and strand.tip_vertex >= 0:
            p = verts[strand.tip_vertex]
            y_rel = (p[1] - hc[1]) / max(1e-3, hr[1])
            z_rel = (p[2] - hc[2]) / max(1e-3, hr[2])
            front_w = max(0.0, min(1.0, (-y_rel - 0.15) / 0.85))
            height_w = max(0.0, 1.0 - abs(z_rel + 0.15) / 1.45)
            out[strand.tip_vertex] = max(out[strand.tip_vertex], amp * front_w * height_w)
    return out
