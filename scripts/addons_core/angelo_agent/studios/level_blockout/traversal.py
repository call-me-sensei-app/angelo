# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python deterministic player traversal, parabolic jump-arc, clearance & walkability solver (NO_NUMPY_OK)."""

import math

PLAYER_METRIC_PROFILES = {
    "FPS_STANDARD": {
        "label": "FPS Standard",
        "player_height": 1.80,
        "eye_height": 1.65,
        "crouch_height": 1.10,
        "player_radius": 0.35,
        "step_height": 0.35,
        "max_slope_deg": 42.0,
        "jump_height": 1.20,
        "jump_distance": 3.80,
        "sprint_jump_distance": 5.40,
        "mantle_height": 2.20,
        "door_width": 1.20,
        "door_height": 2.40,
        "cover_low_height": 1.05,
        "cover_high_height": 2.00,
        "gravity": 9.81,
    },
    "THIRD_PERSON": {
        "label": "Third-Person Action",
        "player_height": 1.80,
        "eye_height": 1.55,
        "crouch_height": 1.15,
        "player_radius": 0.40,
        "step_height": 0.40,
        "max_slope_deg": 45.0,
        "jump_height": 1.40,
        "jump_distance": 4.20,
        "sprint_jump_distance": 6.00,
        "mantle_height": 2.40,
        "door_width": 1.60,
        "door_height": 2.60,
        "cover_low_height": 1.10,
        "cover_high_height": 2.10,
        "gravity": 9.81,
    },
    "PLATFORMER": {
        "label": "Platformer / Stylized",
        "player_height": 1.60,
        "eye_height": 1.40,
        "crouch_height": 0.95,
        "player_radius": 0.35,
        "step_height": 0.45,
        "max_slope_deg": 50.0,
        "jump_height": 2.40,
        "jump_distance": 5.60,
        "sprint_jump_distance": 7.50,
        "mantle_height": 3.00,
        "door_width": 1.40,
        "door_height": 2.40,
        "cover_low_height": 0.95,
        "cover_high_height": 1.90,
        "gravity": 14.0,
    },
}

TRAVERSAL_VERDICTS = ("WALKABLE", "STEP_UP", "JUMPABLE", "MANTLE", "TOO_STEEP", "UNREACHABLE")

_NUMERIC_KEYS = (
    "player_height",
    "eye_height",
    "crouch_height",
    "player_radius",
    "step_height",
    "max_slope_deg",
    "jump_height",
    "jump_distance",
    "sprint_jump_distance",
    "mantle_height",
    "door_width",
    "door_height",
    "cover_low_height",
    "cover_high_height",
    "gravity",
)


def resolve_player_metrics(profile="FPS_STANDARD", overrides=None):
    """Return a clean, validated player-metrics dict from a preset name or custom dict."""
    if isinstance(profile, dict):
        base_name = str(profile.get("profile") or "FPS_STANDARD").upper()
        base = dict(PLAYER_METRIC_PROFILES.get(base_name, PLAYER_METRIC_PROFILES["FPS_STANDARD"]))
        base["profile"] = base_name if base_name in PLAYER_METRIC_PROFILES else "CUSTOM"
        merged = {**base, **{k: v for k, v in profile.items() if k in _NUMERIC_KEYS and v is not None}}
    else:
        name = str(profile or "FPS_STANDARD").upper()
        base = dict(PLAYER_METRIC_PROFILES.get(name, PLAYER_METRIC_PROFILES["FPS_STANDARD"]))
        base["profile"] = name if name in PLAYER_METRIC_PROFILES else "CUSTOM"
        merged = base
    if isinstance(overrides, dict):
        for k, v in overrides.items():
            if k in _NUMERIC_KEYS and v is not None:
                merged[k] = float(v)
        if any(k in _NUMERIC_KEYS for k in overrides):
            merged["profile"] = "CUSTOM" if merged["profile"] == "CUSTOM" else merged["profile"]
    # Physical sanity clamps
    merged["player_height"] = max(0.3, float(merged["player_height"]))
    merged["eye_height"] = min(merged["player_height"], max(0.2, float(merged["eye_height"])))
    merged["crouch_height"] = min(merged["player_height"], max(0.2, float(merged["crouch_height"])))
    merged["player_radius"] = max(0.08, float(merged["player_radius"]))
    merged["step_height"] = max(0.05, float(merged["step_height"]))
    merged["max_slope_deg"] = min(85.0, max(5.0, float(merged["max_slope_deg"])))
    merged["jump_height"] = max(0.1, float(merged["jump_height"]))
    merged["jump_distance"] = max(0.2, float(merged["jump_distance"]))
    merged["sprint_jump_distance"] = max(merged["jump_distance"], float(merged["sprint_jump_distance"]))
    merged["mantle_height"] = max(merged["jump_height"], float(merged["mantle_height"]))
    merged["gravity"] = max(1.0, float(merged["gravity"]))
    return merged


def classify_surface_slope(normal_z, profile="FPS_STANDARD"):
    """Classify a surface normal's Z component against active ``max_slope_deg``."""
    m = resolve_player_metrics(profile)
    nz = max(-1.0, min(1.0, float(normal_z)))
    if nz < -0.15:
        return "CEILING"
    if nz <= 1e-4:
        return "WALL"
    angle_deg = math.degrees(math.acos(max(0.0, min(1.0, nz))))
    if angle_deg <= m["max_slope_deg"]:
        return "WALKABLE"
    if angle_deg <= min(72.0, m["max_slope_deg"] + 15.0):
        return "STEEP"
    return "WALL"


def _parabolic_jump_reach(dz, jump_h, max_flat_dist, gravity):
    """Exact horizontal reach on a ballistic arc with apex height ``jump_h`` landing at elevation ``dz``."""
    if dz > jump_h + 1e-6:
        return 0.0, 0.0, 0.0
    vz0 = math.sqrt(2.0 * gravity * jump_h)
    t_flat = 2.0 * vz0 / gravity
    vx = max_flat_dist / max(t_flat, 1e-6)
    # Solve z(t) = vz0*t - 0.5*g*t^2 = dz (descending branch gives max reach)
    disc = max(0.0, vz0 * vz0 - 2.0 * gravity * dz)
    t_land = (vz0 + math.sqrt(disc)) / gravity
    return vx * t_land, t_land, vz0


def evaluate_traversal(
    point_a,
    point_b,
    profile="FPS_STANDARD",
    *,
    sprinting=False,
    ceiling_z=None,
    continuous_surface=False,
    arc_samples=17,
):
    """Evaluate traversal feasibility from ``point_a`` to ``point_b`` under ``profile``.

    Returns verdict (``WALKABLE``, ``STEP_UP``, ``JUMPABLE``, ``MANTLE``, ``TOO_STEEP``, ``UNREACHABLE``),
    deltas, slope angle, ballistic arc points, apex height, and optional headroom clearance.
    """
    m = resolve_player_metrics(profile)
    ax, ay, az = float(point_a[0]), float(point_a[1]), float(point_a[2])
    bx, by, bz = float(point_b[0]), float(point_b[1]), float(point_b[2])
    dx, dy, dz = bx - ax, by - ay, bz - az
    horiz = math.hypot(dx, dy)
    dist_3d = math.sqrt(dx * dx + dy * dy + dz * dz)
    slope_deg = 90.0 if (horiz < 1e-6 and abs(dz) > 1e-6) else (
        math.degrees(math.atan2(abs(dz), max(horiz, 1e-9))) if dist_3d > 1e-6 else 0.0
    )

    flat_reach = m["sprint_jump_distance"] if sprinting else m["jump_distance"]
    max_reach_at_dz, t_flight, vz0 = _parabolic_jump_reach(dz, m["jump_height"], flat_reach, m["gravity"])
    apex_z = max(az, bz) + (0.0 if dz >= m["jump_height"] else max(0.0, m["jump_height"] - max(0.0, dz)))
    actual_apex_z = az + m["jump_height"]

    # Build sampled ballistic arc from A to B for viewport HUD & clearance checks
    n_s = max(3, int(arc_samples))
    arc_points = []
    if t_flight > 1e-6 and dz <= m["jump_height"] + 1e-6:
        for i in range(n_s):
            u = i / float(n_s - 1)
            t = u * t_flight
            z_t = az + vz0 * t - 0.5 * m["gravity"] * t * t
            arc_points.append([round(ax + dx * u, 4), round(ay + dy * u, 4), round(z_t, 4)])
    else:
        for i in range(n_s):
            u = i / float(n_s - 1)
            z_t = az + dz * u + 4.0 * u * (1.0 - u) * min(m["jump_height"], max(0.25, abs(dz) * 0.5))
            arc_points.append([round(ax + dx * u, 4), round(ay + dy * u, 4), round(z_t, 4)])

    # Check optional ceiling headroom clearance
    headroom_ok = True
    crouch_required = False
    if ceiling_z is not None:
        cz = float(ceiling_z)
        min_clear_standing = min(cz - az, cz - bz)
        if min_clear_standing < m["crouch_height"] - 1e-4:
            headroom_ok = False
        elif min_clear_standing < m["player_height"] - 1e-4:
            crouch_required = True
        jump_headroom_ok = (cz - actual_apex_z) >= (m["crouch_height"] - 1e-4)
    else:
        jump_headroom_ok = True

    # Classify verdict in priority order
    step_ok = (dz >= -m["step_height"] and dz <= m["step_height"] + 1e-4 and horiz <= max(1.2, 2.5 * m["player_radius"]))
    walk_slope_ok = slope_deg <= m["max_slope_deg"] + 1e-4
    # A short climb <= step_height is STEP_UP if slope exceeds max_slope_deg; otherwise WALKABLE if continuous/flat
    jump_ok = (dz <= m["jump_height"] + 1e-4) and (horiz <= max_reach_at_dz + 1e-4) and jump_headroom_ok
    mantle_ok = (
        dz > m["jump_height"]
        and dz <= m["mantle_height"] + 1e-4
        and horiz <= max(m["player_radius"] * 2.5, flat_reach * 0.65)
        and headroom_ok
    )

    if not headroom_ok:
        verdict = "UNREACHABLE"
    elif continuous_surface:
        if walk_slope_ok:
            verdict = "WALKABLE"
        elif 0.0 < dz <= m["step_height"] + 1e-4:
            verdict = "STEP_UP"
        elif jump_ok:
            verdict = "JUMPABLE"
        elif mantle_ok:
            verdict = "MANTLE"
        else:
            verdict = "TOO_STEEP"
    else:
        if abs(dz) <= 0.05 and horiz <= m["player_radius"] * 2.0:
            verdict = "WALKABLE"
        elif 0.0 < dz <= m["step_height"] + 1e-4 and horiz <= max(0.85, m["player_radius"] * 2.2):
            verdict = "STEP_UP"
        elif walk_slope_ok and horiz <= m["player_radius"] * 2.5 and abs(dz) <= m["step_height"]:
            verdict = "WALKABLE"
        elif jump_ok:
            verdict = "JUMPABLE"
        elif mantle_ok:
            verdict = "MANTLE"
        elif slope_deg > m["max_slope_deg"] and horiz > 1e-4 and dz > 0.0 and horiz <= flat_reach:
            verdict = "TOO_STEEP"
        else:
            verdict = "UNREACHABLE"

    return {
        "verdict": verdict,
        "reachable": verdict in ("WALKABLE", "STEP_UP", "JUMPABLE", "MANTLE"),
        "profile": m["profile"],
        "sprinting": bool(sprinting),
        "horizontal_m": round(horiz, 4),
        "vertical_m": round(dz, 4),
        "distance_3d_m": round(dist_3d, 4),
        "slope_deg": round(slope_deg, 2),
        "max_slope_deg": round(m["max_slope_deg"], 2),
        "max_jump_reach_m": round(max_reach_at_dz, 4),
        "apex_z_m": round(actual_apex_z, 4),
        "headroom_ok": bool(headroom_ok),
        "crouch_required": bool(crouch_required),
        "jump_headroom_ok": bool(jump_headroom_ok),
        "arc_points": arc_points,
        "metrics": m,
    }
