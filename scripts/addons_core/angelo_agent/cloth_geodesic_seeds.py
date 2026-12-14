# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Anatomical part seeding and single-pass multi-label geodesic Voronoi partitioning for garments.

Fixes two major defects:
1. Skirt / dress center-seam split: single-tube lower garments (skirts, dresses, or unbifurcated
   lower hems) never receive binary ``PART_LEG_L`` / ``PART_LEG_R`` seeds so front/back center seams
   blend smoothly across hips & thighs.
2. Hanging I-pose sleeves & yawed avatars: transforms garment vertices via ``body_frame.orient``
   and uses arm bone-segment proximity (or hanging-arm lateral fallback) when arms hang close to torso.

Lazy-imports ``numpy``; imports NO ``bpy``.
"""

import heapq
import math

from .cloth_refit_frame import _arm_vertex_mask_from_bones
from .cloth_refit_rigid import _band_components

PART_TRUNK = 0
PART_ARM_L = 1
PART_ARM_R = 2
PART_LEG_L = 3
PART_LEG_R = 4
PART_NAMES = ("TRUNK", "ARM_L", "ARM_R", "LEG_L", "LEG_R")


def is_single_tube_lower(verts_c, edges, body_frame, cloth_mask, garment_region=None):
    """Return True when the garment's lower region is a single continuous tube (skirt/dress), not trousers."""
    import numpy as np

    if garment_region in ("SKIRT", "DRESS", "SLEEVED_DRESS"):
        return True
    if garment_region == "PANTS":
        return False
    if body_frame is None or len(verts_c) < 6:
        return False
    h = max(float(body_frame.height), 1e-4)
    cm = np.ones(len(verts_c), dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    c_idx = np.flatnonzero(cm)
    if len(c_idx) < 6:
        return False
    cv = verts_c[c_idx]
    z_crotch = float(body_frame.z_crotch)
    if float(cv[:, 2].min()) >= z_crotch - 0.04 * h:
        return False
    z_lo = max(float(cv[:, 2].min()), z_crotch - 0.28 * h)
    z_hi = z_crotch - 0.03 * h
    if z_hi <= z_lo + 0.01 * h:
        return False
    e_loc = None
    if edges is not None and len(edges):
        e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
        in_c = cm[e[:, 0]] & cm[e[:, 1]]
        remap = np.full(len(verts_c), -1, dtype=np.int32)
        remap[c_idx] = np.arange(len(c_idx), dtype=np.int32)
        e_loc = remap[e[in_c]]
    comps = _band_components(cv, e_loc, z_lo, z_hi, max(float(cv[:, 2].max() - cv[:, 2].min()), 1e-4))
    return len(comps) <= 1


def part_seeds_from_frame(verts, edges, body_frame, cloth_mask, *, garment_region=None, bones=None):
    """Select high-confidence anatomical seed vertices on the garment (canonical-yaw & I-pose safe)."""
    import numpy as np

    n = len(verts)
    cm = np.ones(n, dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    if body_frame is None or n == 0:
        return {PART_TRUNK: np.flatnonzero(cm)}

    orient = getattr(body_frame, "orient", None)
    vc = orient.to_canonical(verts) if (orient is not None and not orient.is_canonical) else np.asarray(verts, dtype=np.float64)
    bones_c = orient.bones_to_canonical(bones) if (bones and orient is not None and not orient.is_canonical) else (bones or [])

    h = max(float(body_frame.height), 1e-4)
    cx = float(body_frame.center_x)
    dx = vc[:, 0] - cx
    z = vc[:, 2]
    sh_x = float(body_frame.shoulder_half_x)
    z_sh = float(body_frame.z_shoulder)
    z_crotch = float(body_frame.z_crotch)
    z_armpit = z_sh - 0.11 * h
    _, _, tr_rx, _ = body_frame.sample_slice(z)

    seeds = {}
    is_lower = garment_region in ("SKIRT", "PANTS")
    is_sleeveless = garment_region in ("TORSO_TOP", "DRESS")
    single_tube = is_single_tube_lower(vc, edges, body_frame, cm, garment_region=garment_region)

    # Trunk core seeds (for single-tube skirts/dresses, extend trunk all the way down so center seams stay smooth).
    z_trunk_lo = float(z.min()) - 0.01 if single_tube else (z_crotch + 0.03 * h)
    trunk_m = cm & (z >= z_trunk_lo) & (z <= z_sh + 0.06 * h) & (
        (np.abs(dx) < np.maximum(tr_rx * 0.88, sh_x * 0.62)) | (single_tube & (z < z_crotch))
    )
    if np.any(trunk_m):
        seeds[PART_TRUNK] = np.flatnonzero(trunk_m)

    # Sleeves: lateral shoulder threshold PLUS bone-segment proximity / hanging-arm fallback for I-pose arms.
    if not is_lower and not is_sleeveless:
        arm_z = (z >= z_sh - 0.48 * h) & (z <= z_sh + 0.08 * h)
        arm_l_m = cm & arm_z & (dx > sh_x * 1.12)
        arm_r_m = cm & arm_z & (dx < -sh_x * 1.12)
        if bones_c and getattr(body_frame, "bone_roles", None):
            bone_arm_m = _arm_vertex_mask_from_bones(vc, bones_c, body_frame.bone_roles, cx, h)
            arm_l_m = arm_l_m | (cm & arm_z & bone_arm_m & (dx > 0.0))
            arm_r_m = arm_r_m | (cm & arm_z & bone_arm_m & (dx < 0.0))
        else:
            # Hanging I-pose without bones: arms hang close to ribcage just outside trunk width.
            if float(getattr(body_frame, "arm_angle_l", 0.65)) > 1.02:
                arm_l_m = arm_l_m | (cm & arm_z & (dx > np.maximum(tr_rx * 1.06, sh_x * 0.85)))
            if float(getattr(body_frame, "arm_angle_r", 0.65)) > 1.02:
                arm_r_m = arm_r_m | (cm & arm_z & (dx < -np.maximum(tr_rx * 1.06, sh_x * 0.85)))
        if np.any(arm_l_m):
            seeds[PART_ARM_L] = np.flatnonzero(arm_l_m)
        if np.any(arm_r_m):
            seeds[PART_ARM_R] = np.flatnonzero(arm_r_m)
        # Ensure bone-seeded arm vertices are never simultaneously seeded as trunk.
        if PART_TRUNK in seeds and (PART_ARM_L in seeds or PART_ARM_R in seeds):
            arm_any = arm_l_m | arm_r_m
            kept_t = seeds[PART_TRUNK][~arm_any[seeds[PART_TRUNK]]]
            if len(kept_t):
                seeds[PART_TRUNK] = kept_t

    # Legs: ONLY seed left/right leg partitions for bifurcated trousers (never single-tube skirts/dresses!).
    if not single_tube:
        leg_z = z < (z_crotch - 0.015 * h)
        _, _, hip_rx_arr, _ = body_frame.sample_slice(np.array([float(body_frame.z_hip)]))
        leg_sep = max(0.025 * h, float(hip_rx_arr[0]) * 0.24)
        leg_l_m = cm & leg_z & (dx > leg_sep)
        leg_r_m = cm & leg_z & (dx < -leg_sep)
        if np.any(leg_l_m):
            seeds[PART_LEG_L] = np.flatnonzero(leg_l_m)
        if np.any(leg_r_m):
            seeds[PART_LEG_R] = np.flatnonzero(leg_r_m)

    if (PART_ARM_L in seeds or PART_ARM_R in seeds) and PART_TRUNK in seeds:
        ribs = cm & (z >= z_crotch) & (z < z_armpit) & (np.abs(dx) < tr_rx * 0.92)
        if PART_ARM_L in seeds:
            ribs &= ~arm_l_m
        if PART_ARM_R in seeds:
            ribs &= ~arm_r_m
        if np.any(ribs):
            seeds[PART_TRUNK] = np.unique(np.concatenate([seeds[PART_TRUNK], np.flatnonzero(ribs)]))
    return seeds


def single_pass_voronoi_geodesic(adj, seeds_dict, n_verts):
    """Simultaneous multi-label Voronoi Dijkstra: computes exact nearest part for all vertices in 1 pass."""
    import numpy as np

    owner = np.full(n_verts, -1, dtype=np.int8)
    dist = np.full(n_verts, math.inf, dtype=np.float64)
    heap = []
    for p_id in sorted(seeds_dict.keys()):
        for s in seeds_dict[p_id]:
            si = int(s)
            if 0 <= si < n_verts and dist[si] > 0.0:
                dist[si] = 0.0
                owner[si] = int(p_id)
                heap.append((0.0, int(p_id), si))
    heapq.heapify(heap)
    while heap:
        d, pid, u = heapq.heappop(heap)
        if d > dist[u] or (d == dist[u] and pid > owner[u]):
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist[v] or (nd == dist[v] and pid < owner[v]):
                dist[v] = nd
                owner[v] = pid
                heapq.heappush(heap, (nd, pid, v))
    return owner, dist
