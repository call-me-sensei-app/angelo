# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy goal-directed curved arrival, terrain/stair foot placement, ballistic jump & traversal critic.

Clean-room Angelo v4.1.0 engine extending ``procedural_motion`` (identical across macOS, Windows, and Linux;
zero scipy, zero external datasets). Operates in Blender world coordinates (Right-Handed, +Z up, default
rest facing -Y) externally and compiles cleanly into the 51-joint Ajian neutral rig (LH +Y up, +Z forward)
via the exact similarity transform ``bl_to_lh(x, y, z) = (-x, z, -y)`` for ``motion_clip -> motion_plant``.
"""

from __future__ import annotations

import math
from math import pi

import numpy as np
from numpy import cos, sin

_TRAPZ = getattr(np, "trapezoid", getattr(np, "trapz", None))

from .gait import Performer, armkey, floor_pitch, hand_basis, ik, step
from .math_np import Rotation as R, gaussian_filter1d
from .rig import T, align, carry_digits, chain, ids, mag, mv, pack, rad, tr, turn, unit, vec

ANKLE_REST_HEIGHT = 0.07533  # Exact sole-to-ankle height matching gait.floor_pitch(side, 0, 0)
STAND_HIP_HEIGHT = 0.885
GRAVITY_DEFAULT = 9.81


# ---------------------------------------------------------------------------
# Coordinate Transforms: Blender World (+Z up, -Y fwd) <-> LH Neutral (+Y up, +Z fwd)
# ---------------------------------------------------------------------------

def bl_to_lh(p_bl):
    """Map Blender world XYZ ``(..., 3)`` -> Ajian LH neutral-rig XYZ ``(..., 3)``."""
    arr = np.asarray(p_bl, dtype=np.float64)
    if arr.shape[-1] != 3:
        raise ValueError(f"bl_to_lh requires last dimension 3, got shape {arr.shape}")
    return np.stack([-arr[..., 0], arr[..., 2], -arr[..., 1]], axis=-1)


def lh_to_bl(p_lh):
    """Map Ajian LH neutral-rig XYZ ``(..., 3)`` -> Blender world XYZ ``(..., 3)``."""
    arr = np.asarray(p_lh, dtype=np.float64)
    if arr.shape[-1] != 3:
        raise ValueError(f"lh_to_bl requires last dimension 3, got shape {arr.shape}")
    return np.stack([-arr[..., 0], -arr[..., 2], arr[..., 1]], axis=-1)


def bl_heading_to_lh_yaw_rad(tx_bl, ty_bl):
    """Map horizontal travel vector ``(tx_bl, ty_bl)`` in Blender XY to LH yaw around +Y (0 = Blender -Y)."""
    return np.arctan2(-np.asarray(tx_bl, dtype=np.float64), -np.asarray(ty_bl, dtype=np.float64))


def lh_yaw_to_bl_fwd(yaw_lh_rad):
    """Map LH yaw around +Y back to Blender world horizontal unit forward ``(fx_bl, fy_bl)``."""
    y = np.asarray(yaw_lh_rad, dtype=np.float64)
    return -np.sin(y), -np.cos(y)


def _norm2(vx, vy, fallback=(0.0, -1.0)):
    n = math.hypot(float(vx), float(vy))
    if n < 1e-8:
        return float(fallback[0]), float(fallback[1])
    return float(vx) / n, float(vy) / n


def _smoothstep01(u):
    x = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def _smootherstep01(u):
    x = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
    return x * x * x * (10.0 + x * (-15.0 + 6.0 * x))


# ---------------------------------------------------------------------------
# Natural Cubic Spline (Pure NumPy Thomas Tridiagonal Solver)
# ---------------------------------------------------------------------------

def _natural_cubic_coeffs(s_knots, y_knots):
    s = np.asarray(s_knots, dtype=np.float64)
    y = np.asarray(y_knots, dtype=np.float64)
    n = len(s)
    if n <= 2:
        return np.zeros_like(y)
    h = np.maximum(1e-9, np.diff(s))
    m_int = n - 2
    a = h[:-1].copy()
    b = 2.0 * (h[:-1] + h[1:])
    c = h[1:].copy()
    rhs = 6.0 * ((y[2:] - y[1:-1]) / h[1:, None] - (y[1:-1] - y[:-2]) / h[:-1, None])
    for i in range(1, m_int):
        w = a[i] / max(1e-12, b[i - 1])
        b[i] -= w * c[i - 1]
        rhs[i] -= w * rhs[i - 1]
    sol = np.zeros_like(rhs)
    sol[-1] = rhs[-1] / max(1e-12, b[-1])
    for i in range(m_int - 2, -1, -1):
        sol[i] = (rhs[i] - c[i] * sol[i + 1]) / max(1e-12, b[i])
    M = np.zeros_like(y)
    M[1:-1] = sol
    return M


def _eval_cubic_spline(s_knots, y_knots, M, s_query):
    s = np.asarray(s_knots, dtype=np.float64)
    y = np.asarray(y_knots, dtype=np.float64)
    sq = np.clip(np.asarray(s_query, dtype=np.float64), s[0], s[-1])
    idx = np.clip(np.searchsorted(s, sq, side="right") - 1, 0, len(s) - 2)
    h = np.maximum(1e-9, s[idx + 1] - s[idx])
    a = (s[idx + 1] - sq) / h
    b = (sq - s[idx]) / h
    h2_6 = (h * h) / 6.0
    return (
        a[:, None] * y[idx]
        + b[:, None] * y[idx + 1]
        + ((a ** 3 - a) * h2_6)[:, None] * M[idx]
        + ((b ** 3 - b) * h2_6)[:, None] * M[idx + 1]
    )


# ---------------------------------------------------------------------------
# TerrainField: Discrete Stairs, Ramps, Platforms & Live Blender BVHTree Query
# ---------------------------------------------------------------------------

def _normalize_stair_spec(st):
    """Normalize a parametric staircase dict into Blender world basis."""
    start = [float(v) for v in st.get("start", (0.0, 0.0, 0.0))]
    if len(start) == 2:
        start.append(0.0)
    steps = max(1, int(st.get("steps", 10)))
    tread = max(0.15, float(st.get("tread", 0.30)))
    rise = float(st.get("rise", 0.17))
    width = max(0.4, float(st.get("width", 1.5)))
    end_landing = max(0.0, float(st.get("landing_length", 1.2)))
    if st.get("end") is not None:
        end = [float(v) for v in st["end"]]
        dx_e, dy_e = end[0] - start[0], end[1] - start[1]
        if math.hypot(dx_e, dy_e) < 1e-6:
            raise ValueError("stair 'end' must not coincide horizontally with 'start'")
        fx, fy = _norm2(dx_e, dy_e)
    elif st.get("direction") is not None:
        d = st["direction"]
        if math.hypot(float(d[0]), float(d[1])) < 1e-6:
            raise ValueError("stair 'direction' must have non-zero horizontal length")
        fx, fy = _norm2(d[0], d[1])
    else:
        hdg = math.radians(float(st.get("heading_deg", 0.0)))
        # Compass azimuth: 0 deg = +Y, 90 deg = +X, 180 deg = -Y
        fx, fy = math.sin(hdg), math.cos(hdg)
    rx, ry = fy, -fx  # right vector perpendicular to (fx, fy) in XY
    return {
        "start": (start[0], start[1], start[2]),
        "fwd": (fx, fy),
        "right": (rx, ry),
        "steps": steps,
        "tread": tread,
        "rise": rise,
        "width": width,
        "landing_length": end_landing,
    }


def _normalize_platform_spec(pl):
    c = [float(v) for v in pl.get("center", (0.0, 0.0, 0.0))]
    if len(c) == 2:
        c.append(float(pl.get("z", 0.0)))
    sz = [float(v) for v in pl.get("size", (2.0, 2.0))]
    return {
        "cx": c[0],
        "cy": c[1],
        "z": float(pl.get("z", c[2])),
        "hx": max(0.1, 0.5 * sz[0]),
        "hy": max(0.1, 0.5 * (sz[1] if len(sz) > 1 else sz[0])),
    }


def _normalize_ramp_spec(rp):
    a = [float(v) for v in rp.get("start", (0.0, 0.0, 0.0))]
    b = [float(v) for v in rp.get("end", (0.0, 3.0, 1.0))]
    if len(a) == 2:
        a.append(0.0)
    if len(b) == 2:
        b.append(0.0)
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = max(1e-4, math.hypot(dx, dy))
    fx, fy = dx / length, dy / length
    rx, ry = fy, -fx
    dz = b[2] - a[2]
    slope = dz / length
    nx, ny, nz = -fx * slope, -fy * slope, 1.0
    nn = math.sqrt(nx * nx + ny * ny + nz * nz)
    return {
        "start": (a[0], a[1], a[2]),
        "dz": dz,
        "length": length,
        "fwd": (fx, fy),
        "right": (rx, ry),
        "half_width": max(0.2, 0.5 * float(rp.get("width", 2.0))),
        "normal": (nx / nn, ny / nn, nz / nn),
    }


class TerrainField:
    """Unified Blender-world terrain query combining live ``BVHTree`` callbacks with parametric stairs/ramps/platforms."""

    def __init__(self, *, base_z=0.0, stairs=(), platforms=(), ramps=(), surface_fn=None):
        self.base_z = float(base_z)
        self.stairs = [_normalize_stair_spec(s) for s in (stairs or ())]
        self.platforms = [_normalize_platform_spec(p) for p in (platforms or ())]
        self.ramps = [_normalize_ramp_spec(r) for r in (ramps or ())]
        self.surface_fn = surface_fn
        self.is_flat = (surface_fn is None) and (not self.stairs) and (not self.platforms) and (not self.ramps)

    def query(self, x, y, z_hint=None):
        """Return ``(z_bl, normal_xyz, surface_kind)`` at Blender XY ``(x, y)``.

        Explicit geometry (BVH hits, stairs, ramps, platforms) always takes precedence over the
        ``base_z`` background plane so descending stairs, trenches, and subterranean rooms below
        ``base_z`` never disappear. When ``z_hint`` is provided, candidates within the step-climb
        band ``[z_hint - 1.5, z_hint + 0.45]`` are preferred by proximity to ``z_hint`` so ceilings
        and upper stories are never grabbed.
        """
        if self.is_flat:
            return self.base_z, (0.0, 0.0, 1.0), "FLAT"

        xf, yf = float(x), float(y)
        explicit = []

        if self.surface_fn is not None:
            try:
                hit = self.surface_fn(xf, yf, z_hint)
                if hit is not None:
                    hits_list = hit if isinstance(hit, list) else [hit]
                    for item in hits_list:
                        if item is None:
                            continue
                        hz, hn = item
                        nz = float(hn[2])
                        kind = "SLOPE" if nz < 0.992 else "SURFACE"
                        explicit.append((float(hz), (float(hn[0]), float(hn[1]), nz), kind))
            except Exception:
                pass

        for st in self.stairs:
            dx = xf - st["start"][0]
            dy = yf - st["start"][1]
            along = dx * st["fwd"][0] + dy * st["fwd"][1]
            across = dx * st["right"][0] + dy * st["right"][1]
            total_run = st["steps"] * st["tread"]
            # Cover approach apron [-0.55..0) at start Z as well as steps and top landing
            if abs(across) <= 0.5 * st["width"] + 0.05 and -0.55 <= along <= total_run + st["landing_length"]:
                if along < 0.0:
                    step_idx = 0
                elif along < total_run:
                    step_idx = int(math.floor(along / st["tread"])) + 1
                else:
                    step_idx = st["steps"]
                step_idx = max(0, min(st["steps"], step_idx))
                z_st = st["start"][2] + step_idx * st["rise"]
                explicit.append((z_st, (0.0, 0.0, 1.0), "TREAD" if step_idx > 0 else "FLAT"))

        for rp in self.ramps:
            dx = xf - rp["start"][0]
            dy = yf - rp["start"][1]
            along = dx * rp["fwd"][0] + dy * rp["fwd"][1]
            across = dx * rp["right"][0] + dy * rp["right"][1]
            if abs(across) <= rp["half_width"] + 0.05 and -0.02 <= along <= rp["length"] + 0.02:
                u = max(0.0, min(1.0, along / rp["length"]))
                explicit.append((rp["start"][2] + u * rp["dz"], rp["normal"], "SLOPE"))

        for pl in self.platforms:
            if abs(xf - pl["cx"]) <= pl["hx"] + 0.03 and abs(yf - pl["cy"]) <= pl["hy"] + 0.03:
                explicit.append((pl["z"], (0.0, 0.0, 1.0), "PLATFORM"))

        cands = explicit if explicit else [(self.base_z, (0.0, 0.0, 1.0), "FLAT")]

        if z_hint is not None:
            zh = float(z_hint)
            # Step-offset floor selection: reject overhead ceilings/upper stories (> zh + 0.45 m)
            # and stand on the HIGHEST walkable surface in [zh - 1.50, zh + 0.45] so stairs/platforms
            # sitting atop a ground floor slab are never tunneled through.
            in_band = [c for c in cands if (zh - 1.50) <= c[0] <= (zh + 0.45)]
            if in_band:
                return max(in_band, key=lambda c: c[0])
            return min(cands, key=lambda c: abs(c[0] - zh))
        return max(cands, key=lambda c: c[0])

    def snap_foot_to_tread(self, x, y, z_hint, fwd_xy, *, foot_half_len=0.105, edge_margin=0.035):
        """Snap a planned foothold cleanly onto a discrete stair tread / platform without misclassifying ramps."""
        if self.is_flat:
            zf = float(z_hint) if z_hint is not None else self.base_z
            return float(x), float(y), zf, (0.0, 0.0, 1.0), False
        z_c, n_c, kind = self.query(x, y, z_hint)

        fx, fy = _norm2(fwd_xy[0], fwd_xy[1])
        probe = foot_half_len + edge_margin
        # Probe front (toe) and rear (heel) using z_c directly (never +0.4 which could grab a ceiling!)
        z_f, _, _ = self.query(x + fx * probe, y + fy * probe, z_c)
        z_b, _, _ = self.query(x - fx * probe, y - fy * probe, z_c)

        # Check residual against the local tangent plane so continuous slopes/ramps are never mistaken for stairs!
        nz_safe = max(0.25, float(n_c[2]))
        slope_dz = -((float(n_c[0]) * fx + float(n_c[1]) * fy) / nz_safe) * probe
        res_f = abs((z_f - z_c) - slope_dz)
        res_b = abs((z_b - z_c) + slope_dz)
        if kind == "SLOPE" and res_f <= 0.035 and res_b <= 0.035:
            return float(x), float(y), z_c, n_c, False

        front_edge = abs(z_f - z_c) > 0.04
        back_edge = abs(z_b - z_c) > 0.04

        if not front_edge and not back_edge:
            return float(x), float(y), z_c, n_c, (kind == "TREAD")

        # Search along heading within +-0.22 m for a centered tread location where toe & heel sit on z_c
        # Adapt ball-of-foot half-length for narrow schema-valid treads (0.15..0.27 m)
        ball_half = min(foot_half_len, 0.068)
        best_pos = (float(x), float(y), z_c, n_c, kind)
        best_score = -1e9
        for shift in np.linspace(-0.22, 0.22, 23):
            sx = float(x) + fx * float(shift)
            sy = float(y) + fy * float(shift)
            zc, nc, kc = self.query(sx, sy, z_hint)
            if abs(zc - z_c) > 0.28:
                continue
            zf_b, _, _ = self.query(sx + fx * ball_half, sy + fy * ball_half, zc)
            zb_b, _, _ = self.query(sx - fx * ball_half, sy - fy * ball_half, zc)
            zf, _, _ = self.query(sx + fx * foot_half_len, sy + fy * foot_half_len, zc)
            zb, _, _ = self.query(sx - fx * foot_half_len, sy - fy * foot_half_len, zc)
            zf2, _, _ = self.query(sx + fx * probe, sy + fy * probe, zc)
            zb2, _, _ = self.query(sx - fx * probe, sy - fy * probe, zc)
            ok_ball = (abs(zf_b - zc) <= 0.035) and (abs(zb_b - zc) <= 0.035)
            ok_inner = (abs(zf - zc) <= 0.035) and (abs(zb - zc) <= 0.035)
            ok_margin = (abs(zf2 - zc) <= 0.035) and (abs(zb2 - zc) <= 0.035)
            score = (
                (6.0 if ok_ball else 0.0)
                + (10.0 if ok_inner else 0.0)
                + (4.0 if ok_margin else 0.0)
                - 3.5 * abs(float(shift))
                - 1.5 * abs(zc - z_c)
            )
            if score > best_score:
                best_score = score
                best_pos = (sx, sy, zc, nc, kc)

        is_stair_hit = (best_pos[4] == "TREAD") or (best_pos[4] == "SURFACE" and max(abs(z_f - z_c), abs(z_b - z_c)) >= 0.08)
        return best_pos[0], best_pos[1], best_pos[2], best_pos[3], is_stair_hit

    def sample_swing_obstacle_z(self, p0_xy, z0, p1_xy, z1, *, samples=7):
        """Find the highest intermediate terrain/riser Z along a swing path between two footholds."""
        z_hi = max(float(z0), float(z1))
        if self.is_flat:
            return z_hi
        z_hint = z_hi
        for u in np.linspace(0.12, 0.88, max(3, int(samples))):
            px = float(p0_xy[0]) + float(u) * (float(p1_xy[0]) - float(p0_xy[0]))
            py = float(p0_xy[1]) + float(u) * (float(p1_xy[1]) - float(p0_xy[1]))
            zq, _, _ = self.query(px, py, z_hint)
            if zq <= z_hi + 0.42:  # Ignore overhead ceilings/bridges while catching risers & barriers
                z_hi = max(z_hi, zq)
        return z_hi


def stair_centerline_waypoints(stair_spec, *, approach_m=0.45, exit_m=0.55):
    """Build bottom-to-top Blender world waypoints for a parametric staircase."""
    st = _normalize_stair_spec(stair_spec)
    x0, y0, z0 = st["start"]
    fx, fy = st["fwd"]
    run_len = st["steps"] * st["tread"]
    top_z = z0 + st["steps"] * st["rise"]
    p_start = [x0 - fx * approach_m, y0 - fy * approach_m, z0]
    p_bot = [x0, y0, z0]
    p_mid = [x0 + fx * (0.5 * run_len), y0 + fy * (0.5 * run_len), z0 + 0.5 * st["steps"] * st["rise"]]
    p_top = [x0 + fx * (run_len + exit_m), y0 + fy * (run_len + exit_m), top_z]
    return [p_start, p_bot, p_mid, p_top]


# ---------------------------------------------------------------------------
# Curved Arrival Path & Speed/Banking Profile Solver
# ---------------------------------------------------------------------------

def solve_arrival_path(
    waypoints_bl,
    *,
    arrival_seconds=None,
    gait="auto",
    speed=None,
    start_speed=0.0,
    end_speed=0.0,
    stop_at_end=True,
    terrain=None,
    hz=120,
):
    """Compile a C2 arc-length curved path through Blender world ``waypoints_bl`` arriving at exact ``arrival_seconds``."""
    has_explicit_z = any(len(pt) >= 3 for pt in waypoints_bl)
    pts_in = []
    for pt in waypoints_bl:
        if len(pt) == 2:
            z_q = terrain.query(pt[0], pt[1])[0] if terrain is not None else 0.0
            pts_in.append([float(pt[0]), float(pt[1]), float(z_q)])
        else:
            pts_in.append([float(pt[0]), float(pt[1]), float(pt[2])])
    if len(pts_in) < 2:
        raise ValueError("waypoints must contain at least 2 points")

    # Deduplicate adjacent zero-length waypoints
    dedup = [pts_in[0]]
    for p in pts_in[1:]:
        if math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > 1e-4 or abs(p[2] - dedup[-1][2]) > 1e-4:
            dedup.append(p)
    if len(dedup) < 2:
        raise ValueError("waypoints have zero total horizontal travel")

    pts = np.asarray(dedup, dtype=np.float64)
    chord = np.linalg.norm(np.diff(pts[:, :2], axis=0), axis=1)
    # Detect sharp 180-deg hairpin reversals between consecutive waypoint legs
    sharp_reversal = False
    if len(pts) >= 3:
        legs = np.diff(pts[:, :2], axis=0)
        leg_n = np.maximum(1e-6, np.linalg.norm(legs, axis=1))
        leg_u = legs / leg_n[:, None]
        dots = np.sum(leg_u[:-1] * leg_u[1:], axis=1)
        sharp_reversal = bool(np.any(dots < -0.55))

    chord = np.maximum(chord, 1e-4)
    s_knots = np.concatenate([[0.0], np.cumsum(chord)])
    M_xy = _natural_cubic_coeffs(s_knots, pts[:, :2])

    # Adaptive arc-length reparameterization table so spline derivatives are exact wrt arc length
    n_lut = max(513, min(4097, len(pts) * 32 + 1))
    s_raw = np.linspace(0.0, float(s_knots[-1]), n_lut)
    xy_raw = _eval_cubic_spline(s_knots, pts[:, :2], M_xy, s_raw)
    seg_ds = np.linalg.norm(np.diff(xy_raw, axis=0), axis=1)
    arc_raw = np.concatenate([[0.0], np.cumsum(seg_ds)])
    total_len = float(arc_raw[-1])
    if total_len < 1e-4:
        raise ValueError("waypoints have zero arc length")

    # Re-evaluate xy uniformly in true arc length so curvature & banking never distort on sharp bends
    arc_lut = np.linspace(0.0, total_len, n_lut)
    s_uni = np.interp(arc_lut, arc_raw, s_raw)
    xy_lut = _eval_cubic_spline(s_knots, pts[:, :2], M_xy, s_uni)
    ds_uni = max(1e-6, total_len / float(n_lut - 1))
    dxy = np.gradient(xy_lut, ds_uni, axis=0)
    ddxy = np.gradient(dxy, ds_uni, axis=0)
    spd_lut = np.maximum(1e-6, np.linalg.norm(dxy, axis=1))
    kappa_lut = (dxy[:, 0] * ddxy[:, 1] - dxy[:, 1] * ddxy[:, 0]) / (spd_lut ** 3)
    kappa_lut = gaussian_filter1d(np.clip(kappa_lut, -3.5, 3.5), 4.0)

    # Choose gait & duration if arrival_seconds not explicitly pinned
    g_kind = str(gait or "auto").strip().lower()
    # Sample terrain along the whole path (not just endpoints) to catch hills, stairs & climbs
    z_span_est = 0.0
    if terrain is not None and not terrain.is_flat:
        probe_idx = np.linspace(0, n_lut - 1, min(33, n_lut)).astype(int)
        zh_p = float(pts[0, 2])
        z_probes = []
        for pi_i in probe_idx:
            zq, _, _ = terrain.query(xy_lut[pi_i, 0], xy_lut[pi_i, 1], zh_p)
            z_probes.append(zq)
            zh_p = zq
        z_span_est = float(np.sum(np.abs(np.diff(z_probes))))
    elif has_explicit_z:
        z_span_est = float(np.sum(np.abs(np.diff(pts[:, 2]))))
    is_climb = z_span_est > 0.25 and (z_span_est / max(0.2, total_len)) > 0.14

    # Estimate physically achievable minimum duration for Critic diagnostics
    v_cap_phys = 3.2 if is_climb else 6.8
    ramp_min_s = (0.20 if start_speed < 0.2 else 0.0) + (0.25 if stop_at_end else 0.0)
    min_feasible_s = round(max(0.35, total_len / v_cap_phys + ramp_min_s), 3)

    if arrival_seconds is not None:
        dur = max(0.35, float(arrival_seconds))
        avg_spd = total_len / dur
        if g_kind == "auto":
            g_kind = "walk" if (avg_spd <= 1.85 or is_climb) else ("run" if avg_spd <= 4.6 else "sprint")
    else:
        if g_kind == "auto":
            g_kind = "walk" if (total_len < 3.5 or is_climb) else "run"
        default_v = {"walk": 1.25, "run": 3.05, "sprint": 4.8}.get(g_kind, 2.2)
        if is_climb and speed is None:
            default_v = min(default_v, 1.35)
        v_req = float(speed) if speed is not None else default_v
        v_req = max(0.55, min(6.5, v_req))
        # Account for start/stop ramp overhead so cruise speed matches requested speed
        ramp_pad = (0.28 if start_speed < 0.2 else 0.0) + (0.34 if stop_at_end else 0.0)
        dur = max(0.5, total_len / v_req + ramp_pad)

    n = max(6, int(round(dur * hz)) + 1)
    t = np.linspace(0.0, dur, n, dtype=np.float64)
    dt = dur / float(n - 1)
    u = t / dur

    v_start = max(0.0, float(start_speed))
    v_end = 0.0 if stop_at_end else max(0.0, float(end_speed))
    v_mean = total_len / dur

    # Build C2 speed profile with start/end boundary velocities & curvature slow-down
    ramp_in = min(0.24, 0.50 / dur) if v_start < 0.25 * v_mean else min(0.10, 0.20 / dur)
    ramp_out = min(0.26, 0.58 / dur) if v_end < 0.25 * v_mean else min(0.10, 0.20 / dur)
    env_in = _smootherstep01(u / max(1e-4, ramp_in))
    env_out = _smootherstep01((1.0 - u) / max(1e-4, ramp_out))

    # Iterative fixed-point solve so curvature slowdown still preserves EXACT integral(v dt) == total_len
    s_t = np.linspace(0.0, total_len, n)
    for _ in range(4):
        kap_t = np.interp(s_t, arc_lut, np.abs(kappa_lut))
        # Corner slowdown factor: slows gently on sharp bends (a_lat_max ~ 4.8 m/s^2)
        curv_factor = 1.0 / np.sqrt(1.0 + (kap_t * max(0.8, v_mean) / 2.2) ** 2)
        base_shape = env_in * env_out * curv_factor
        # Blend boundary velocities cleanly so v(0) ~ v_start, v(T) ~ v_end
        boundary = (1.0 - env_in) * v_start + (1.0 - env_out) * v_end
        b_int = float(_TRAPZ(boundary, t))
        shape_int = max(1e-6, float(_TRAPZ(base_shape, t)))
        rem = total_len - b_int
        if rem <= 0.05 * total_len:
            # Boundary speeds alone exceed distance; gently scale interior while keeping endpoints smooth
            v_prof = np.maximum(0.02, boundary + 0.05 * v_mean * base_shape)
            v_prof *= total_len / max(1e-6, float(_TRAPZ(v_prof, t)))
        else:
            v_prof = boundary + (rem / shape_int) * base_shape
        s_raw_int = np.concatenate([[0.0], np.cumsum(0.5 * (v_prof[:-1] + v_prof[1:]) * dt)])
        s_t = s_raw_int * (total_len / max(1e-9, float(s_raw_int[-1])))

    # Evaluate exact Blender world XY, tangent, yaw, curvature & banking along s_t
    px = np.interp(s_t, arc_lut, xy_lut[:, 0])
    py = np.interp(s_t, arc_lut, xy_lut[:, 1])
    # Compute smooth tangent from arc-length LUT (never degenerates when v == 0 at start/stop!)
    tx_lut = dxy[:, 0] / spd_lut
    ty_lut = dxy[:, 1] / spd_lut
    tx = np.interp(s_t, arc_lut, tx_lut)
    ty = np.interp(s_t, arc_lut, ty_lut)
    tnorm = np.maximum(1e-8, np.hypot(tx, ty))
    tx /= tnorm
    ty /= tnorm

    yaw_lh = np.unwrap(bl_heading_to_lh_yaw_rad(tx, ty))
    speed_t = np.gradient(s_t, dt)
    kappa_t = np.interp(s_t, arc_lut, kappa_lut)
    # Signed centripetal banking angle in degrees (leans INTO the curve)
    bank_rad = np.arctan(np.clip((speed_t ** 2) * kappa_t / GRAVITY_DEFAULT, -0.42, 0.42))
    bank_deg = gaussian_filter1d(np.degrees(bank_rad), max(2.0, 0.08 * hz))

    # Query ground elevation along centerline (preserve explicit 3D waypoint Z when terrain is flat!)
    pz = np.zeros(n, dtype=np.float64)
    z_hint = float(pts[0, 2])
    if terrain is not None and not terrain.is_flat:
        for i in range(n):
            zq, _, _ = terrain.query(px[i], py[i], z_hint)
            pz[i] = zq
            z_hint = zq
    elif has_explicit_z:
        s_knot_arc = np.interp(s_knots, s_raw, arc_raw)
        pz[:] = np.interp(s_t, s_knot_arc, pts[:, 2])
    else:
        pz[:] = terrain.base_z if terrain is not None else float(pts[0, 2])

    return {
        "t": t,
        "dt": dt,
        "duration": dur,
        "total_len": total_len,
        "gait": g_kind,
        "s": s_t,
        "speed": speed_t,
        "pos_bl": np.column_stack([px, py, pz]),
        "fwd_xy": np.column_stack([tx, ty]),
        "yaw_lh": yaw_lh,
        "kappa": kappa_t,
        "bank_deg": bank_deg,
        "stop_at_end": bool(stop_at_end),
        "waypoints_bl": pts,
        "min_feasible_seconds": min_feasible_s,
        "infeasible_timing": bool(arrival_seconds is not None and (total_len / dur) > v_cap_phys * 1.05),
        "sharp_reversal": sharp_reversal,
    }


# ---------------------------------------------------------------------------
# Footstep Planner on Curved Path + Discrete Terrain/Stairs
# ---------------------------------------------------------------------------

def _biomech_step_rate(speed_mps, slope_grade=0.0):
    """Steps per second (single footfalls/s) adapted smoothly from walk -> run -> stairs."""
    v = max(0.0, float(speed_mps))
    if v < 0.08:
        return 0.0
    if v < 1.85:
        base_rate = float(np.clip(1.55 + 0.65 * (v - 0.8), 1.35, 2.35))
    else:
        base_rate = float(np.clip(2.45 + 0.36 * (v - 1.85), 2.35, 3.85))
    # On stairs / steep inclines (>18% grade), shorten stride & bump cadence slightly so feet hit treads cleanly
    if abs(slope_grade) > 0.18:
        stair_boost = min(1.38, 1.0 + 0.45 * min(0.8, abs(slope_grade)))
        base_rate *= stair_boost
    return base_rate


def _plan_locomotion_footsteps(path_info, terrain, *, lead_side=1, start_feet_bl=None):
    """Schedule discrete left/right footholds along a curved 3D path, snapping cleanly onto stair treads."""
    t = path_info["t"]
    dt = path_info["dt"]
    dur = path_info["duration"]
    s = path_info["s"]
    spd = path_info["speed"]
    pos_bl = path_info["pos_bl"]
    fwd_xy = path_info["fwd_xy"]
    yaw_lh = path_info["yaw_lh"]
    stop_at_end = path_info["stop_at_end"]
    n = len(t)

    # Local elevation gradient dz/ds along path to detect stairs/slopes
    dz_ds = np.gradient(pos_bl[:, 2]) / np.maximum(1e-4, np.gradient(s))
    dz_ds = gaussian_filter1d(np.clip(dz_ds, -1.2, 1.2), max(2.0, 0.06 / max(dt, 1e-4)))

    # Integrate nominal step phase (enforce tight stride <= 0.27 m on stairs/steep grades at peak speed so treads are never skipped)
    rates = np.empty(n, dtype=np.float64)
    for i in range(n):
        r_i = _biomech_step_rate(spd[i], dz_ds[i])
        if abs(float(dz_ds[i])) > 0.14 and float(spd[i]) > 0.08:
            r_i = max(r_i, float(spd[i]) / 0.27)
        rates[i] = r_i
    phase_raw = np.concatenate([[0.0], np.cumsum(0.5 * (rates[:-1] + rates[1:]) * dt)])
    total_steps_est = float(phase_raw[-1])

    # Reserve brief settle window at end if stopping so trailing foot closes beside lead foot
    settle_t = min(0.26, 0.18 * dur) if stop_at_end else 0.0
    active_end_t = max(0.2, dur - settle_t)
    end_idx = int(np.searchsorted(t, active_end_t))
    end_idx = max(2, min(n - 1, end_idx))

    # Ensure step count keeps every single step within anatomical leg reach (horizontal <= 0.62 m walk / 0.85 m run, rise <= 0.22 m)
    total_horiz = float(path_info["total_len"])
    total_vert = float(np.sum(np.abs(np.diff(pos_bl[:, 2]))))
    # Cap stair stride tightly (~0.28 m) whenever vertical elevation change is significant so consecutive treads are never skipped
    has_steps = total_vert > 0.20 and (total_vert / max(0.2, total_horiz)) > 0.14
    max_step_horiz = 0.28 if has_steps else (0.62 if path_info["gait"] == "walk" else 0.85)
    min_steps_reach = max(
        2,
        int(math.ceil(total_horiz / max_step_horiz)),
        int(math.ceil(total_vert / 0.20)) if total_vert > 0.20 else 2,
    )
    n_steps = max(min_steps_reach, int(round(max(1.8, total_steps_est))))
    # Distribute phase linearly on ultra-short / ultra-slow paths so footsteps never collapse onto one timestamp
    p_at_end = float(phase_raw[end_idx])
    if p_at_end < 1e-4:
        phase_scaled = np.linspace(0.0, float(n_steps) * float(n - 1) / float(end_idx), n)
    else:
        phase_scaled = phase_raw * (float(n_steps) / p_at_end)

    # Initial stance feet at t=0
    fx0, fy0 = float(fwd_xy[0, 0]), float(fwd_xy[0, 1])
    rx0, ry0 = fy0, -fx0  # Blender right vector
    stance_w = 0.088 if path_info["gait"] == "walk" else 0.068
    z0 = float(pos_bl[0, 2])

    steps_by_side = {-1: [], 1: []}
    for side in (-1, 1):
        if start_feet_bl is not None and side in start_feet_bl:
            fp = start_feet_bl[side]
            sx, sy, sz = float(fp[0]), float(fp[1]), float(fp[2])
            _, nrm0, _ = terrain.query(sx, sy, sz)
        else:
            sx = float(pos_bl[0, 0]) + side * stance_w * rx0 - (0.04 if side == lead_side else -0.04) * fx0
            sy = float(pos_bl[0, 1]) + side * stance_w * ry0 - (0.04 if side == lead_side else -0.04) * fy0
            sx, sy, sz, nrm0, _ = terrain.snap_foot_to_tread(sx, sy, z0, (fx0, fy0))
        steps_by_side[side].append({
            "t_strike": 0.0,
            "pos_bl": np.array([sx, sy, sz], dtype=np.float64),
            "normal_bl": np.array(nrm0, dtype=np.float64),
            "yaw_lh": float(yaw_lh[0]) + side * math.radians(4.5),
            "is_stair": False,
            "is_initial": True,
        })

    # Place each step k = 1..n_steps at phase_scaled == k (preserving strictly increasing timestamps)
    cur_side = int(lead_side)
    last_idx = 0
    for k in range(1, n_steps + 1):
        idx = int(np.searchsorted(phase_scaled, float(k)))
        idx = max(min(end_idx, last_idx + 1), min(end_idx, idx))
        last_idx = idx
        tk = float(t[idx])
        fx, fy = float(fwd_xy[idx, 0]), float(fwd_xy[idx, 1])
        rx, ry = fy, -fx
        v_k = float(spd[idx])
        w_lat = 0.088 if v_k < 1.8 else 0.062
        # On the final step of a stopping arrival, plant squarely beside the exact target mark pos_bl[-1]
        if k == n_steps and stop_at_end:
            fx_e, fy_e = float(fwd_xy[-1, 0]), float(fwd_xy[-1, 1])
            rx_e, ry_e = fy_e, -fx_e
            cand_x = float(pos_bl[-1, 0]) + cur_side * 0.092 * rx_e
            cand_y = float(pos_bl[-1, 1]) + cur_side * 0.092 * ry_e
            zh = float(pos_bl[-1, 2])
            fx, fy = fx_e, fy_e
        else:
            # Slight forward lead proportional to speed (muted on stairs so footsteps hit sequential treads)
            fwd_lead = 0.0 if has_steps else (min(0.14, 0.04 * v_k) if (k < n_steps or not stop_at_end) else 0.0)
            cand_x = float(pos_bl[idx, 0]) + cur_side * w_lat * rx + fwd_lead * fx
            cand_y = float(pos_bl[idx, 1]) + cur_side * w_lat * ry + fwd_lead * fy
            zh = float(pos_bl[idx, 2])
        sx, sy, sz, nrm, is_tread = terrain.snap_foot_to_tread(cand_x, cand_y, zh, (fx, fy))
        # Only classify as stair if discrete tread/step edge (never continuous ramps with sloped normal!)
        is_slope_surface = float(nrm[2]) < 0.992 and not is_tread
        is_stair = bool(is_tread and not is_slope_surface)
        steps_by_side[cur_side].append({
            "t_strike": tk,
            "pos_bl": np.array([sx, sy, sz], dtype=np.float64),
            "normal_bl": np.array(nrm, dtype=np.float64),
            "yaw_lh": float(yaw_lh[idx]) + cur_side * math.radians(4.5),
            "is_stair": is_stair,
            "is_initial": False,
        })
        cur_side = -cur_side

    # If stopping cleanly at end, close the trailing foot neatly alongside the final mark
    if stop_at_end:
        fx_e, fy_e = float(fwd_xy[-1, 0]), float(fwd_xy[-1, 1])
        rx_e, ry_e = fy_e, -fx_e
        z_e = float(pos_bl[-1, 2])
        close_side = cur_side
        cx = float(pos_bl[-1, 0]) + close_side * 0.092 * rx_e
        cy = float(pos_bl[-1, 1]) + close_side * 0.092 * ry_e
        sx, sy, sz, nrm, is_tread = terrain.snap_foot_to_tread(cx, cy, z_e, (fx_e, fy_e))
        t_close = max(active_end_t + 0.06, dur - 0.04)
        steps_by_side[close_side].append({
            "t_strike": min(dur, t_close),
            "pos_bl": np.array([sx, sy, sz], dtype=np.float64),
            "normal_bl": np.array(nrm, dtype=np.float64),
            "yaw_lh": float(yaw_lh[-1]) + close_side * math.radians(6.0),
            "is_stair": bool(is_tread),
            "is_initial": False,
        })
        cur_side = -close_side

    return steps_by_side, cur_side


def _eval_foot_tracks_for_locomotion(path_info, steps_by_side, terrain):
    """Evaluate continuous 120 Hz foot positions, pitches, rolls, yaws & boolean contacts from scheduled footsteps."""
    t = path_info["t"]
    spd = path_info["speed"]
    n = len(t)
    is_run_gait = path_info["gait"] in ("run", "sprint")

    out = {}
    events = []
    for side in (-1, 1):
        fsteps = steps_by_side[side]
        ank_bl = np.zeros((n, 3), dtype=np.float64)
        pitch_deg = np.zeros(n, dtype=np.float64)
        toe_deg = np.zeros(n, dtype=np.float64)
        roll_deg = np.zeros(n, dtype=np.float64)
        yaw_lh_arr = np.zeros(n, dtype=np.float64)
        contact = np.ones(n, dtype=bool)

        for idx_s, fs in enumerate(fsteps):
            if not fs.get("is_initial"):
                events.append({
                    "at_s": round(float(fs["t_strike"]), 4),
                    "foot": "LEFT" if side < 0 else "RIGHT",
                    "kind": "STAIR_STEP" if fs["is_stair"] else "STEP",
                    "position": [round(float(v), 4) for v in fs["pos_bl"]],
                    "elevation_m": round(float(fs["pos_bl"][2]), 4),
                })

        # Fill stance & swing intervals between consecutive footsteps of the same foot
        for k in range(len(fsteps)):
            cur = fsteps[k]
            p0 = cur["pos_bl"]
            n0 = cur["normal_bl"]
            y0 = cur["yaw_lh"]
            t0 = cur["t_strike"]

            # Compute slope pitch/roll alignment in the foot's local heading frame
            fx0, fy0 = lh_yaw_to_bl_fwd(y0)
            rx0, ry0 = float(fy0), -float(fx0)
            # Slope angle along forward (+pitch = toe up when climbing slope; kept 0 on flat stair treads)
            if cur["is_stair"] or n0[2] > 0.999:
                sp0, sr0 = 0.0, 0.0
            else:
                fwd_dot = float(n0[0] * fx0 + n0[1] * fy0)
                rgt_dot = float(n0[0] * rx0 + n0[1] * ry0)
                sp0 = math.degrees(math.atan2(fwd_dot, max(0.2, float(n0[2]))))
                sr0 = math.degrees(math.atan2(-rgt_dot, max(0.2, float(n0[2]))))
                sp0 = float(np.clip(sp0, -24.0, 24.0))
                sr0 = float(np.clip(sr0, -14.0, 14.0))

            if k + 1 >= len(fsteps):
                m = t >= t0 - 1e-9
                ank_bl[m, 0] = p0[0]
                ank_bl[m, 1] = p0[1]
                ank_bl[m, 2] = p0[2] + ANKLE_REST_HEIGHT
                pitch_deg[m] = sp0
                toe_deg[m] = sp0
                roll_deg[m] = sr0
                yaw_lh_arr[m] = y0
                contact[m] = True
                continue

            nxt = fsteps[k + 1]
            p1 = nxt["pos_bl"]
            y1 = nxt["yaw_lh"]
            t1 = nxt["t_strike"]
            span_s = max(1e-4, t1 - t0)

            # Duty factor: longer stance on walks/stairs, shorter stance on runs
            v_mid = float(np.interp(0.5 * (t0 + t1), t, spd))
            dz_step = float(p1[2] - p0[2])
            if abs(dz_step) >= 0.04 or cur["is_stair"] or nxt["is_stair"]:
                duty = 0.56 if v_mid < 2.2 else 0.44
            elif is_run_gait and v_mid > 2.1:
                duty = 0.34
            else:
                duty = 0.54
            t_off = t0 + duty * span_s

            # Stance phase [t0, t_off]: foot stays LOCKED in XY and Z (zero slip!), with subtle heel-toe roll
            m_st = (t >= t0 - 1e-9) & (t <= t_off + 1e-9)
            if np.any(m_st):
                u_st = np.clip((t[m_st] - t0) / max(1e-5, t_off - t0), 0.0, 1.0)
                # Subtle push-off heel lift during final 22% of stance
                push = _smoothstep01((u_st - 0.78) / 0.22)
                p_ang = sp0 + 18.0 * push * min(1.0, v_mid / 1.5)
                ank_bl[m_st, 0] = p0[0]
                ank_bl[m_st, 1] = p0[1]
                ank_bl[m_st, 2] = p0[2] + ANKLE_REST_HEIGHT + 0.012 * push * min(1.0, v_mid / 1.5)
                pitch_deg[m_st] = p_ang
                toe_deg[m_st] = sp0
                roll_deg[m_st] = sr0
                yaw_lh_arr[m_st] = y0
                contact[m_st] = True

            # Swing phase (t_off, t1): obstacle-clearing arc over risers/kerbs!
            m_sw = (t > t_off + 1e-9) & (t < t1 - 1e-9)
            if np.any(m_sw):
                u_sw = np.clip((t[m_sw] - t_off) / max(1e-5, t1 - t_off), 0.0, 1.0)
                prog_xy = _smootherstep01(u_sw)
                # Query highest obstacle/riser between p0 and p1
                z_obs = terrain.sample_swing_obstacle_z(p0[:2], p0[2], p1[:2], p1[2])
                base_clear = (0.095 if (abs(dz_step) >= 0.04 or nxt["is_stair"]) else (0.11 if v_mid > 2.2 else 0.058))
                # Ensure apex clears BOTH endpoints AND every intermediate stair riser nosing!
                z_lin = p0[2] + (p1[2] - p0[2]) * _smoothstep01(u_sw)
                peak_target = max(z_obs, p0[2], p1[2]) + base_clear
                # Asymmetric lift envelope: rises earlier when climbing UP stairs to clear the riser cleanly!
                if dz_step > 0.03:
                    arch_u = np.sin(pi * np.power(u_sw, 0.72)) ** 1.4
                elif dz_step < -0.03:
                    arch_u = np.sin(pi * np.power(u_sw, 1.25)) ** 1.4
                else:
                    arch_u = np.sin(pi * u_sw) ** 1.5
                extra_h = max(base_clear, peak_target - 0.5 * (p0[2] + p1[2]))
                z_swing = np.maximum(z_lin, z_lin + extra_h * arch_u)
                # Slight outward lateral clearance flare during mid-swing
                fx_s, fy_s = lh_yaw_to_bl_fwd(0.5 * (y0 + y1))
                rx_s, ry_s = float(fy_s), -float(fx_s)
                flare = side * 0.022 * np.sin(pi * u_sw)

                xs_sw = p0[0] + (p1[0] - p0[0]) * prog_xy + flare * rx_s
                ys_sw = p0[1] + (p1[1] - p0[1]) * prog_xy + flare * ry_s
                # Hard terrain-following clearance over every intermediate riser/kerb at each sample
                if not terrain.is_flat:
                    if dz_step > 0.03:
                        z_up_env = p0[2] + (p1[2] - p0[2]) * _smoothstep01(u_sw / 0.55) + base_clear * np.sin(pi * u_sw)
                        z_swing = np.maximum(z_swing, z_up_env)
                    z_floor_env = np.empty_like(z_swing)
                    zh_sw = max(p0[2], p1[2], z_obs)
                    for qi in range(len(xs_sw)):
                        zq_i, _, _ = terrain.query(xs_sw[qi], ys_sw[qi], zh_sw)
                        if zq_i > zh_sw + 0.45:
                            zq_i = zh_sw
                        end_fade = math.sin(pi * float(u_sw[qi])) ** 0.5
                        z_floor_env[qi] = zq_i + 0.045 * end_fade
                    z_swing = np.maximum(z_swing, z_floor_env)

                ank_bl[m_sw, 0] = xs_sw
                ank_bl[m_sw, 1] = ys_sw
                ank_bl[m_sw, 2] = z_swing + ANKLE_REST_HEIGHT

                # Dynamic ankle pitch: push-off -> tucked mid-swing -> level/slight heel-lead landing
                p_sw = 24.0 * np.sin(pi * u_sw) * (1.0 - 0.5 * u_sw) - 10.0 * _smoothstep01((u_sw - 0.65) / 0.35) * (0.0 if nxt["is_stair"] else 1.0)
                pitch_deg[m_sw] = p_sw
                toe_deg[m_sw] = 0.7 * p_sw
                roll_deg[m_sw] = sr0 * (1.0 - u_sw)
                # Smooth unwrapped yaw interpolation
                dy = (y1 - y0 + pi) % (2.0 * pi) - pi
                yaw_lh_arr[m_sw] = y0 + dy * prog_xy
                contact[m_sw] = False

        out[side] = {
            "ank_bl": ank_bl,
            "pitch_deg": pitch_deg,
            "toe_deg": toe_deg,
            "roll_deg": roll_deg,
            "yaw_lh": yaw_lh_arr,
            "contact": contact,
        }

    events.sort(key=lambda e: e["at_s"])
    return out, events


# ---------------------------------------------------------------------------
# Ballistic Procedural Jump Segment Planner (Takeoff, Flight, Landing)
# ---------------------------------------------------------------------------

def _plan_jump_segment(
    start_pos_bl,
    target_pos_bl,
    *,
    start_vel_bl=(0.0, 0.0, 0.0),
    start_yaw_lh=0.0,
    start_feet_bl=None,
    terrain=None,
    apex_clearance=0.38,
    prep_seconds=None,
    land_seconds=None,
    style="AUTO",
    gravity=None,
    player_profile="THIRD_PERSON",
    hz=120,
):
    """Synthesize a C1 4-phase ballistic jump (gather -> takeoff -> parabolic flight -> landing recovery)."""
    from ..studios.level_blockout.traversal import evaluate_traversal, resolve_player_metrics

    metrics = resolve_player_metrics(player_profile)
    p0 = np.array([float(start_pos_bl[0]), float(start_pos_bl[1]), float(start_pos_bl[2])], dtype=np.float64)
    p1 = np.array([float(target_pos_bl[0]), float(target_pos_bl[1]), float(target_pos_bl[2])], dtype=np.float64)
    if terrain is not None and not terrain.is_flat:
        z1_q, n1_q, _ = terrain.query(p1[0], p1[1], p1[2])
        if abs(z1_q - p1[2]) <= 0.35:
            p1[2] = z1_q
    else:
        n1_q = (0.0, 0.0, 1.0)

    dx, dy, dz = float(p1[0] - p0[0]), float(p1[1] - p0[1]), float(p1[2] - p0[2])
    horiz = math.hypot(dx, dy)
    v0_xy = math.hypot(float(start_vel_bl[0]), float(start_vel_bl[1]))
    fx, fy = _norm2(dx, dy, fallback=lh_yaw_to_bl_fwd(start_yaw_lh))
    rx, ry = fy, -fx
    jump_yaw_lh = float(bl_heading_to_lh_yaw_rad(fx, fy))

    # Classify jump style
    st = str(style or "AUTO").upper()
    if st == "AUTO":
        if dz < -0.55 and horiz < 1.5:
            st = "DROP_DOWN"
        elif v0_xy >= 1.4:
            st = "RUNNING_LEAP"
        else:
            st = "STANDING_JUMP"

    # Evaluate reachability against Angelo Level Blockout Player Metrics
    traversal_eval = evaluate_traversal(
        p0.tolist(), p1.tolist(), profile=player_profile, sprinting=(v0_xy >= 2.8 or st == "RUNNING_LEAP"),
    )

    # Clear intermediate gap obstacles using profile gravity
    obs_z = terrain.sample_swing_obstacle_z(p0[:2], p0[2], p1[:2], p1[2], samples=9) if terrain is not None else max(p0[2], p1[2])
    clear_m = max(0.18, float(apex_clearance))
    if st == "DROP_DOWN":
        clear_m = min(clear_m, 0.22)
    clear_m = max(clear_m, 0.10 * horiz)
    z_apex = max(p0[2], p1[2], obs_z) + clear_m

    g = max(1.0, float(gravity if gravity is not None else metrics["gravity"]))
    vz0_nom = math.sqrt(2.0 * g * max(0.05, z_apex - p0[2]))
    t_up = vz0_nom / g
    t_down = math.sqrt(2.0 * max(0.05, z_apex - p1[2]) / g)
    t_flight = max(0.24, t_up + t_down)
    # Recompute exact vz0 for t_flight so p0[2] + vz0*t_flight - 0.5*g*t_flight^2 == p1[2] identically!
    vz0 = (dz + 0.5 * g * t_flight * t_flight) / t_flight
    z_apex_actual = p0[2] + (vz0 * vz0 / (2.0 * g) if vz0 > 0.0 else 0.0)
    v_imp = abs(vz0 - g * t_flight)

    t_prep = float(prep_seconds) if prep_seconds is not None else (0.14 if st == "RUNNING_LEAP" else 0.26)
    t_land = float(land_seconds) if land_seconds is not None else float(np.clip(0.28 + 0.03 * v_imp, 0.28, 0.48))
    dur = t_prep + t_flight + t_land

    n = max(12, int(round(dur * hz)) + 1)
    t = np.linspace(0.0, dur, n, dtype=np.float64)

    t_takeoff = t_prep
    t_touchdown = t_prep + t_flight

    # Compute smooth forward carry during gather so RUNNING_LEAP preserves approach velocity without braking
    v_in_fwd = max(0.0, float(start_vel_bl[0]) * fx + float(start_vel_bl[1]) * fy)
    if st == "RUNNING_LEAP" and v_in_fwd > 0.35 and horiz > 0.35:
        prep_disp = min(0.32 * horiz, max(0.05, v_in_fwd * t_prep * 0.85))
    else:
        prep_disp = min(0.05, 0.25 * horiz)
    flight_horiz = max(0.0, horiz - prep_disp)
    v_flight_xy = flight_horiz / max(1e-5, t_flight)

    root_bl = np.zeros((n, 3), dtype=np.float64)
    yaw_arr = np.zeros(n, dtype=np.float64)
    torso_pitch_add = np.zeros(n, dtype=np.float64)
    arm_lift_add = np.zeros(n, dtype=np.float64)
    crouch_depth = 0.21 if st == "STANDING_JUMP" else 0.13
    land_dip = float(np.clip(0.052 * v_imp, 0.11, 0.30))

    dy_yaw = (jump_yaw_lh - start_yaw_lh + pi) % (2.0 * pi) - pi

    # Stance feet at takeoff and landing
    stance_w = 0.095
    if start_feet_bl is not None:
        l_start = np.array(start_feet_bl[-1], dtype=np.float64)
        r_start = np.array(start_feet_bl[1], dtype=np.float64)
    else:
        l_start = np.array([p0[0] - stance_w * rx, p0[1] - stance_w * ry, p0[2]], dtype=np.float64)
        r_start = np.array([p0[0] + stance_w * rx, p0[1] + stance_w * ry, p0[2]], dtype=np.float64)

    l_land_xy = (p1[0] - stance_w * rx + (0.06 * fx if st == "RUNNING_LEAP" else 0.0),
                 p1[1] - stance_w * ry + (0.06 * fy if st == "RUNNING_LEAP" else 0.0))
    r_land_xy = (p1[0] + stance_w * rx - (0.06 * fx if st == "RUNNING_LEAP" else 0.0),
                 p1[1] + stance_w * ry - (0.06 * fy if st == "RUNNING_LEAP" else 0.0))
    if terrain is not None and not terrain.is_flat:
        lx, ly, lz, _, _ = terrain.snap_foot_to_tread(l_land_xy[0], l_land_xy[1], p1[2], (fx, fy))
        rx_l, ry_l, rz, _, _ = terrain.snap_foot_to_tread(r_land_xy[0], r_land_xy[1], p1[2], (fx, fy))
        l_end = np.array([lx, ly, lz], dtype=np.float64)
        r_end = np.array([rx_l, ry_l, rz], dtype=np.float64)
    else:
        l_end = np.array([l_land_xy[0], l_land_xy[1], p1[2]], dtype=np.float64)
        r_end = np.array([r_land_xy[0], r_land_xy[1], p1[2]], dtype=np.float64)

    feet_out = {}
    for side in (-1, 1):
        feet_out[side] = {
            "ank_bl": np.zeros((n, 3), dtype=np.float64),
            "pitch_deg": np.zeros(n, dtype=np.float64),
            "toe_deg": np.zeros(n, dtype=np.float64),
            "roll_deg": np.zeros(n, dtype=np.float64),
            "yaw_lh": np.zeros(n, dtype=np.float64),
            "contact": np.ones(n, dtype=bool),
        }

    for i in range(n):
        ti = float(t[i])
        if ti <= t_takeoff:
            u = ti / max(1e-5, t_takeoff)
            # Gather crouch dips deepest at u = 0.55, then drives explosively upward to takeoff
            dip = crouch_depth * math.sin(pi * min(1.0, u / 0.85)) ** 1.6
            push_up = 0.055 * float(_smoothstep01((u - 0.72) / 0.28))
            s_prep = prep_disp * u
            root_bl[i, 0] = p0[0] + s_prep * fx
            root_bl[i, 1] = p0[1] + s_prep * fy
            root_bl[i, 2] = p0[2] + STAND_HIP_HEIGHT - dip + push_up
            yaw_arr[i] = start_yaw_lh + dy_yaw * float(_smoothstep01(u))
            torso_pitch_add[i] = 22.0 * math.sin(pi * min(1.0, u / 0.88)) ** 1.4
            arm_lift_add[i] = -38.0 * math.sin(pi * min(1.0, u / 0.75)) + 52.0 * float(_smoothstep01((u - 0.68) / 0.32))
            for side, f0 in ((-1, l_start), (1, r_start)):
                heel_rise = 0.035 * float(_smoothstep01((u - 0.74) / 0.26))
                feet_out[side]["ank_bl"][i] = [f0[0], f0[1], f0[2] + ANKLE_REST_HEIGHT + heel_rise]
                feet_out[side]["pitch_deg"][i] = 26.0 * float(_smoothstep01((u - 0.74) / 0.26))
                feet_out[side]["toe_deg"][i] = 0.0
                feet_out[side]["yaw_lh"][i] = yaw_arr[i] + side * math.radians(5.0)
                feet_out[side]["contact"][i] = True
        elif ti < t_touchdown:
            tf = ti - t_takeoff
            u = tf / max(1e-5, t_flight)
            x_f = p0[0] + prep_disp * fx + flight_horiz * fx * u
            y_f = p0[1] + prep_disp * fy + flight_horiz * fy * u
            z_ground_arc = p0[2] + vz0 * tf - 0.5 * g * tf * tf
            root_bl[i] = [x_f, y_f, z_ground_arc + STAND_HIP_HEIGHT + 0.055 * (1.0 - u)]
            yaw_arr[i] = jump_yaw_lh
            torso_pitch_add[i] = 10.0 + 10.0 * math.sin(pi * u)
            arm_lift_add[i] = 52.0 * (1.0 - 0.65 * u) * math.cos(0.45 * pi * u) + 18.0 * math.sin(pi * u)

            tuck = math.sin(pi * u) ** 1.15
            for side, f0, f1 in ((-1, l_start, l_end), (1, r_start, r_end)):
                stagger = (0.16 * side * math.sin(pi * u)) if st == "RUNNING_LEAP" else 0.0
                p_lin = f0 + (f1 - f0) * float(_smoothstep01(u))
                z_foot_arc = z_ground_arc + ANKLE_REST_HEIGHT + (0.28 if st == "RUNNING_LEAP" else 0.24) * tuck
                z_foot_arc = max(z_foot_arc, p_lin[2] + ANKLE_REST_HEIGHT + 0.04 * tuck)
                if terrain is not None and not terrain.is_flat:
                    zq_fl, _, _ = terrain.query(p_lin[0] + stagger * fx, p_lin[1] + stagger * fy, z_ground_arc)
                    if zq_fl <= z_apex_actual + 0.35:
                        z_foot_arc = max(z_foot_arc, zq_fl + ANKLE_REST_HEIGHT + 0.05 * tuck)
                feet_out[side]["ank_bl"][i] = [
                    p_lin[0] + stagger * fx,
                    p_lin[1] + stagger * fy,
                    z_foot_arc,
                ]
                feet_out[side]["pitch_deg"][i] = 32.0 * (1.0 - u) - 12.0 * u
                feet_out[side]["toe_deg"][i] = 24.0 * (1.0 - u) - 8.0 * u
                feet_out[side]["yaw_lh"][i] = jump_yaw_lh + side * math.radians(5.0)
                feet_out[side]["contact"][i] = False
        else:
            u = (ti - t_touchdown) / max(1e-5, t_land)
            # C1 impact absorption: EXACT 0.0 dip at touchdown (u=0), smooth peak at u=0.35, exact 0.0 at u=1.0!
            if u <= 0.35:
                abs_env = math.sin(0.5 * pi * (u / 0.35)) ** 1.35
            else:
                abs_env = 1.0 - float(_smootherstep01((u - 0.35) / 0.65))
            dip = land_dip * abs_env
            root_bl[i] = [p1[0], p1[1], p1[2] + STAND_HIP_HEIGHT - dip]
            yaw_arr[i] = jump_yaw_lh
            torso_pitch_add[i] = (14.0 + 14.0 * min(1.0, v_imp / 5.0)) * abs_env
            arm_lift_add[i] = -20.0 * abs_env
            for side, f1 in ((-1, l_end), (1, r_end)):
                feet_out[side]["ank_bl"][i] = [f1[0], f1[1], f1[2] + ANKLE_REST_HEIGHT]
                feet_out[side]["pitch_deg"][i] = 0.0
                feet_out[side]["toe_deg"][i] = 0.0
                feet_out[side]["yaw_lh"][i] = jump_yaw_lh + side * math.radians(6.0)
                feet_out[side]["contact"][i] = True

    events = [
        {
            "at_s": round(t_takeoff, 4),
            "foot": "BOTH",
            "kind": "TAKEOFF",
            "position": [round(float(v), 4) for v in p0],
            "elevation_m": round(float(p0[2]), 4),
        },
        {
            "at_s": round(t_touchdown, 4),
            "foot": "BOTH",
            "kind": "LANDING",
            "position": [round(float(v), 4) for v in p1],
            "elevation_m": round(float(p1[2]), 4),
        },
    ]

    jump_report = {
        "style": st,
        "verdict": traversal_eval["verdict"],
        "gravity": round(float(g), 3),
        "horizontal_m": round(float(horiz), 3),
        "vertical_m": round(float(dz), 3),
        "apex_z_m": round(float(z_apex_actual), 3),
        "flight_s": round(float(t_flight), 3),
        "takeoff_speed_mps": round(float(math.hypot(v_flight_xy, vz0)), 3),
        "landing_error_mm": round(float(np.linalg.norm(0.5 * (l_end + r_end) - p1)) * 1000.0, 2),
    }

    return {
        "t": t,
        "duration": dur,
        "root_bl": root_bl,
        "yaw_lh": yaw_arr,
        "bank_deg": np.zeros(n, dtype=np.float64),
        "speed": np.where(t <= t_takeoff, prep_disp / max(1e-5, t_prep), np.where(t <= t_touchdown, v_flight_xy, 0.0)),
        "torso_pitch_add": torso_pitch_add,
        "arm_lift_add": arm_lift_add,
        "feet": feet_out,
        "events": events,
        "end_pos_bl": p1,
        "end_yaw_lh": jump_yaw_lh,
        "end_feet_bl": {-1: l_end, 1: r_end},
        "jump_report": jump_report,
    }


def _plan_pause_or_turn_segment(
    start_pos_bl,
    *,
    start_yaw_lh=0.0,
    target_yaw_lh=None,
    start_feet_bl=None,
    seconds=1.0,
    terrain=None,
    hz=120,
):
    """Hold stance or execute a planted-foot in-place turn."""
    dur = max(0.25, float(seconds))
    n = max(6, int(round(dur * hz)) + 1)
    t = np.linspace(0.0, dur, n, dtype=np.float64)
    p0 = np.array([float(start_pos_bl[0]), float(start_pos_bl[1]), float(start_pos_bl[2])], dtype=np.float64)
    y0 = float(start_yaw_lh)
    y1 = y0 if target_yaw_lh is None else float(target_yaw_lh)
    dy = (y1 - y0 + pi) % (2.0 * pi) - pi
    u = _smootherstep01(t / dur)
    yaw_arr = y0 + dy * u

    root_bl = np.repeat([[p0[0], p0[1], p0[2] + STAND_HIP_HEIGHT]], n, axis=0)
    stance_w = 0.092
    fx0, fy0 = lh_yaw_to_bl_fwd(y0)
    rx0, ry0 = float(fy0), -float(fx0)
    fx1, fy1 = lh_yaw_to_bl_fwd(y0 + dy)
    rx1, ry1 = float(fy1), -float(fx1)

    feet_out = {}
    end_feet = {}
    events = []
    turning = abs(dy) > math.radians(10.0)
    for side in (-1, 1):
        if start_feet_bl is not None and side in start_feet_bl:
            f_start = np.array(start_feet_bl[side], dtype=np.float64)
        else:
            f_start = np.array([p0[0] + side * stance_w * rx0, p0[1] + side * stance_w * ry0, p0[2]], dtype=np.float64)
        f_end = np.array([p0[0] + side * stance_w * rx1, p0[1] + side * stance_w * ry1, p0[2]], dtype=np.float64)
        if terrain is not None and not terrain.is_flat:
            z_e, _, _ = terrain.query(f_end[0], f_end[1], p0[2])
            f_end[2] = z_e
        end_feet[side] = f_end

        ank = np.zeros((n, 3), dtype=np.float64)
        yw = np.zeros(n, dtype=np.float64)
        ct = np.ones(n, dtype=bool)
        if not turning:
            end_feet[side] = f_start.copy()
            ank[:, 0] = f_start[0]
            ank[:, 1] = f_start[1]
            ank[:, 2] = f_start[2] + ANKLE_REST_HEIGHT
            yw[:] = y0 + side * math.radians(5.0)
        else:
            # Staggered step-turn: right foot steps [0.15..0.52], left foot steps [0.50..0.88]
            t_a, t_b = (0.15 * dur, 0.52 * dur) if side == 1 else (0.50 * dur, 0.88 * dur)
            for i in range(n):
                ti = float(t[i])
                if ti <= t_a:
                    ank[i] = [f_start[0], f_start[1], f_start[2] + ANKLE_REST_HEIGHT]
                    yw[i] = y0 + side * math.radians(5.0)
                    ct[i] = True
                elif ti >= t_b:
                    ank[i] = [f_end[0], f_end[1], f_end[2] + ANKLE_REST_HEIGHT]
                    yw[i] = (y0 + dy) + side * math.radians(5.0)
                    ct[i] = True
                else:
                    us = (ti - t_a) / max(1e-5, t_b - t_a)
                    pp = f_start + (f_end - f_start) * float(_smootherstep01(us))
                    ank[i] = [pp[0], pp[1], pp[2] + ANKLE_REST_HEIGHT + 0.048 * math.sin(pi * us)]
                    yw[i] = y0 + dy * float(_smootherstep01(us)) + side * math.radians(5.0)
                    ct[i] = False
            events.append({
                "at_s": round(t_b, 4),
                "foot": "LEFT" if side < 0 else "RIGHT",
                "kind": "STEP",
                "position": [round(float(v), 4) for v in f_end],
                "elevation_m": round(float(f_end[2]), 4),
            })

        feet_out[side] = {
            "ank_bl": ank,
            "pitch_deg": np.zeros(n, dtype=np.float64),
            "toe_deg": np.zeros(n, dtype=np.float64),
            "roll_deg": np.zeros(n, dtype=np.float64),
            "yaw_lh": yw,
            "contact": ct,
        }

    return {
        "t": t,
        "duration": dur,
        "root_bl": root_bl,
        "yaw_lh": yaw_arr,
        "bank_deg": np.zeros(n, dtype=np.float64),
        "speed": np.zeros(n, dtype=np.float64),
        "torso_pitch_add": np.zeros(n, dtype=np.float64),
        "arm_lift_add": np.zeros(n, dtype=np.float64),
        "feet": feet_out,
        "events": events,
        "end_pos_bl": p0,
        "end_yaw_lh": y0 + dy,
        "end_feet_bl": end_feet,
        "jump_report": None,
    }


# ---------------------------------------------------------------------------
# Full 51-Joint World-Space Skeleton Synthesis + Traversal Critic
# ---------------------------------------------------------------------------

def _synthesize_51joint_world(
    t,
    root_bl,
    yaw_lh,
    bank_deg,
    speed,
    torso_pitch_add,
    arm_lift_add,
    feet_bl,
    *,
    seed=42,
    hz=120,
):
    """Solve world-space 51-joint Performer poses (LH neutral rig) with full leg IK, spine banking & arm swing."""
    n = len(t)
    dur = float(t[-1] - t[0]) if n > 1 else 1.0
    x = Performer(dur, seed, hz=hz)
    # Match exact sample count n
    if x.n != n:
        x.n = n
        x.t = t.copy()
        x.z = np.zeros(n, dtype=np.float64)
        x.D = {i: np.broadcast_to(np.eye(3, dtype=np.float64), (n, 3, 3)).copy() for i in [0] + ids}
        x.chest_lift = x.wave(0.88) * 0.67
        x.breath = np.sin(x.t * 2.0 * pi / 3.81 + x.rng.uniform(0.0, 6.28))

    dt = dur / max(1, n - 1)
    root_lh = bl_to_lh(root_bl)
    ank_L_lh = bl_to_lh(feet_bl[-1]["ank_bl"])
    ank_R_lh = bl_to_lh(feet_bl[1]["ank_bl"])
    ct_L = feet_bl[-1]["contact"]
    ct_R = feet_bl[1]["contact"]

    # Derive natural stride phase from alternating foot forward offset in heading frame (for arm counter-swing & pelvic twist)
    R_yaw = turn(np.zeros(n), np.degrees(yaw_lh), np.zeros(n))
    rel_L = mv(tr(R_yaw), ank_L_lh - root_lh)
    rel_R = mv(tr(R_yaw), ank_R_lh - root_lh)
    # Positive when right foot is ahead of left foot -> drives natural pelvic yaw & opposite-arm swing!
    stride_diff = np.clip((rel_R[:, 2] - rel_L[:, 2]) / 0.55, -1.35, 1.35)
    stride_diff = gaussian_filter1d(stride_diff, max(1.5, 0.025 * hz))
    run_mix = np.clip((speed - 1.65) / 1.4, 0.0, 1.0)
    move_env = np.clip(speed / 0.75, 0.0, 1.0)

    # Vertical elevation slope for ascent/descent torso lean
    vz = np.gradient(root_bl[:, 2], dt)
    climb_lean = np.clip(vz * 8.5, -6.0, 14.0) * move_env
    climb_lean = gaussian_filter1d(climb_lean, max(2.0, 0.06 * hz))

    # Spine & head local angles + world heading rotation R_yaw (zero gimbal twist on 360-deg turns!)
    sw = x.wave(0.65)
    b = x.breath
    spd_pitch = (3.5 * move_env + 6.5 * run_mix) + climb_lean + torso_pitch_add
    pelv_yaw = -7.5 * stride_diff * (0.65 + 0.35 * move_env)
    chest_yaw = 9.5 * stride_diff * (0.65 + 0.45 * run_mix) + 0.7 * sw
    pelv_roll = 0.55 * bank_deg + 2.8 * stride_diff * move_env
    chest_roll = 0.85 * bank_deg - 2.2 * stride_diff * move_env

    # Lookahead head yaw subtly anticipates upcoming turns
    look_idx = np.clip(np.arange(n) + int(round(0.28 * hz)), 0, n - 1)
    yaw_ahead_deg = np.clip(np.degrees(yaw_lh[look_idx] - yaw_lh), -32.0, 32.0)
    yaw_ahead_deg = gaussian_filter1d(yaw_ahead_deg, max(2.0, 0.08 * hz))

    hip_l = (spd_pitch * 0.65 + 0.28 * b, pelv_yaw, pelv_roll)
    chest_l = (spd_pitch * 0.92 + 0.36 * b, chest_yaw, chest_roll)
    back_l = tuple(0.5 * (a0 + b0) for a0, b0 in zip(hip_l, chest_l))
    head_l = (0.35 * spd_pitch - 0.25 * climb_lean + 0.32 * b, yaw_ahead_deg * 0.65 + 0.8 * sw, 0.35 * bank_deg)
    neck_l = tuple(0.52 * a0 + 0.48 * b0 for a0, b0 in zip(chest_l, head_l))

    x.root = root_lh.copy()
    x.hip = hip_l
    x.chest = chest_l
    x.head = head_l
    for j, ang in zip([1, 2, 3, 4, 5], [hip_l, back_l, chest_l, neck_l, head_l]):
        x.D[j] = R_yaw @ turn(*ang)

    # World-space hip reachability ceiling ONLY on planted stance feet (never drag pelvis down for a swinging foot!)
    lmax_leg = float(mag(vec(70)) + mag(vec(71))) - 0.004
    for _pass in range(2):
        for j, ank_w, ct_m in ((69, ank_L_lh, ct_L), (83, ank_R_lh, ct_R)):
            delta = mv(x.D[1], vec(j))
            h_hip = x.root + delta
            diff_xz = (h_hip - ank_w)[:, [0, 2]]
            d_xz = np.linalg.norm(diff_xz, axis=1)
            max_xz = math.sqrt(max(0.04, lmax_leg * lmax_leg - 0.56 * 0.56))
            over = ct_m & (d_xz > max_xz)
            if np.any(over):
                pull = (d_xz[over] - max_xz) / np.maximum(1e-6, d_xz[over])
                x.root[over, 0] -= diff_xz[over, 0] * pull
                x.root[over, 2] -= diff_xz[over, 1] * pull

    for j, ank_w, ct_m in ((69, ank_L_lh, ct_L), (83, ank_R_lh, ct_R)):
        delta = mv(x.D[1], vec(j))
        h_hip = x.root + delta
        lmax = mag(vec(j + 1)) + mag(vec(j + 2)) - 0.005
        d_xz = mag((h_hip - ank_w)[:, [0, 2]])
        d_eff = np.minimum(d_xz, lmax - 0.02)
        ceil_y = ank_w[:, 1] - delta[:, 1] + np.sqrt(np.maximum(0.04, lmax ** 2 - d_eff ** 2))
        # Apply full hip reachability drop on EVERY planted frame (1.0 during stance, smooth ease-out during swing!)
        w_ct = np.maximum(ct_m.astype(np.float64), gaussian_filter1d(ct_m.astype(np.float64), max(1.5, 0.03 * hz)))
        diff_y = x.root[:, 1] - ceil_y
        dropped = x.root[:, 1] - 0.5 * (diff_y + np.sqrt(diff_y * diff_y + 0.002 ** 2))
        x.root[:, 1] = x.root[:, 1] + w_ct * (dropped - x.root[:, 1])

    x.p = chain(x.root, x.D)

    # Clamp any swinging foot that momentarily exceeds leg reach toward the hip (keeping planted feet bit-exact!)
    for j, ank_w, ct_m in ((69, ank_L_lh, ct_L), (83, ank_R_lh, ct_R)):
        A_pos = x.p[j]
        lmax = float(mag(vec(j + 1)) + mag(vec(j + 2))) - 0.004
        vec_ha = ank_w - A_pos
        dist_ha = np.linalg.norm(vec_ha, axis=1)
        too_far = (~ct_m) & (dist_ha > lmax)
        if np.any(too_far):
            ank_w[too_far] = A_pos[too_far] + vec_ha[too_far] * (lmax / dist_ha[too_far])[:, None]

    # World-space 2-bone leg IK with exact world-yaw knee poles & slope-aligned foot/toe orientations
    for side, j, ank_w, fdata in ((-1, 69, ank_L_lh, feet_bl[-1]), (1, 83, ank_R_lh, feet_bl[1])):
        A_pos = x.p[j]
        f_yaw_deg = np.degrees(fdata["yaw_lh"])
        pole_yaw_deg = f_yaw_deg + side * (5.5 + 3.0 * run_mix)
        R_pole = turn(np.zeros(n), pole_yaw_deg, np.zeros(n))
        R_shin = turn(np.zeros(n), 0.55 * pole_yaw_deg + 0.45 * f_yaw_deg, np.zeros(n))
        pole_vec = mv(R_pole, np.array([0.0, 0.0, 1.0]))
        x.D[j], x.D[j + 1], _, _ = ik(j, A_pos, ank_w, pole_vec, R_pole, R_shin, margin=0.0003, soft=0.0)
        # Foot orientation: world foot yaw + pitch (heel/toe rocker + slope) + slope roll
        R_foot_yaw = turn(np.zeros(n), f_yaw_deg, np.zeros(n))
        x.D[j + 2] = R_foot_yaw @ turn(fdata["pitch_deg"], np.zeros(n), fdata["roll_deg"])
        x.D[j + 3] = R_foot_yaw @ turn(fdata["toe_deg"], np.zeros(n), fdata["roll_deg"])

    x.p = chain(x.root, x.D)

    # Counter-swinging athletic arms + jump drive + fingers (rotated cleanly by R_yaw!)
    for side in (-1, 1):
        j = armkey(side)
        # Opposite arm swings forward with opposite leg
        swing_sig = -side * stride_diff
        ua = (6.0 + 12.0 * run_mix) + (24.0 + 26.0 * run_mix) * swing_sig * move_env + arm_lift_add
        bend = (16.0 + 70.0 * run_mix) + (10.0 + 14.0 * run_mix) * np.maximum(0.0, swing_sig) * move_env + 0.25 * np.abs(arm_lift_add)
        bend = np.clip(bend, 10.0, 118.0)
        lat = 16.0 + 4.0 * run_mix + 4.0 * np.maximum(0.0, -arm_lift_add / 35.0)
        fa = ua - bend
        wa = fa - 4.0
        inw = 6.0 + 10.0 * run_mix * np.maximum(0.0, swing_sig)

        # Clavicle
        x.D[j - 1] = x.D[3] @ turn(np.zeros(n), -side * (2.0 + 4.5 * swing_sig * move_env), side * (0.8 + 0.4 * b))

        # Arm direction vectors in local heading frame, then rotated into world via R_yaw
        arm_l = np.column_stack([side * sin(lat * rad), -cos(lat * rad) * cos(ua * rad), -cos(lat * rad) * sin(ua * rad)])
        fore_l = np.column_stack([side * (0.12 - 0.08 * run_mix), -cos(fa * rad), -sin(fa * rad)])
        palm_l = np.column_stack([np.full(n, side * 0.10), -cos(wa * rad), -sin(wa * rad)])
        tw_m = turn(np.zeros(n), -side * inw, np.zeros(n))
        fore_l = mv(tw_m, unit(fore_l))
        palm_l = mv(tw_m, unit(palm_l))
        U_l = turn(ua, np.full(n, -side * 10.0), np.full(n, -side * 12.0))
        F_l = turn(fa, -side * (14.0 + inw), np.full(n, -side * 28.0))
        idx_l = np.column_stack([np.full(n, -side * 0.35), sin(-wa * rad), cos(wa * rad)])

        U_w = R_yaw @ U_l
        F_w = R_yaw @ F_l
        D_u = align(mv(U_w, vec(j + 1)), mv(R_yaw, unit(arm_l))) @ U_w
        D_f = align(mv(F_w, vec(j + 2)), mv(R_yaw, unit(fore_l))) @ F_w
        D_h = R_yaw @ hand_basis(j + 2, palm_l, idx_l)

        x.D[j] = D_u
        x.D[j + 1] = D_f
        x.D[j + 2] = D_h
        x.fingers(side, 0.32 + 0.15 * run_mix)

    # Natural blinks + lookahead gaze
    blink = np.zeros(n, dtype=np.float64)
    bt = 1.05
    while bt + 0.2 < dur:
        blink = np.maximum(blink, step(t, bt - 0.07, bt) - step(t, bt + 0.02, bt + 0.14))
        bt += 3.1
    x.expression = np.column_stack([
        blink,
        0.995 * blink,
        np.full(n, 0.09) + 0.015 * b,
        np.clip(yaw_ahead_deg / 45.0, -0.6, 0.6),
        np.clip(climb_lean / 25.0, -0.3, 0.4),
        np.full(n, 0.07 + 0.08 * run_mix),
        np.full(n, 0.22),
    ])

    root_out, q_out = x.finish()
    poses_hi = np.column_stack((root_out, q_out.reshape(n, -1)))
    contacts_hi = np.column_stack((ct_L, ct_R))
    return poses_hi, contacts_hi, x.expression


def audit_traversal_clip(
    poses_lh,
    contacts,
    *,
    terrain=None,
    final_target_bl=None,
    jump_reports=(),
    fps=60.0,
    start_frame=1,
    timing_issues=(),
    footsteps=(),
):
    """Run deterministic quantitative Traversal Critic returning structured faults with frames & fix hints."""
    from .rig import unpack

    p_lh, _ = unpack(poses_lh[:, :3], poses_lh[:, 3:])
    root_bl = lh_to_bl(p_lh[1])
    hip_L_bl = lh_to_bl(p_lh[69])
    hip_R_bl = lh_to_bl(p_lh[83])
    ank_L_bl = lh_to_bl(p_lh[71])
    ank_R_bl = lh_to_bl(p_lh[85])
    toe_L_bl = lh_to_bl(p_lh[72])
    toe_R_bl = lh_to_bl(p_lh[86])
    fps_val = max(1.0, float(fps))

    def _f_at(idx):
        return int(start_frame) + int(idx), round(float(idx) / fps_val, 4)

    max_slip_m = 0.0
    worst_slip = (0, "LEFT")
    max_pen_m = 0.0
    max_stance_pen_m = 0.0
    worst_stance_pen = (0, "LEFT")
    riser_clips = 0
    worst_riser = (0, "LEFT", 0.0)
    for col, side_name, ank_bl, toe_bl in ((0, "LEFT", ank_L_bl, toe_L_bl), (1, "RIGHT", ank_R_bl, toe_R_bl)):
        mask = np.asarray(contacts[:, col], dtype=bool)
        n = len(mask)
        i = 0
        while i < n:
            if not mask[i]:
                if terrain is not None and not terrain.is_flat:
                    zq, _, _ = terrain.query(ank_bl[i, 0], ank_bl[i, 1], ank_bl[i, 2] - ANKLE_REST_HEIGHT)
                    pen_a = (zq + ANKLE_REST_HEIGHT - 0.025) - ank_bl[i, 2]
                    zq_t, _, _ = terrain.query(toe_bl[i, 0], toe_bl[i, 1], toe_bl[i, 2])
                    pen_t = (zq_t - 0.020) - toe_bl[i, 2]
                    pen = max(pen_a, pen_t)
                    if pen > 0.015:
                        riser_clips += 1
                        max_pen_m = max(max_pen_m, float(pen))
                        if float(pen) > worst_riser[2]:
                            worst_riser = (i, side_name, float(pen))
                i += 1
                continue
            j = i
            while j < n and mask[j]:
                j += 1
            if j - i >= 2:
                seg_xy = ank_bl[i:j, :2]
                drifts = np.linalg.norm(seg_xy - seg_xy[0], axis=1)
                idx_max = int(np.argmax(drifts))
                drift = float(drifts[idx_max])
                if drift > max_slip_m:
                    max_slip_m = drift
                    worst_slip = (i + idx_max, side_name)
            if terrain is not None and not terrain.is_flat:
                for k in range(i, j):
                    zq, _, _ = terrain.query(ank_bl[k, 0], ank_bl[k, 1], ank_bl[k, 2] - ANKLE_REST_HEIGHT)
                    pen = (zq + ANKLE_REST_HEIGHT - 0.015) - ank_bl[k, 2]
                    if pen > 0.0:
                        max_pen_m = max(max_pen_m, float(pen))
                        if float(pen) > max_stance_pen_m:
                            max_stance_pen_m = float(pen)
                            worst_stance_pen = (k, side_name)
            i = j

    # 2. Leg anatomical overstretch check
    l_max = float(mag(vec(70)) + mag(vec(71))) + 0.008
    over_L_mask = np.linalg.norm(ank_L_bl - hip_L_bl, axis=1) > l_max
    over_R_mask = np.linalg.norm(ank_R_bl - hip_R_bl, axis=1) > l_max
    overstretch = int(np.sum(over_L_mask) + np.sum(over_R_mask))
    worst_over_idx = int(np.argmax(over_L_mask | over_R_mask)) if overstretch > 0 else 0

    # 3. Arrival target error (horizontal XY + elevation)
    arrival_err_mm = None
    if final_target_bl is not None:
        tgt = np.asarray(final_target_bl, dtype=np.float64)
        end_xy = 0.5 * (ank_L_bl[-1, :2] + ank_R_bl[-1, :2])
        end_z = 0.5 * (ank_L_bl[-1, 2] + ank_R_bl[-1, 2]) - ANKLE_REST_HEIGHT
        arrival_err_mm = round(math.sqrt((end_xy[0] - tgt[0]) ** 2 + (end_xy[1] - tgt[1]) ** 2 + (end_z - tgt[2]) ** 2) * 1000.0, 2)

    # 4. Horizontal speed & per-step stair rise checks
    max_speed_mps = 0.0
    if len(root_bl) >= 2:
        v_xy = np.linalg.norm(np.diff(root_bl[:, :2], axis=0), axis=1) * fps_val
        max_speed_mps = round(float(np.max(v_xy)), 3)
    max_step_rise_m = 0.0
    worst_step_rise = (int(start_frame), 0.0, "BOTH")
    stair_fs = [e for e in (footsteps or ()) if e.get("kind") == "STAIR_STEP"]
    for a, b in zip(stair_fs[:-1], stair_fs[1:]):
        dz_step = abs(float(b.get("elevation_m", 0.0)) - float(a.get("elevation_m", 0.0)))
        if dz_step > max_step_rise_m:
            max_step_rise_m = dz_step
            worst_step_rise = (
                int(b.get("frame", start_frame)),
                round(float(b.get("at_s", 0.0)), 3),
                str(b.get("foot", "BOTH")),
            )

    faults = []
    if max_slip_m > 0.025:
        fr, ats = _f_at(worst_slip[0])
        faults.append({
            "code": "traversal.foot_slip",
            "severity": "FAULT",
            "foot": worst_slip[1],
            "frame": fr,
            "at_s": ats,
            "actual": round(max_slip_m * 1000.0, 2),
            "limit": 25.0,
            "detail": f"Foot slip {max_slip_m * 1000.0:.1f} mm exceeds 25 mm tolerance at frame {fr}",
            "suggested_fix": "Increase arrival_seconds or reduce stride speed along sharp bends",
        })
    if riser_clips > 0:
        fr, ats = _f_at(worst_riser[0])
        faults.append({
            "code": "traversal.riser_clip",
            "severity": "FAULT",
            "foot": worst_riser[1],
            "frame": fr,
            "at_s": ats,
            "actual": round(worst_riser[2] * 1000.0, 2),
            "limit": 15.0,
            "detail": f"Swing foot clipped terrain/riser on {riser_clips} frames (max {worst_riser[2] * 1000.0:.1f} mm at frame {fr})",
            "suggested_fix": "Verify terrain_mode='OBJECTS' includes stair meshes cleanly or increase arrival_seconds",
        })
    if max_stance_pen_m > 0.020:
        fr, ats = _f_at(worst_stance_pen[0])
        faults.append({
            "code": "traversal.stance_penetration",
            "severity": "FAULT",
            "foot": worst_stance_pen[1],
            "frame": fr,
            "at_s": ats,
            "actual": round(max_stance_pen_m * 1000.0, 2),
            "limit": 20.0,
            "detail": f"Stance foot penetrates terrain by {max_stance_pen_m * 1000.0:.1f} mm at frame {fr}",
            "suggested_fix": "Adjust start_position/waypoint elevation or supply accurate ground_objects",
        })
    if overstretch > 0:
        fr, ats = _f_at(worst_over_idx)
        faults.append({
            "code": "traversal.leg_overstretch",
            "severity": "FAULT",
            "foot": "BOTH",
            "frame": fr,
            "at_s": ats,
            "actual": overstretch,
            "limit": 0,
            "detail": f"Leg reach exceeded anatomical length on {overstretch} samples (first at frame {fr})",
            "suggested_fix": "Increase arrival_seconds or shorten stair rise",
        })
    if arrival_err_mm is not None and arrival_err_mm > 180.0:
        fr, ats = _f_at(len(root_bl) - 1)
        faults.append({
            "code": "traversal.arrival_miss",
            "severity": "FAULT",
            "foot": "BOTH",
            "frame": fr,
            "at_s": ats,
            "actual": arrival_err_mm,
            "limit": 180.0,
            "detail": f"Arrival error {arrival_err_mm:.1f} mm exceeds 180 mm mark tolerance",
            "suggested_fix": "Verify final waypoint sits on walkable terrain and stop_at_end=True",
        })
    if max_step_rise_m > 0.28:
        faults.append({
            "code": "traversal.step_rise",
            "severity": "FAULT",
            "foot": worst_step_rise[2],
            "frame": worst_step_rise[0],
            "at_s": worst_step_rise[1],
            "actual": round(max_step_rise_m, 3),
            "limit": 0.28,
            "detail": f"Consecutive stair foothold rise {max_step_rise_m:.2f} m exceeds 0.28 m anatomical limit at frame {worst_step_rise[0]}",
            "suggested_fix": "Slow stair climb speed or increase arrival_seconds so feet hit each tread",
        })
    for ti_issue in (timing_issues or ()):
        faults.append(dict(ti_issue))
    for jr in jump_reports:
        verdict = str(jr.get("verdict") or "")
        if verdict not in ("WALKABLE", "STEP_UP", "JUMPABLE"):
            faults.append({
                "code": "traversal.jump_infeasible",
                "severity": "FAULT",
                "foot": "BOTH",
                "frame": int(start_frame),
                "at_s": 0.0,
                "actual": verdict,
                "limit": "JUMPABLE",
                "detail": f"Jump ({jr['horizontal_m']} m horiz, {jr['vertical_m']:+.2f} m vert) verdict is {verdict}",
                "suggested_fix": "Shorten gap/height or switch player_profile='PLATFORMER'",
            })

    return {
        "passed": len(faults) == 0,
        "feasible": len(faults) == 0,
        "verification_stage": "PLANNED",
        "faults": faults,
        "arrival_error_mm": arrival_err_mm,
        "max_foot_slip_mm": round(max_slip_m * 1000.0, 2),
        "max_ground_penetration_mm": round(max_pen_m * 1000.0, 2),
        "max_stance_penetration_mm": round(max_stance_pen_m * 1000.0, 2),
        "riser_clip_count": int(riser_clips),
        "leg_overstretch_count": int(overstretch),
        "max_speed_mps": max_speed_mps,
        "max_step_rise_m": round(max_step_rise_m, 3),
        "jump_verdicts": list(jump_reports),
        "start_position": [round(float(v), 4) for v in root_bl[0]],
        "end_position": [round(float(v), 4) for v in root_bl[-1]],
        "elevation_gain_m": round(float(root_bl[-1, 2] - root_bl[0, 2]), 4),
        "fps": float(fps),
    }


# ---------------------------------------------------------------------------
# Public High-Level Entry Points: Single Arrival & Multi-Segment Choreography
# ---------------------------------------------------------------------------

def _resample_bool(arr, n_out):
    """Conservative contact resampling: frame is marked planted only if both surrounding hi-rate samples are planted."""
    grid = np.linspace(0.0, len(arr) - 1, int(n_out))
    lo = np.clip(np.floor(grid).astype(int), 0, len(arr) - 1)
    hi = np.clip(np.ceil(grid).astype(int), 0, len(arr) - 1)
    return (arr[lo] & arr[hi]).copy()


def _resample_poses_nlerp(poses, n_out):
    from .gait import resample_poses
    return resample_poses(poses, n_out)


def _resample_2d(arr, n_out):
    grid = np.linspace(0.0, len(arr) - 1, int(n_out))
    a = np.clip(grid.astype(int), 0, len(arr) - 2)
    f = (grid - a)[:, None]
    return arr[a] + f * (arr[a + 1] - arr[a])


def compose_traversal(
    segments,
    *,
    terrain=None,
    stairs=(),
    platforms=(),
    ramps=(),
    base_z=0.0,
    surface_fn=None,
    fps=60.0,
    scene_fps=None,
    seed=42,
    player_profile="THIRD_PERSON",
    start_position=None,
    start_heading_deg=None,
    start_frame=1,
    hz=120,
    max_output_frames=3600,
):
    """Compile a multi-segment traversal choreography (``arrive`` / ``stairs`` / ``jump`` / ``turn`` / ``pause``).

    Returns poses ``[T, 207]`` (LH neutral rig), explicit foot ``contacts`` ``[T, 2]``, ``facial`` ``[T, 7]``,
    timestamped ``footsteps`` (with scene-clock frame numbers), and structured ``critic`` audit metrics.
    """
    if not isinstance(segments, (list, tuple)) or not segments:
        raise ValueError("segments must be a non-empty list of traversal segment dicts")
    seed_safe = abs(int(seed)) % (2 ** 31 - 1)

    # Gather any inline stairs/platforms/ramps declared on segments into the shared TerrainField
    all_stairs = list(stairs or ())
    all_platforms = list(platforms or ())
    all_ramps = list(ramps or ())
    for seg in segments:
        if isinstance(seg, dict):
            if isinstance(seg.get("stairs"), dict):
                all_stairs.append(seg["stairs"])
            elif isinstance(seg.get("stairs"), list):
                all_stairs.extend(seg["stairs"])
            if isinstance(seg.get("platform"), dict):
                all_platforms.append(seg["platform"])
            if isinstance(seg.get("ramp"), dict):
                all_ramps.append(seg["ramp"])

    tf = terrain if isinstance(terrain, TerrainField) else TerrainField(
        base_z=base_z, stairs=all_stairs, platforms=all_platforms, ramps=all_ramps, surface_fn=surface_fn,
    )

    # Align internal solver hz to an exact integer multiple of target fps so every output frame is an exact IK solve (0.0 mm slip!)
    fps_val = max(12.0, min(120.0, float(fps)))
    marker_fps = max(1.0, float(scene_fps if scene_fps is not None else fps_val))
    sub_mult = max(1, int(round(float(hz) / fps_val)))
    hz_eff = float(fps_val) * sub_mult
    max_frames_cap = max(2, int(max_output_frames))
    max_dur_s = float(max_frames_cap - 1) / fps_val

    # Preflight aggregate duration & distance budget BEFORE allocating dense solver arrays
    est_dur_s = 0.0
    est_dist_m = 0.0
    for seg_i, raw_seg in enumerate(segments):
        if not isinstance(raw_seg, dict) or "kind" not in raw_seg:
            raise ValueError(f"segment[{seg_i}] must be a dict with 'kind'")
        k_pf = str(raw_seg["kind"]).strip().lower()
        if k_pf in ("pause", "turn"):
            est_dur_s += max(0.25, float(raw_seg.get("seconds", 1.0)))
        elif k_pf == "jump":
            est_dur_s += 1.2
        else:
            wps_pf = raw_seg.get("waypoints") or []
            if len(wps_pf) >= 2:
                d_pf = sum(
                    math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1]))
                    for a, b in zip(wps_pf[:-1], wps_pf[1:])
                )
                est_dist_m += d_pf
                if raw_seg.get("arrival_seconds") is not None or raw_seg.get("seconds") is not None:
                    est_dur_s += max(0.35, float(raw_seg.get("arrival_seconds", raw_seg.get("seconds"))))
                else:
                    est_dur_s += max(0.5, d_pf / max(0.55, float(raw_seg.get("speed") or 2.0)))
    if est_dist_m > 1000.0:
        raise ValueError(f"Total traversal path distance {est_dist_m:.1f} m exceeds 1000 m synchronous budget")
    if int(round(est_dur_s * fps_val)) + 1 > max_frames_cap:
        raise ValueError(
            f"Estimated traversal length ({est_dur_s:.2f} s at {fps_val:g} fps > {max_frames_cap} frames) "
            f"exceeds maximum clip budget ({max_dur_s:.1f} s at {fps_val:g} fps)"
        )

    seg_chunks = []
    all_events = []
    jump_reports = []
    timing_issues = []
    seg_summaries = []

    cur_pos = None
    if start_position is not None:
        sp = [float(v) for v in start_position]
        if len(sp) == 2:
            sp.append(tf.query(sp[0], sp[1])[0])
        cur_pos = np.array(sp, dtype=np.float64)
    cur_vel = np.zeros(3, dtype=np.float64)
    if start_heading_deg is not None:
        hdg = math.radians(float(start_heading_deg))
        cur_yaw = float(bl_heading_to_lh_yaw_rad(math.sin(hdg), math.cos(hdg)))
    else:
        cur_yaw = 0.0
    cur_feet = None
    lead_side = 1
    t_cursor = 0.0
    final_target_bl = None

    for seg_i, raw_seg in enumerate(segments):
        kind = str(raw_seg["kind"]).strip().lower()
        is_last = (seg_i == len(segments) - 1)
        nxt_kind = str(segments[seg_i + 1].get("kind", "")).strip().lower() if not is_last else ""

        if kind in ("arrive", "locomotion", "walk", "run", "sprint", "stairs"):
            wps = list(raw_seg.get("waypoints") or [])
            if kind == "stairs" and not wps:
                st_raw = raw_seg.get("stairs")
                if st_raw is None:
                    st_list = [all_stairs[0]] if all_stairs else []
                elif isinstance(st_raw, list):
                    st_list = st_raw
                else:
                    st_list = [st_raw]
                if not st_list:
                    raise ValueError("stairs segment requires 'stairs' spec or explicit 'waypoints'")
                wps = []
                for fi, st_item in enumerate(st_list):
                    flight_wps = stair_centerline_waypoints(
                        st_item,
                        approach_m=(0.0 if (fi > 0 or cur_pos is not None) else 0.45),
                    )
                    wps.extend(flight_wps)
            if not wps:
                raise ValueError(f"segment[{seg_i}] ({kind}) requires 'waypoints'")
            # Prepend current position if continuous from previous segment and first waypoint differs
            if cur_pos is not None:
                wp0 = wps[0]
                if math.hypot(float(wp0[0]) - cur_pos[0], float(wp0[1]) - cur_pos[1]) > 0.08:
                    wps = [cur_pos.tolist()] + wps
            elif len(wps) == 1:
                raise ValueError(f"segment[{seg_i}] ({kind}) needs at least 2 waypoints on first segment")

            gait_choice = raw_seg.get("gait") or (kind if kind in ("walk", "run", "sprint") else "auto")
            stop_end = raw_seg.get("stop_at_end")
            if stop_end is None:
                stop_end = is_last or nxt_kind in ("pause", "turn")
            start_spd = float(np.linalg.norm(cur_vel[:2]))
            end_spd = 0.0 if stop_end else (2.4 if nxt_kind == "jump" else 1.5)

            path_info = solve_arrival_path(
                wps,
                arrival_seconds=raw_seg.get("arrival_seconds", raw_seg.get("seconds")),
                gait=gait_choice,
                speed=raw_seg.get("speed"),
                start_speed=start_spd,
                end_speed=end_spd,
                stop_at_end=bool(stop_end),
                terrain=tf,
                hz=hz_eff,
            )
            if path_info.get("infeasible_timing"):
                timing_issues.append({
                    "code": "traversal.infeasible_timing",
                    "severity": "FAULT",
                    "segment": seg_i,
                    "foot": "BOTH",
                    "frame": int(round(start_frame + t_cursor * marker_fps)),
                    "at_s": round(t_cursor, 4),
                    "actual": round(path_info["duration"], 3),
                    "limit": path_info["min_feasible_seconds"],
                    "detail": (
                        f"Segment {seg_i} ({path_info['total_len']:.2f} m in {path_info['duration']:.2f} s) "
                        f"exceeds physical speed envelope (minimum feasible {path_info['min_feasible_seconds']:.2f} s)"
                    ),
                    "suggested_fix": f"Set arrival_seconds >= {path_info['min_feasible_seconds']:.2f}",
                })
            if path_info.get("sharp_reversal"):
                timing_issues.append({
                    "code": "traversal.sharp_reversal",
                    "severity": "FAULT",
                    "segment": seg_i,
                    "foot": "BOTH",
                    "frame": int(round(start_frame + (t_cursor + 0.5 * path_info["duration"]) * marker_fps)),
                    "at_s": round(t_cursor + 0.5 * path_info["duration"], 4),
                    "actual": 180.0,
                    "limit": 125.0,
                    "detail": f"Segment {seg_i} contains a sharp 180-deg hairpin reversal without a stop/turn transition",
                    "suggested_fix": "Split into two arrive segments separated by a turn segment",
                })
            steps_by_side, lead_side = _plan_locomotion_footsteps(
                path_info, tf, lead_side=lead_side, start_feet_bl=cur_feet,
            )
            f_tracks, evs = _eval_foot_tracks_for_locomotion(path_info, steps_by_side, tf)

            n_s = len(path_info["t"])
            # Root height follows smooth ground elevation between both feet + natural gait bob
            f_z_avg = 0.5 * (f_tracks[-1]["ank_bl"][:, 2] + f_tracks[1]["ank_bl"][:, 2]) - ANKLE_REST_HEIGHT
            f_z_smooth = gaussian_filter1d(f_z_avg, max(2.5, 0.06 * hz_eff))
            spd = path_info["speed"]
            in_air = (~f_tracks[-1]["contact"]) & (~f_tracks[1]["contact"])
            double_sup = f_tracks[-1]["contact"] & f_tracks[1]["contact"]
            bob = np.where(in_air, 0.022, np.where(double_sup, -0.014, 0.006)) * np.clip(spd / 1.5, 0.0, 1.2)
            bob = gaussian_filter1d(bob, max(1.5, 0.03 * hz_eff))
            hip_drop_spd = 0.022 * np.clip((spd - 1.2) / 2.5, 0.0, 1.0)

            root_bl = np.column_stack([
                path_info["pos_bl"][:, 0],
                path_info["pos_bl"][:, 1],
                f_z_smooth + STAND_HIP_HEIGHT - hip_drop_spd + bob,
            ])

            chunk = {
                "t": path_info["t"] + t_cursor,
                "root_bl": root_bl,
                "yaw_lh": path_info["yaw_lh"],
                "bank_deg": path_info["bank_deg"],
                "speed": spd,
                "torso_pitch_add": np.zeros(n_s, dtype=np.float64),
                "arm_lift_add": np.zeros(n_s, dtype=np.float64),
                "feet": f_tracks,
            }
            for e in evs:
                e_copy = dict(e)
                e_copy["at_s"] = round(float(e["at_s"]) + t_cursor, 4)
                e_copy["frame"] = int(round(start_frame + e_copy["at_s"] * marker_fps))
                all_events.append(e_copy)

            cur_pos = path_info["pos_bl"][-1].copy()
            v_end_mag = float(spd[-1])
            cur_vel = np.array([v_end_mag * path_info["fwd_xy"][-1, 0], v_end_mag * path_info["fwd_xy"][-1, 1], 0.0])
            cur_yaw = float(path_info["yaw_lh"][-1])
            cur_feet = {
                -1: np.array([
                    float(f_tracks[-1]["ank_bl"][-1, 0]),
                    float(f_tracks[-1]["ank_bl"][-1, 1]),
                    float(f_tracks[-1]["ank_bl"][-1, 2]) - ANKLE_REST_HEIGHT,
                ], dtype=np.float64),
                1: np.array([
                    float(f_tracks[1]["ank_bl"][-1, 0]),
                    float(f_tracks[1]["ank_bl"][-1, 1]),
                    float(f_tracks[1]["ank_bl"][-1, 2]) - ANKLE_REST_HEIGHT,
                ], dtype=np.float64),
            }
            final_target_bl = path_info["waypoints_bl"][-1].copy()
            if not tf.is_flat:
                final_target_bl[2] = tf.query(final_target_bl[0], final_target_bl[1], final_target_bl[2])[0]
            seg_summaries.append({
                "index": seg_i,
                "kind": kind,
                "gait": path_info["gait"],
                "t_start": round(t_cursor, 4),
                "t_end": round(t_cursor + path_info["duration"], 4),
                "distance_m": round(path_info["total_len"], 3),
                "min_feasible_seconds": path_info["min_feasible_seconds"],
                "steps": len(evs),
            })
            t_cursor += path_info["duration"]
            seg_chunks.append(chunk)

        elif kind == "jump":
            tgt = raw_seg.get("landing") if raw_seg.get("landing") is not None else raw_seg.get("target")
            if tgt is None:
                raise ValueError(f"segment[{seg_i}] (jump) requires 'landing' or 'target' [x, y, z]")
            tgt_p = [float(v) for v in tgt]
            if len(tgt_p) == 2:
                tgt_p.append(tf.query(tgt_p[0], tgt_p[1])[0])
            if cur_pos is None:
                st_p = raw_seg.get("start") or [0.0, 0.0, tf.base_z]
                cur_pos = np.array([float(st_p[0]), float(st_p[1]), float(st_p[2]) if len(st_p) > 2 else tf.query(st_p[0], st_p[1])[0]], dtype=np.float64)

            jres = _plan_jump_segment(
                cur_pos,
                tgt_p,
                start_vel_bl=cur_vel,
                start_yaw_lh=cur_yaw,
                start_feet_bl=cur_feet,
                terrain=tf,
                apex_clearance=float(raw_seg.get("apex_clearance", 0.38)),
                prep_seconds=raw_seg.get("prep_seconds"),
                land_seconds=raw_seg.get("land_seconds"),
                style=raw_seg.get("style", "AUTO"),
                player_profile=player_profile,
                hz=hz_eff,
            )
            chunk = {
                "t": jres["t"] + t_cursor,
                "root_bl": jres["root_bl"],
                "yaw_lh": jres["yaw_lh"],
                "bank_deg": jres["bank_deg"],
                "speed": jres["speed"],
                "torso_pitch_add": jres["torso_pitch_add"],
                "arm_lift_add": jres["arm_lift_add"],
                "feet": jres["feet"],
            }
            for e in jres["events"]:
                e_copy = dict(e)
                e_copy["at_s"] = round(float(e["at_s"]) + t_cursor, 4)
                e_copy["frame"] = int(round(start_frame + e_copy["at_s"] * marker_fps))
                all_events.append(e_copy)
            jump_reports.append(jres["jump_report"])
            cur_pos = jres["end_pos_bl"].copy()
            cur_vel = np.zeros(3, dtype=np.float64)
            cur_yaw = float(jres["end_yaw_lh"])
            cur_feet = {k: v.copy() for k, v in jres["end_feet_bl"].items()}
            final_target_bl = cur_pos.copy()
            seg_summaries.append({
                "index": seg_i,
                "kind": "jump",
                "t_start": round(t_cursor, 4),
                "t_end": round(t_cursor + jres["duration"], 4),
                **jres["jump_report"],
            })
            t_cursor += jres["duration"]
            seg_chunks.append(chunk)

        elif kind in ("pause", "turn"):
            if cur_pos is None:
                st_p = raw_seg.get("position") or [0.0, 0.0, tf.base_z]
                cur_pos = np.array([float(st_p[0]), float(st_p[1]), float(st_p[2]) if len(st_p) > 2 else tf.query(st_p[0], st_p[1])[0]], dtype=np.float64)
            tgt_yaw = None
            if raw_seg.get("look_at") is not None:
                la = raw_seg["look_at"]
                tgt_yaw = float(bl_heading_to_lh_yaw_rad(float(la[0]) - cur_pos[0], float(la[1]) - cur_pos[1]))
            elif raw_seg.get("yaw_deg") is not None:
                hdg = math.radians(float(raw_seg["yaw_deg"]))
                tgt_yaw = float(bl_heading_to_lh_yaw_rad(math.sin(hdg), math.cos(hdg)))
            pres = _plan_pause_or_turn_segment(
                cur_pos,
                start_yaw_lh=cur_yaw,
                target_yaw_lh=tgt_yaw,
                start_feet_bl=cur_feet,
                seconds=float(raw_seg.get("seconds", 1.0)),
                terrain=tf,
                hz=hz_eff,
            )
            chunk = {
                "t": pres["t"] + t_cursor,
                "root_bl": pres["root_bl"],
                "yaw_lh": pres["yaw_lh"],
                "bank_deg": pres["bank_deg"],
                "speed": pres["speed"],
                "torso_pitch_add": pres["torso_pitch_add"],
                "arm_lift_add": pres["arm_lift_add"],
                "feet": pres["feet"],
            }
            for e in pres["events"]:
                e_copy = dict(e)
                e_copy["at_s"] = round(float(e["at_s"]) + t_cursor, 4)
                e_copy["frame"] = int(round(start_frame + e_copy["at_s"] * marker_fps))
                all_events.append(e_copy)
            cur_vel = np.zeros(3, dtype=np.float64)
            cur_yaw = float(pres["end_yaw_lh"])
            cur_feet = {k: v.copy() for k, v in pres["end_feet_bl"].items()}
            final_target_bl = cur_pos.copy()
            seg_summaries.append({
                "index": seg_i,
                "kind": kind,
                "t_start": round(t_cursor, 4),
                "t_end": round(t_cursor + pres["duration"], 4),
            })
            t_cursor += pres["duration"]
            seg_chunks.append(chunk)
        else:
            raise ValueError(f"Unsupported traversal segment kind {kind!r}")

    # Enforce strict post-plan frame cap (matching motion_clip.MAX_FRAMES = 3600) identically in dry_run & live!
    total_dur = float(t_cursor)
    n_out = max(2, int(round(total_dur * fps_val)) + 1)
    if n_out > max_frames_cap:
        raise ValueError(
            f"Compiled traversal has {n_out} frames ({total_dur:.2f} s at {fps_val:g} fps), "
            f"exceeding the {max_frames_cap}-frame clip limit"
        )

    # Concatenate segments cleanly (dropping duplicate boundary sample & unwrapping yaw across boundaries)
    t_all, root_all, yaw_all, bank_all, spd_all, tp_all, al_all = [], [], [], [], [], [], []
    feet_all = {s: {k: [] for k in ("ank_bl", "pitch_deg", "toe_deg", "roll_deg", "yaw_lh", "contact")} for s in (-1, 1)}
    for ci, ch in enumerate(seg_chunks):
        sl = slice(None) if ci == 0 else slice(1, None)
        t_all.append(ch["t"][sl])
        root_all.append(ch["root_bl"][sl])
        y_seg = ch["yaw_lh"][sl].copy()
        if yaw_all:
            prev_y = float(yaw_all[-1][-1])
            y_seg += round((prev_y - float(y_seg[0])) / (2.0 * pi)) * (2.0 * pi)
        yaw_all.append(y_seg)
        bank_all.append(ch["bank_deg"][sl])
        spd_all.append(ch["speed"][sl])
        tp_all.append(ch["torso_pitch_add"][sl])
        al_all.append(ch["arm_lift_add"][sl])
        for s in (-1, 1):
            for k in feet_all[s]:
                arr = ch["feet"][s][k][sl].copy()
                if k == "yaw_lh" and feet_all[s][k]:
                    py_f = float(feet_all[s][k][-1][-1])
                    arr += round((py_f - float(arr[0])) / (2.0 * pi)) * (2.0 * pi)
                feet_all[s][k].append(arr)

    t_cat = np.concatenate(t_all)
    root_cat = np.vstack(root_all)
    yaw_cat = np.concatenate(yaw_all)
    bank_cat = np.concatenate(bank_all)
    spd_cat = np.concatenate(spd_all)
    tp_cat = np.concatenate(tp_all)
    al_cat = np.concatenate(al_all)
    feet_cat = {
        s: {k: (np.vstack(v) if k == "ank_bl" else np.concatenate(v)) for k, v in d.items()}
        for s, d in feet_all.items()
    }

    # Light seam smoothing on root Z, yaw & torso pitch across multi-segment handoffs (never smears stance feet!)
    if len(seg_chunks) > 1:
        root_cat[:, 2] = gaussian_filter1d(root_cat[:, 2], 1.5)
        yaw_cat = gaussian_filter1d(yaw_cat, 1.5)
        tp_cat = gaussian_filter1d(tp_cat, 2.0)

    poses_hi, contacts_hi, facial_hi = _synthesize_51joint_world(
        t_cat, root_cat, yaw_cat, bank_cat, spd_cat, tp_cat, al_cat, feet_cat, seed=seed_safe, hz=hz_eff,
    )

    total_dur = float(t_cat[-1] - t_cat[0])
    # Pick exact solved IK frames (zero quaternion NLERP slip!) aligned closest to each output frame timestamp
    t_out = np.linspace(float(t_cat[0]), float(t_cat[-1]), n_out, dtype=np.float64)
    idx_out = np.clip(np.searchsorted(t_cat, t_out, side="left"), 0, len(t_cat) - 1)
    prev_i = np.maximum(0, idx_out - 1)
    use_prev = (t_out - t_cat[prev_i]) < (t_cat[idx_out] - t_out)
    pick = np.where(use_prev, prev_i, idx_out)
    poses_out = poses_hi[pick].copy()
    contacts_out = contacts_hi[pick].copy()
    facial_out = facial_hi[pick].copy()

    critic = audit_traversal_clip(
        poses_out,
        contacts_out,
        terrain=tf,
        final_target_bl=final_target_bl,
        jump_reports=jump_reports,
        fps=fps_val,
        start_frame=start_frame,
        timing_issues=timing_issues,
        footsteps=all_events,
    )

    return {
        "controller": "procedural_traversal",
        "duration": round(total_dur, 4),
        "playable_duration": round((n_out - 1) / fps_val, 4),
        "fps": fps_val,
        "scene_fps": marker_fps,
        "frames": n_out,
        "poses": poses_out,
        "contacts": contacts_out,
        "facial": facial_out,
        "footsteps": all_events,
        "segments": seg_summaries,
        "critic": critic,
        "has_terrain": not tf.is_flat,
    }


def generate_arrival_gait(
    waypoints_bl,
    *,
    arrival_seconds=None,
    gait="auto",
    speed=None,
    stop_at_end=True,
    terrain=None,
    stairs=(),
    platforms=(),
    ramps=(),
    base_z=0.0,
    surface_fn=None,
    fps=60.0,
    scene_fps=None,
    seed=42,
    start_frame=1,
):
    """Convenience single-segment wrapper for ``run.arrive(waypoints, arrival_seconds)``."""
    seg = {
        "kind": "arrive",
        "waypoints": list(waypoints_bl),
        "gait": gait,
        "stop_at_end": bool(stop_at_end),
    }
    if arrival_seconds is not None:
        seg["arrival_seconds"] = float(arrival_seconds)
    if speed is not None:
        seg["speed"] = float(speed)
    return compose_traversal(
        [seg],
        terrain=terrain,
        stairs=stairs,
        platforms=platforms,
        ramps=ramps,
        base_z=base_z,
        surface_fn=surface_fn,
        fps=fps,
        scene_fps=scene_fps,
        seed=seed,
        start_frame=start_frame,
    )


__all__ = (
    "ANKLE_REST_HEIGHT",
    "STAND_HIP_HEIGHT",
    "TerrainField",
    "audit_traversal_clip",
    "bl_heading_to_lh_yaw_rad",
    "bl_to_lh",
    "compose_traversal",
    "generate_arrival_gait",
    "lh_to_bl",
    "lh_yaw_to_bl_fwd",
    "solve_arrival_path",
    "stair_centerline_waypoints",
)
