# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared toe axis and skin transition for a standing Rig from Markers foot."""

import numpy as np


def toe_endpoint(foot, ankle, ball, front_y):
    """Meet the front contour on the centre line of the forefoot.

    Aiming at the end of the longest toe skews the transverse axis. That
    leaves the little toe behind the pivot on a foot that turns out.
    """
    span = max(ball[1] - front_y, 1e-9)
    slope = np.clip((ball[0] - ankle[0]) / max(ankle[1] - ball[1], span), -0.6, 0.6)
    depth = ball[1] - foot[:, 1]
    centre = (depth > 0) & (np.abs(foot[:, 0] - ball[0] - slope * depth) < 0.18 * span)
    if np.count_nonzero(centre) >= 8:
        span = np.clip(np.percentile(depth[centre], 98), 0.6 * span, span)
    tip = foot[centre & (depth > 0.8 * span)]
    z = np.median(tip[:, 2]) if len(tip) else ball[2]
    return np.array([ball[0] + slope * span, ball[1] - span, np.clip(z, 0., ankle[2])])


def blend_forefoot(pts, into, bones, groups, vw, dirty):
    """Transfer rotation from the foot to the toes across the toe hinge.

    The heat solve measures distance to one central toe bone. At the same
    distance along the foot it can leave the outside toes behind the others.
    Use the toe's own axis, so a placed marker also moves the weight band.
    """
    def point(co):
        return into[:3, :3] @ np.asarray(co) + into[:3, 3]

    up = into[:3, 2] / max(np.linalg.norm(into[:3, 2]), 1e-12)
    for side in ("L", "R"):
        foot, toe = "DEF-foot." + side, "DEF-toe." + side
        if foot not in groups or toe not in groups:
            continue
        ball = point(bones[toe].head_local)
        forward = point(bones[toe].tail_local) - ball
        forward -= (forward @ up) * up
        length = np.linalg.norm(forward)
        limit = 0.3 * np.linalg.norm(ball - point(bones[foot].head_local))
        width = min(0.4 * length, limit)
        if width < 1e-9:
            continue
        along = (pts - ball) @ (forward / length)
        # A thick pad needs a wider transition than a thin toe of the same
        # length. Measure this foot's skin at the hinge, excluding the shin
        # and any nearby geometry. Keep the arch and toe tips out of the band.
        pad = [i for i in np.flatnonzero(np.abs(along) < 0.5 * width)
               if vw[i].get(foot, 0.) + vw[i].get(toe, 0.) >= 0.5]
        if len(pad) >= 8:
            bottom, top = np.percentile((pts[pad] - ball) @ up, (10, 90))
            # Keep the front edge in the first quarter of the toe segment.
            # Beyond the pad, independent phalanges need all four weight slots.
            width = min(limit, 0.5 * length, max(width, top - bottom))
        t = np.clip(0.5 + along / width, 0., 1.)
        target = t * t * (3. - 2. * t)
        # The heat solve can leave small toe weights even under the arch.
        # Account for the whole foot, including points behind the transition.
        for i, d in enumerate(vw):
            old = d.get(toe, 0.)
            pair = old + d.get(foot, 0.)
            if pair < 0.5:
                continue
            if target[i] == 0.:
                if old:
                    d[foot] = pair
                    del d[toe]
                    dirty.add(i)
                continue
            new = old + min(1., 4. * (pair - 0.5)) * (pair * target[i] - old)
            if abs(new - old) > 1e-6:
                d[foot], d[toe] = pair - new, new
                dirty.add(i)
