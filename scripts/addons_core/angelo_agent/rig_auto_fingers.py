# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' fingertip markers (doc/angelo/rigging.rst, "Fingers"). numpy only, no Blender.

Fingers are not read from the mesh: digits named from a mesh's shape were wrong too often on unseen hands (2.1.0's
fingers review: 35 misnamed of 326 counter-cases). Instead each hand has a fingertip marker per finger the person
(or the agent, from a render) places, and the person checks:

* The middle finger's tip is the hand's own end marker (``HAND_TIP``): the hand follows the wrist-to-middle-fingertip
  line, as before. ``MARKERS`` adds the thumb, index, ring and little fingertips.
* **Unset** (never placed): a fingertip sits where the fitted metarig puts that finger now, following the hand
  (``defaults``), is drawn as a small open ring, is neither a guess nor doubtful, and is never stored or used by the
  fit, so a rig built without fingertips is the rig built before them.
* **Set** (placed by the person, or proposed by the agent): the finger's chain turns and scales from its knuckle so
  its tip lands on the marker (``fit``); its knuckle stays where the hand puts it.
* ``doubtful`` names a set fingertip that is too near or too far from its wrist for any hand (``REACH`` of the
  wrist-to-middle-fingertip length) or across the body's midline from it.

``REFERENCE`` is Rigify's human metarig (Blender 5.3's bundled Rigify), left side, armature space, facing -Y: the
wrist, and each finger's knuckle (``.01`` head) and tip (``.03`` tail); the right side is its mirror.
``test_blender_rig_auto_fingers`` reads them from the real metarig, so a Rigify change fails there first.
"""

import numpy as np

DIGITS = ("THUMB", "INDEX", "RING", "PINKY")
CHAINS = {"THUMB": "thumb", "INDEX": "f_index", "MIDDLE": "f_middle", "RING": "f_ring", "PINKY": "f_pinky"}
MARKERS = tuple("%s_TIP_%s" % (digit, side) for side in ("L", "R") for digit in DIGITS)
REACH = (0.25, 1.6)   # of the wrist-to-middle-fingertip length: where any hand's fingertips can be

REFERENCE = {   # left side; metres, armature space (test_blender_rig_auto_fingers pins them to the real metarig)
    "WRIST": (0.6594, 0.0492, 1.3061),
    "THUMB": ((0.6705, 0.0214, 1.2738), (0.7194, -0.0098, 1.1995)),
    "INDEX": ((0.7464, 0.0051, 1.2482), (0.7892, 0.0006, 1.1636)),
    "MIDDLE": ((0.7518, 0.0277, 1.2487), (0.7888, 0.0216, 1.1525)),
    "RING": ((0.7540, 0.0521, 1.2482), (0.7781, 0.0498, 1.1577)),
    "PINKY": ((0.7528, 0.0763, 1.2428), (0.7611, 0.0772, 1.1782)),
}


def parse(name):
    """(digit, side) of a fingertip marker name, or None."""
    if name not in MARKERS:
        return None
    digit, _, side = name.rpartition("_TIP_")
    return digit, side


def reference(side):
    """The metarig's wrist and {digit: (knuckle, tip)} for ``side`` ("L" or "R")."""
    flip = np.array([1.0 if side == "L" else -1.0, 1.0, 1.0])
    wrist = np.asarray(REFERENCE["WRIST"], float) * flip
    return wrist, {d: (np.asarray(REFERENCE[d][0], float) * flip, np.asarray(REFERENCE[d][1], float) * flip)
                   for d in CHAINS}


def _hand_map(side, wrist, hand_tip):
    from .rig_auto_fit import Map
    ref_wrist, ref = reference(side)
    return Map(ref_wrist, ref["MIDDLE"][1], wrist, hand_tip)


def defaults(markers):
    """{fingertip: point} where the fitted metarig puts each finger following its hand, from ``markers``' wrists and
    middle fingertips (the body's frame, as ``rig_auto_review.complete`` gives them)."""
    out = {}
    for side in ("L", "R"):
        wrist, tip = markers.get("WRIST_" + side), markers.get("HAND_TIP_" + side)
        if wrist is None or tip is None or np.linalg.norm(np.asarray(tip) - np.asarray(wrist)) < 1e-9:
            continue
        hand = _hand_map(side, np.asarray(wrist, float), np.asarray(tip, float))
        _wrist, ref = reference(side)
        for digit in DIGITS:
            out["%s_TIP_%s" % (digit, side)] = hand.point(ref[digit][1])
    return out


def doubtful(markers, set_tips):
    """The set fingertips (``set_tips``) out of any hand's reach of their wrist, or across the midline from it
    (the body's frame: midline x = 0)."""
    out = []
    for name in sorted(set_tips):
        digit_side = parse(name)
        if digit_side is None or name not in markers:
            continue
        side = digit_side[1]
        wrist, end = markers.get("WRIST_" + side), markers.get("HAND_TIP_" + side)
        if wrist is None or end is None:
            continue
        wrist, end, tip = (np.asarray(p, float) for p in (wrist, end, markers[name]))
        length, reach = float(np.linalg.norm(end - wrist)), float(np.linalg.norm(tip - wrist))
        crossed = np.sign(tip[0]) != np.sign(wrist[0]) and abs(tip[0]) > 0.25 * length
        if length < 1e-9 or not REACH[0] * length <= reach <= REACH[1] * length or crossed:
            out.append(name)
    return out


def fit(bones, maps, part, measured):
    """Turn each set finger's chain so its tip lands on its marker (``rig_auto_fit.fit`` calls this after the hand's
    map): ``maps`` and ``part`` get a map per set finger and its three bones; ``measured`` holds the set fingertips.
    The knuckle stays where the hand's map puts it."""
    from .rig_auto_fit import Map
    for name in MARKERS:
        if name not in measured:
            continue
        digit, side = parse(name)
        chain = ["%s.%02d.%s" % (CHAINS[digit], k, side) for k in (1, 2, 3)]
        if not all(c in bones for c in chain):
            continue
        hand = maps.get("hand." + side)
        knuckle, tip = np.asarray(bones[chain[0]]["head"], float), np.asarray(bones[chain[2]]["tail"], float)
        try:
            maps[name] = Map(knuckle, tip, hand.point(knuckle), np.asarray(measured[name], float))
        except ValueError:   # A fingertip on its knuckle: the finger keeps the hand's map.
            continue
        for bone in chain:
            part[bone] = name


def _finger_runs(w_f, length):
    """Detect 4 separated finger clusters along the palm-across axis in the distal finger band."""
    w_lo, w_hi = float(w_f.min()), float(w_f.max())
    span = w_hi - w_lo
    if span < 0.12 * length:
        return None, None
    bins = max(24, min(96, int(np.ceil(span / max(0.008 * length, 1e-4)))))
    hist, edges = np.histogram(w_f, bins=bins, range=(w_lo, w_hi))
    peak = float(np.percentile(hist[hist > 0], 75)) if np.any(hist > 0) else 0.0
    if peak < 2.0:
        return None, None
    for frac in (0.12, 0.22, 0.32):
        occ = hist >= max(2.0, frac * peak)
        padded = np.concatenate([[False], occ, [False]])
        cuts = np.flatnonzero(padded[1:] != padded[:-1])
        runs = [(int(a), int(b) - 1) for a, b in zip(cuts[::2], cuts[1::2]) if hist[a:b].sum() >= 6]
        if len(runs) == 4:
            return runs, edges
    return None, None


def hand_geometry(body, wrist, tip, side):
    """Measure palm plane (across, dorsal), dorsal arch, and separated 5-finger shafts when present."""
    vec = tip - wrist
    length = float(np.linalg.norm(vec))
    if length < 1e-4:
        return None
    along = vec / length
    rel = body.points - wrist
    u = rel @ along
    perp = rel - np.outer(u, along)
    pdist = np.linalg.norm(perp, axis=1)
    hmask = (u >= 0.04 * length) & (u <= 1.04 * length) & (pdist <= 0.78 * length)
    if int(np.count_nonzero(hmask)) < 24:
        return None
    u_h, perp_h, pts_h = u[hmask], perp[hmask], body.points[hmask]
    palm_m = (u_h >= 0.12 * length) & (u_h <= 0.52 * length)
    p_perp = perp_h[palm_m] if int(np.count_nonzero(palm_m)) >= 12 else perp_h
    centred = p_perp - p_perp.mean(axis=0)
    vals, vecs = np.linalg.eigh(centred.T @ centred)
    if vals[-1] <= 1e-12 or vals[-2] <= 1e-12:
        return None
    across = vecs[:, -1]
    across -= float(across @ along) * along
    across /= max(float(np.linalg.norm(across)), 1e-12)
    if float(across @ np.array([0.0, 1.0, 0.0])) < 0.0:
        across = -across
    dorsal = side * np.cross(along, across)
    dorsal /= max(float(np.linalg.norm(dorsal)), 1e-12)
    k_band = (u_h >= 0.42 * length) & (u_h <= 0.56 * length)
    arch = float(np.median((pts_h[k_band] - wrist) @ dorsal)) if int(np.count_nonzero(k_band)) >= 6 else 0.0
    # Detect separated 4 fingers past the inter-finger webbing (0.65..0.90 L).
    f_band = (u_h >= 0.65 * length) & (u_h <= 0.90 * length)
    fingers = None
    if int(np.count_nonzero(f_band)) >= 32:
        w_f = (pts_h[f_band] - wrist) @ across
        runs, edges = _finger_runs(w_f, length)
        if runs is not None:
            all_w = (pts_h - wrist) @ across
            all_d = (pts_h - wrist) @ dorsal
            fingers = {}
            idx_edge = edges[runs[0][0]]
            for digit, (a, b) in zip(("INDEX", "MIDDLE", "RING", "PINKY"), runs):
                lo_e, hi_e = edges[a], edges[b + 1]
                cm = (u_h >= 0.50 * length) & (all_w >= lo_e) & (all_w <= hi_e)
                if int(np.count_nonzero(cm)) < 6:
                    continue
                c_u = u_h[cm]
                w_c = float(np.median(all_w[cm]))
                near_k = cm & (u_h <= 0.68 * length)
                d_k = float(np.median(all_d[near_k])) if np.any(near_k) else arch
                tip_u = float(np.percentile(c_u, 98))
                t_sub = cm & (u_h >= tip_u - 0.06 * length)
                d_t = float(np.median(all_d[t_sub])) if np.any(t_sub) else d_k
                fingers[digit] = (
                    wrist + 0.48 * length * along + w_c * across + d_k * dorsal,
                    wrist + tip_u * along + w_c * across + d_t * dorsal,
                )
            # Thumb: cluster on the -across side beyond index outer edge.
            tm = (u_h >= 0.05 * length) & (u_h <= 0.80 * length) & (all_w < idx_edge - 0.035 * length)
            if int(np.count_nonzero(tm)) >= 12:
                t_pts = pts_h[tm]
                dist_w = np.linalg.norm(t_pts - wrist, axis=1)
                far = t_pts[dist_w >= float(np.percentile(dist_w, 90))]
                t_tip = np.median(far, axis=0)
                t_dir = t_tip - wrist
                t_dir /= max(float(np.linalg.norm(t_dir)), 1e-12)
                t_proj = (t_pts - wrist) @ t_dir
                near = t_pts[t_proj <= float(np.percentile(t_proj, 22))]
                t_base = np.median(near, axis=0)
                fingers["THUMB"] = (t_base, t_tip)
            if len(fingers) < 4:
                fingers = None
    return {"across": across, "dorsal": dorsal, "arch": arch, "fingers": fingers}
