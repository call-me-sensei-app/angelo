# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rotation-minimizing frame tube sweeper for Painterly Foliage trunks & branches (NumPy only, no bpy)."""

import math

import numpy as np


def _rmf_frames(pts):
    """Double-reflection rotation-minimizing frames (Wang et al. 2008) along a 3D polyline."""
    n = len(pts)
    tangents = np.zeros((n, 3), dtype=np.float64)
    for i in range(n):
        if i == 0:
            t = pts[1] - pts[0]
        elif i == n - 1:
            t = pts[-1] - pts[-2]
        else:
            t = pts[i + 1] - pts[i - 1]
        tn = float(np.linalg.norm(t))
        tangents[i] = t / tn if tn > 1e-8 else np.array([0.0, 0.0, 1.0])

    ref = np.array([1.0, 0.0, 0.0]) if abs(tangents[0, 0]) < 0.85 else np.array([0.0, 1.0, 0.0])
    r0 = np.cross(tangents[0], ref)
    r0 /= max(float(np.linalg.norm(r0)), 1e-8)
    s0 = np.cross(tangents[0], r0)

    r_list, s_list = [r0], [s0]
    for i in range(n - 1):
        v1 = pts[i + 1] - pts[i]
        c1 = float(np.dot(v1, v1))
        if c1 < 1e-12:
            r_list.append(r_list[-1].copy())
            s_list.append(s_list[-1].copy())
            continue
        rL = r_list[-1] - (2.0 / c1) * float(np.dot(v1, r_list[-1])) * v1
        tL = tangents[i] - (2.0 / c1) * float(np.dot(v1, tangents[i])) * v1
        v2 = tangents[i + 1] - tL
        c2 = float(np.dot(v2, v2))
        rn = rL if c2 < 1e-12 else (rL - (2.0 / c2) * float(np.dot(v2, rL)) * v2)
        rn -= float(np.dot(rn, tangents[i + 1])) * tangents[i + 1]
        rn /= max(float(np.linalg.norm(rn)), 1e-8)
        r_list.append(rn)
        s_list.append(np.cross(tangents[i + 1], rn))
    return tangents, np.asarray(r_list), np.asarray(s_list)


def sweep_skeleton_mesh(skeleton, lobes=None, *, trunk_sides=14, branch_sides=8):
    """Sweep capped RMF quad/tri tubes for trunk, branches & root stubs with UVs, ``wind_mask`` & ``pf_ao``."""
    nodes = skeleton["nodes"]
    radii = skeleton["radii"]
    chains = skeleton["chains"]
    if len(nodes) == 0 or not chains:
        return {
            "verts": np.zeros((0, 3), dtype=np.float32),
            "faces": [],
            "uvs": np.zeros((0, 2), dtype=np.float32),
            "wind_mask": np.zeros((0,), dtype=np.float32),
            "pf_ao": np.zeros((0,), dtype=np.float32),
        }

    h = float(skeleton.get("height_m", 6.0))
    root_flare = float(skeleton.get("root_flare", 0.85))
    phi = float(skeleton.get("bend_ang", 0.0))

    all_v, all_f, all_uv, all_wind, all_ao = [], [], [], [], []
    v_off = 0

    def _canopy_ao(pt):
        if not lobes:
            return 1.0
        min_nd = 2.0
        for lb in lobes:
            c = np.asarray(lb["center"], dtype=np.float64)
            lr = np.asarray(lb["radii"], dtype=np.float64)
            nd = float(np.linalg.norm((pt - c) / np.maximum(lr * 1.25, 1e-4)))
            min_nd = min(min_nd, nd)
        if min_nd < 1.35:
            return float(np.clip(0.50 + 0.50 * ((min_nd - 0.55) / 0.80), 0.45, 1.0))
        return 1.0

    def _sweep_one(pts_in, rads_in, sides, is_main_trunk=False, sink_start=False):
        nonlocal v_off
        pts = np.asarray(pts_in, dtype=np.float64).copy()
        rads = np.asarray(rads_in, dtype=np.float64).copy()
        if len(pts) < 2:
            return
        if sink_start:
            d0 = pts[1] - pts[0]
            dn = float(np.linalg.norm(d0))
            if dn > 1e-6:
                pts[0] = pts[0] - (d0 / dn) * (0.7 * float(rads[0]))
        sm_pts, sm_rads = [pts[0]], [rads[0]]
        for i in range(len(pts) - 1):
            r_a, r_b = float(rads[i]), float(rads[i + 1])
            if r_b < r_a * 0.80:
                sm_pts.append(0.65 * pts[i] + 0.35 * pts[i + 1])
                sm_rads.append(r_a * 0.82 + r_b * 0.18)
                sm_pts.append(0.30 * pts[i] + 0.70 * pts[i + 1])
                sm_rads.append(r_a * 0.30 + r_b * 0.70)
            sm_pts.append(pts[i + 1])
            sm_rads.append(rads[i + 1])
        pts = np.asarray(sm_pts, dtype=np.float64)
        rads = np.asarray(sm_rads, dtype=np.float64)
        tangents, r_frames, s_frames = _rmf_frames(pts)
        n_rings = len(pts)
        r_mean = max(float(np.mean(rads)), 0.02)
        arc = 0.0
        ring_starts = []
        ring_w = []
        ring_ao = []
        ring_v = []

        for i in range(n_rings):
            if i > 0:
                arc += float(np.linalg.norm(pts[i] - pts[i - 1]))
            v_coord = arc / (2.0 * math.pi * r_mean)
            ring_starts.append(v_off)
            z_h = float(pts[i, 2])
            w_val = float(np.clip((max(0.0, z_h) / max(h, 0.1)) ** 1.35, 0.0, 1.0))
            ao_val = _canopy_ao(pts[i])
            ring_w.append(w_val)
            ring_ao.append(ao_val)
            ring_v.append(v_coord)

            for j in range(sides):
                u_coord = j / float(sides)
                theta = u_coord * 2.0 * math.pi
                rad = float(rads[i])
                if is_main_trunk:
                    flare_mul = 1.0 + root_flare * math.exp(-max(0.0, z_h) / max(0.08 * h, 0.05))
                    flute = 1.0 + 0.18 * math.cos(5.0 * theta + phi) * math.exp(-max(0.0, z_h) / max(0.18 * h, 0.1))
                    rad *= flare_mul * flute
                pos = pts[i] + (math.cos(theta) * r_frames[i] + math.sin(theta) * s_frames[i]) * rad
                all_v.append((float(pos[0]), float(pos[1]), float(pos[2])))
                all_uv.append((float(u_coord), float(v_coord)))
                all_wind.append(w_val)
                all_ao.append(ao_val)
                v_off += 1

        for i in range(n_rings - 1):
            r0, r1 = ring_starts[i], ring_starts[i + 1]
            for j in range(sides):
                jn = (j + 1) % sides
                all_f.append((r0 + j, r0 + jn, r1 + jn, r1 + j))

        # Watertight pinched end caps on start & tip rings (zero open boundary edges!).
        base_c = v_off
        all_v.append((float(pts[0, 0]), float(pts[0, 1]), float(pts[0, 2])))
        all_uv.append((0.5, float(ring_v[0])))
        all_wind.append(ring_w[0])
        all_ao.append(ring_ao[0])
        v_off += 1
        r0 = ring_starts[0]
        for j in range(sides):
            jn = (j + 1) % sides
            all_f.append((base_c, r0 + jn, r0 + j))

        tip_p = pts[-1] + tangents[-1] * max(0.005, float(rads[-1]) * 0.45)
        tip_c = v_off
        all_v.append((float(tip_p[0]), float(tip_p[1]), float(tip_p[2])))
        all_uv.append((0.5, float(ring_v[-1])))
        all_wind.append(ring_w[-1])
        all_ao.append(ring_ao[-1])
        v_off += 1
        r_last = ring_starts[-1]
        for j in range(sides):
            jn = (j + 1) % sides
            all_f.append((r_last + j, r_last + jn, tip_c))

    for c_idx, ch in enumerate(chains):
        is_trunk = (c_idx == 0)
        _sweep_one(nodes[ch], radii[ch], trunk_sides if is_trunk else branch_sides, is_main_trunk=is_trunk, sink_start=not is_trunk)

    for r_pts, r_rads in skeleton.get("root_stubs", ()):
        _sweep_one(r_pts, r_rads, branch_sides, is_main_trunk=False, sink_start=True)

    return {
        "verts": np.asarray(all_v, dtype=np.float32),
        "faces": all_f,
        "uvs": np.asarray(all_uv, dtype=np.float32),
        "wind_mask": np.asarray(all_wind, dtype=np.float32),
        "pf_ao": np.asarray(all_ao, dtype=np.float32),
    }
