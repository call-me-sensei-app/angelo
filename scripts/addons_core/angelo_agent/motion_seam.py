# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An in-between's keys merged into a curve without changing how the curve plays outside the gap (doc/angelo/
ai_motion.rst, "In-between"; 2.2.0 ai-motion v6 review r5 MUST 4).

Inserting keys at the gap's ends and recalculating the curve moves automatic Bezier handles on the outer side of a seam,
so the person's animation just outside the gap changed. ``Exterior`` records each end's outer segment (the key before
the gap's first frame, the key after its last) and how the curve plays there, then puts the segments back:

* where the end already had a key, its outer handle and the neighbour's handle as they were;
* where it had none, the outer segment split exactly at the end (de Casteljau), so the inserted key and the
  neighbour's handle reproduce the original curve's shape there;

each touched handle made Free, so no later recalculation moves it. Beyond the curve's first and last keys it plays by
its extrapolation: Constant holds the end key's value; Linear runs on along a line whose slope Blender takes from the
end key's outer handle (a Bezier key) or from its neighbouring key (a Linear one). The merge can change that neighbour
(a gap that ends next to the last key) or the end key itself (a gap that starts before the first key), so each side's
slope is recorded from the stored coordinates as Blender reads them, and where the merged curve's differs, its end key
is made Bezier with its outer handle on the original line, long (``OUTER_REACH``) so a late timeline's float rounding
can't tilt it; a Linear first key also gets thirds handles toward its neighbour, so the segment it plays stays straight
(r6 MUST 1, r7 MUST 1). ``check`` then samples the outer segments, and each end and points beyond it, again and refuses
(ValueError) any change. A curve with an active modifier is refused (``refuse_modifiers``): its keys hold values the
modifier then changes, so evaluated values can't be written back as keys.
"""

import numpy as np
from mathutils import Vector

SAMPLES_PER_FRAME = 8
TOLERANCE = 1e-5
OPEN_REACH = 100.0   # Frames beyond each end sampled too (its extrapolation is a line: two points fix it).
OUTER_REACH = 100.0   # How far out a re-pinned end handle reaches: its direction is all Blender reads.


def refuse_modifiers(curve):
    if any(not m.mute for m in curve.modifiers):
        raise ValueError("%s[%d] has an F-Curve modifier, so the in-between's values can't be written as its keys; "
                         "apply or remove the modifier first" % (curve.data_path, curve.array_index))


def outward_slope(curve, keys, side):
    """How much the curve's extrapolation changes per frame going outward on ``side`` (-1: before its first key, 1:
    after its last), from the stored coordinates as Blender's ``fcurve_eval_keyframes_extrapolate`` reads them: 0 for
    Constant extrapolation or a Constant end key, a Linear end key's line to its neighbouring key, else the end key's
    outer handle."""
    if curve.extrapolation != 'LINEAR' or not keys:
        return 0.0
    key = keys[0] if side < 0 else keys[-1]
    if key.interpolation == 'CONSTANT':
        return 0.0
    if key.interpolation == 'LINEAR':
        if len(keys) < 2:
            return 0.0
        other = keys[1] if side < 0 else keys[-2]
        dx = other.co.x - key.co.x
        return 0.0 if dx == 0.0 else side * (other.co.y - key.co.y) / dx
    handle = key.handle_left if side < 0 else key.handle_right
    dx = key.co.x - handle.x
    return 0.0 if dx == 0.0 else side * (key.co.y - handle.y) / dx


def _bezier_split(p0, p1, p2, p3, x):
    """(left segment's second and third control points, the point) of the cubic split where its x is ``x``."""
    lo, hi = 0.0, 1.0
    for _ in range(60):   # A Bezier F-curve's x is monotonic on a segment (Blender keeps its handles so).
        t = (lo + hi) / 2.0
        q = ((1 - t) ** 3) * p0.x + 3 * ((1 - t) ** 2) * t * p1.x + 3 * (1 - t) * t * t * p2.x + t ** 3 * p3.x
        lo, hi = (t, hi) if q < x else (lo, t)
    t = (lo + hi) / 2.0
    a, b, c = p0.lerp(p1, t), p1.lerp(p2, t), p2.lerp(p3, t)
    d, e = a.lerp(b, t), b.lerp(c, t)
    return a, d, d.lerp(e, t), (b, e, c)


def _curve_times(curve):
    """(points, sorted_xs, order_or_None) via numpy ``foreach_get`` so dense curves need no O(N) Keyframe wrapping."""
    import numpy as np
    pts = curve.keyframe_points
    count = len(pts)
    if not count:
        return pts, np.empty(0), None
    co = np.empty(2 * count)
    pts.foreach_get("co", co)
    xs = co[0::2]
    order = np.argsort(xs, kind="stable") if np.any(np.diff(xs) < 0) else None
    return pts, (xs[order] if order is not None else xs), order


def _key_at(pts, xs, order, frame):
    """Last keyframe whose ``round(co.x, 4) == round(frame, 4)``, or None (O(log N))."""
    import numpy as np
    target = round(float(frame), 4)
    lo = int(np.searchsorted(xs, target - 1e-3, side="left"))
    hi = int(np.searchsorted(xs, target + 1e-3, side="right"))
    found = None
    for i in range(lo, hi):
        if round(float(xs[i]), 4) == target:
            found = pts[int(order[i]) if order is not None else i]
    return found


def _handles(points, order=None):
    """Both handles in time order. Bulk RNA reads keep long baked tails out of the Python key loop."""
    data = np.empty((2, len(points) * 2), dtype=np.float32)
    if len(points):
        points.foreach_get("handle_left", data[0])
        points.foreach_get("handle_right", data[1])
    rows = data.reshape(2, -1, 2).transpose(1, 0, 2)
    return rows if order is None else rows[order]


class Exterior:
    """A curve's playback outside ``[first, last]`` next to the gap, kept through the merge (see the module)."""

    def __init__(self, curve, first, last):
        import numpy as np
        self.curve, self.first, self.last = curve, first, last
        pts, xs, order = _curve_times(curve)
        count = len(xs)

        def pt(i):
            return pts[int(order[i]) if order is not None else i]
        self.ends = []   # (end frame, side, neighbour's frame, whether the end had a key, plan of handles)
        # (the curve's end frame after the merge, side, slope per frame outward): each side's extrapolation.
        self.tails = []
        if count:
            left_ends = [pt(0), pt(1)] if count >= 2 else [pt(0)]
            right_ends = [pt(count - 2), pt(count - 1)] if count >= 2 else [pt(count - 1)]
            self.tails.append((min(first, float(xs[0])), -1, outward_slope(curve, left_ends, -1)))
            self.tails.append((max(last, float(xs[-1])), 1, outward_slope(curve, right_ends, 1)))
        i_before = int(np.searchsorted(xs, first - 1e-6, side="left")) - 1
        i_after = int(np.searchsorted(xs, last + 1e-6, side="right"))
        # update() smooths across the F-Curve, including mixed Free/Auto keys left by older fills.
        # The immediate neighbours are owned by the split plans below. Farther keys have no new
        # neighbours, but smoothing can still move their handles. Save them by prefix/suffix.
        handles = _handles(pts, order)
        self.before = handles[:max(0, i_before)]
        self.after = handles[i_after + 1:]
        for end, side, n_idx in ((first, -1, i_before if i_before >= 0 else None),
                                 (last, 1, i_after if i_after < count else None)):
            if n_idx is None:   # Played by extrapolation outside: ``tails``.
                continue
            n = pt(n_idx)
            own = _key_at(pts, xs, order, end)
            across = None
            if own is None:
                a_idx = (int(np.searchsorted(xs, xs[n_idx], side="right")) if side < 0
                         else int(np.searchsorted(xs, xs[n_idx], side="left")) - 1)
                if 0 <= a_idx < count:
                    across = pt(a_idx)
            plan = self._plan(n, own, side, end, across)
            self.ends.append((end, side, n.co.x, own is not None, plan))
        self.samples = self._sample()

    def _plan(self, n, own, side, end, other):
        """The handles that keep the outer segment as it is now: {(frame, handle): point}. The neighbour's far handle
        too: an automatic handle pair is recalculated together, which would move the segment beyond it."""
        far = "handle_left" if side < 0 else "handle_right"
        plan = {(round(n.co.x, 4), far): Vector(getattr(n, far))}
        n_handle = "handle_right" if side < 0 else "handle_left"
        if own is not None:   # The end keeps its key: both handles of the outer segment as they are.
            own_handle = "handle_left" if side < 0 else "handle_right"
            plan[(round(n.co.x, 4), n_handle)] = Vector(getattr(n, n_handle))
            plan[(round(end, 4), own_handle)] = Vector(getattr(own, own_handle))
            return plan
        if other is None:
            return plan
        left, right = (n, other) if side < 0 else (other, n)
        if left.interpolation != 'BEZIER':
            return plan   # Linear or constant: a key at the end on the same curve keeps the segment; checked after.
        p0, p1 = Vector(left.co), Vector(left.handle_right)
        p2, p3 = Vector(right.handle_left), Vector(right.co)
        a, d, _, (_, e, c) = _bezier_split(p0, p1, p2, p3, end)
        if side < 0:   # Outer segment [n, end]: n's right handle and the end key's left handle.
            plan.update({(round(n.co.x, 4), "handle_right"): a, (round(end, 4), "handle_left"): d})
        else:          # Outer segment [end, n]: the end key's right handle and n's left handle.
            plan.update({(round(end, 4), "handle_right"): e, (round(n.co.x, 4), "handle_left"): c})
        return plan

    def _segments(self):
        out = []
        for end, side, neighbour, _, _ in self.ends:
            lo, hi = (neighbour, end) if side < 0 else (end, neighbour)
            out.append((lo, hi, side))
        return out

    def _sample(self):
        values = [(end + side * d, self.curve.evaluate(end + side * d), side) for end, side, _ in self.tails
                  for d in (0.0, 1.0, OPEN_REACH)]
        for lo, hi, side in self._segments():
            count = max(2, int((hi - lo) * SAMPLES_PER_FRAME))
            for i in range(count + 1):
                frame = lo + (hi - lo) * i / count
                if (frame < self.first or frame > self.last) or abs(frame - self.first) < 1e-9 or \
                        abs(frame - self.last) < 1e-9:
                    values.append((frame, self.curve.evaluate(frame), side))
        return values

    def shift_after(self, delta=0.0, sign=1.0):
        """Apply ``y -> sign * y + delta`` to the curve and recorded exterior state at and after ``last`` (whole
        ``2*pi`` turns on an Euler angle or negating all four quaternion channels together), keeping 3D exterior
        playback identical while keeping the right join continuous with the gap."""
        import numpy as np
        if delta == 0.0 and sign == 1.0:
            return
        for _, side, _, _, plan in self.ends:
            if side > 0:
                for key in list(plan):
                    point = plan[key]
                    plan[key] = Vector((point.x, sign * point.y + delta))
        self.tails = [(end, side, sign * slope if side > 0 else slope) for end, side, slope in self.tails]
        self.samples = [(f, sign * v + delta if side > 0 else v, side) for f, v, side in self.samples]
        self.after[:, :, 1] = sign * self.after[:, :, 1].astype(float) + delta
        pts = self.curve.keyframe_points
        count = len(pts)
        if not count:
            return
        co = np.empty(2 * count)
        pts.foreach_get("co", co)
        mask = co[0::2] > self.last + 1e-6
        if not np.any(mask):
            return
        for attr in ("co", "handle_left", "handle_right"):
            buf = co if attr == "co" else np.empty(2 * count)
            if attr != "co":
                pts.foreach_get(attr, buf)
            buf[1::2][mask] = sign * buf[1::2][mask] + delta
            pts.foreach_set(attr, buf)

    def _open_plan(self):
        """{(frame, handle): point} putting each end's Linear extrapolation back where the merge changed it (see the
        module); such end keys made Bezier. Nothing for Constant extrapolation or a Constant end key (they hold the
        end's value: checked)."""
        plan = {}
        if self.curve.extrapolation != 'LINEAR' or not self.tails:
            return plan
        pts, xs, order = _curve_times(self.curve)
        count = len(xs)
        if count < 2:
            return plan

        def pt(i):
            return pts[int(order[i]) if order is not None else i]
        for end, side, slope in self.tails:
            pair = [pt(0), pt(1)] if side < 0 else [pt(count - 2), pt(count - 1)]
            key, n = (pair[0], pair[1]) if side < 0 else (pair[1], pair[0])
            if abs(key.co.x - end) > 1e-4 or key.interpolation == 'CONSTANT':
                continue
            if abs(outward_slope(self.curve, pair, side) - slope) <= 1e-9 * max(1.0, abs(slope)):
                continue   # The merge left it: the person's key as it is.
            outer = "handle_left" if side < 0 else "handle_right"
            plan[(round(end, 4), outer)] = Vector((end + side * OUTER_REACH, key.co.y + slope * OUTER_REACH))
            if key.interpolation == 'LINEAR' and side < 0:   # It plays the segment to n: kept the same straight line.
                third = (Vector(n.co) - Vector(key.co)) / 3.0
                plan[(round(end, 4), "handle_right")] = Vector(key.co) + third
                plan[(round(n.co.x, 4), "handle_left")] = Vector(n.co) - third
            key.interpolation = 'BEZIER'
        return plan

    def restore(self):
        """The planned handles put back on the merged curve, each made Free (no recalculation moves it)."""
        plans = [plan for _, _, _, _, plan in self.ends] + [self._open_plan()]
        frames = {frame for plan in plans for frame, _ in plan}
        if not frames:
            return
        pts, xs, order = _curve_times(self.curve)
        keys = {f: _key_at(pts, xs, order, f) for f in frames}
        for end, _, _, _, _ in self.ends:
            # A mixed pair can realign its Free side on a later, unrelated fill. Keep the
            # freshly calculated inner tangent too, without coupling it to the outer one.
            key = keys.get(round(end, 4))
            if key is not None:
                key.handle_left_type = key.handle_right_type = 'FREE'
        for plan in plans:
            for (frame, handle), point in plan.items():
                key = keys.get(frame)
                if key is None:
                    continue
                setattr(key, handle + "_type", 'FREE')
                setattr(key, handle, point)
        self.curve.update()
        pts, xs, order = _curve_times(self.curve)
        keys = {f: _key_at(pts, xs, order, f) for f in frames}
        for plan in plans:   # Set once more: the update may correct a handle it had just been given.
            for (frame, handle), point in plan.items():
                key = keys.get(frame)
                if key is not None:
                    setattr(key, handle, point)
        for key, left, right in self._drifted(pts, order):
            key.handle_left_type = key.handle_right_type = 'FREE'
            key.handle_left, key.handle_right = left, right

    def _drifted(self, pts, order):
        """Only make distant keys manual if smoothing actually moved a handle."""
        if not len(self.before) and not len(self.after):
            return
        now = _handles(pts, order)
        for offset, saved in ((0, self.before), (len(pts) - len(self.after), self.after)):
            if not len(saved):
                continue
            changed = np.any(now[offset:offset + len(saved)] != saved, axis=(1, 2))
            for i in np.flatnonzero(changed):
                j = int(offset + i)
                yield pts[j if order is None else int(order[j])], *saved[i]

    def check(self):
        """ValueError when the curve plays differently anywhere outside the gap next to it than before the merge."""
        # Each sample against its own size: a large far extrapolation sample never widens what a seam may change (r8
        # MUST 1).
        errors = [(abs(self.curve.evaluate(f) - v), TOLERANCE * max(1.0, abs(v))) for f, v, _ in self.samples]
        worst = max((e for e, allowed in errors if e > allowed), default=None)
        if next(self._drifted(self.curve.keyframe_points, None), None) is not None:
            raise ValueError("%s[%d] changed a handle beyond the fill" % (self.curve.data_path, self.curve.array_index))
        if worst is not None:
            raise ValueError("%s[%d] can't be filled without changing it outside the gap (by %.3g); nothing changed"
                             % (self.curve.data_path, self.curve.array_index, worst))
