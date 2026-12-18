# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python geometry & transform math for Angelo Animator Pack v3.0.0 tools (no bpy, no numpy).

Covers:
- Smoothstep boundary falloff weights (Temp Pivot, Global Offset, World-Space Xform holds)
- 4x4 homogeneous rigid-transform helpers for Temporary Pivot composition
- Arc-length curve resampling & parallel-transport / Z-up heading frames for Animation Repathing
- Bilateral bone name pairing (English + Japanese MMD) & mirror animation cycle half-phase indexing
- Persistent Selection Set JSON normalization & validation
- Velocity-based spacing color ramp for Camera-Space / 3D Motion Arcs
"""

import json
import math
import re

SELECTION_SETS_PROP = "angelo_selection_sets_v1"
REPATH_META_PROP = "angelo_repath_v1"
TEMP_PIVOT_PREFIX = "Angelo_TempPivot_"
REPATH_CURVE_PREFIX = "Angelo_Repath_"

# Extended bilateral bone pairing covering Blender (.L/.R), Mixamo/Unreal (Left/Right),
# camelCase, prefix (L_/R_), and Japanese MMD (左/右) naming conventions.
_MIRROR_PATTERNS = (
    (re.compile(r"([._\- ])L(\.\d+)?$"), r"\1R\2"),
    (re.compile(r"([._\- ])R(\.\d+)?$"), r"\1L\2"),
    (re.compile(r"([._\- ])l(\.\d+)?$"), r"\1r\2"),
    (re.compile(r"([._\- ])r(\.\d+)?$"), r"\1l\2"),
    (re.compile(r"^L([._\-])"), r"R\1"),
    (re.compile(r"^R([._\-])"), r"L\1"),
    (re.compile(r"^l([._\-])"), r"r\1"),
    (re.compile(r"^r([._\-])"), r"l\1"),
    (re.compile(r"^Left([A-Z_\-. ]|$)"), r"Right\1"),
    (re.compile(r"^Right([A-Z_\-. ]|$)"), r"Left\1"),
    (re.compile(r"^left([a-zA-Z_\-. ]|$)"), r"right\1"),
    (re.compile(r"^right([a-zA-Z_\-. ]|$)"), r"left\1"),
    (re.compile(r"([._\- ])Left([._\- ]|$)"), r"\1Right\2"),
    (re.compile(r"([._\- ])Right([._\- ]|$)"), r"\1Left\2"),
    (re.compile(r"([._\- ])left([._\- ]|$)"), r"\1right\2"),
    (re.compile(r"([._\- ])right([._\- ]|$)"), r"\1left\2"),
)


def mirror_bone_name_extended(name):
    """Return mirrored left<->right bone counterpart (English + Japanese MMD), or ``name`` for center bones."""
    raw = str(name or "")
    if "左" in raw:
        return raw.replace("左", "右", 1)
    if "右" in raw:
        return raw.replace("右", "左", 1)
    for pat, repl in _MIRROR_PATTERNS:
        out, count = pat.subn(repl, raw, count=1)
        if count:
            return out
    return raw


def bone_side(name):
    """Return ``'L'``, ``'R'``, or ``'C'`` for a bone name."""
    raw = str(name or "")
    if "左" in raw:
        return "L"
    if "右" in raw:
        return "R"
    mir = mirror_bone_name_extended(raw)
    if mir == raw:
        return "C"
    low = raw.lower()
    if any(tok in low for tok in ("left", ".l", "_l", "-l", " l")) or low.startswith(("l_", "l.", "l-")):
        return "L"
    if any(tok in low for tok in ("right", ".r", "_r", "-r", " r")) or low.startswith(("r_", "r.", "r-")):
        return "R"
    return "C"


def range_falloff_weight(frame, frame_start, frame_end, falloff_frames=0):
    """Smoothstep C1 window weight in [0, 1] across ``[frame_start, frame_end]`` with symmetric boundary feather."""
    f = float(frame)
    fs = float(frame_start)
    fe = float(frame_end)
    if f < fs or f > fe:
        return 0.0
    ff = max(0.0, float(falloff_frames))
    if ff <= 1e-6 or fe <= fs:
        return 1.0
    half_span = 0.5 * (fe - fs)
    eff = min(ff, half_span) if half_span > 1e-6 else ff
    w = 1.0
    if f - fs < eff:
        t = max(0.0, min(1.0, (f - fs) / max(eff, 1e-6)))
        w = min(w, t * t * (3.0 - 2.0 * t))
    if fe - f < eff:
        t = max(0.0, min(1.0, (fe - f) / max(eff, 1e-6)))
        w = min(w, t * t * (3.0 - 2.0 * t))
    return w


def mirror_frame_source(frame, frame_start, frame_end, cycle_half_offset=False):
    """Map target frame to source frame when mirroring an animation range (supports half-cycle walk/run flip)."""
    f = int(frame)
    fs = int(frame_start)
    fe = int(frame_end)
    if not cycle_half_offset or fe <= fs:
        return f
    span = fe - fs
    half = span // 2
    return fs + ((f - fs + half) % span)


# --- Pure 3D vector & rigid 3x3 / 4x4 helpers (no numpy/mathutils) ---

def _v_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _v_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _v_len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _v_norm(a, fallback=(0.0, 1.0, 0.0)):
    ln = _v_len(a)
    if ln < 1e-9:
        return fallback
    inv = 1.0 / ln
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def _euler_xyz_to_mat3(rx, ry, rz):
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    return (
        (cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz),
        (cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz),
        (-sy, sx * cy, cx * cy),
    )


def _mat3_mul_vec(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def apply_pivot_delta_point(point_xyz, pivot_xyz, delta_loc_xyz=(0.0, 0.0, 0.0), delta_rot_deg=(0.0, 0.0, 0.0)):
    """Rotate & translate ``point_xyz`` rigidly around ``pivot_xyz`` (pure host-testable formula)."""
    p = (float(point_xyz[0]), float(point_xyz[1]), float(point_xyz[2]))
    piv = (float(pivot_xyz[0]), float(pivot_xyz[1]), float(pivot_xyz[2]))
    dloc = (float(delta_loc_xyz[0]), float(delta_loc_xyz[1]), float(delta_loc_xyz[2]))
    r = _euler_xyz_to_mat3(
        math.radians(float(delta_rot_deg[0])),
        math.radians(float(delta_rot_deg[1])),
        math.radians(float(delta_rot_deg[2])),
    )
    rel = _v_sub(p, piv)
    rotated = _mat3_mul_vec(r, rel)
    return _v_add(_v_add(piv, rotated), dloc)


# --- Arc-length curve resampling & Animation Repathing math ---

def polyline_arc_lengths(points):
    """Compute cumulative arc lengths along 3D polyline ``points``."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in (points or ())]
    if not pts:
        return []
    lengths = [0.0]
    total = 0.0
    for i in range(1, len(pts)):
        total += _v_len(_v_sub(pts[i], pts[i - 1]))
        lengths.append(total)
    return lengths


def sample_polyline_at_distance(points, arc_lengths, distance):
    """Evaluate 3D position and unit forward tangent along ``points`` at arc-length ``distance`` (O(log N))."""
    n = len(points) if points is not None else 0
    if n == 0:
        return (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    if n == 1:
        p0 = points[0]
        return (float(p0[0]), float(p0[1]), float(p0[2])), (0.0, 1.0, 0.0)
    total = float(arc_lengths[-1])
    if total < 1e-9:
        p0 = points[0]
        return (float(p0[0]), float(p0[1]), float(p0[2])), (0.0, 1.0, 0.0)

    d = max(0.0, min(total, float(distance)))
    lo, hi = 0, n - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if arc_lengths[mid] <= d:
            lo = mid
        else:
            hi = mid
    p_lo = points[lo]
    p_hi = points[hi]
    a = (float(p_lo[0]), float(p_lo[1]), float(p_lo[2]))
    b = (float(p_hi[0]), float(p_hi[1]), float(p_hi[2]))
    seg_len = float(arc_lengths[hi]) - float(arc_lengths[lo])
    t = ((d - float(arc_lengths[lo])) / seg_len) if seg_len > 1e-9 else 0.0
    pos = _v_add(_v_scale(a, 1.0 - t), _v_scale(b, t))
    tangent = _v_norm(_v_sub(b, a), fallback=(0.0, 1.0, 0.0))
    return pos, tangent


def fit_control_knots(points, knot_count=6):
    """Down-sample a dense 3D trajectory into ``knot_count`` arc-length-spaced curve control points."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in (points or ())]
    if not pts:
        return []
    if len(pts) <= 2:
        return list(pts)
    k = max(2, min(int(knot_count), len(pts)))
    arcs = polyline_arc_lengths(pts)
    total = arcs[-1]
    if total < 1e-9:
        return [pts[0], (pts[0][0], pts[0][1] + 0.5, pts[0][2])]
    knots = []
    for i in range(k):
        dist = total * (i / (k - 1))
        pos, _tan = sample_polyline_at_distance(pts, arcs, dist)
        knots.append(pos)
    return knots


def build_path_frame(tangent, world_up=(0.0, 0.0, 1.0), prev_right=None):
    """Build right-handed orthonormal frame ``(right, forward, up)`` along path ``tangent``."""
    fwd = _v_norm(tangent, fallback=(0.0, 1.0, 0.0))
    up_ref = _v_norm(world_up, fallback=(0.0, 0.0, 1.0))
    right = _v_cross(fwd, up_ref)
    if _v_len(right) < 1e-5:
        if prev_right is not None:
            right = _v_norm(_v_sub(prev_right, _v_scale(fwd, _v_dot(prev_right, fwd))), fallback=(1.0, 0.0, 0.0))
        else:
            right = _v_norm(_v_cross(fwd, (1.0, 0.0, 0.0)), fallback=(1.0, 0.0, 0.0))
    else:
        right = _v_norm(right, fallback=(1.0, 0.0, 0.0))
        if prev_right is not None and _v_dot(right, prev_right) < 0.0:
            right = _v_scale(right, -1.0)
    up = _v_norm(_v_cross(right, fwd), fallback=up_ref)
    return right, fwd, up


def compute_repath_frames(orig_positions, new_curve_points, *, preserve_speed=True, bank_strength=0.0):
    """Compute repathed world positions, heading yaw deltas, and turn bank angles for each frame.

    Preserves lateral sway and vertical bounce measured relative to the original smoothed path
    so character strides remain grounded and natural when redirected along any curved 3D spline.
    """
    orig = [(float(p[0]), float(p[1]), float(p[2])) for p in (orig_positions or ())]
    curve = [(float(p[0]), float(p[1]), float(p[2])) for p in (new_curve_points or ())]
    n = len(orig)
    if n == 0 or len(curve) < 2:
        return []

    # Build smoothed planar baseline of original motion so bob/sway stays relative to the baseline.
    baseline = []
    for i in range(n):
        w0 = max(0, i - 2)
        w1 = min(n - 1, i + 2)
        cnt = w1 - w0 + 1
        bx = sum(orig[j][0] for j in range(w0, w1 + 1)) / cnt
        by = sum(orig[j][1] for j in range(w0, w1 + 1)) / cnt
        bz = orig[0][2] + (orig[-1][2] - orig[0][2]) * (i / max(1, n - 1))
        baseline.append((bx, by, bz))

    orig_arcs = polyline_arc_lengths(baseline)
    orig_total = orig_arcs[-1]
    curve_arcs = polyline_arc_lengths(curve)
    curve_total = curve_arcs[-1]

    results = []
    prev_orig_right = None
    prev_new_right = None
    prev_new_fwd = None
    for i in range(n):
        # Original frame tangent along smoothed baseline
        if i == 0:
            o_tan = _v_sub(baseline[min(1, n - 1)], baseline[0])
        elif i == n - 1:
            o_tan = _v_sub(baseline[-1], baseline[max(0, n - 2)])
        else:
            o_tan = _v_sub(baseline[i + 1], baseline[i - 1])
        if _v_len(o_tan) < 1e-6:
            o_tan = _v_sub(orig[-1], orig[0])
        o_right, o_fwd, o_up = build_path_frame(o_tan, prev_right=prev_orig_right)
        prev_orig_right = o_right

        # Decompose original point's local offset (lateral sway, forward surge, vertical bounce)
        rel = _v_sub(orig[i], baseline[i])
        lat = _v_dot(rel, o_right)
        surge = _v_dot(rel, o_fwd)
        vert = _v_dot(rel, o_up)

        # Arc-length mapping along the target curve
        if preserve_speed and orig_total > 1e-6:
            dist = min(curve_total, orig_arcs[i])
        elif orig_total > 1e-6:
            dist = curve_total * (orig_arcs[i] / orig_total)
        else:
            dist = curve_total * (i / max(1, n - 1))

        c_pos, c_tan = sample_polyline_at_distance(curve, curve_arcs, dist)
        n_right, n_fwd, n_up = build_path_frame(c_tan, prev_right=prev_new_right)
        prev_new_right = n_right

        # Signed yaw delta from original heading to new curve heading
        orig_yaw = math.atan2(o_fwd[1], o_fwd[0])
        new_yaw = math.atan2(n_fwd[1], n_fwd[0])
        yaw_delta = new_yaw - orig_yaw
        while yaw_delta > math.pi:
            yaw_delta -= 2.0 * math.pi
        while yaw_delta < -math.pi:
            yaw_delta += 2.0 * math.pi

        # Curvature-driven bank angle (roll into turn)
        bank_rad = 0.0
        if prev_new_fwd is not None and abs(float(bank_strength)) > 1e-6:
            turn_cross = _v_cross(prev_new_fwd, n_fwd)
            signed_turn = _v_dot(turn_cross, n_up)
            bank_rad = max(-0.55, min(0.55, signed_turn * float(bank_strength) * 6.0))
        prev_new_fwd = n_fwd

        world_pos = _v_add(
            c_pos,
            _v_add(_v_scale(n_right, lat), _v_add(_v_scale(n_fwd, surge), _v_scale(n_up, vert))),
        )
        results.append({
            "orig_pos": orig[i],
            "orig_base": baseline[i],
            "orig_frame": (o_right, o_fwd, o_up),
            "new_pos": world_pos,
            "new_base": c_pos,
            "new_frame": (n_right, n_fwd, n_up),
            "yaw_delta": yaw_delta,
            "bank_rad": bank_rad,
        })
    return results


# --- Selection Sets JSON serialization ---

def parse_selection_sets(raw):
    """Parse persisted selection sets JSON string into a clean ``{name: {"bones": [...], "color": str}}`` dict."""
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return {}
    sets = data.get("sets") if isinstance(data, dict) else None
    if not isinstance(sets, dict):
        return {}
    out = {}
    for raw_name, entry in sets.items():
        name = str(raw_name or "").strip()[:48]
        if not name or not isinstance(entry, dict):
            continue
        bones = []
        seen = set()
        for b in entry.get("bones") or ():
            bn = str(b or "").strip()
            if bn and bn not in seen:
                seen.add(bn)
                bones.append(bn)
        color = str(entry.get("color") or "BLUE").upper()
        if color not in ("BLUE", "TEAL", "AMBER", "CORAL", "VIOLET", "GREEN"):
            color = "BLUE"
        out[name] = {"bones": bones, "color": color}
    return out


def serialize_selection_sets(sets_dict):
    """Serialize selection sets mapping deterministically for ``armature.data[SELECTION_SETS_PROP]``."""
    clean = parse_selection_sets({"version": 1, "sets": sets_dict})
    return json.dumps({"version": 1, "sets": clean}, sort_keys=True, separators=(",", ":"))


# --- Velocity-based Motion Arc Spacing Color Ramp ---

def spacing_velocity_colors(positions):
    """Return per-segment normalized speed in [0, 1] and RGBA tuple (slow=teal -> mid=amber -> fast=coral)."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in (positions or ())]
    if len(pts) < 2:
        return []
    speeds = [_v_len(_v_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1)]
    s_min = min(speeds)
    s_max = max(speeds)
    s_avg = sum(speeds) / len(speeds)
    is_uniform = (s_max - s_min) <= max(1e-6, s_avg * 0.015)
    span = max(s_max - s_min, 1e-6)
    teal = (0.18, 0.80, 0.78, 0.94)
    amber = (0.96, 0.72, 0.22, 0.95)
    coral = (0.96, 0.34, 0.30, 0.98)
    out = []
    for spd in speeds:
        u = 0.5 if is_uniform else max(0.0, min(1.0, (spd - s_min) / span))
        if u <= 0.5:
            t = u * 2.0
            col = tuple(teal[c] + (amber[c] - teal[c]) * t for c in range(4))
        else:
            t = (u - 0.5) * 2.0
            col = tuple(amber[c] + (coral[c] - amber[c]) * t for c in range(4))
        out.append((u, col))
    return out
