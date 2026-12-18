# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python keyframe & F-curve slider math for Angelo Animator Pack (no bpy, no numpy).

Implements all 17 Animbot/Animo-grade keyframe manipulation sliders plus chain-aware
overlapping action stagger, Bezier tangent easing, Euler continuity unwrapping, and
quaternion normalization/sign-continuity.
"""

import heapq
import math

SLIDER_MODES = (
    "TWEEN",
    "BLEND_NEIGHBOR",
    "BLEND_DEFAULT",
    "BLEND_EASE",
    "PUSH_PULL",
    "SCALE_LEFT",
    "SCALE_RIGHT",
    "SCALE_AVERAGE",
    "SCALE_DEFAULT",
    "CONNECT_NEIGHBOR",
    "BLEND_INFINITY",
    "SMOOTH_HARSH",
    "SIMPLIFY_BAKE",
    "TIME_OFFSET",
    "TIME_OFFSET_STAGGER",
    "WAVE_NOISE",
    "EASE_TANGENTS",
)

# Short two- or three-letter badges used on the compact docked Graph/Timeline slider bar.
SLIDER_BADGES = {
    "TWEEN": "TW",
    "BLEND_NEIGHBOR": "BN",
    "BLEND_DEFAULT": "BD",
    "BLEND_EASE": "BE",
    "PUSH_PULL": "PP",
    "SCALE_LEFT": "SL",
    "SCALE_RIGHT": "SR",
    "SCALE_AVERAGE": "SA",
    "SCALE_DEFAULT": "SD",
    "CONNECT_NEIGHBOR": "CN",
    "BLEND_INFINITY": "BI",
    "SMOOTH_HARSH": "SH",
    "SIMPLIFY_BAKE": "SB",
    "TIME_OFFSET": "TO",
    "TIME_OFFSET_STAGGER": "STG",
    "WAVE_NOISE": "WN",
    "EASE_TANGENTS": "ET",
}


def default_channel_value(data_path, array_index=0):
    """Return canonical rest/default scalar value for an animation RNA data_path."""
    dp = str(data_path or "")
    idx = int(array_index)
    if dp.endswith("scale") or dp.endswith(".scale"):
        return 1.0
    if dp.endswith("rotation_quaternion") or dp.endswith(".rotation_quaternion"):
        return 1.0 if idx == 0 else 0.0
    if dp.endswith("rotation_axis_angle") or dp.endswith(".rotation_axis_angle"):
        return 1.0 if idx == 2 else 0.0
    return 0.0


def _lerp(a, b, t):
    return float(a) + (float(b) - float(a)) * float(t)


def _clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def _smoothstep(t):
    u = _clamp(t, 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


def _eval_piecewise_linear(points, frame):
    """Evaluate (frame, value) polyline at ``frame`` with linear extrapolation at ends."""
    if not points:
        return 0.0
    if len(points) == 1:
        return float(points[0][1])
    x = float(frame)
    if x <= points[0][0]:
        dx = points[1][0] - points[0][0]
        if abs(dx) < 1e-9:
            return float(points[0][1])
        slope = (points[1][1] - points[0][1]) / dx
        return float(points[0][1]) + slope * (x - points[0][0])
    if x >= points[-1][0]:
        dx = points[-1][0] - points[-2][0]
        if abs(dx) < 1e-9:
            return float(points[-1][1])
        slope = (points[-1][1] - points[-2][1]) / dx
        return float(points[-1][1]) + slope * (x - points[-1][0])
    lo, hi = 0, len(points) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if points[mid][0] <= x:
            lo = mid
        else:
            hi = mid
    x0, y0 = points[lo]
    x1, y1 = points[hi]
    if abs(x1 - x0) < 1e-9:
        return float(y0)
    t = (x - x0) / (x1 - x0)
    return _lerp(y0, y1, t)


def _hash_noise_1d(x, seed=0):
    """Deterministic value-noise in [-1, 1] with smooth cubic interpolation."""
    xi = math.floor(x)
    xf = x - xi
    u = xf * xf * (3.0 - 2.0 * xf)

    def _h(n):
        v = math.sin(float(n) * 127.1 + float(seed) * 311.7) * 43758.5453123
        return (v - math.floor(v)) * 2.0 - 1.0

    return _lerp(_h(xi), _h(xi + 1), u)


def _contiguous_segments(indices):
    """Split sorted index list into contiguous [start_idx, end_idx] runs."""
    if not indices:
        return []
    ordered = sorted(set(int(i) for i in indices))
    segs = []
    start = prev = ordered[0]
    for idx in ordered[1:]:
        if idx == prev + 1:
            prev = idx
        else:
            segs.append((start, prev))
            start = prev = idx
    segs.append((start, prev))
    return segs


def _decimate_indices(points, selected_indices, error_threshold):
    """Return sorted indices to KEEP after value-deviation decimation on ``selected_indices``."""
    n = len(points)
    if n < 3 or len(selected_indices) < 3:
        return list(range(n))
    sel_set = set(selected_indices)
    segs = _contiguous_segments(selected_indices)
    keep = set(range(n))
    for s0, s1 in segs:
        if s1 - s0 < 2:
            continue
        seg_pts = [(float(points[i][0]), float(points[i][1])) for i in range(s0, s1 + 1)]
        m = len(seg_pts)
        left = {i: i - 1 for i in range(1, m)}
        right = {i: i + 1 for i in range(m - 1)}
        alive = [True] * m

        def _dev(li, mi, ri):
            (x0, y0), (x1, y1), (x2, y2) = seg_pts[li], seg_pts[mi], seg_pts[ri]
            if abs(x2 - x0) < 1e-9:
                return abs(y1 - y0)
            return abs(y1 - (y0 + (y2 - y0) * (x1 - x0) / (x2 - x0)))

        heap = [(_dev(i - 1, i, i + 1), i, i - 1, i + 1) for i in range(1, m - 1)]
        heapq.heapify(heap)
        while heap:
            cost, idx, before, after = heapq.heappop(heap)
            if not alive[idx] or left[idx] != before or right[idx] != after:
                continue
            if cost > error_threshold:
                break
            alive[idx] = False
            right[before], left[after] = after, before
            for nb in (before, after):
                if 0 < nb < m - 1 and alive[nb]:
                    heapq.heappush(heap, (_dev(left[nb], nb, right[nb]), nb, left[nb], right[nb]))
        for local_i, is_alive in enumerate(alive):
            if not is_alive and (s0 + local_i) in sel_set:
                keep.discard(s0 + local_i)
    return sorted(keep)


def apply_slider_to_keyframes(
    keyframes,
    selected_indices,
    mode,
    factor,
    *,
    default_value=0.0,
    overshoot=True,
    frequency=0.25,
    amplitude=None,
    seed=0,
    max_time_shift=12.0,
    step_frames=1,
    stagger_shift=None,
    eval_fn=None,
):
    """Apply a slider operation to sorted ``keyframes`` (list of ``(frame, value)`` pairs).

    Returns a dict:
        ``{"keyframes": [(frame, value), ...], "changed": int, "handle_ease": float | None}``

    Notes:
    - ``factor`` is nominally in ``[-1.0, 1.0]`` (and up to ``[-2.0, 2.0]`` when ``overshoot=True``).
    - Preserves non-selected keyframes untouched except when ``SIMPLIFY_BAKE`` inserts baked frames inside a segment.
    - Pure Python (no ``bpy`` / ``numpy``); deterministic and host-tested.
    """
    if mode not in SLIDER_MODES:
        raise ValueError(f"Unsupported slider mode: {mode!r}")
    pts = [(float(f), float(v)) for f, v in (keyframes or ())]
    n = len(pts)
    if n == 0:
        return {"keyframes": [], "changed": 0, "handle_ease": None}

    lim = 2.0 if overshoot else 1.0
    fac = _clamp(float(factor), -lim, lim)
    sel = sorted(set(int(i) for i in (selected_indices or ()) if 0 <= int(i) < n))
    if not sel:
        return {"keyframes": list(pts), "changed": 0, "handle_ease": None}

    if mode == "EASE_TANGENTS":
        # Handled directly on Bezier handles by the Blender layer; values stay intact.
        return {"keyframes": list(pts), "changed": len(sel), "handle_ease": fac}

    if mode == "SIMPLIFY_BAKE":
        if fac < -1e-6:
            # Decimate redundant interior keys; scale threshold from curve value span.
            ys = [pts[i][1] for i in sel]
            span = max(max(ys) - min(ys), 1e-3)
            err = span * (abs(fac) ** 1.6) * 0.25
            kept_idx = _decimate_indices(pts, sel, err)
            new_pts = [pts[i] for i in kept_idx]
            return {"keyframes": new_pts, "changed": n - len(new_pts), "handle_ease": None, "kept_indices": kept_idx}
        if fac > 1e-6:
            # Bake / densify integer frames across selected span(s), evaluating real curve when eval_fn is provided.
            step = max(1, int(round(step_frames)))
            segs = _contiguous_segments(sel)
            by_frame = {round(f, 4): (f, v) for f, v in pts}
            added_frames = []
            for s0, s1 in segs:
                f0 = int(math.ceil(pts[s0][0]))
                f1 = int(math.floor(pts[s1][0]))
                for fr in range(f0, f1 + 1, step):
                    key = round(float(fr), 4)
                    if key not in by_frame:
                        val = float(eval_fn(float(fr))) if callable(eval_fn) else _eval_piecewise_linear(pts, float(fr))
                        by_frame[key] = (float(fr), val)
                        added_frames.append((float(fr), val))
            new_pts = sorted(by_frame.values(), key=lambda pair: pair[0])
            return {"keyframes": new_pts, "changed": len(added_frames), "handle_ease": None, "added_frames": added_frames}
        return {"keyframes": list(pts), "changed": 0, "handle_ease": None}

    out = list(pts)
    segs = _contiguous_segments(sel)
    changed = 0

    if mode == "TIME_OFFSET_STAGGER":
        shift = float(stagger_shift) if stagger_shift is not None else fac * float(max_time_shift)
        for i in sel:
            f_i, v_i = pts[i]
            new_v = _eval_piecewise_linear(pts, f_i - shift)
            if abs(new_v - v_i) > 1e-9:
                changed += 1
            out[i] = (f_i, new_v)
        return {"keyframes": out, "changed": changed, "handle_ease": None}

    if mode == "TIME_OFFSET":
        shift = fac * float(max_time_shift)
        for i in sel:
            f_i, v_i = pts[i]
            new_v = _eval_piecewise_linear(pts, f_i - shift)
            if abs(new_v - v_i) > 1e-9:
                changed += 1
            out[i] = (f_i, new_v)
        return {"keyframes": out, "changed": changed, "handle_ease": None}

    if mode == "WAVE_NOISE":
        ys = [pts[i][1] for i in sel]
        auto_amp = max((max(ys) - min(ys)) * 0.12, 0.05)
        amp = float(amplitude) if (amplitude is not None and amplitude > 0.0) else auto_amp
        freq = max(1e-4, float(frequency))
        for i in sel:
            f_i, v_i = pts[i]
            if fac < 0.0:
                delta = math.sin(f_i * freq * 2.0 * math.pi + float(seed)) * amp * abs(fac)
            else:
                delta = _hash_noise_1d(f_i * freq, seed=seed) * amp * fac
            new_v = v_i + delta
            if abs(new_v - v_i) > 1e-9:
                changed += 1
            out[i] = (f_i, new_v)
        return {"keyframes": out, "changed": changed, "handle_ease": None}

    for s0, s1 in segs:
        left_i = max(0, s0 - 1)
        right_i = min(n - 1, s1 + 1)
        f_left, v_left = pts[left_i]
        f_right, v_right = pts[right_i]
        seg_vals = [pts[i][1] for i in range(s0, s1 + 1)]
        seg_avg = sum(seg_vals) / max(1, len(seg_vals))

        if mode == "SMOOTH_HARSH":
            # Multi-pass weighted filter for negative factor (smooth) or unsharp mask for positive (harsh).
            strength = abs(fac)
            smoothed = [pts[i][1] for i in range(n)]
            passes = max(1, int(math.ceil(strength * 3.0)))
            alpha = _clamp(strength / passes, 0.0, 1.0)
            for _ in range(passes):
                nxt = list(smoothed)
                for i in range(s0, s1 + 1):
                    p2 = smoothed[max(0, i - 2)]
                    p1 = smoothed[max(0, i - 1)]
                    c0 = smoothed[i]
                    n1 = smoothed[min(n - 1, i + 1)]
                    n2 = smoothed[min(n - 1, i + 2)]
                    avg5 = (p2 + 2.0 * p1 + 3.0 * c0 + 2.0 * n1 + n2) / 9.0
                    if fac < 0.0:
                        nxt[i] = _lerp(c0, avg5, alpha)
                    else:
                        # Unsharp mask: exaggerate deviation from local smooth baseline.
                        nxt[i] = c0 + (c0 - avg5) * (alpha * 1.5)
                smoothed = nxt
            for i in range(s0, s1 + 1):
                if abs(smoothed[i] - pts[i][1]) > 1e-9:
                    changed += 1
                out[i] = (pts[i][0], smoothed[i])
            continue

        if mode == "CONNECT_NEIGHBOR":
            # Rigid vertical shift of the segment so its boundary connects toward left (<0) or right (>0) neighbor.
            if fac < 0.0:
                delta = (v_left - pts[s0][1]) * abs(fac)
            else:
                delta = (v_right - pts[s1][1]) * fac
            for i in range(s0, s1 + 1):
                new_v = pts[i][1] + delta
                if abs(new_v - pts[i][1]) > 1e-9:
                    changed += 1
                out[i] = (pts[i][0], new_v)
            continue

        for i in range(s0, s1 + 1):
            f_i, v_i = pts[i]
            span_f = max(f_right - f_left, 1e-6)
            u = _clamp((f_i - f_left) / span_f, 0.0, 1.0)
            linear_v = _lerp(v_left, v_right, u)
            new_v = v_i

            if mode == "TWEEN":
                # Classic Animbot/Maya Tween: factor in [-1, 1] maps 0 -> midpoint (0.5), -1 -> left, +1 -> right.
                t = 0.5 + 0.5 * fac
                new_v = _lerp(v_left, v_right, t)
            elif mode == "BLEND_NEIGHBOR":
                if fac < 0.0:
                    new_v = _lerp(v_i, v_left, abs(fac))
                else:
                    new_v = _lerp(v_i, v_right, fac)
            elif mode == "BLEND_DEFAULT":
                new_v = _lerp(v_i, float(default_value), fac)
            elif mode == "BLEND_EASE":
                # Negative factor favors ease-in (stay near left longer); positive favors ease-out (reach right faster).
                if fac < 0.0:
                    eased_u = u * u * u
                    target_v = _lerp(v_left, v_right, eased_u)
                    new_v = _lerp(v_i, target_v, abs(fac))
                else:
                    inv = 1.0 - u
                    eased_u = 1.0 - inv * inv * inv
                    target_v = _lerp(v_left, v_right, eased_u)
                    new_v = _lerp(v_i, target_v, fac)
            elif mode == "PUSH_PULL":
                # Positive pushes away from linear neighbor line (exaggerate); negative pulls toward it (relax).
                new_v = linear_v + (v_i - linear_v) * (1.0 + fac)
            elif mode == "SCALE_LEFT":
                new_v = v_left + (v_i - v_left) * (1.0 + fac)
            elif mode == "SCALE_RIGHT":
                new_v = v_right + (v_i - v_right) * (1.0 + fac)
            elif mode == "SCALE_AVERAGE":
                new_v = seg_avg + (v_i - seg_avg) * (1.0 + fac)
            elif mode == "SCALE_DEFAULT":
                d0 = float(default_value)
                new_v = d0 + (v_i - d0) * (1.0 + fac)
            elif mode == "BLEND_INFINITY":
                # Extrapolate incoming slope (< 0) or outgoing slope (> 0) beyond the selected segment.
                if fac < 0.0:
                    pre_i = max(0, left_i - 1)
                    dx = pts[left_i][0] - pts[pre_i][0]
                    slope = ((pts[left_i][1] - pts[pre_i][1]) / dx) if abs(dx) > 1e-9 else 0.0
                    extrap = v_left + slope * (f_i - f_left)
                    new_v = _lerp(v_i, extrap, abs(fac))
                else:
                    post_i = min(n - 1, right_i + 1)
                    dx = pts[post_i][0] - pts[right_i][0]
                    slope = ((pts[post_i][1] - pts[right_i][1]) / dx) if abs(dx) > 1e-9 else 0.0
                    extrap = v_right + slope * (f_i - f_right)
                    new_v = _lerp(v_i, extrap, fac)

            if abs(new_v - v_i) > 1e-9:
                changed += 1
            out[i] = (f_i, new_v)

    return {"keyframes": out, "changed": changed, "handle_ease": None}


def order_bone_chain_for_stagger(bone_names, parent_map):
    """Order ``bone_names`` root-to-tip by hierarchy depth for natural overlapping-action stagger.

    Preserves input order as tiebreaker for sibling branches or independent controls.
    """
    names = list(bone_names or ())
    pmap = dict(parent_map or {})
    index_of = {name: i for i, name in enumerate(names)}

    def _depth(name):
        seen = set()
        d = 0
        cur = pmap.get(name)
        while cur and cur not in seen:
            seen.add(cur)
            d += 1
            cur = pmap.get(cur)
        return d

    return sorted(names, key=lambda bn: (_depth(bn), index_of[bn]))


def unwrap_euler_sequence(values):
    """Unwrap 2*pi discontinuities on a sequence of Euler radian values."""
    vals = [float(v) for v in (values or ())]
    if len(vals) < 2:
        return vals
    out = [vals[0]]
    prev = vals[0]
    for cur in vals[1:]:
        v = cur
        while v - prev > math.pi:
            v -= 2.0 * math.pi
        while v - prev < -math.pi:
            v += 2.0 * math.pi
        out.append(v)
        prev = v
    return out


def normalize_quaternion_sequence(quats):
    """Normalize and sign-align a sequence of (w, x, y, z) quaternions for shortest-arc continuity."""
    out = []
    prev = None
    for q in (quats or ()):
        w, x, y, z = float(q[0]), float(q[1]), float(q[2]), float(q[3])
        mag = math.sqrt(w * w + x * x + y * y + z * z)
        if mag < 1e-12:
            w, x, y, z = 1.0, 0.0, 0.0, 0.0
        else:
            inv = 1.0 / mag
            w, x, y, z = w * inv, x * inv, y * inv, z * inv
        if prev is not None and (w * prev[0] + x * prev[1] + y * prev[2] + z * prev[3]) < 0.0:
            w, x, y, z = -w, -x, -y, -z
        cur = (w, x, y, z)
        out.append(cur)
        prev = cur
    return out
