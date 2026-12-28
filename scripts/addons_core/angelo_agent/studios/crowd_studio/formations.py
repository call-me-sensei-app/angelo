# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic formation layout solvers, stable agent IDs, and Roads->Sidewalk lane extraction."""

from __future__ import annotations

import math
import numpy as np

from ...refusal_codes import RefusalError
from .look import hash_keys_float01_vec, stable_float01
from .spec import (
    MAX_TRAJ_SAMPLES,
    MOTION_LINEAR,
    MOTION_PATH,
    MOTION_STATIC,
    MOTION_TRAJECTORY,
)

# Stable formation numeric prefix so agent IDs remain unambiguous per mode.
_FORMATION_CODE = {
    "AUDIENCE": 1,
    "CIRCLE": 2,
    "FOLLOW_CURVE": 3,
    "SIDEWALK": 4,
    "MARCH": 5,
    "STADIUM": 6,
    "SURFACE": 7,
    "WEIGHT_PAINT": 8,
    "GROUPS": 9,
    "RVO2_SIM": 10,
}


def make_agent_id(formation, primary, secondary=0):
    """Deterministic positive 31-bit key from ``(formation, primary, secondary)`` (supports 16,384 ordinals)."""
    fc = _FORMATION_CODE.get(str(formation).upper(), 0)
    val = ((fc & 0xF) << 27) | ((int(primary) & 0x1FFF) << 14) | (int(secondary) & 0x3FFF)
    return int(val & 0x7FFFFFFF)


def _sample_polyline_at(pts, cum_s, s_val):
    """Interpolate 3D position and unit tangent along a polyline at arc length ``s_val``."""
    total = float(cum_s[-1]) if len(cum_s) else 0.0
    if len(pts) < 2 or total < 1e-6:
        p0 = pts[0] if len(pts) else (0.0, 0.0, 0.0)
        return np.array(p0, dtype=np.float32), np.array([0.0, 1.0, 0.0], dtype=np.float32)
    s = max(0.0, min(total, float(s_val)))
    idx = int(np.searchsorted(cum_s, s, side="right")) - 1
    idx = max(0, min(len(pts) - 2, idx))
    s0, s1 = float(cum_s[idx]), float(cum_s[idx + 1])
    t = (s - s0) / max(1e-6, s1 - s0)
    p0 = np.asarray(pts[idx], dtype=np.float64)
    p1 = np.asarray(pts[idx + 1], dtype=np.float64)
    pos = p0 + (p1 - p0) * t
    seg = p1 - p0
    ln = float(np.linalg.norm(seg))
    tang = (seg / ln) if ln > 1e-6 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    return pos.astype(np.float32), tang.astype(np.float32)


def _polyline_cum_s(pts):
    arr = np.asarray(pts, dtype=np.float64)
    if len(arr) < 2:
        return np.zeros(len(arr), dtype=np.float64)
    d = np.linalg.norm(np.diff(arr, axis=0), axis=1)
    return np.concatenate(([0.0], np.cumsum(d)))


def _make_uturn_loop(fwd_pts, rev_pts, width_offset=0.25):
    """Join an outgoing lane and returning lane into a smooth closed loop with rounded U-turn endcaps."""
    f = [tuple(float(c) for c in p) for p in fwd_pts]
    r = [tuple(float(c) for c in p) for p in rev_pts]
    if len(f) < 2 or len(r) < 2:
        return f
    # Endcap from f[-1] -> r[0] and from r[-1] -> f[0]
    def _arc(p_a, p_b, out_dir):
        mid = ((p_a[0] + p_b[0]) * 0.5, (p_a[1] + p_b[1]) * 0.5, (p_a[2] + p_b[2]) * 0.5)
        rad = max(0.1, 0.5 * math.hypot(p_b[0] - p_a[0], p_b[1] - p_a[1]))
        odx, ody = out_dir[0], out_dir[1]
        ol = math.hypot(odx, ody) or 1.0
        odx, ody = odx / ol, ody / ol
        ax = (p_a[0] - mid[0], p_a[1] - mid[1])
        pts = []
        for k in (1, 2, 3):
            ang = math.pi * (k / 4.0)
            ca, sa = math.cos(ang), math.sin(ang)
            pts.append((
                mid[0] + ax[0] * ca + odx * rad * sa,
                mid[1] + ax[1] * ca + ody * rad * sa,
                mid[2],
            ))
        return pts

    t_end = (f[-1][0] - f[-2][0], f[-1][1] - f[-2][1])
    t_start = (f[0][0] - f[1][0], f[0][1] - f[1][1])
    return f + _arc(f[-1], r[0], t_end) + r + _arc(r[-1], f[0], t_start)


def extract_sidewalk_lanes_from_road(solved_road, *, agent_radius=0.35):
    """Extract contiguous sidewalk lanes from a ``roads_facades`` solved road network.

    Uses the shared hub-trimming segments so sidewalks split cleanly at intersections,
    creates opposing dual lanes joined by U-turns when ``sidewalk_width >= 4 * agent_radius``
    (or a single lane when narrower), and returns ``(lanes, warnings)``.
    """
    from ..roads_facades.solver import trim_ribbon_outside_hubs

    hubs = solved_road.get("hubs") or []
    lanes = []
    warnings = []
    min_dual_sw = 4.0 * float(agent_radius)

    for rib in solved_road.get("ribbons") or ():
        sw = float(rib.get("sidewalk_width_m", 0.0))
        if sw <= 1e-3:
            continue
        hw = 0.5 * float(rib.get("width_m", 7.0))
        ch = float(rib.get("curb_height_m", 0.15))
        segments = trim_ribbon_outside_hubs(rib, hubs, fallback_original=False)
        for seg_pts, seg_frames in segments:
            if len(seg_pts) < 2:
                continue
            for side in (-1.0, 1.0):
                center_lat = side * (hw + 0.5 * sw)
                if sw >= min_dual_sw:
                    off = min(0.28 * sw, max(0.32, float(agent_radius) * 1.15))
                    lat_a = center_lat - side * off
                    lat_b = center_lat + side * off
                    pts_a = [
                        (
                            p[0] + b[0] * lat_a + n[0] * ch,
                            p[1] + b[1] * lat_a + n[1] * ch,
                            p[2] + b[2] * lat_a + n[2] * ch,
                        )
                        for p, (_t, n, b) in zip(seg_pts, seg_frames)
                    ]
                    pts_b = [
                        (
                            p[0] + b[0] * lat_b + n[0] * ch,
                            p[1] + b[1] * lat_b + n[1] * ch,
                            p[2] + b[2] * lat_b + n[2] * ch,
                        )
                        for p, (_t, n, b) in zip(reversed(seg_pts), reversed(seg_frames))
                    ]
                    loop = _make_uturn_loop(pts_a, pts_b)
                    lanes.append({"points": loop, "cyclic": True, "edge_id": rib.get("id", "")})
                else:
                    pts_c = [
                        (
                            p[0] + b[0] * center_lat + n[0] * ch,
                            p[1] + b[1] * center_lat + n[1] * ch,
                            p[2] + b[2] * center_lat + n[2] * ch,
                        )
                        for p, (_t, n, b) in zip(seg_pts, seg_frames)
                    ]
                    lanes.append({"points": pts_c, "cyclic": False, "edge_id": rib.get("id", "")})
                    warnings.append(f"Narrow sidewalk on road '{rib.get('id', '?')}' ({sw:.2f} m): using single lane.")
    return lanes, warnings


def _surface_dart_throwing(tri_v0, tri_v1, tri_v2, tri_weights, *, count, min_dist, seed, formation_name):
    """Fixed-order deterministic Poisson-disk dart throwing on triangles.

    Higher ``count`` strictly appends new sample ordinals without reshuffling earlier agents.
    """
    n_tris = len(tri_v0)
    if n_tris == 0 or count <= 0:
        return (
            np.zeros(0, dtype=np.int32),
            np.zeros((0, 3), dtype=np.float32),
            np.zeros(0, dtype=np.float32),
        )
    w = np.asarray(tri_weights, dtype=np.float64)
    w = np.maximum(0.0, w)
    w_sum = float(w.sum())
    if w_sum <= 1e-12:
        return (
            np.zeros(0, dtype=np.int32),
            np.zeros((0, 3), dtype=np.float32),
            np.zeros(0, dtype=np.float32),
        )
    cdf = np.cumsum(w) / w_sum
    cdf[-1] = 1.0

    cell_size = max(0.2, float(min_dist))
    min_d2 = cell_size * cell_size
    grid: dict[tuple[int, int, int], list[int]] = {}
    placed_pos = []
    placed_ids = []
    placed_yaws = []

    max_attempts = max(count * 12, 256)
    batch_size = min(max_attempts, max(256, count * 2))
    attempt_cursor = 0

    while len(placed_pos) < count and attempt_cursor < max_attempts:
        cur_n = min(batch_size, max_attempts - attempt_cursor)
        ords = np.arange(attempt_cursor, attempt_cursor + cur_n, dtype=np.uint64)
        attempt_cursor += cur_n
        u_tri = hash_keys_float01_vec(seed, ords, salt=11)
        u_r1 = hash_keys_float01_vec(seed, ords, salt=22)
        u_r2 = hash_keys_float01_vec(seed, ords, salt=33)
        u_yaw = hash_keys_float01_vec(seed, ords, salt=44)

        t_idx = np.clip(np.searchsorted(cdf, u_tri, side="right"), 0, n_tris - 1)
        sr1 = np.sqrt(np.clip(u_r1, 0.0, 1.0))
        b0 = (1.0 - sr1)[:, None]
        b1 = (sr1 * (1.0 - u_r2))[:, None]
        b2 = (sr1 * u_r2)[:, None]
        cand = (b0 * tri_v0[t_idx] + b1 * tri_v1[t_idx] + b2 * tri_v2[t_idx]).astype(np.float32)

        for ci in range(cur_n):
            if len(placed_pos) >= count:
                break
            p = cand[ci]
            gx = int(math.floor(float(p[0]) / cell_size))
            gy = int(math.floor(float(p[1]) / cell_size))
            gz = int(math.floor(float(p[2]) / cell_size))
            ok = True
            for dx in (-1, 0, 1):
                if not ok:
                    break
                for dy in (-1, 0, 1):
                    if not ok:
                        break
                    for dz in (-1, 0, 1):
                        bucket = grid.get((gx + dx, gy + dy, gz + dz))
                        if not bucket:
                            continue
                        for pi in bucket:
                            q = placed_pos[pi]
                            dd = (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2
                            if dd < min_d2:
                                ok = False
                                break
                        if not ok:
                            break
            if ok:
                idx_new = len(placed_pos)
                placed_pos.append(p)
                placed_ids.append(make_agent_id(formation_name, 0, idx_new))
                placed_yaws.append(float(u_yaw[ci]) * 2.0 * math.pi - math.pi)
                grid.setdefault((gx, gy, gz), []).append(idx_new)

    return (
        np.asarray(placed_ids, dtype=np.int32),
        np.asarray(placed_pos, dtype=np.float32).reshape((-1, 3)),
        np.asarray(placed_yaws, dtype=np.float32),
    )


def solve_formation_layout(
    params,
    *,
    surface_tris=None,
    surface_raycast_fn=None,
    curve_lanes=None,
    road_solved=None,
    focus_pos=None,
):
    """Solve deterministic agent layout for any non-RVO2 formation.

    Returns dict with keys:
      ``ids`` (N,), ``positions`` (N,3), ``yaws`` (N,), ``lane`` (N,), ``u0`` (N,),
      ``lateral`` (N,), ``pace`` (N,), ``face`` (N,), ``motion_mode`` (int),
      ``owned_lanes`` (list or None), ``march_axis`` (3-tuple), ``warnings`` (list[str]).
    """
    formation = str(params.get("formation") or "AUDIENCE").upper()
    seed = int(params.get("seed", 42))
    count = max(1, int(params.get("count", 80)))
    rows = max(1, int(params.get("rows", 8)))
    cols = max(1, int(params.get("columns", 10)))
    grid_cap = None
    if formation in ("AUDIENCE", "STADIUM", "MARCH") and params.get("_grid_from_count"):
        cols = max(1, int(math.ceil(math.sqrt(float(count) * 1.25))))
        rows = max(1, int(math.ceil(float(count) / float(cols))))
        grid_cap = count
    sx = max(0.3, float(params.get("spacing_x", 1.15)))
    sy = max(0.3, float(params.get("spacing_y", 1.25)))
    radius = max(0.5, float(params.get("radius", 6.0)))
    thickness = max(0.0, float(params.get("thickness", 3.5)))
    arc_deg = max(1.0, min(360.0, float(params.get("arc_deg", 360.0))))
    tier_rise = max(0.0, float(params.get("tier_rise", 0.55)))
    fill = max(0.0, min(1.0, float(params.get("fill", 1.0))))
    jitter = max(0.0, min(1.0, float(params.get("jitter", 0.25))))
    agent_radius = max(0.15, float(params.get("agent_radius", 0.35)))
    speed = max(0.0, float(params.get("speed", 1.35)))
    path_end = str(params.get("path_end") or "WRAP").upper()
    group_size = max(2, min(8, int(params.get("group_size", 4))))
    has_focus = bool(params.get("focus"))

    warnings = []
    owned_lanes = None
    march_axis = (0.0, 1.0, 0.0)
    motion_mode = MOTION_STATIC

    ids_list = []
    pos_list = []
    yaw_list = []
    lane_list = []
    lane_cyclic_list = []
    u0_list = []
    lat_list = []
    pace_list = []
    face_list = []

    if formation == "AUDIENCE":
        # Rows along -Y (extending back from stage at +Y), cols centered on X
        half_x = 0.5 * (cols - 1) * sx
        for r in range(rows):
            for c in range(cols):
                if grid_cap is not None and len(ids_list) >= grid_cap:
                    break
                aid = make_agent_id(formation, r, c)
                if fill < 1.0 and stable_float01(seed, aid, 901) >= fill:
                    continue
                jx = (stable_float01(seed, aid, 11) - 0.5) * jitter * min(sx * 0.7, max(0.0, sx - 2.0 * agent_radius))
                jy = (stable_float01(seed, aid, 12) - 0.5) * jitter * min(sy * 0.7, max(0.0, sy - 2.0 * agent_radius))
                x = -half_x + c * sx + jx
                y = -r * sy + jy
                yaw = (stable_float01(seed, aid, 13) - 0.5) * 0.32 * max(0.2, jitter)
                ids_list.append(aid)
                pos_list.append((x, y, 0.0))
                yaw_list.append(yaw)
                lane_list.append(0)
                lane_cyclic_list.append(True)
                u0_list.append(0.0)
                lat_list.append(0.0)
                pace_list.append(0.0)
                face_list.append(1.0 if has_focus else 0.0)
            if grid_cap is not None and len(ids_list) >= grid_cap:
                break

    elif formation == "STADIUM":
        # Stepped bleacher tiers rising by tier_rise along -Y (curved by arc_deg if < 360 or flat if arc_deg == 360)
        use_curved = arc_deg < 359.5 and radius > 1.0
        arc_rad = math.radians(arc_deg)
        half_x = 0.5 * (cols - 1) * sx
        for r in range(rows):
            z = r * tier_rise
            for c in range(cols):
                if grid_cap is not None and len(ids_list) >= grid_cap:
                    break
                aid = make_agent_id(formation, r, c)
                if fill < 1.0 and stable_float01(seed, aid, 902) >= fill:
                    continue
                jx = (stable_float01(seed, aid, 21) - 0.5) * jitter * 0.18 * sx
                jy = (stable_float01(seed, aid, 22) - 0.5) * jitter * 0.12 * sy
                if use_curved:
                    rad_r = radius + r * sy + jy
                    frac = (c / max(1, cols - 1)) - 0.5 if cols > 1 else 0.0
                    theta = frac * arc_rad + jx / max(1.0, rad_r)
                    x = rad_r * math.sin(theta)
                    y = -rad_r * math.cos(theta)
                    # +Y forward convention: angle such that (-sin(yaw), cos(yaw)) points toward (-x, -y)
                    yaw = math.atan2(x, -y)
                else:
                    x = -half_x + c * sx + jx
                    y = -r * sy + jy
                    yaw = (stable_float01(seed, aid, 23) - 0.5) * 0.18
                ids_list.append(aid)
                pos_list.append((x, y, z))
                yaw_list.append(yaw)
                lane_list.append(0)
                lane_cyclic_list.append(True)
                u0_list.append(0.0)
                lat_list.append(0.0)
                pace_list.append(0.0)
                face_list.append(1.0 if has_focus else 0.0)
            if grid_cap is not None and len(ids_list) >= grid_cap:
                break

    elif formation == "CIRCLE":
        # Equal-area radial ring/arc with spatial-grid iterative separation so agents never overlap
        r0 = max(0.25, radius)
        r1 = max(r0 + 0.01, r0 + thickness)
        arc_rad = math.radians(arc_deg)
        min_sep = max(0.3, 2.0 * agent_radius)
        n_rings = max(1, int(round(max(thickness, min_sep) / max(0.5, sy))))
        xy_pts = []
        raw_ids = []
        for idx_i in range(count):
            ring_i = idx_i % n_rings
            slot_i = idx_i // n_rings
            aid = make_agent_id(formation, ring_i, slot_i)
            if fill < 1.0 and stable_float01(seed, aid, 903) >= fill:
                continue
            u_r = (ring_i + 0.15 + 0.7 * stable_float01(seed, aid, 31)) / float(n_rings)
            rad_i = math.sqrt(r0 * r0 + (r1 * r1 - r0 * r0) * u_r)
            u_th = ((idx_i * 0.61803398875 + stable_float01(seed, aid, 32) * 0.08 * jitter) % 1.0)
            theta = (u_th - 0.5) * arc_rad
            xy_pts.append([rad_i * math.sin(theta), -rad_i * math.cos(theta)])
            raw_ids.append(aid)
        if len(xy_pts) > 1:
            arr_xy = np.asarray(xy_pts, dtype=np.float32)
            cell_sz = max(0.3, min_sep)
            for _ in range(4):
                grid_c: dict[tuple[int, int], list[int]] = {}
                for ii in range(len(arr_xy)):
                    grid_c.setdefault(
                        (int(math.floor(arr_xy[ii, 0] / cell_sz)), int(math.floor(arr_xy[ii, 1] / cell_sz))), []
                    ).append(ii)
                for ii in range(len(arr_xy)):
                    gx = int(math.floor(arr_xy[ii, 0] / cell_sz))
                    gy = int(math.floor(arr_xy[ii, 1] / cell_sz))
                    for dx_c in (-1, 0, 1):
                        for dy_c in (-1, 0, 1):
                            for jj in grid_c.get((gx + dx_c, gy + dy_c), ()):
                                if jj <= ii:
                                    continue
                                dx = float(arr_xy[ii, 0] - arr_xy[jj, 0])
                                dy = float(arr_xy[ii, 1] - arr_xy[jj, 1])
                                d = math.hypot(dx, dy)
                                if d < min_sep:
                                    if d < 1e-5:
                                        ang_e = (ii * 2.39996) % (2.0 * math.pi)
                                        nx_e, ny_e = math.cos(ang_e), math.sin(ang_e)
                                        push = 0.5 * min_sep
                                    else:
                                        nx_e, ny_e = dx / d, dy / d
                                        push = 0.52 * (min_sep - d)
                                    arr_xy[ii, 0] += nx_e * push
                                    arr_xy[ii, 1] += ny_e * push
                                    arr_xy[jj, 0] -= nx_e * push
                                    arr_xy[jj, 1] -= ny_e * push
            xy_pts = arr_xy.tolist()
        for aid, (x, y) in zip(raw_ids, xy_pts):
            yaw = math.atan2(x, -y) + (stable_float01(seed, aid, 33) - 0.5) * 0.25 * jitter
            ids_list.append(aid)
            pos_list.append((float(x), float(y), 0.0))
            yaw_list.append(yaw)
            lane_list.append(0)
            lane_cyclic_list.append(True)
            u0_list.append(0.0)
            lat_list.append(0.0)
            pace_list.append(0.0)
            face_list.append(1.0 if has_focus else 0.0)

    elif formation == "MARCH":
        # Phalanx grid marching along +Y with shared speed and low phase jitter
        motion_mode = MOTION_TRAJECTORY if surface_raycast_fn is not None else MOTION_LINEAR
        half_x = 0.5 * (cols - 1) * sx
        for r in range(rows):
            for c in range(cols):
                if grid_cap is not None and len(ids_list) >= grid_cap:
                    break
                aid = make_agent_id(formation, r, c)
                if fill < 1.0 and stable_float01(seed, aid, 904) >= fill:
                    continue
                jx = (stable_float01(seed, aid, 41) - 0.5) * jitter * 0.22 * sx
                jy = (stable_float01(seed, aid, 42) - 0.5) * jitter * 0.22 * sy
                x = -half_x + c * sx + jx
                y = -r * sy + jy
                yaw = (stable_float01(seed, aid, 43) - 0.5) * 0.14 * jitter
                ids_list.append(aid)
                pos_list.append((x, y, 0.0))
                yaw_list.append(yaw)
                lane_list.append(0)
                lane_cyclic_list.append(True)
                u0_list.append(0.0)
                lat_list.append(0.0)
                pace_list.append(speed)
                face_list.append(0.0)
            if grid_cap is not None and len(ids_list) >= grid_cap:
                break

    elif formation in ("FOLLOW_CURVE", "SIDEWALK"):
        motion_mode = MOTION_PATH
        if formation == "SIDEWALK":
            if road_solved is None:
                raise ValueError("SIDEWALK formation requires a valid roads_facades road network in 'path'.")
            lanes, sw_warns = extract_sidewalk_lanes_from_road(road_solved, agent_radius=agent_radius)
            warnings.extend(sw_warns)
            if not lanes:
                raise ValueError("SIDEWALK formation refused: road network has zero usable sidewalk width.")
            owned_lanes = lanes
        else:
            lanes = list(curve_lanes or ())
            if not lanes:
                # Default graceful S-curve when user calls CREATE_CROWD without selecting a curve yet
                s_pts = [
                    (t * 2.0 - 14.0, math.sin(t * 0.45) * 3.5, 0.0)
                    for t in range(15)
                ]
                lanes = [{"points": s_pts, "cyclic": (path_end == "WRAP"), "user_live": False}]
                owned_lanes = lanes
                warnings.append("No path curve specified; created a default pedestrian curve.")
            elif path_end == "UTURN" and not lanes[0].get("cyclic"):
                # Build owned U-turn loop lanes so agents seamlessly turn around without teleporting
                new_lanes = []
                off = max(0.4, agent_radius * 1.35)
                for ln in lanes:
                    pts = ln["points"]
                    if len(pts) < 2:
                        continue
                    fwd, rev = [], []
                    for i, p in enumerate(pts):
                        p_a = pts[max(0, i - 1)]
                        p_b = pts[min(len(pts) - 1, i + 1)]
                        dx, dy = p_b[0] - p_a[0], p_b[1] - p_a[1]
                        dl = math.hypot(dx, dy) or 1.0
                        rx, ry = dy / dl, -dx / dl
                        fwd.append((p[0] + rx * off, p[1] + ry * off, p[2]))
                        rev.append((p[0] - rx * off, p[1] - ry * off, p[2]))
                    rev.reverse()
                    loop_pts = _make_uturn_loop(fwd, rev)
                    if surface_raycast_fn is not None:
                        loop_pts = [
                            (lp[0], lp[1], hz if (hz := surface_raycast_fn(lp[0], lp[1], lp[2])) is not None else lp[2])
                            for lp in loop_pts
                        ]
                    new_lanes.append({"points": loop_pts, "cyclic": True})
                lanes = new_lanes or lanes
                owned_lanes = lanes
            elif surface_raycast_fn is not None:
                # Project curve samples onto surface into owned lanes so agents stay grounded
                proj_lanes = []
                for ln in lanes:
                    ppts = []
                    for p in ln["points"]:
                        hit_z = surface_raycast_fn(p[0], p[1], p[2])
                        ppts.append((p[0], p[1], hit_z if hit_z is not None else p[2]))
                    proj_lanes.append({"points": ppts, "cyclic": bool(ln.get("cyclic", False))})
                lanes = proj_lanes
                owned_lanes = lanes

        lane_lens = []
        lane_cums = []
        for ln in lanes:
            cs = _polyline_cum_s(ln["points"])
            lane_cums.append(cs)
            lane_lens.append(float(cs[-1]) if len(cs) else 0.0)
        total_len = sum(lane_lens)
        if total_len < 1e-4:
            raise ValueError(f"{formation} path has zero length.")

        # Allocate count proportionally across lanes (at least 1 per non-empty lane up to count)
        n_lanes = len(lanes)
        alloc = [0] * n_lanes
        for i in range(count):
            u_l = stable_float01(seed, i, 501) * total_len
            acc = 0.0
            chosen = n_lanes - 1
            for li, ll in enumerate(lane_lens):
                acc += ll
                if u_l <= acc:
                    chosen = li
                    break
            alloc[chosen] += 1

        max_lat = max(0.0, 0.5 * thickness) if formation == "FOLLOW_CURVE" else min(0.14, agent_radius * 0.4)
        for li, ln_count in enumerate(alloc):
            if ln_count <= 0:
                continue
            pts = lanes[li]["points"]
            is_cyc = bool(lanes[li].get("cyclic", False))
            cs = lane_cums[li]
            ll = max(1e-4, lane_lens[li])
            # On sidewalks, share base lane pace so same-lane pedestrians flow smoothly without overtaking/clipping
            lane_pace_mul = 0.90 + 0.20 * stable_float01(seed, li, 550)
            for ord_i in range(ln_count):
                aid = make_agent_id(formation, li, ord_i)
                u0 = (ord_i + 0.15 + 0.7 * stable_float01(seed, aid, 51)) / float(ln_count)
                u0 = u0 % 1.0
                lat = (stable_float01(seed, aid, 52) - 0.5) * 2.0 * max_lat
                if formation == "SIDEWALK":
                    pace_mul = lane_pace_mul
                else:
                    pace_mul = 1.0 + (stable_float01(seed, aid, 53) - 0.5) * 0.35 * max(0.2, jitter)
                p0, tang = _sample_polyline_at(pts, cs, u0 * ll)
                rx, ry = float(tang[1]), -float(tang[0])
                rl = math.hypot(rx, ry) or 1.0
                pos = (float(p0[0]) + (rx / rl) * lat, float(p0[1]) + (ry / rl) * lat, float(p0[2]))
                yaw = math.atan2(-float(tang[0]), float(tang[1]))
                ids_list.append(aid)
                pos_list.append(pos)
                yaw_list.append(yaw)
                lane_list.append(li)
                lane_cyclic_list.append(is_cyc)
                u0_list.append(u0)
                lat_list.append(lat)
                pace_list.append(max(0.15, speed * pace_mul))
                face_list.append(0.0)

    elif formation in ("SURFACE", "WEIGHT_PAINT"):
        min_sep = max(0.3, 2.05 * agent_radius)
        if surface_tris is not None and len(surface_tris[0]) > 0:
            v0, v1, v2, w = surface_tris
            ids_a, pos_a, yaw_a = _surface_dart_throwing(
                v0, v1, v2, w, count=count, min_dist=min_sep, seed=seed, formation_name=formation,
            )
            if len(ids_a) < count:
                warnings.append(f"Surface spacing fit {len(ids_a)} of {count} requested agents.")
            return {
                "ids": ids_a,
                "positions": pos_a,
                "yaws": yaw_a,
                "lane": np.zeros(len(ids_a), dtype=np.int32),
                "lane_cyclic": np.ones(len(ids_a), dtype=bool),
                "u0": np.zeros(len(ids_a), dtype=np.float32),
                "lateral": np.zeros(len(ids_a), dtype=np.float32),
                "pace": np.zeros(len(ids_a), dtype=np.float32),
                "face": np.full(len(ids_a), 1.0 if has_focus else 0.0, dtype=np.float32),
                "motion_mode": MOTION_STATIC,
                "owned_lanes": None,
                "march_axis": march_axis,
                "warnings": warnings,
            }
        # Fallback to ground square of radius*2 when no surface mesh is passed
        side = max(4.0, radius * 2.0)
        tri_v0 = np.array([[-0.5 * side, -0.5 * side, 0.0], [-0.5 * side, -0.5 * side, 0.0]], dtype=np.float32)
        tri_v1 = np.array([[0.5 * side, -0.5 * side, 0.0], [0.5 * side, 0.5 * side, 0.0]], dtype=np.float32)
        tri_v2 = np.array([[0.5 * side, 0.5 * side, 0.0], [-0.5 * side, 0.5 * side, 0.0]], dtype=np.float32)
        ids_a, pos_a, yaw_a = _surface_dart_throwing(
            tri_v0, tri_v1, tri_v2, np.array([1.0, 1.0], dtype=np.float64),
            count=count, min_dist=min_sep, seed=seed, formation_name=formation,
        )
        warnings.append("No surface mesh specified; scattered on ground plane.")
        return {
            "ids": ids_a,
            "positions": pos_a,
            "yaws": yaw_a,
            "lane": np.zeros(len(ids_a), dtype=np.int32),
            "u0": np.zeros(len(ids_a), dtype=np.float32),
            "lateral": np.zeros(len(ids_a), dtype=np.float32),
            "pace": np.zeros(len(ids_a), dtype=np.float32),
            "face": np.full(len(ids_a), 1.0 if has_focus else 0.0, dtype=np.float32),
            "motion_mode": MOTION_STATIC,
            "owned_lanes": None,
            "march_axis": march_axis,
            "warnings": warnings,
        }

    elif formation == "GROUPS":
        # Social conversation clusters of 2..group_size facing each cluster centroid with actual radius spacing
        group_r = max(0.85, agent_radius * 2.8)
        max_cluster_r = group_r * (0.78 + 0.14 * group_size) + agent_radius
        min_center_sep = max(2.6, max_cluster_r * 2.25)
        n_groups = max(1, int(math.ceil(count / 2.0)))
        if surface_tris is not None and len(surface_tris[0]) > 0:
            v0, v1, v2, w = surface_tris
            _cids, centers, _cyaws = _surface_dart_throwing(
                v0, v1, v2, w, count=n_groups, min_dist=min_center_sep, seed=seed + 777, formation_name=formation,
            )
        else:
            area_needed = n_groups * (min_center_sep * min_center_sep) * 1.4
            side = max(6.0, radius * 2.0, math.sqrt(area_needed))
            tri_v0 = np.array([[-0.5 * side, -0.5 * side, 0.0], [-0.5 * side, -0.5 * side, 0.0]], dtype=np.float32)
            tri_v1 = np.array([[0.5 * side, -0.5 * side, 0.0], [0.5 * side, 0.5 * side, 0.0]], dtype=np.float32)
            tri_v2 = np.array([[0.5 * side, 0.5 * side, 0.0], [-0.5 * side, 0.5 * side, 0.0]], dtype=np.float32)
            _cids, centers, _cyaws = _surface_dart_throwing(
                tri_v0, tri_v1, tri_v2, np.array([1.0, 1.0], dtype=np.float64),
                count=n_groups, min_dist=min_center_sep, seed=seed + 777, formation_name=formation,
            )

        remaining = count
        for gi in range(len(centers)):
            if remaining <= 0:
                break
            cx, cy, cz = float(centers[gi, 0]), float(centers[gi, 1]), float(centers[gi, 2])
            g_members = 2 + int(stable_float01(seed, gi, 601) * (group_size - 1))
            if gi == len(centers) - 1:
                g_members = min(remaining, group_size)
            else:
                g_members = min(remaining, max(2, min(group_size, g_members)))
            base_ang = stable_float01(seed, gi, 602) * 2.0 * math.pi
            rad_g = group_r * (0.78 + 0.14 * g_members)
            for mi in range(g_members):
                aid = make_agent_id(formation, gi, mi)
                ang = base_ang + (2.0 * math.pi * mi / float(g_members)) + (stable_float01(seed, aid, 61) - 0.5) * 0.25 * jitter
                r_m = rad_g * (0.9 + 0.2 * stable_float01(seed, aid, 62))
                x = cx + r_m * math.cos(ang)
                y = cy + r_m * math.sin(ang)
                z = cz
                if surface_raycast_fn is not None:
                    hz = surface_raycast_fn(x, y, cz)
                    if hz is not None:
                        z = hz
                yaw = math.atan2(x - cx, cy - y) + (stable_float01(seed, aid, 63) - 0.5) * math.radians(30.0)
                ids_list.append(aid)
                pos_list.append((x, y, z))
                yaw_list.append(yaw)
                lane_list.append(0)
                lane_cyclic_list.append(True)
                u0_list.append(0.0)
                lat_list.append(0.0)
                pace_list.append(0.0)
                face_list.append(0.0)
            remaining -= g_members
        if remaining > 0:
            warnings.append(f"GROUPS spacing fit {count - remaining} of {count} requested agents.")

    else:
        raise ValueError(f"Unsupported static/path formation: {formation!r}")

    positions = np.asarray(pos_list, dtype=np.float32).reshape((-1, 3))
    if surface_raycast_fn is not None and formation in ("AUDIENCE", "CIRCLE", "STADIUM", "MARCH"):
        for i in range(len(positions)):
            hz = surface_raycast_fn(float(positions[i, 0]), float(positions[i, 1]), float(positions[i, 2]))
            if hz is not None:
                if formation == "STADIUM":
                    positions[i, 2] += hz
                else:
                    positions[i, 2] = hz

    return {
        "ids": np.asarray(ids_list, dtype=np.int32),
        "positions": positions,
        "yaws": np.asarray(yaw_list, dtype=np.float32),
        "lane": np.asarray(lane_list, dtype=np.int32),
        "lane_cyclic": np.asarray(lane_cyclic_list, dtype=bool),
        "u0": np.asarray(u0_list, dtype=np.float32),
        "lateral": np.asarray(lat_list, dtype=np.float32),
        "pace": np.asarray(pace_list, dtype=np.float32),
        "face": np.asarray(face_list, dtype=np.float32),
        "motion_mode": int(motion_mode),
        "owned_lanes": owned_lanes,
        "march_axis": march_axis,
        "warnings": warnings,
    }


def bake_march_surface_trajectory(positions, yaws, pace, *, surface_raycast_fn, frame_start, frame_end, fps, march_axis=(0.0, 1.0, 0.0)):
    """Bake bounded grounded trajectory arrays ``(F_out, N, 3), (F_out, N), (F_out, N), (F_out, N), frame_step``."""
    n_agents = len(positions)
    f0, f1 = int(frame_start), max(int(frame_start) + 1, int(frame_end))
    n_frames = f1 - f0 + 1
    total_samples = n_agents * n_frames
    if total_samples > 4 * MAX_TRAJ_SAMPLES:
        raise RefusalError(
            f"MARCH surface trajectory requires {total_samples:,} samples ({n_agents} agents x {n_frames} frames), "
            f"exceeding the {4 * MAX_TRAJ_SAMPLES:,} simulation budget.",
            code="LIMIT_EXCEEDED",
        )
    frame_step = max(1, int(math.ceil(float(total_samples) / float(MAX_TRAJ_SAMPLES))))
    rem = (n_frames - 1) % frame_step
    sim_frames = n_frames + ((frame_step - rem) if rem else 0)
    n_stored = 1 + (sim_frames - 1) // frame_step
    dt = 1.0 / max(1.0, float(fps))
    ax = np.asarray(march_axis, dtype=np.float32)
    ax_n = float(np.linalg.norm(ax)) or 1.0
    ax = ax / ax_n

    pos_t = np.empty((n_stored, n_agents, 3), dtype=np.float32)
    yaw_t = np.repeat(np.asarray(yaws, dtype=np.float32)[None, :], n_stored, axis=0)
    dist_t = np.zeros((n_stored, n_agents), dtype=np.float32)
    rest_t = np.zeros((n_stored, n_agents), dtype=np.float32)

    cur_z = positions[:, 2].copy()
    store_idx = 0
    for fi in range(sim_frames):
        t = fi * dt
        step = (pace[:, None] * t) * ax[None, :]
        p = positions + step
        if surface_raycast_fn is not None:
            for ai in range(n_agents):
                hz = surface_raycast_fn(float(p[ai, 0]), float(p[ai, 1]), float(cur_z[ai]))
                if hz is not None:
                    cur_z[ai] = hz
                p[ai, 2] = cur_z[ai]
        if fi % frame_step == 0:
            pos_t[store_idx] = p
            dist_t[store_idx] = pace * t
            rest_t[store_idx] = (pace < 0.05).astype(np.float32)
            store_idx += 1

    return pos_t, yaw_t, dist_t, rest_t, int(frame_step)
