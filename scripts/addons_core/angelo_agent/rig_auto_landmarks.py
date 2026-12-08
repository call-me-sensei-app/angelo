# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a standing character's joints are, from its mesh alone: Rig from Markers' landmarks (doc/angelo/rigging.rst,
"Rig from Markers"). numpy only, no Blender; the points come from ``rig_auto_body.Body``.

The character stands upright in an A or T pose (arms held away from the body), as character meshes for rigging do.
Every landmark is measured from the surface where the surface shows it, and placed by published body proportions
only where it does not (an elbow or knee inside a straight limb); the person moves any of them with the marker modal
before the rig is built. Each guess is a note, never silence.

* **Groin**: the lowest height where the front silhouette closes between the legs.
* **Legs** (each side): the leg's outline followed down from the groin, row by row. Hip joint above the groin by
  ``HIP_ABOVE_GROIN``; ankle where the leg's front-to-back depth has grown half way from the shin's to the foot's
  length (the joint sits in the middle of the foot's rise); heel, ball and toe tip from the foot's points; knee half
  way between hip and ankle (thigh and shin are the same length to within 1% of height in Drillis & Contini 1966),
  on the leg's cross-section.
* **Arms** (each side): the arm's middle line is followed in the front view from its furthest point out toward the
  body until its outline jumps into the trunk (the armpit), where the shoulder joint is; the hand tip is then the
  point furthest along the shoulder-to-hand direction (a steep arm reaches furthest out at its hand's corner).
  Along the line, the elbow sits at ``ELBOW_AT`` of the shoulder-to-fingertip length and the wrist at the narrowest
  cross-section in ``WRIST_SPAN`` (forearm tapering into a broader hand), else at ``WRIST_AT``.
* **Neck and head**: the head top is the highest point; the neck the narrowest trunk row between the shoulders and
  the head, where the head joins it; the neck's base the top of the shoulders; the chin the head's front-most point
  in its lowest ``CHIN_SPAN``.

All points are in the body's frame (faces -Y, left toward +X, floor at z = 0); ``Landmarks.world`` maps them back.
"""

import numpy as np

from .rig_auto_body import Body, Silhouette

HIP_ABOVE_GROIN = 0.055   # of height: hip joints above the crotch (ANSUR crotch ~0.47 H; hip joint ~0.53 H)
GROIN_FALLBACK = 0.47     # of height, when the legs never part (a long coat, a robe)
ELBOW_AT = 0.42           # of shoulder-to-fingertip: upper arm 0.186 H of 0.44 H (Drillis & Contini 1966)
WRIST_AT = 0.755          # ... (upper arm + forearm 0.332 H of 0.44 H)
WRIST_SPAN = (0.62, 0.86)
WRIST_CONTRAST = 0.1      # the narrowest cross-section is the wrist only when 10% narrower than the widest there
BALL_AT = 0.7             # of the foot from heel to toe tip: the ball (metatarsophalangeal joints)
CHIN_SPAN = 0.3           # of the head's height, from the neck up
TRUNK_JUMP = 0.08         # of height: the arm's outline is in the trunk when it reaches this much further in a column
RING_POINTS = 20          # a cross-section ring with fewer points is not measured
ANKLE_FALLBACK = 0.039    # of height, when the foot's rise can't be read (Drillis & Contini 1966)
ARM_FLOOR = 0.25          # of height: arm points start above the shins
NECK_BASE_WIDTH = 1.8     # the shoulders begin where the trunk is this many times the neck's width
NECK_TOP_WIDTH = 1.15     # the neck's narrow run: rows at most this many times its narrowest width
SIDES = {"L": 1, "R": -1}

MARKERS = ("HEAD_TOP", "CHIN", "NECK", "SHOULDER_L", "SHOULDER_R", "ELBOW_L", "ELBOW_R", "WRIST_L", "WRIST_R",
           "HAND_TIP_L", "HAND_TIP_R", "GROIN", "HIP_L", "HIP_R", "KNEE_L", "KNEE_R", "ANKLE_L", "ANKLE_R",
           "HEEL_L", "HEEL_R", "BALL_L", "BALL_R", "TOE_L", "TOE_R")


class Landmarks:
    def __init__(self, body, points, measures, notes):
        self.body, self.points, self.measures, self.notes = body, points, measures, notes
        self.height, self.facing = body.height, body.facing

    def world(self):
        return {name: self.body.to_world(p) for name, p in self.points.items()}


def _median(points, axis, default=0.0):
    return float(np.median(points[:, axis])) if len(points) else default


def _groin(body, sil, notes):
    h, mid = body.height, sil.column(0.0)
    reach = max(1, int(0.25 * h / sil.size))
    split_seen = False
    for row in range(sil.row(0.12 * h), sil.row(0.7 * h)):
        line = sil.grid[row]
        middle = line[max(0, mid - 1):mid + 2].any()
        both = line[mid + 2:mid + reach].any() and line[max(0, mid - reach):max(0, mid - 1)].any()
        if not middle and both:
            split_seen = True
        elif split_seen and middle:
            return sil.z(row) - 0.5 * sil.size
    notes.append("the legs never part in the front view: groin placed at %.0f%% of height" % (100 * GROIN_FALLBACK))
    return GROIN_FALLBACK * h


def _leg_points(body, sil, groin, side):
    """Which points are the leg's (a mask): its outline followed down from the groin, row by row (a splayed leg
    or a hand hanging beside the thigh does not join it)."""
    allowed = {}
    centre = None
    for row in range(sil.row(groin) - 1, -1, -1):
        runs = [(a, b) for a, b in sil.runs(row) if (sil.x(a) + sil.x(b)) * side > 0]
        if not runs:
            continue
        if centre is None:
            pick = min(runs, key=lambda r: abs(sil.x(r[0] if side > 0 else r[1])))   # the run next to the midline
        else:
            pick = min(runs, key=lambda r: abs(0.5 * (r[0] + r[1]) - centre))
        centre = 0.5 * (pick[0] + pick[1])
        allowed[row] = (pick[0] - 1, pick[1] + 1)
    pts = body.points
    rows = np.clip((pts[:, 2] / sil.size).astype(np.int64), 0, sil.grid.shape[0] - 1)
    cols = np.clip(((pts[:, 0] - sil.x0) / sil.size).astype(np.int64), 0, sil.grid.shape[1] - 1)
    keep = np.zeros(len(pts), dtype=bool)
    for row, (a, b) in allowed.items():
        keep |= (rows == row) & (cols >= a) & (cols <= b)
    return keep & (pts[:, 2] < groin)


def _leg(body, sil, groin, side, out, notes, tag, legs):
    h = body.height
    mask = _leg_points(body, sil, groin, side)
    legs |= mask
    leg = body.points[mask]
    if len(leg) < 32:
        notes.append("no %s leg found below the groin" % ("left" if side > 0 else "right"))
        return
    top = leg[(leg[:, 2] > groin - 0.06 * h) & (leg[:, 2] < groin - 0.01 * h)]
    hip = np.array([_median(top, 0, side * 0.1 * h), _median(top, 1), groin + HIP_ABOVE_GROIN * h])
    # Ankle: the joint sits in the middle of the foot's rise, where the leg's front-to-back depth, scanning down, has
    # grown half way from the shin's to the foot's length on the floor (a boot or a bare foot alike).
    step = 0.005 * h
    depth = {}
    for k in range(1, 42):
        z = k * step
        ring = leg[(leg[:, 2] >= z - step) & (leg[:, 2] < z + step)]
        if len(ring) >= RING_POINTS:
            depth[z] = float(np.percentile(ring[:, 1], 98) - np.percentile(ring[:, 1], 2))
    shin = [d for z, d in depth.items() if 0.12 * h <= z <= 0.2 * h]
    floor = [d for z, d in depth.items() if z <= 0.015 * h]
    ankle_z = None
    if shin and floor:
        half = 0.5 * (float(np.median(shin)) + max(floor))
        heights = sorted((z for z in depth if z <= 0.2 * h), reverse=True)
        for upper, lower in zip(heights, heights[1:]):
            if depth[upper] < half <= depth[lower]:
                ankle_z = lower + (upper - lower) * (half - depth[lower]) / (depth[upper] - depth[lower])
                break
    if ankle_z is None:
        notes.append("the %s ankle is placed by proportion" % tag)
        ankle_z = ANKLE_FALLBACK * h
    ankle_z = float(np.clip(ankle_z, 0.02 * h, 0.12 * h))
    ring = leg[np.abs(leg[:, 2] - ankle_z) < 0.012 * h]
    ankle = np.array([_median(ring, 0, hip[0]), _median(ring, 1, hip[1]), ankle_z])
    foot = leg[leg[:, 2] < ankle_z]
    if len(foot) < 8:
        foot = leg[leg[:, 2] < 0.05 * h]
    if len(foot) < 8:   # No foot under this leg: the foot's joints by proportion in front of the ankle, said so.
        notes.append("no %s foot found under the leg: its heel, ball and toes are placed by proportion" % tag)
        foot = ankle + np.array([[0.0, 0.05 * h, -ankle_z], [0.0, -0.1 * h, -ankle_z], [0.0, -0.1 * h, 0.0]])
    front_y = float(np.percentile(foot[:, 1], 1))
    back_y = float(np.percentile(foot[:, 1], 99))
    tip = foot[foot[:, 1] <= front_y + 0.01 * h]
    heel = foot[foot[:, 1] >= back_y - 0.01 * h]
    toe = np.array([_median(tip, 0, ankle[0]), front_y, float(np.clip(_median(tip, 2), 0.0, ankle_z))])
    heel_p = np.array([_median(heel, 0, ankle[0]), back_y, 0.0])
    ball_y = back_y + BALL_AT * (front_y - back_y)
    near = foot[np.abs(foot[:, 1] - ball_y) < 0.01 * h]
    ball_z = 0.5 * (float(near[:, 2].min()) + float(near[:, 2].max())) if len(near) else 0.25 * ankle_z
    ball = np.array([_median(near, 0, ankle[0]), ball_y, ball_z])
    knee_z = 0.5 * (hip[2] + ankle[2])
    ring = leg[np.abs(leg[:, 2] - knee_z) < 0.012 * h]
    knee = np.array([_median(ring, 0, 0.5 * (hip[0] + ankle[0])), _median(ring, 1, 0.5 * (hip[1] + ankle[1])),
                     knee_z])
    out.update({"HIP_" + tag: hip, "KNEE_" + tag: knee, "ANKLE_" + tag: ankle, "HEEL_" + tag: heel_p,
                "BALL_" + tag: ball, "TOE_" + tag: toe})


def _trace_arm(body, sil, tip, side):
    """The arm's middle line in the front view from the fingertips toward the body, as (x, z) pairs, and the x where
    it merges with the trunk: the first column whose outline reaches ``TRUNK_JUMP`` of the height further up or down
    than the column before. A hand thinner than its forearm, a thick arm or a steep one widens the outline a little
    per column; the trunk, hanging far below the arm, widens it at once."""
    line, previous = [], None
    z_prev = tip[2]
    col = sil.column(tip[0])
    stop = sil.column(0.0)
    jump = max(2, int(TRUNK_JUMP * body.height / sil.size))
    while (col - stop) * side > 0:
        runs = sil.column_runs(col)
        if runs:
            row = sil.row(z_prev)
            pick = min(runs, key=lambda r: 0 if r[0] <= row <= r[1] else min(abs(r[0] - row), abs(r[1] - row)))
            jumped = previous is not None and (pick[0] < previous[0] - jump or pick[1] > previous[1] + jump)
            if jumped and len(line) >= 5:
                return np.array(line), sil.x(col)
            previous = pick
            z_prev = sil.z(0.5 * (pick[0] + pick[1]))
            line.append((sil.x(col), z_prev))
        col -= side
    return np.array(line), 0.0


def _furthest_along(points, start, direction, h):
    """The fingertips: the points furthest from ``start`` along ``direction`` (an arm hanging steeply reaches
    furthest out at its hand's outer corner, not at its tip)."""
    along = (points - start) @ direction
    end = points[along > float(along.max()) - 0.01 * h]
    return np.array([_median(end, k) for k in range(3)])


def _arm_y(body, x, z, radius):
    near = body.points[(np.abs(body.points[:, 0] - x) < radius) & (np.abs(body.points[:, 2] - z) < radius)]
    return _median(near, 1)


def _spread(body, centre, direction, half, radius):
    """The widest extent of the cross-section through ``centre`` square to ``direction``."""
    rel = body.points - centre
    along = rel @ direction
    perp = rel - np.outer(along, direction)
    keep = (np.abs(along) < half) & (np.linalg.norm(perp, axis=1) < radius)
    ring = perp[keep]
    if len(ring) < 6:
        return None
    centred = ring - ring.mean(axis=0)
    _, vectors = np.linalg.eigh(centred.T @ centred)
    widest = centred @ vectors[:, -1]
    return float(np.percentile(widest, 95) - np.percentile(widest, 5))


def _arm(body, sil, groin, side, out, notes, tag, legs):
    h = body.height
    # The arm's points: on its side, above the shins and not the legs' (a steep arm's hand hangs below the groin).
    above = body.points[(body.points[:, 2] > ARM_FLOOR * h) & (body.points[:, 0] * side > 0) & ~legs]
    if len(above) < 32:
        notes.append("no %s arm found" % ("left" if side > 0 else "right"))
        return
    reach = float((above[:, 0] * side).max())
    end = above[above[:, 0] * side > reach - 0.01 * h]
    tip = np.array([side * reach, _median(end, 1), _median(end, 2)])
    line, merge_x = _trace_arm(body, sil, tip, side)
    if len(line) < 8 or merge_x == 0.0:
        notes.append("the %s arm could not be followed to the body: is it held away from the body (A or T pose)?" % tag)
        if len(line) < 2:
            return
        merge_x = line[-1][0]
    upper = line[np.abs(line[:, 0] - merge_x) < 0.15 * h]
    if len(upper) >= 2 and np.ptp(upper[:, 0]) > 1e-9:
        slope, offset = np.polyfit(upper[:, 0], upper[:, 1], 1)
        shoulder_z = slope * merge_x + offset
    else:
        shoulder_z = float(line[-1][1])
    radius = 0.03 * h
    shoulder = np.array([merge_x, _arm_y(body, merge_x, shoulder_z, radius), shoulder_z])
    for _ in range(2):   # The tip again, along the arm now that the shoulder is known.
        direction = tip - shoulder
        if np.linalg.norm(direction) > 0.0:
            tip = _furthest_along(above, shoulder, direction / np.linalg.norm(direction), h)
    # The middle line from shoulder to fingertip, in 3D, measured along the shoulder-to-fingertip chord: a path's own
    # length grows with every wobble of the sampled outline, a chord's does not, and a bent elbow still follows the
    # path at each place along it.
    ordered = line[::-1]
    path = np.array([shoulder] + [np.array([x, _arm_y(body, x, z, radius), z]) for x, z in ordered] + [tip])
    chord = tip - shoulder
    total = float(np.linalg.norm(chord))
    if total <= 0.0:
        return
    along = np.maximum.accumulate(np.clip((path - shoulder) @ chord / total ** 2, 0.0, 1.0))
    keep = np.concatenate([[True], np.diff(along) > 1e-9])
    path, along = path[keep], along[keep]

    def at(fraction):
        point = np.array([np.interp(fraction, along, path[:, k]) for k in range(3)])
        i = int(np.clip(np.searchsorted(along, fraction), 1, len(along) - 1))
        direction = path[min(i + 2, len(path) - 1)] - path[max(i - 2, 0)]
        n = np.linalg.norm(direction)
        return point, (direction / n if n else chord / total)

    elbow, _ = at(ELBOW_AT)
    widths = []
    for f in np.linspace(WRIST_SPAN[0], WRIST_SPAN[1], 13):
        point, direction = at(f)
        width = _spread(body, point, direction, 0.006 * h, 0.08 * h)
        if width is not None:
            widths.append((width, f))
    wrist_f = WRIST_AT
    if len(widths) >= 5:
        narrow, widest = min(widths), max(w for w, _ in widths)
        if narrow[0] < (1.0 - WRIST_CONTRAST) * widest:
            wrist_f = narrow[1]
        else:
            notes.append("the %s wrist is placed by proportion (no narrowing between forearm and hand)" % tag)
    wrist, _ = at(wrist_f)
    out.update({"SHOULDER_" + tag: shoulder, "ELBOW_" + tag: elbow, "WRIST_" + tag: wrist, "HAND_TIP_" + tag: tip})


def _centre_y(body, z, half_width, default):
    ring = body.points[(np.abs(body.points[:, 2] - z) < 0.01 * body.height) & (np.abs(body.points[:, 0]) < half_width)]
    return _median(ring, 1, default)


def _head(body, sil, out, measures, notes):
    h, mid = body.height, sil.column(0.0)
    top_pts = body.points[body.points[:, 2] > h - 0.01 * h]
    top = np.array([0.0, _median(top_pts, 1), h])
    shoulders = [out[k][2] for k in ("SHOULDER_L", "SHOULDER_R") if k in out]
    low = max(shoulders) if shoulders else 0.75 * h
    widths = {}
    for row in range(sil.row(low), sil.row(h - 0.06 * h)):
        for a, b in sil.runs(row):
            if a <= mid <= b:
                widths[row] = (b - a + 1) * sil.size
    if not widths:
        notes.append("no neck found between the shoulders and the head")
        return
    narrowest = min(widths, key=widths.get)
    neck_width = widths[narrowest]
    neck_row = narrowest   # The head joins the neck at the top of its narrow run, where the jaw widens it.
    while neck_row + 1 in widths and widths[neck_row + 1] <= NECK_TOP_WIDTH * neck_width:
        neck_row += 1
    neck_z = sil.z(neck_row)
    base_z = low
    for row in range(narrowest, sil.row(low) - 1, -1):
        if row in widths and widths[row] > NECK_BASE_WIDTH * neck_width:
            base_z = sil.z(row)
            break
    half = 0.5 * neck_width
    head_base = np.array([0.0, _centre_y(body, neck_z, half, top[1]), neck_z])
    neck = np.array([0.0, _centre_y(body, base_z, 2 * half, head_base[1]), base_z])
    head = body.points[(body.points[:, 2] > neck_z) & (body.points[:, 2] < neck_z + CHIN_SPAN * (h - neck_z))
                       & (np.abs(body.points[:, 0]) < 2 * half)]
    if len(head):
        front = float(np.percentile(head[:, 1], 1))
        chin = np.array([0.0, front, _median(head[head[:, 1] <= front + 0.005 * h], 2, neck_z)])
    else:
        chin = head_base.copy()
    out.update({"HEAD_TOP": top, "NECK": neck, "CHIN": chin})
    measures["head_base"] = head_base
    # The head's own size, for placing the face: half its width, and its front and back, at each height of it.
    skull = body.points[body.points[:, 2] > neck_z]
    measures["head_half_width"] = float(np.percentile(np.abs(skull[:, 0]), 99)) if len(skull) else half
    measures["head_front"] = float(np.percentile(skull[:, 1], 1)) if len(skull) else head_base[1]
    measures["head_back"] = float(np.percentile(skull[:, 1], 99)) if len(skull) else head_base[1]


def find(vertices, triangles, face=None, seed=0):
    """Landmarks of a standing character from its world-space mesh (vertices (n, 3), triangles (m, 3))."""
    body = Body(vertices, triangles, seed=seed, face=face)
    sil = Silhouette(body)
    notes = list(body.notes)
    out, measures = {}, {}
    legs = np.zeros(len(body.points), dtype=bool)
    groin = _groin(body, sil, notes)
    out["GROIN"] = np.array([0.0, _centre_y(body, groin, 0.05 * body.height, 0.0), groin])
    for tag, side in SIDES.items():
        _leg(body, sil, groin, side, out, notes, tag, legs)
        _arm(body, sil, groin, side, out, notes, tag, legs)
    _head(body, sil, out, measures, notes)
    missing = [m for m in MARKERS if m not in out]
    if missing:
        notes.append("not found: %s" % ", ".join(missing))
    return Landmarks(body, out, measures, notes)
