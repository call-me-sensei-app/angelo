# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The rig markers for the person's review (doc/angelo/rigging.rst, "Rig from Markers"). numpy only, no Blender.

Nothing is rigged from what Rig from Markers finds alone: the person sees every marker the rig needs and builds from them.
``complete`` gives every one of ``rig_auto_landmarks.MARKERS``, in the body's frame (faces -Y, left toward +X,
midline x = 0, floor z = 0):

* a landmark found keeps its place;
* one not found takes its other side's place, mirrored across the midline, when that side was found;
* else a default spot in proportion to the character's height (``DEFAULT``: an A pose, arms about 45 degrees down),
  at the depth of the body's middle.

Every marker not found is **guessed** until the person moves it. A marker found can still be wrong (a hood read as
the head, a sleeve as the hand), so ``doubtful`` names the ones that break a rule any standing body keeps (``RULES``);
those are drawn like guesses, "to check". Neither list is a promise about the others: the person checks every marker.
"""

import itertools

import numpy as np

from . import rig_auto_landmarks

# Of the height: (across, up); x is outward on the marker's own side, + front offsets (y) for the foot. The foot's
# three spots differ across and up a little too, so the front view never stacks them exactly.
DEFAULT = {"HEAD_TOP": (0.0, 1.0), "CHIN": (0.0, 0.87), "NECK": (0.0, 0.82), "GROIN": (0.0, 0.47),
           "SHOULDER": (0.12, 0.81), "ELBOW": (0.24, 0.69), "WRIST": (0.34, 0.59), "HAND_TIP": (0.41, 0.52),
           "HIP": (0.055, 0.52), "KNEE": (0.06, 0.28), "ANKLE": (0.06, 0.04), "HEEL": (0.05, 0.0),
           "BALL": (0.065, 0.012), "TOE": (0.075, 0.0)}
FOOT_FRONT = {"HEEL": 0.03, "BALL": -0.07, "TOE": -0.11}   # of the height, along y (the front is -y)

# A standing body's segments, as a share of its height: (from, to, lowest, highest). The middle of each range is an
# adult's (Drillis and Contini's segment lengths); the ends allow a child's or a stylised character's proportions
# (a head a third of the height shortens every limb) and a long-limbed one, about half and one and a half times.
SEGMENTS = (("SHOULDER", "ELBOW", 0.08, 0.3), ("ELBOW", "WRIST", 0.06, 0.26), ("WRIST", "HAND_TIP", 0.03, 0.18),
            ("HIP", "KNEE", 0.12, 0.38), ("KNEE", "ANKLE", 0.12, 0.38))
# A limb's two long segments against each other ((upper, lower), lowest, highest): an adult's is about 1.27 for the arm
# and 1.0 for the leg, and a stylised body keeps them near each other too.
RATIOS = ((("SHOULDER", "ELBOW"), ("ELBOW", "WRIST"), 0.6, 2.0), (("HIP", "KNEE"), ("KNEE", "ANKLE"), 0.6, 1.7))
LIMB_LENGTHS = {"arm": (("SHOULDER", "ELBOW", "WRIST", "HAND_TIP"), 0.2, 0.62),   # a whole limb, of the height
                "leg": (("HIP", "KNEE", "ANKLE"), 0.28, 0.65)}
LIMBS = {"HEAD_TOP": "head", "CHIN": "head", "NECK": "head", "GROIN": "pelvis", "HIP_L": "pelvis",
         "HIP_R": "pelvis"}
LIMBS.update({j + s: ("arm" if j in ("SHOULDER", "ELBOW", "WRIST", "HAND_TIP") else "leg") + s
              for s in ("_L", "_R") for j in ("SHOULDER", "ELBOW", "WRIST", "HAND_TIP", "KNEE", "ANKLE", "HEEL",
                                              "BALL", "TOE")})
ARM = ("SHOULDER", "ELBOW", "WRIST", "HAND_TIP")
APART = 0.03        # of the height: markers of different limbs closer than this stand on one spot
UNEVEN = 0.3        # a left segment and its right one differing by more than this share of the longer
FOLDED = 100.0      # degrees: an elbow or knee bent tighter than this in a rest pose doubles back
HAND_BENT = 135.0   # degrees: a hand bent tighter than this at the wrist is not a rest pose's
RISING = 15.0       # degrees: an arm segment rising more than this above level is not an A or T pose's
INWARD = 0.03       # of the height: an arm joint this much nearer the midline than the one before it turns back
SHOULDER_WIDTH = (0.04, 0.2)   # of the height: a shoulder joint's distance from the midline
SHOULDER_DROP = (-0.03, 0.14)  # of the height: how far a shoulder joint sits below the neck marker
LEG_TO_TRUNK = (0.8, 2.6)   # hip to ankle against hip to neck: an adult's is about 1.6, a child's or chibi's near 1
TRUNK_DEPTH = 0.075   # of the height: a shoulder or hip joint farther than this from the trunk's middle plane is out
ARM_DEPTH = 0.1       # of the height: an arm joint farther than this in front of or behind that plane is not A or T
ANKLE_HEIGHT = 0.1    # of the height: an ankle this near the floor is placed by the floor, never blamed for a length
ABOVE_SHOULDER = 0.1   # of the height: a hand this far above its shoulder is not a rest pose's
OFF_BODY = 0.07     # of the height: a joint farther than this from the mesh's surface is off the body
RULES = ("segment", "ratio", "limb", "uneven", "folded", "turned", "shoulder", "plane", "order", "side", "raised",
         "together", "off_body", "upright")


def _default(name, body, depth):
    side = 1.0 if name.endswith("_L") else -1.0 if name.endswith("_R") else 0.0
    base = name[:-2] if side else name
    across, up = DEFAULT[base]
    h = body.height
    return np.array([side * across * h, depth + FOOT_FRONT.get(base, 0.0) * h, up * h])


def complete(points, body):
    """(markers, guessed): every marker in the body's frame, and the names of those not found."""
    depth = float(np.median(body.points[:, 1])) if len(body.points) else 0.0
    markers, guessed = {}, set()
    for name in rig_auto_landmarks.MARKERS:
        if name in points:
            markers[name] = np.asarray(points[name], dtype=np.float64)
            continue
        guessed.add(name)
        other = name[:-2] + ("_R" if name.endswith("_L") else "_L") if name.endswith(("_L", "_R")) else None
        if other in points:
            markers[name] = np.asarray(points[other], dtype=np.float64) * np.array([-1.0, 1.0, 1.0])
        else:
            markers[name] = _default(name, body, depth)
    return markers, guessed


def given_markers(text):
    """The markers an agent proposes itself (``angelo.auto_rig_propose``'s ``markers``: what it read from a render of
    the character, or worked out), as ``{marker: world point}``. ``text`` is a JSON object of marker names
    (``rig_auto_landmarks.MARKERS``, and the fingertips of ``rig_auto_fingers.MARKERS``) to world positions
    ``[x, y, z]``. Raises ``ValueError(code, *names)``: ``markers_json``
    (not a JSON object), ``markers_unknown`` (names that are not markers) or ``markers_point`` (values that are not three
    finite numbers). They are only ever proposals: the person checks every marker before anything is built."""
    import json
    import math
    try:
        given = json.loads(text) if text.strip() else {}
    except ValueError:
        raise ValueError("markers_json") from None
    if not isinstance(given, dict):
        raise ValueError("markers_json")
    from . import rig_auto_fingers
    unknown = sorted(str(name) for name in given if name not in rig_auto_landmarks.MARKERS + rig_auto_fingers.MARKERS)
    if unknown:
        raise ValueError("markers_unknown", *unknown)
    bad = sorted(name for name, value in given.items()
                 if not isinstance(value, (list, tuple)) or len(value) != 3
                 or not all(type(c) in (int, float) and math.isfinite(c) for c in value))
    if bad:
        raise ValueError("markers_point", *bad)
    return {name: np.array([float(c) for c in value]) for name, value in given.items()}


def far_off(given, body):
    """The names in ``given`` (world points) more than the body's height outside its bounds (``body.points``, the
    character's own frame): a typo or another unit, never a joint of this character (the break-it of cbf0cb68986, N8)."""
    low, high = body.points.min(axis=0), body.points.max(axis=0)
    out = []
    for name, point in given.items():
        local = body.from_world(point)
        gap = np.maximum(np.maximum(low - local, local - high), 0.0)
        if float(np.linalg.norm(gap)) > body.height:
            out.append(name)
    return sorted(out)


def _angle(a, b, c):
    """The angle at ``b`` between ``a`` and ``c``, degrees (180 for a straight chain)."""
    u, v = a - b, c - b
    n = float(np.linalg.norm(u) * np.linalg.norm(v))
    return 180.0 if n < 1e-12 else float(np.degrees(np.arccos(np.clip(np.dot(u, v) / n, -1.0, 1.0))))


def _rise(a, b):
    """How far the segment from ``a`` to ``b`` climbs above level, degrees (negative going down)."""
    d = b - a
    return float(np.degrees(np.arctan2(d[2], max(float(np.hypot(d[0], d[1])), 1e-12))))


def doubtful(markers, body, rules=RULES):
    """{marker: [rule, ...]} for the markers (body frame) that break a rule any standing character's rest pose (A or
    T, the pose Rig from Markers asks for) keeps. Lengths are shares of the character's height.

    * ``segment``: an arm or leg segment far shorter or longer than any body of this height has (``SEGMENTS``);
    * ``ratio``: a limb's upper and lower segments far apart in length (``RATIOS``), the one farther from usual named;
    * ``limb``: a whole arm or leg far too short or long (``LIMB_LENGTHS``), or a leg against the trunk
      (``LEG_TO_TRUNK``: a skirt or a robe read as the hips);
    * ``uneven``: a segment and its other side's differ by more than ``UNEVEN``; the side farther from the middle of
      its range is named;
    * ``folded``: an elbow or knee bent back on itself (``FOLDED``), a hand bent at the wrist (``HAND_BENT``);
    * ``turned``: an arm segment climbing (``RISING``) or turning back toward the midline (``INWARD``);
    * ``shoulder``: a shoulder joint too near or far from the midline, or too far below the neck or above it;
    * ``plane``: a shoulder or hip joint outside the trunk's depth, an arm joint well in front of or behind it (an A
      or T pose holds the arms beside the body: a wing, a cape or a backpack behind it is no arm);
    * ``order``: head top, chin, neck, groin and each hip, knee, ankle not in that order from the top down;
    * ``side``: a left or right marker across the midline;
    * ``raised``: a wrist or hand tip well above its shoulder (``ABOVE_SHOULDER``);
    * ``together``: markers of different limbs on one spot (``APART``);
    * ``off_body``: a joint farther from the mesh's surface than a limb is thick (``OFF_BODY``);
    * ``upright``: every marker, on a body longer than tall that does not stand on two legs (``Body.upright_doubt``:
      four legs, a tail crossing the shins), whose joints no rule here can vouch for.
    A rule names both ends of what it finds when it cannot tell which end is wrong; a length never blames an ankle the
    floor places (``ANKLE_HEIGHT``)."""
    h = max(float(body.height), 1e-9)
    m = {k: np.asarray(v, dtype=np.float64) for k, v in markers.items()}
    out = {}

    def flag(rule, *names):
        if rule in rules:
            for name in names:
                if name in m and rule not in out.setdefault(name, []):
                    out[name].append(rule)

    upright = getattr(body, "upright_doubt", None)
    if upright is not None and upright() is not None:
        flag("upright", *m)

    def blame(rule, *names):   # A length rule: an ankle the floor places is never the wrong end.
        flag(rule, *(n for n in names if not (n.startswith("ANKLE") and 0.0 <= m[n][2] <= ANKLE_HEIGHT * h)))

    def length(a, b, s):
        return float(np.linalg.norm(m[b + s] - m[a + s])) / h if a + s in m and b + s in m else None

    for s in ("_L", "_R"):
        sign = 1.0 if s == "_L" else -1.0
        for a, b, low, high in SEGMENTS:
            span = length(a, b, s)
            if span is not None and not low <= span <= high:
                blame("segment", a + s, b + s)
        for upper, lower, low, high in RATIOS:
            u, w = length(*upper, s), length(*lower, s)
            if u and w and not low <= u / w <= high:   # The segment farther from its usual share is named.
                usual = {seg[:2]: 0.5 * (seg[2] + seg[3]) for seg in SEGMENTS}
                worse = upper if abs(np.log(u / usual[upper])) >= abs(np.log(w / usual[lower])) else lower
                blame("ratio", worse[0] + s, worse[1] + s)
        for chain, low, high in LIMB_LENGTHS.values():
            spans = [length(a, b, s) for a, b in zip(chain, chain[1:])]
            if all(x is not None for x in spans) and not low <= sum(spans) <= high:
                blame("limb", *(n + s for n in chain))
        leg = [length(a, b, s) for a, b in (("HIP", "KNEE"), ("KNEE", "ANKLE"))]
        if None not in leg and "HIP" + s in m and "NECK" in m:
            trunk = (m["NECK"][2] - m["HIP" + s][2]) / h
            if trunk <= 0 or not LEG_TO_TRUNK[0] <= sum(leg) / trunk <= LEG_TO_TRUNK[1]:
                flag("limb", "HIP" + s)
        for a, b, c, least in (("SHOULDER", "ELBOW", "WRIST", FOLDED), ("HIP", "KNEE", "ANKLE", FOLDED),
                               ("ELBOW", "WRIST", "HAND_TIP", HAND_BENT)):
            if all(n + s in m for n in (a, b, c)) and _angle(m[a + s], m[b + s], m[c + s]) < least:
                flag("folded", b + s, c + s)
        for a, b in zip(ARM, ARM[1:]):
            if a + s in m and b + s in m:
                if _rise(m[a + s], m[b + s]) > RISING or sign * (m[b + s][0] - m[a + s][0]) < -INWARD * h:
                    flag("turned", b + s)
        if "SHOULDER" + s in m:
            shoulder = m["SHOULDER" + s]
            if not SHOULDER_WIDTH[0] * h <= sign * shoulder[0] <= SHOULDER_WIDTH[1] * h:
                flag("shoulder", "SHOULDER" + s)
            if "NECK" in m and not SHOULDER_DROP[0] * h <= m["NECK"][2] - shoulder[2] <= SHOULDER_DROP[1] * h:
                flag("shoulder", "SHOULDER" + s)
            for name in ("WRIST" + s, "HAND_TIP" + s):
                if name in m and m[name][2] > shoulder[2] + ABOVE_SHOULDER * h:
                    flag("raised", name)
        for a, b in (("HIP", "KNEE"), ("KNEE", "ANKLE")):
            if a + s in m and b + s in m and m[a + s][2] <= m[b + s][2]:
                flag("order", a + s, b + s)
        for name in (n for n in m if n.endswith(s)):
            if sign * m[name][0] < -0.02 * h:
                flag("side", name)
    for a, b, low, high in SEGMENTS:
        left, right = length(a, b, "_L"), length(a, b, "_R")
        if left and right and abs(left - right) > UNEVEN * max(left, right):
            middle = 0.5 * (low + high)
            s = "_L" if abs(left - middle) >= abs(right - middle) else "_R"
            blame("uneven", a + s, b + s)
    if "plane" in rules and len(body.points):
        trunk = body.points[(body.points[:, 2] > 0.5 * h) & (body.points[:, 2] < 0.75 * h)]
        middle = float(np.median(trunk[:, 1])) if len(trunk) else float(np.median(body.points[:, 1]))
        for name, point in m.items():
            limit = TRUNK_DEPTH if name.startswith(("SHOULDER", "HIP")) else ARM_DEPTH if LIMBS.get(name, "")[
                :3] == "arm" else None
            if limit is not None and abs(point[1] - middle) > limit * h:
                flag("plane", name)
    line = [n for n in ("HEAD_TOP", "CHIN", "NECK", "GROIN") if n in m]
    for a, b in zip(line, line[1:]):
        if m[a][2] <= m[b][2]:
            flag("order", a, b)
    for a, b in itertools.combinations(sorted(m), 2):
        if LIMBS.get(a) != LIMBS.get(b) and np.linalg.norm(m[a] - m[b]) < APART * h:
            flag("together", a, b)
    if "off_body" in rules and len(body.points):
        surface = np.asarray(body.points, dtype=np.float64)
        for name in sorted(m):
            if np.min(np.linalg.norm(surface - m[name], axis=1)) > OFF_BODY * h:
                flag("off_body", name)
    return out


def fit_view(width, height, region_width, region_height, lens, sensor=36.0, margin=1.15, band=0.0, top=0.0):
    """(distance, shift) of the orthographic view that shows ``width`` x ``height`` (scene units, times ``margin``)
    whole in a region of that many pixels, between a ``band`` of pixels kept clear at its bottom (the hint) and ``top``
    pixels kept clear at its top (the overlays drawn there): the view's centre goes ``shift`` scene units below the
    framed middle (above it when ``top`` is the larger). Blender's orthographic view shows
    ``2 * distance * sensor / lens`` across the region's longer side (``BKE_camera_params_compute_viewplane``)."""
    usable = max(float(region_height) - float(band) - float(top), 1.0)
    per_unit = min(float(region_width) / (margin * float(width)), usable / (margin * float(height)))   # Pixels.
    distance = max(float(region_width), float(region_height)) * float(lens) / (2.0 * float(sensor) * per_unit)
    return distance, 0.5 * (float(band) - float(top)) / per_unit


def fit_distance(width, height, region_width, region_height, lens, sensor=36.0, margin=1.15):
    """``fit_view``'s distance with no band."""
    return fit_view(width, height, region_width, region_height, lens, sensor, margin)[0]


def cycle(near, previous):
    """The marker a press takes among ``near`` (nearest first): the nearest, or the one after ``previous`` when the
    press repeats one on the same spot (Blender's select-cycle: each press takes the next of markers stacked there)."""
    if not near:
        return None
    if previous in near:
        return near[(near.index(previous) + 1) % len(near)]
    return near[0]
