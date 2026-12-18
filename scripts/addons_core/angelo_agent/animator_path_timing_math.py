# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 30-preset easing, shape-locked path re-timing, even speed, 3D Bezier handle projection,
physical m/s speed analysis, and travel-direction orientation math (no bpy, no numpy)."""

import math

from . import animator_tools_math as tmath
from .animator_path_ease_math import (  # noqa: F401
    EASE_CHANNEL_SCOPES, EASE_PRESET_IDS, EASE_PRESET_SPECS, FACE_TRAVEL_BACKUP_PROP,
    LEGACY_FACE_TRAVEL_BACKUP_PROP, OVERSHOOT_MODES, OVERSHOOT_PRESETS, TRAVEL_FORWARD_AXES, TRAVEL_UP_AXES,
    _AXIS_VECTORS, _EXPO_BASE, _EXPO_SPAN, _RAW_EASE_SPECS, _bounce_out, _clamp01, eval_cubic_bezier_y_at_x,
    eval_ease, validate_axis_pair, validate_custom_bezier,
)
from .animator_path_travel_math import (  # noqa: F401
    _build_orthonormal_travel_frame, _least_aligned_axis, _local_axis_basis, _mat3_inv, _mat3_mul, _mat3_transpose,
    _rot_axis_angle_mat3, compute_travel_orientations, compute_travel_orientations_detailed,
    project_bezier_handle_world, world_delta_to_local_3d,
)


# --- Physical Velocity (m/s), Color Mapping & Viewport Label Selection ---

def velocity_rgba(speed, s_min, s_max, alpha=0.94, *, s_avg=None):
    """Map physical speed into Angelo's velocity ramp (slow=teal -> mid=amber -> fast=coral)."""
    teal = (0.18, 0.80, 0.78, float(alpha))
    amber = (0.96, 0.72, 0.22, float(alpha))
    coral = (0.96, 0.34, 0.30, float(alpha))
    span = float(s_max) - float(s_min)
    ref = float(s_avg) if s_avg is not None else max(abs(float(s_max)), abs(float(s_min)))
    is_uniform = span <= max(1e-6, ref * 0.015)
    u = 0.5 if is_uniform else _clamp01((float(speed) - float(s_min)) / span)
    if u <= 0.5:
        t = u * 2.0
        return tuple(teal[c] + (amber[c] - teal[c]) * t for c in range(4))
    t = (u - 0.5) * 2.0
    return tuple(amber[c] + (coral[c] - amber[c]) * t for c in range(4))


def compute_frame_speeds_mps(samples, fps=24.0, unit_scale=1.0):
    """Compute physical speed in m/s for ``[(frame, (x, y, z)), ...]`` respecting scene ``unit_scale``."""
    items = [(float(f), (float(p[0]), float(p[1]), float(p[2]))) for f, p in (samples or ())]
    n = len(items)
    fps_val = max(1e-3, float(fps or 24.0))
    scale_m = max(1e-9, float(unit_scale if unit_scale is not None else 1.0))
    if n == 0:
        return {
            "speeds_mps": [], "segment_speeds_mps": [],
            "min_mps": 0.0, "max_mps": 0.0, "avg_mps": 0.0, "peak_frame": None,
            "total_distance_m": 0.0, "fps": round(fps_val, 3), "unit_scale": scale_m,
        }
    if n == 1:
        f0 = int(round(items[0][0]))
        return {
            "speeds_mps": [(f0, 0.0)], "segment_speeds_mps": [],
            "min_mps": 0.0, "max_mps": 0.0, "avg_mps": 0.0, "peak_frame": f0,
            "total_distance_m": 0.0, "fps": round(fps_val, 3), "unit_scale": scale_m,
        }

    seg_speeds = []
    total_dist_m = 0.0
    total_df = 0.0
    for i in range(n - 1):
        df = max(1e-6, abs(items[i + 1][0] - items[i][0]))
        dist_m = tmath._v_len(tmath._v_sub(items[i + 1][1], items[i][1])) * scale_m
        total_dist_m += dist_m
        total_df += df
        seg_speeds.append(dist_m * fps_val / df)

    frame_speeds = []
    for i in range(n):
        if i == 0:
            spd = seg_speeds[0]
        elif i == n - 1:
            spd = seg_speeds[-1]
        else:
            df = max(1e-6, abs(items[i + 1][0] - items[i - 1][0]))
            dist_m = tmath._v_len(tmath._v_sub(items[i + 1][1], items[i - 1][1])) * scale_m
            spd = dist_m * fps_val / df
        frame_speeds.append((int(round(items[i][0])), round(float(spd), 4)))

    vals = [s for _f, s in frame_speeds]
    peak_i = max(range(n), key=lambda idx: frame_speeds[idx][1])
    mean_traveled = (total_dist_m * fps_val / total_df) if total_df > 1e-6 else 0.0
    return {
        "speeds_mps": frame_speeds,
        "segment_speeds_mps": [round(float(s), 4) for s in seg_speeds],
        "min_mps": round(min(vals), 4),
        "max_mps": round(max(vals), 4),
        "avg_mps": round(float(mean_traveled), 4),
        "peak_frame": frame_speeds[peak_i][0],
        "total_distance_m": round(float(total_dist_m), 4),
        "fps": round(fps_val, 3),
        "unit_scale": scale_m,
    }


def select_speed_label_indices(samples, speeds_mps, knot_frames=(), max_labels=14, *, preserve_priority=False):
    """Pick a bounded subset of sample indices to annotate with ``m/s`` and frame badges.

    When ``preserve_priority=True``, returns indices in visual priority order (endpoints -> peak -> knots -> strides)
    so 2D overlap suppression always retains peak speed and endpoints first.
    """
    n = len(samples or ())
    if n == 0:
        return []
    cap = max(2, int(max_labels))
    kset = {int(f) for f in (knot_frames or ())}
    spd_by_frame = {int(f): float(s) for f, s in (speeds_mps or ())}

    chosen = []
    seen = set()

    def _add(idx):
        if 0 <= idx < n and idx not in seen and len(chosen) < cap:
            seen.add(idx)
            chosen.append(idx)

    # Always prioritize endpoints and the peak-speed frame.
    peak_i = max(range(n), key=lambda i: spd_by_frame.get(int(samples[i][0]), 0.0))
    _add(peak_i)
    _add(0)
    _add(n - 1)

    # Next prioritize keyframe knots evenly if there are many.
    knot_indices = [i for i in range(n) if int(samples[i][0]) in kset and i not in seen]
    if len(knot_indices) <= (cap - len(chosen)):
        for i in knot_indices:
            _add(i)
    elif knot_indices:
        rem = cap - len(chosen)
        for k in range(rem):
            pick = knot_indices[int(round(k * (len(knot_indices) - 1) / max(1, rem - 1)))]
            _add(pick)

    # Fill sparse intervals with evenly spaced stride markers when few knots exist.
    if len(chosen) < min(6, cap) and n > 4:
        target = min(6, cap)
        for k in range(target):
            idx = int(round(k * (n - 1) / max(1, target - 1)))
            _add(idx)

    return chosen if preserve_priority else sorted(chosen)


def speed_uniformity_cv(positions):
    """Return coefficient of variation (std / mean) of per-step speeds (0.0 = perfectly uniform speed)."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in (positions or ())]
    if len(pts) < 3:
        return 0.0
    steps = [tmath._v_len(tmath._v_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1)]
    mean = sum(steps) / len(steps)
    if mean < 1e-9:
        return 0.0
    var = sum((s - mean) ** 2 for s in steps) / len(steps)
    return math.sqrt(var) / mean


# --- Shape-Locked Arc-Length Path Re-Timing, Deviation Measurement & Even Speed ---

def _resolve_segments(n, segment_indices=None):
    if n < 2:
        return []
    if not segment_indices:
        return [(0, n - 1)]
    bounds = sorted({0, n - 1} | {int(i) for i in segment_indices if 0 <= int(i) < n})
    return [(bounds[k], bounds[k + 1]) for k in range(len(bounds) - 1) if bounds[k + 1] > bounds[k]]


def _sample_polyline_indexed(pts, arcs, distance):
    """O(log N) arc-length lookup returning ``(pos, unit_tangent, frac_index)`` without copying ``pts``."""
    n = len(pts)
    if n == 0:
        return (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0.0
    if n == 1:
        return pts[0], (0.0, 1.0, 0.0), 0.0
    total = arcs[-1]
    if total < 1e-9:
        return pts[0], (0.0, 1.0, 0.0), 0.0
    d = max(0.0, min(total, float(distance)))
    if d <= 0.0:
        return pts[0], tmath._v_norm(tmath._v_sub(pts[1], pts[0]), fallback=(0.0, 1.0, 0.0)), 0.0
    if d >= total:
        return pts[-1], tmath._v_norm(tmath._v_sub(pts[-1], pts[-2]), fallback=(0.0, 1.0, 0.0)), float(n - 1)
    lo, hi = 0, n - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if arcs[mid] <= d:
            lo = mid
        else:
            hi = mid
    seg_len = arcs[hi] - arcs[lo]
    t = ((d - arcs[lo]) / seg_len) if seg_len > 1e-9 else 0.0
    a, b = pts[lo], pts[hi]
    pos = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)
    tan = tmath._v_norm((b[0] - a[0], b[1] - a[1], b[2] - a[2]), fallback=(0.0, 1.0, 0.0))
    return pos, tan, float(lo) + t


def retime_positions_along_path_detailed(
    positions,
    preset_id="CUBIC_IN_OUT",
    *,
    segment_indices=None,
    custom_bezier=None,
    overshoot_mode="CLAMP",
    out_count=None,
    sub_steps=1,
):
    """Redistribute positions along a 3D polyline using ``preset_id`` with O(N log N) arc-length lookup.

    Supports dense supersampled input ``positions`` (``sub_steps >= 1``) mapped onto ``out_count`` integer frames,
    plus explicit ``overshoot_mode`` (``CLAMP`` or ``EXTEND_TANGENT``) and exact overshoot/source-index telemetry.
    """
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in (positions or ())]
    n_src = len(pts)
    sub = max(1, int(sub_steps))
    n_out = int(out_count) if out_count is not None else ((n_src - 1) // sub + 1 if n_src > 0 else 0)
    if n_src == 0 or n_out == 0:
        return {
            "positions": [], "source_u": [], "overshoot_clamped": False,
            "clamped_samples": 0, "overshoot_extrapolated": False,
        }
    if n_src == 1 or n_out == 1:
        return {
            "positions": [pts[0]] * n_out, "source_u": [0.0] * n_out, "overshoot_clamped": False,
            "clamped_samples": 0, "overshoot_extrapolated": False,
        }
    if custom_bezier is not None:
        validate_custom_bezier(custom_bezier)
    omode = str(overshoot_mode or "CLAMP").upper()
    if omode not in OVERSHOOT_MODES:
        raise ValueError(f"Unsupported overshoot_mode: {overshoot_mode!r}")

    out = [pts[min(n_src - 1, i * sub)] for i in range(n_out)]
    src_u = [float(min(n_src - 1, i * sub)) for i in range(n_out)]
    clamped_samples = 0
    extrapolated = False

    for f0, f1 in _resolve_segments(n_out, segment_indices):
        s0 = min(n_src - 1, f0 * sub)
        s1 = min(n_src - 1, f1 * sub)
        seg_pts = pts[s0:s1 + 1]
        arcs = tmath.polyline_arc_lengths(seg_pts)
        total = arcs[-1]
        if total < 1e-9:
            continue
        # Unit start/end tangents for optional tangent extrapolation on Back/Elastic curves.
        start_tan = (0.0, 1.0, 0.0)
        for k in range(len(seg_pts) - 1):
            d = tmath._v_sub(seg_pts[k + 1], seg_pts[k])
            if tmath._v_len(d) > 1e-9:
                start_tan = tmath._v_norm(d)
                break
        end_tan = start_tan
        for k in range(len(seg_pts) - 1, 0, -1):
            d = tmath._v_sub(seg_pts[k], seg_pts[k - 1])
            if tmath._v_len(d) > 1e-9:
                end_tan = tmath._v_norm(d)
                break

        span = float(f1 - f0)
        for idx in range(f0, f1 + 1):
            t = (idx - f0) / span
            raw_eased = eval_ease(preset_id, t, custom_bezier=custom_bezier)
            if raw_eased < -1e-7 or raw_eased > 1.0 + 1e-7:
                if omode == "EXTEND_TANGENT":
                    extrapolated = True
                    if raw_eased < 0.0:
                        out[idx] = tmath._v_add(seg_pts[0], tmath._v_scale(start_tan, total * raw_eased))
                        src_u[idx] = float(s0)
                    else:
                        out[idx] = tmath._v_add(seg_pts[-1], tmath._v_scale(end_tan, total * (raw_eased - 1.0)))
                        src_u[idx] = float(s1)
                    continue
                clamped_samples += 1
                eased = _clamp01(raw_eased)
            else:
                eased = _clamp01(raw_eased)
            new_pos, _tan, local_u = _sample_polyline_indexed(seg_pts, arcs, total * eased)
            out[idx] = new_pos
            src_u[idx] = float(s0) + local_u

    return {
        "positions": out,
        "source_u": src_u,
        "overshoot_clamped": clamped_samples > 0,
        "clamped_samples": clamped_samples,
        "overshoot_extrapolated": extrapolated,
    }


def retime_positions_along_path(
    positions, preset_id="CUBIC_IN_OUT", *, segment_indices=None, custom_bezier=None, overshoot_mode="CLAMP",
):
    """Redistribute frame positions along the exact 3D polyline using ``preset_id``."""
    return retime_positions_along_path_detailed(
        positions,
        preset_id=preset_id,
        segment_indices=segment_indices,
        custom_bezier=custom_bezier,
        overshoot_mode=overshoot_mode,
    )["positions"]


def compute_even_speed_positions(positions, *, segment_indices=None):
    """Resample ``positions`` at constant arc-length speed along the exact 3D trajectory."""
    return retime_positions_along_path(positions, preset_id="LINEAR", segment_indices=segment_indices)


def _point_to_segment_dist(p, a, b):
    ab = tmath._v_sub(b, a)
    ab2 = tmath._v_dot(ab, ab)
    if ab2 <= 1e-18:
        return tmath._v_len(tmath._v_sub(p, a))
    t = _clamp01(tmath._v_dot(tmath._v_sub(p, a), ab) / ab2)
    proj = (a[0] + ab[0] * t, a[1] + ab[1] * t, a[2] + ab[2] * t)
    return tmath._v_len(tmath._v_sub(p, proj))


def _one_way_polyline_dev(query_pts, ref_pts):
    if not query_pts or not ref_pts:
        return 0.0
    if len(ref_pts) == 1:
        return max(tmath._v_len(tmath._v_sub(p, ref_pts[0])) for p in query_pts)
    worst = 0.0
    for p in query_pts:
        best = float("inf")
        for i in range(len(ref_pts) - 1):
            d = _point_to_segment_dist(p, ref_pts[i], ref_pts[i + 1])
            if d < best:
                best = d
        if best > worst:
            worst = best
    return worst


def measure_two_way_path_deviation_m(source_pts, result_pts, *, unit_scale=1.0):
    """Measure symmetric Hausdorff polyline deviation (meters) between ``source_pts`` and ``result_pts``."""
    src = [(float(p[0]), float(p[1]), float(p[2])) for p in (source_pts or ())]
    dst = [(float(p[0]), float(p[1]), float(p[2])) for p in (result_pts or ())]
    if len(src) < 2 or len(dst) < 2:
        return 0.0
    # Bound work on huge clips by downsampling query points while keeping endpoints.
    def _cap_pts(seq, cap=180):
        if len(seq) <= cap:
            return seq
        return [seq[int(round(i * (len(seq) - 1) / (cap - 1)))] for i in range(cap)]

    s_q, d_q = _cap_pts(src), _cap_pts(dst)
    dev_bu = max(_one_way_polyline_dev(d_q, s_q), _one_way_polyline_dev(s_q, d_q))
    return float(dev_bu) * max(1e-9, float(unit_scale or 1.0))
