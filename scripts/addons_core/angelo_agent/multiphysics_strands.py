# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rigid-body initialization and XPBD strand/rope solver helpers for Multi-Physics simulation."""

import math

from mathutils import Vector
import numpy as np

from .gpu_sim_ext_bridge import run_xpbd_strands_native
from .refusal_codes import RefusalError


def _init_rigid_state(obj, mat_props):
    bb = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    xs, ys, zs = [p.x for p in bb], [p.y for p in bb], [p.z for p in bb]
    ext = np.array([max(0.05, max(xs) - min(xs)), max(0.05, max(ys) - min(ys)), max(0.05, max(zs) - min(zs))], dtype=np.float64)
    vol = float(ext[0] * ext[1] * ext[2])
    mass = max(0.1, vol * float(mat_props["density"]))
    pos = np.array([0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), 0.5 * (min(zs) + max(zs))], dtype=np.float64)
    rad = float(0.5 * np.linalg.norm(ext))
    half_z = float(0.5 * ext[2])
    return {
        "obj": obj, "pos": pos, "orig_pos": pos.copy(), "vel": np.zeros(3, dtype=np.float64),
        "mass": mass, "inv_mass": 1.0 / mass, "radius": rad, "half_ext": ext * 0.5, "half_z": half_z,
        "restitution": float(mat_props["restitution"]), "friction": float(mat_props["friction"]),
        "impacts": 0, "traj": [],
    }


def _init_strand_state(obj):
    # Supports both CURVE splines and poly-edge MESH ropes/cables
    strands = []
    mw = np.array(obj.matrix_world, dtype=np.float64)
    if obj.type == "CURVE":
        for sp_idx, sp in enumerate(obj.data.splines):
            if sp.type == "BEZIER" and sp.bezier_points:
                pts = np.array([tuple(bp.co) for bp in sp.bezier_points], dtype=np.float64)
            else:
                pts = np.array([tuple(pt.co[:3]) for pt in sp.points], dtype=np.float64)
            if len(pts) < 2:
                continue
            wpts = pts @ mw[:3, :3].T + mw[:3, 3]
            segs = np.linalg.norm(wpts[1:] - wpts[:-1], axis=1)
            inv_m = np.ones(len(wpts), dtype=np.float64)
            inv_m[0] = 0.0  # Root pinned to scalp / anchor
            strands.append({"spline_idx": sp_idx, "pos": wpts, "vel": np.zeros_like(wpts), "rest": segs, "inv_m": inv_m})
    elif obj.type == "MESH" and len(obj.data.vertices) >= 2:
        pts = np.array([tuple(v.co) for v in obj.data.vertices], dtype=np.float64)
        wpts = pts @ mw[:3, :3].T + mw[:3, 3]
        segs = np.linalg.norm(wpts[1:] - wpts[:-1], axis=1)
        inv_m = np.ones(len(wpts), dtype=np.float64)
        inv_m[0] = 0.0
        strands.append({"spline_idx": 0, "pos": wpts, "vel": np.zeros_like(wpts), "rest": segs, "inv_m": inv_m})
    return strands


def _write_strand_state(obj, strands):
    if abs(obj.matrix_world.determinant()) < 1e-12:
        raise RefusalError(f"multiphysics_coupled_sim: singular transform on {obj.name}", code="VALIDATION")
    inv = np.array(obj.matrix_world.inverted(), dtype=np.float64)
    if obj.type == "CURVE":
        for st in strands:
            sp_idx = st["spline_idx"]
            if not (0 <= sp_idx < len(obj.data.splines)):
                continue
            sp = obj.data.splines[sp_idx]
            lpts = st["pos"] @ inv[:3, :3].T + inv[:3, 3]
            if sp.type == "BEZIER" and sp.bezier_points:
                for i, bp in enumerate(sp.bezier_points):
                    bp.co = tuple(lpts[i])
            else:
                for i, pt in enumerate(sp.points):
                    pt.co = (float(lpts[i, 0]), float(lpts[i, 1]), float(lpts[i, 2]), 1.0)
    elif obj.type == "MESH" and strands:
        from . import mesh_buffers
        lpts = strands[0]["pos"] @ inv[:3, :3].T + inv[:3, 3]
        mesh_buffers.write_positions(obj.data, lpts.astype(np.float32).ravel())
        obj.data.update()


def _step_strand_xpbd(st, dt, grav, wind, stiff, bend, ground_z, rigids):
    pos, vel, rest, inv_m = st["pos"], st["vel"], st["rest"], st["inv_m"]
    n = len(pos)
    if n < 2:
        return
    old_pos = pos.copy()
    free = inv_m > 0.0
    vel[free] = vel[free] * math.exp(-0.5 * dt) + (grav + wind * 0.15) * dt
    pos[free] += vel[free] * dt

    # Stretch constraints (XPBD)
    for _ in range(3):
        for i in range(n - 1):
            w0, w1 = inv_m[i], inv_m[i + 1]
            ws = w0 + w1
            if ws <= 0.0:
                continue
            d = pos[i + 1] - pos[i]
            ln = float(np.linalg.norm(d))
            if ln > 1e-8:
                corr = ((ln - rest[i]) / ln) * d * stiff
                pos[i] += corr * (w0 / ws)
                pos[i + 1] -= corr * (w1 / ws)
        # 3-point bending resistance (Cosserat/XPBD rod smoothness)
        if bend > 1e-4 and n >= 3:
            for i in range(1, n - 1):
                if inv_m[i] > 0.0:
                    mid = 0.5 * (pos[i - 1] + pos[i + 1])
                    pos[i] += (mid - pos[i]) * (bend * 0.25)

    # Two-way coupling with rigid bodies & ground
    for i in range(n):
        if inv_m[i] <= 0.0:
            continue
        if pos[i, 2] < ground_z:
            pos[i, 2] = ground_z
        for rg in rigids:
            rel = pos[i] - rg["pos"]
            dist = float(np.linalg.norm(rel))
            min_r = rg["radius"] * 0.85
            if 1e-6 < dist < min_r:
                nrm = rel / dist
                pen = min_r - dist
                pos[i] += nrm * pen
                imp = -nrm * (pen * 0.08 / max(1e-4, dt))
                rg["vel"] += imp * rg["inv_mass"]
                rg["impacts"] += 1
    vel[:] = (pos - old_pos) / max(1e-6, dt)


def _step_strands_native_or_py(strand_groups, dt, grav, wind, stiff, bend, ground_z, rigids, run_strands_fn=None):
    """Dispatch uniform-length strand batches onto Metal/CUDA/C++17 XPBD solver with two-way rigid coupling."""
    runner = run_strands_fn if run_strands_fn is not None else run_xpbd_strands_native
    buckets = {}
    fallback = []
    for _so, st_list in strand_groups:
        for st in st_list:
            n = len(st["pos"])
            if 2 <= n <= 128:
                buckets.setdefault(n, []).append(st)
            else:
                fallback.append(st)
    spheres = np.array([[rg["pos"][0], rg["pos"][1], rg["pos"][2], rg["radius"] * 0.85] for rg in rigids], dtype=np.float32) if rigids else None
    c_s = max(1e-6, (1.0 - float(stiff)) * 2e-3)
    c_b = max(1e-5, (1.0 - float(bend)) * 1e-2)
    strand_bk = "PYTHON"
    for _npts, group in buckets.items():
        pos_b = np.stack([st["pos"] for st in group], axis=0).astype(np.float32)
        vel_b = np.stack([st["vel"] for st in group], axis=0).astype(np.float32)
        rl_b = np.stack([st["rest"] for st in group], axis=0).astype(np.float32)
        res = runner(
            pos_b, vel_b, rl_b, frames=1, substeps=1, iters=3, dt=dt,
            compliance_stretch=c_s, compliance_bend=c_b, damping=0.5,
            gravity=tuple(float(v) for v in grav), wind=tuple(float(v) * 0.15 for v in wind),
            floor_z=ground_z, spheres=spheres,
        )
        if res is None:
            fallback.extend(group)
            continue
        out_p, out_v, strand_bk = res
        for idx, st in enumerate(group):
            st["pos"][:] = out_p[idx]
            st["vel"][:] = out_v[idx]
            for rg in rigids:
                rel = st["pos"][1:] - rg["pos"][None, :]
                dist = np.linalg.norm(rel, axis=1)
                hit = (dist > 1e-6) & (dist <= rg["radius"] * 0.88)
                if np.any(hit):
                    nrm = rel[hit] / dist[hit, None]
                    imp = -np.sum(nrm, axis=0) * (0.01 / max(1e-4, dt))
                    rg["vel"] += imp * rg["inv_mass"]
                    rg["impacts"] += int(np.sum(hit))
    for st in fallback:
        _step_strand_xpbd(st, dt, grav, wind, stiff, bend, ground_z, rigids)
    return strand_bk
