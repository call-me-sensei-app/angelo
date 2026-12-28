# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/NumPy Vehicle & Mechanical Kinematics: Ackermann, Subframe Wheel Spin, Gear Phase & Catenary."""

from __future__ import annotations

import math
import re

_BLENDER_DUP_RE = re.compile(r"\.\d{3,}$")
_STEER_WHEEL_RE = re.compile(r"(steer(?:ing)?[_\-\s]*wheel|flywheel)", re.I)
_WHEEL_RE = re.compile(r"(wheel|tire|tyre|rim)", re.I)
_CHASSIS_RE = re.compile(r"(chassis|body|hull|frame|cab|car)", re.I)
_CALIPER_RE = re.compile(r"(caliper|brake|disc|knuckle|hub)", re.I)
_FRONT_RE = re.compile(r"(^|[_\-\s])(f|fl|fr|front)([_\-\s]|$)", re.I)
_REAR_RE = re.compile(r"(^|[_\-\s])(rl|rr|rear|back)([_\-\s]|$)", re.I)
_LEFT_RE = re.compile(r"(^|[_\-\s])(l|fl|rl|left)([_\-\s]|$)", re.I)
_RIGHT_RE = re.compile(r"(^|[_\-\s])(r|fr|rr|right)([_\-\s]|$)", re.I)


def detect_vehicle_roles(part_descriptors):
    """Classify vehicle mesh descriptors ``[{name, center, dims}]`` into chassis, wheels & calipers with confidence."""
    roles = {}
    wheels = []
    chassis = None
    chassis_explicit = False
    best_vol = -1.0

    for desc in sorted(part_descriptors, key=lambda d: d["name"]):
        nm = desc["name"]
        clean_nm = _BLENDER_DUP_RE.sub("", str(nm or "").strip())
        dx, dy, dz = [float(v) for v in desc["dims"]]
        vol = dx * dy * dz
        if _CALIPER_RE.search(clean_nm):
            roles[f"caliper_{nm}"] = {"obj": nm, "role": "CALIPER", "conf": 0.9, "reason": "name_caliper"}
            continue
        is_steer_interior = bool(_STEER_WHEEL_RE.search(clean_nm))
        is_wheel_name = bool(_WHEEL_RE.search(clean_nm)) and not is_steer_interior
        # Wheel shape heuristic: roughly circular in Y-Z (or X-Z), thinner along axle
        aspect = max(dy, dz) / max(min(dy, dz), 1e-4)
        is_wheel_shape = (aspect < 1.25) and (dx < 0.85 * max(dy, dz))
        if is_wheel_name or (is_wheel_shape and not is_steer_interior and not _CHASSIS_RE.search(clean_nm)):
            wheels.append({
                "obj": nm,
                "clean_name": clean_nm,
                "center": [float(c) for c in desc["center"]],
                "radius_m": round(0.5 * max(dy, dz), 5),
                "conf": 0.95 if is_wheel_name else 0.65,
                "reason": "name_wheel" if is_wheel_name else "cylindrical_bounds",
            })
        elif _CHASSIS_RE.search(clean_nm):
            if not chassis_explicit or vol > best_vol:
                chassis = {"obj": nm, "role": "CHASSIS", "conf": 0.95, "reason": "name_chassis"}
                chassis_explicit = True
                best_vol = vol
        elif not chassis_explicit and (chassis is None or vol > best_vol):
            chassis = {"obj": nm, "role": "CHASSIS", "conf": 0.72, "reason": "largest_volume"}
            best_vol = vol

    if chassis:
        roles["chassis"] = chassis

    if wheels:
        # Sort wheels front-to-back (+Y forward default in Blender) and left-to-right (-X left, +X right)
        ys = [w["center"][1] for w in wheels]
        xs = [w["center"][0] for w in wheels]
        y_mid = 0.5 * (min(ys) + max(ys))
        x_mid = 0.5 * (min(xs) + max(xs))
        for idx, w in enumerate(wheels):
            cn = w.pop("clean_name", w["obj"])
            if _FRONT_RE.search(cn):
                fb = "F"
            elif _REAR_RE.search(cn):
                fb = "R"
            else:
                fb = "F" if w["center"][1] >= y_mid else "R"
            if _LEFT_RE.search(cn) and not _RIGHT_RE.search(cn):
                lr = "L"
            elif _RIGHT_RE.search(cn) and not _LEFT_RE.search(cn):
                lr = "R"
            else:
                lr = "L" if w["center"][0] <= x_mid else "R"
            key = f"wheel_{fb}{lr}"
            if key in roles:
                key = f"wheel_{fb}{lr}_{idx}"
            roles[key] = {**w, "role": f"WHEEL_{fb}{lr}", "steerable": fb == "F"}

    # Compute wheelbase L and track T
    front_ws = [r for k, r in roles.items() if k.startswith("wheel_F")]
    rear_ws = [r for k, r in roles.items() if k.startswith("wheel_R")]
    wheelbase_m = 2.6
    if front_ws and rear_ws:
        yf = sum(w["center"][1] for w in front_ws) / len(front_ws)
        yr = sum(w["center"][1] for w in rear_ws) / len(rear_ws)
        wheelbase_m = max(abs(yf - yr), 0.25)
    track_m = 1.6
    if len(front_ws) >= 2:
        xs_f = [w["center"][0] for w in front_ws]
        track_m = max(max(xs_f) - min(xs_f), 0.2)
    return {
        "roles": roles,
        "wheel_count": len(wheels),
        "wheelbase_m": round(wheelbase_m, 4),
        "track_m": round(track_m, 4),
    }


def ackermann_angles_rad(steer_center_rad: float, wheelbase_m: float, track_m: float, *, max_steer_deg: float = 35.0):
    """Exact Ackermann inner/outer wheel steering angles from bicycle center steering angle.

    ``steer_center_rad > 0`` turns left (CCW around +Z): left wheel is inner, right wheel is outer.
    Returns ``(left_rad, right_rad, ackermann_err_deg)``.
    """
    lim = math.radians(max(1.0, float(max_steer_deg)))
    delta = max(-lim, min(lim, float(steer_center_rad)))
    if abs(delta) < 1e-6:
        return 0.0, 0.0, 0.0
    L = max(float(wheelbase_m), 0.1)
    T = max(float(track_m), 0.05)
    R = L / math.tan(abs(delta))
    # Prevent singular inner radius when R <= T/2
    r_in = max(R - 0.5 * T, 0.15 * L)
    r_out = R + 0.5 * T
    d_in = min(lim, math.atan(L / r_in))
    d_out = min(lim, math.atan(L / r_out))
    # Theoretical exact cot(d_out) - cot(d_in) == T / L
    err = abs((1.0 / math.tan(d_out) - 1.0 / math.tan(d_in)) - (T / L))
    err_deg = math.degrees(math.atan(err))
    if delta > 0.0:
        return d_in, d_out, round(err_deg, 4)
    return -d_out, -d_in, round(err_deg, 4)


def integrate_wheel_spin_subframe(contact_positions, forward_vectors, radius_m: float):
    """Subframe-integrated signed wheel spin angle ``theta[k]`` (exact in turns and reverse)."""
    r = max(float(radius_m), 1e-4)
    n = len(contact_positions)
    if n == 0:
        return []
    angles = [0.0]
    for i in range(1, n):
        c0 = contact_positions[i - 1]
        c1 = contact_positions[i]
        fwd = forward_vectors[i]
        fn = math.sqrt(fwd[0] * fwd[0] + fwd[1] * fwd[1] + fwd[2] * fwd[2]) or 1.0
        ds = ((c1[0] - c0[0]) * fwd[0] + (c1[1] - c0[1]) * fwd[1] + (c1[2] - c0[2]) * fwd[2]) / fn
        angles.append(angles[-1] + ds / r)
    return angles


def involute_gear_phase_rad(z1: int, z2: int, center_angle_rad: float = 0.0):
    """Exact involute meshing gear ratio & phase offset with tooth 0 on local +X.

    ``theta2 = ratio * theta1 + phi`` where ``ratio = -z1 / z2`` and
    ``phi = (1 + z1/z2) * alpha + pi + pi / z2`` so a valley midpoint of gear 2
    always aligns with tooth 0 of gear 1 at contact angle ``alpha + pi`` for both even and odd ``z2``.
    """
    n1 = max(4, int(z1))
    n2 = max(4, int(z2))
    ratio = -float(n1) / float(n2)
    alpha = float(center_angle_rad)
    phi = (1.0 + float(n1) / float(n2)) * alpha + math.pi + (math.pi / float(n2))
    # Normalize phi into (-pi, pi]
    phi = math.atan2(math.sin(phi), math.cos(phi))
    return {"ratio": round(ratio, 6), "phase_rad": round(phi, 6), "z1": n1, "z2": n2}


def catenary_cable_points(p0, p1, slack_m: float = 0.25, samples: int = 24):
    """Compute realistic gravity-sagging 3D catenary/parabolic cable polyline between ``p0`` and ``p1``."""
    a = [float(c) for c in p0]
    b = [float(c) for c in p1]
    n = max(4, int(samples))
    sag = max(0.0, float(slack_m))
    pts = []
    for k in range(n):
        t = k / float(n - 1)
        x = a[0] + t * (b[0] - a[0])
        y = a[1] + t * (b[1] - a[1])
        # Smooth hyperbolic-like sag profile 4*t*(1-t) peaking at midpoint
        z = a[2] + t * (b[2] - a[2]) - 4.0 * sag * t * (1.0 - t)
        pts.append((round(x, 6), round(y, 6), round(z, 6)))
    return pts


__all__ = (
    "ackermann_angles_rad",
    "catenary_cable_points",
    "detect_vehicle_roles",
    "integrate_wheel_spin_subframe",
    "involute_gear_phase_rad",
)
