# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 30-preset easing curves, custom cubic Bezier solver, and path-timing constants (no bpy, no numpy)."""

import math
from types import MappingProxyType

from . import animator_tools_math as tmath

FACE_TRAVEL_BACKUP_PROP = "_angelo_face_travel_backup_v2"
LEGACY_FACE_TRAVEL_BACKUP_PROP = "angelo_face_travel_backup_v1"

TRAVEL_FORWARD_AXES = ("+Y", "-Y", "+X", "-X", "+Z", "-Z")
TRAVEL_UP_AXES = ("+Z", "+Y", "+X", "-Z", "-Y", "-X")
EASE_CHANNEL_SCOPES = ("LOCATION", "ROTATION", "SCALE", "TRANSFORMS", "ALL")
OVERSHOOT_MODES = ("CLAMP", "EXTEND_TANGENT")

_AXIS_VECTORS = MappingProxyType({
    "+X": (1.0, 0.0, 0.0),
    "-X": (-1.0, 0.0, 0.0),
    "+Y": (0.0, 1.0, 0.0),
    "-Y": (0.0, -1.0, 0.0),
    "+Z": (0.0, 0.0, 1.0),
    "-Z": (0.0, 0.0, -1.0),
})

# 30 canonical easing presets covering Linear, Sine, Quad, Cubic, Quart, Quint, Expo, Circ,
# Back, Bounce, Elastic, and Gravity Arc (fast launch -> midpoint apex hang -> fast landing).
# Each entry maps: (preset_id, category, blender_interpolation, blender_easing, bezier_tuple_or_None).
# Note: GRAVITY_ARC Bezier (1/3, 0.9, 2/3, 0.1) matches 0.5 + 0.5*(0.85*(2u-1)^3 + 0.15*(2u-1))
# to floating-point precision (~1e-15).
_RAW_EASE_SPECS = (
    ("LINEAR", "BASIC", "LINEAR", "AUTO", (0.0, 0.0, 1.0, 1.0)),
    ("SINE_IN", "SMOOTH", "SINE", "EASE_IN", (0.12, 0.0, 0.39, 0.0)),
    ("SINE_OUT", "SMOOTH", "SINE", "EASE_OUT", (0.61, 1.0, 0.88, 1.0)),
    ("SINE_IN_OUT", "SMOOTH", "SINE", "EASE_IN_OUT", (0.37, 0.0, 0.63, 1.0)),
    ("QUAD_IN", "SMOOTH", "QUAD", "EASE_IN", (0.11, 0.0, 0.50, 0.0)),
    ("QUAD_OUT", "SMOOTH", "QUAD", "EASE_OUT", (0.50, 1.0, 0.89, 1.0)),
    ("QUAD_IN_OUT", "SMOOTH", "QUAD", "EASE_IN_OUT", (0.45, 0.0, 0.55, 1.0)),
    ("CUBIC_IN", "SMOOTH", "CUBIC", "EASE_IN", (0.32, 0.0, 0.67, 0.0)),
    ("CUBIC_OUT", "SMOOTH", "CUBIC", "EASE_OUT", (0.33, 1.0, 0.68, 1.0)),
    ("CUBIC_IN_OUT", "SMOOTH", "CUBIC", "EASE_IN_OUT", (0.65, 0.0, 0.35, 1.0)),
    ("QUART_IN", "SNAPPY", "QUART", "EASE_IN", (0.50, 0.0, 0.75, 0.0)),
    ("QUART_OUT", "SNAPPY", "QUART", "EASE_OUT", (0.25, 1.0, 0.50, 1.0)),
    ("QUART_IN_OUT", "SNAPPY", "QUART", "EASE_IN_OUT", (0.76, 0.0, 0.24, 1.0)),
    ("QUINT_IN", "SNAPPY", "QUINT", "EASE_IN", (0.64, 0.0, 0.78, 0.0)),
    ("QUINT_OUT", "SNAPPY", "QUINT", "EASE_OUT", (0.22, 1.0, 0.36, 1.0)),
    ("QUINT_IN_OUT", "SNAPPY", "QUINT", "EASE_IN_OUT", (0.83, 0.0, 0.17, 1.0)),
    ("EXPO_IN", "SNAPPY", "EXPO", "EASE_IN", (0.70, 0.0, 0.84, 0.0)),
    ("EXPO_OUT", "SNAPPY", "EXPO", "EASE_OUT", (0.16, 1.0, 0.30, 1.0)),
    ("EXPO_IN_OUT", "SNAPPY", "EXPO", "EASE_IN_OUT", (0.87, 0.0, 0.13, 1.0)),
    ("CIRC_IN", "SNAPPY", "CIRC", "EASE_IN", (0.55, 0.0, 1.00, 0.45)),
    ("CIRC_OUT", "SNAPPY", "CIRC", "EASE_OUT", (0.00, 0.55, 0.45, 1.0)),
    ("CIRC_IN_OUT", "SNAPPY", "CIRC", "EASE_IN_OUT", (0.85, 0.0, 0.15, 1.0)),
    ("BACK_IN", "DYNAMIC", "BACK", "EASE_IN", (0.36, 0.0, 0.66, -0.56)),
    ("BACK_OUT", "DYNAMIC", "BACK", "EASE_OUT", (0.34, 1.56, 0.64, 1.0)),
    ("BACK_IN_OUT", "DYNAMIC", "BACK", "EASE_IN_OUT", (0.68, -0.60, 0.32, 1.60)),
    ("BOUNCE_IN", "DYNAMIC", "BOUNCE", "EASE_IN", None),
    ("BOUNCE_OUT", "DYNAMIC", "BOUNCE", "EASE_OUT", None),
    ("BOUNCE_IN_OUT", "DYNAMIC", "BOUNCE", "EASE_IN_OUT", None),
    ("ELASTIC_OUT", "DYNAMIC", "ELASTIC", "EASE_OUT", None),
    ("GRAVITY_ARC", "DYNAMIC", "BEZIER", "AUTO", (1.0 / 3.0, 0.9, 2.0 / 3.0, 0.1)),
)

EASE_PRESET_IDS = tuple(row[0] for row in _RAW_EASE_SPECS)
EASE_PRESET_SPECS = MappingProxyType({
    row[0]: MappingProxyType({
        "id": row[0],
        "category": row[1],
        "interpolation": row[2],
        "easing": row[3],
        "bezier": row[4],
    })
    for row in _RAW_EASE_SPECS
})
OVERSHOOT_PRESETS = frozenset({"BACK_IN", "BACK_OUT", "BACK_IN_OUT", "ELASTIC_OUT"})

_EXPO_BASE = 2.0 ** -10.0
_EXPO_SPAN = 1.0 - _EXPO_BASE


def _clamp01(v):
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return float(v)


def validate_custom_bezier(custom_bezier):
    """Validate 4-float cubic Bezier ``[x1, y1, x2, y2]`` with monotonic time ``x1, x2 in [0, 1]``."""
    if custom_bezier is None:
        return None
    if not isinstance(custom_bezier, (list, tuple)) or len(custom_bezier) != 4:
        raise ValueError("custom_bezier must contain exactly 4 finite numbers [x1, y1, x2, y2]")
    vals = []
    for v in custom_bezier:
        fv = float(v)
        if not math.isfinite(fv):
            raise ValueError("custom_bezier values must be finite numbers")
        vals.append(fv)
    x1, y1, x2, y2 = vals
    if not (0.0 <= x1 <= 1.0 and 0.0 <= x2 <= 1.0):
        raise ValueError(f"INVALID_BEZIER_TIME: custom_bezier x1 ({x1}) and x2 ({x2}) must be within [0.0, 1.0]")
    if abs(y1) > 4.0 or abs(y2) > 4.0:
        raise ValueError("custom_bezier y1 and y2 must be within [-4.0, 4.0]")
    return (x1, y1, x2, y2)


def validate_axis_pair(forward_axis, up_axis):
    """Validate non-collinear signed local ``(forward_axis, up_axis)`` pair."""
    fwd_k = str(forward_axis or "+Y").upper()
    up_k = str(up_axis or "+Z").upper()
    if fwd_k not in _AXIS_VECTORS:
        raise ValueError(f"Unsupported forward_axis: {forward_axis!r}")
    if up_k not in _AXIS_VECTORS:
        raise ValueError(f"Unsupported up_axis: {up_axis!r}")
    if abs(tmath._v_dot(_AXIS_VECTORS[fwd_k], _AXIS_VECTORS[up_k])) > 0.99:
        raise ValueError(
            f"COLLINEAR_AXES: forward_axis ({fwd_k}) and up_axis ({up_k}) cannot lie on the same axis"
        )
    return fwd_k, up_k


def _bounce_out(t):
    n1, d1 = 7.5625, 2.75
    if t < 1.0 / d1:
        return n1 * t * t
    if t < 2.0 / d1:
        t -= 1.5 / d1
        return n1 * t * t + 0.75
    if t < 2.5 / d1:
        t -= 2.25 / d1
        return n1 * t * t + 0.9375
    t -= 2.625 / d1
    return n1 * t * t + 0.984375


def eval_cubic_bezier_y_at_x(x1, y1, x2, y2, x):
    """Evaluate cubic Bezier (0,0)-(x1,y1)-(x2,y2)-(1,1) y(x) for x in [0, 1]."""
    bx1, by1, bx2, by2 = validate_custom_bezier((x1, y1, x2, y2))
    tx = _clamp01(x)
    if tx <= 0.0:
        return 0.0
    if tx >= 1.0:
        return 1.0

    def _sample_x(s):
        inv = 1.0 - s
        return 3.0 * inv * inv * s * bx1 + 3.0 * inv * s * s * bx2 + s * s * s

    def _sample_dx(s):
        inv = 1.0 - s
        return 3.0 * inv * inv * bx1 + 6.0 * inv * s * (bx2 - bx1) + 3.0 * s * s * (1.0 - bx2)

    def _sample_y(s):
        inv = 1.0 - s
        return 3.0 * inv * inv * s * by1 + 3.0 * inv * s * s * by2 + s * s * s

    s = tx
    for _ in range(8):
        err = _sample_x(s) - tx
        if abs(err) < 1e-7:
            return _sample_y(s)
        dx = _sample_dx(s)
        if abs(dx) < 1e-6:
            break
        nxt = s - err / dx
        if nxt < 0.0 or nxt > 1.0:
            break
        s = nxt

    lo, hi = 0.0, 1.0
    for _ in range(28):
        mid = 0.5 * (lo + hi)
        if _sample_x(mid) < tx:
            lo = mid
        else:
            hi = mid
    return _sample_y(0.5 * (lo + hi))


def eval_ease(preset_id, t, custom_bezier=None):
    """Evaluate a named easing preset (or 4-float ``custom_bezier``) at normalized time ``t`` in [0, 1]."""
    u = _clamp01(t)
    if custom_bezier is not None:
        bx1, by1, bx2, by2 = validate_custom_bezier(custom_bezier)
        return eval_cubic_bezier_y_at_x(bx1, by1, bx2, by2, u)

    pid = str(preset_id or "LINEAR").upper()
    if pid not in EASE_PRESET_SPECS:
        raise ValueError(f"Unsupported ease preset: {preset_id!r}")
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0

    if pid == "LINEAR":
        return u
    if pid == "SINE_IN":
        return 1.0 - math.cos(0.5 * math.pi * u)
    if pid == "SINE_OUT":
        return math.sin(0.5 * math.pi * u)
    if pid == "SINE_IN_OUT":
        return 0.5 * (1.0 - math.cos(math.pi * u))
    if pid == "QUAD_IN":
        return u * u
    if pid == "QUAD_OUT":
        return 1.0 - (1.0 - u) ** 2
    if pid == "QUAD_IN_OUT":
        return 2.0 * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 2) * 0.5
    if pid == "CUBIC_IN":
        return u ** 3
    if pid == "CUBIC_OUT":
        return 1.0 - (1.0 - u) ** 3
    if pid == "CUBIC_IN_OUT":
        return 4.0 * (u ** 3) if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 3) * 0.5
    if pid == "QUART_IN":
        return u ** 4
    if pid == "QUART_OUT":
        return 1.0 - (1.0 - u) ** 4
    if pid == "QUART_IN_OUT":
        return 8.0 * (u ** 4) if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 4) * 0.5
    if pid == "QUINT_IN":
        return u ** 5
    if pid == "QUINT_OUT":
        return 1.0 - (1.0 - u) ** 5
    if pid == "QUINT_IN_OUT":
        return 16.0 * (u ** 5) if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 5) * 0.5
    if pid == "EXPO_IN":
        return (2.0 ** (10.0 * u - 10.0) - _EXPO_BASE) / _EXPO_SPAN
    if pid == "EXPO_OUT":
        return (1.0 - 2.0 ** (-10.0 * u)) / _EXPO_SPAN
    if pid == "EXPO_IN_OUT":
        if u < 0.5:
            return ((2.0 ** (20.0 * u - 10.0) - _EXPO_BASE) / _EXPO_SPAN) * 0.5
        return 0.5 + ((1.0 - 2.0 ** (-20.0 * (u - 0.5))) / _EXPO_SPAN) * 0.5
    if pid == "CIRC_IN":
        return 1.0 - math.sqrt(max(0.0, 1.0 - u * u))
    if pid == "CIRC_OUT":
        return math.sqrt(max(0.0, 1.0 - (u - 1.0) ** 2))
    if pid == "CIRC_IN_OUT":
        if u < 0.5:
            return (1.0 - math.sqrt(max(0.0, 1.0 - (2.0 * u) ** 2))) * 0.5
        return (math.sqrt(max(0.0, 1.0 - (-2.0 * u + 2.0) ** 2)) + 1.0) * 0.5
    if pid == "BACK_IN":
        c1 = 1.70158
        c3 = c1 + 1.0
        return c3 * (u ** 3) - c1 * (u ** 2)
    if pid == "BACK_OUT":
        c1 = 1.70158
        c3 = c1 + 1.0
        return 1.0 + c3 * ((u - 1.0) ** 3) + c1 * ((u - 1.0) ** 2)
    if pid == "BACK_IN_OUT":
        c1 = 1.70158
        c2 = c1 * 1.525
        if u < 0.5:
            return (((2.0 * u) ** 2) * ((c2 + 1.0) * 2.0 * u - c2)) * 0.5
        return ((((2.0 * u - 2.0) ** 2) * ((c2 + 1.0) * (2.0 * u - 2.0) + c2)) + 2.0) * 0.5
    if pid == "BOUNCE_OUT":
        return _bounce_out(u)
    if pid == "BOUNCE_IN":
        return 1.0 - _bounce_out(1.0 - u)
    if pid == "BOUNCE_IN_OUT":
        if u < 0.5:
            return (1.0 - _bounce_out(1.0 - 2.0 * u)) * 0.5
        return (1.0 + _bounce_out(2.0 * u - 1.0)) * 0.5
    if pid == "ELASTIC_OUT":
        c4 = (2.0 * math.pi) / 3.0
        return (2.0 ** (-10.0 * u)) * math.sin((u * 10.0 - 0.75) * c4) + 1.0
    if pid == "GRAVITY_ARC":
        # Exact match to Bezier (1/3, 0.9, 2/3, 0.1): fast launch, slow midpoint hang, fast landing.
        centered = 2.0 * u - 1.0
        return _clamp01(0.5 + 0.5 * (0.85 * (centered ** 3) + 0.15 * centered))
    return u
