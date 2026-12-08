# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Twist limits by role: how far a bone may turn about its own length (doc/angelo/rigging.rst, "Twist limits").
Plain data, no Blender dependency; ``rig_twist`` reads and writes them on a rig.

**Twist** is a joint's rotation about the bone's own axis (its Y), split from the swing that points the bone elsewhere
(swing-twist: ``q = swing * twist``, the twist applied first in the bone's own frame). A joint's twist is measured
from its role parent as it was at rest (any twist segments between, as in a Rigify forearm, ride along): the forearm's
from the upper arm, the head's from the neck.

**Ranges** (``RANGE``, degrees each way from rest), one per joint: typical active ranges of motion (the American
Academy of Orthopaedic Surgeons' published values: shoulder internal 70 and external 90 rotation, forearm pronation and
supination 80, cervical rotation 80, thoracolumbar rotation 45, hip internal and external rotation 45, ankle inversion
35; the knee's tibial rotation about 40 with the knee bent). A range is symmetric at the larger of its two sides, so a
rest that is the body's neutral never has a valid twist cut. Rigs put one anatomical turn in different bones
(pronation on the forearm in a Mixamo rig, on the hand in a Rigify one; looking aside on the neck, the head or both;
the trunk's turn over up to three spine bones), so each of those bones may carry all of its turn: a turn split over
several bones is bounded bone by bone, not in total. The forearm can rest far from neutral (palms forward rather than
down or in), so its range is shifted by the rest's supination where the elbow shows it (``forearm_range``).

``clamp`` turns every limited bone of a pose back within its range in one walk root outward: each bone's twist is
measured against its role parent's final frame, so a parent turned back hands its children their real frame (they keep
where they point; a twist about a bone's own axis moves no joint below it). The swing is never changed.
"""

import math

from .body_ik_limits import IDENTITY, conj, qmul

# Degrees each way from rest, by role (module doc). Roles not listed (hips, clavicles, toes, fingers) are not limited.
RANGE = {"Spine": 45.0, "Chest": 45.0, "UpperChest": 45.0, "Neck": 80.0, "Head": 80.0}
for _side in ("Left", "Right"):
    RANGE.update({_side + "UpperArm": 90.0, _side + "LowerArm": 80.0, _side + "Hand": 80.0,
                  _side + "UpperLeg": 45.0, _side + "LowerLeg": 40.0, _side + "Foot": 35.0})
PRONATION = SUPINATION = 80.0   # Forearm, from neutral (thumb forward with the palm toward the body or down).
FOREARM = ("LowerArm", "Hand")   # A side's pronating bones: their ranges shift with the rest's supination.


def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return tuple(x / n for x in v) if n > 1e-12 else (0.0, 0.0, 0.0)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _wrap(theta):
    """``theta`` in (-pi, pi]."""
    theta = math.fmod(theta + math.pi, 2.0 * math.pi)
    if theta <= 0.0:
        theta += 2.0 * math.pi
    return theta - math.pi


def twist_angle(q):
    """The twist of the local rotation ``q`` ((w, x, y, z)) about its own Y axis, radians in (-pi, pi]; 0 when the
    swing is a half turn (the twist is undefined there)."""
    w, y = q[0], q[2]
    if abs(w) < 1e-9 and abs(y) < 1e-9:
        return 0.0
    return _wrap(2.0 * math.atan2(y, w))


def with_twist(q, theta):
    """``q`` with its swing kept and its twist about Y set to ``theta``."""
    now = twist_angle(q)
    turn = (math.cos((theta - now) / 2.0), 0.0, math.sin((theta - now) / 2.0), 0.0)
    return qmul(q, turn)   # Twist applied first, in the bone's own frame: q = swing * twist.


def ranges(roles, stored=None, forearm=None):
    """{role: (low, high) radians} for the ``roles`` a rig has: a range stored on the rig (``stored``: {role: (low,
    high)}) where there is one, else the role's own (``RANGE``), a pronating bone's shifted by its rest (``forearm``:
    {role: (low, high)} from ``forearm_range``)."""
    stored, forearm = stored or {}, forearm or {}
    out = {}
    for role in roles:
        if role in stored:
            low, high = stored[role]
            out[role] = (min(float(low), 0.0), max(float(high), 0.0))
            continue
        if role not in RANGE:
            continue
        if role in forearm:
            out[role] = forearm[role]
            continue
        r = math.radians(RANGE[role])
        out[role] = (-r, r)
    return out


def rest_supination(side, distal, neutral, thumb_side):
    """The rest's supination from neutral, radians (palms forward from a T pose is about +pi/2, palms back about
    -pi/2): the turn about the forearm's ``distal`` direction from ``neutral`` (where the thumb points with the forearm
    neutral) to ``thumb_side`` (from the little finger's knuckle to the index finger's). All in one right-handed frame
    (the armature's: a mirroring object transform makes a left arm a right one there, ``rig_twist._forearm``). None
    when either shows no direction square to the forearm.

    Neutral is the thumb toward the side the elbow flexes to (thumb up with the elbow bent at a right angle and the
    upper arm down; palm down in a T pose, toward the thigh with the arm down: both thumb forward). Supination turns
    the thumb from neutral toward ``side * (neutral x distal)``: outward with the elbow bent, up in a T pose."""
    d = _unit(distal)
    n = _unit(tuple(a - d[i] * _dot(neutral, d) for i, a in enumerate(neutral)))
    t = _unit(tuple(a - d[i] * _dot(thumb_side, d) for i, a in enumerate(thumb_side)))
    if _dot(n, n) < 0.5 or _dot(t, t) < 0.5:
        return None
    sign = 1.0 if side == "Left" else -1.0
    u = tuple(sign * c for c in _cross(n, d))
    return math.atan2(_dot(t, u), _dot(t, n))


def forearm_range(side, rest, bone_y, distal):
    """The pronating bones' (low, high) twist range, radians about the bone's own Y, for a rest ``rest`` radians
    supinated (``rest_supination``, same frame): supination ``SUPINATION`` and pronation ``PRONATION`` from neutral,
    the rest always inside (a range never forbids the rest pose). ``bone_y``: the bone's Y axis at rest, ``distal``: the
    forearm's direction toward the hand. Supination is a negative turn about a distal Y on the left side, a positive
    one on the right (the sides mirror). A range may reach past a half turn (a far rest); the clamp reads twists on the
    range's side of the seam (``hold``)."""
    low, high = -math.radians(PRONATION) - rest, math.radians(SUPINATION) - rest   # In supination, from rest.
    low, high = min(low, 0.0), max(high, 0.0)
    k = (-1.0 if side == "Left" else 1.0) * (1.0 if _dot(bone_y, distal) >= 0.0 else -1.0)
    a, b = k * low, k * high
    return (min(a, b), max(a, b))


def unclear_range():
    """The pronating bones' range when the rest shows no neutral (a straight elbow: the hand's turn at rest could be
    the forearm's or the upper arm's roll, in any split): a provisional whole pronation-to-supination arc each way, wide
    though a rest far from neutral can still need more; the person sets the real one (``rig_twist`` marks the bone to
    check)."""
    r = math.radians(PRONATION + SUPINATION)
    return (-r, r)


def nearest(theta, low, high):
    """``theta``'s representation (theta + 2 pi k) nearest the interval [low, high] (inside it when one is)."""
    best = None
    for k in (-2, -1, 0, 1, 2):
        rep = theta + 2.0 * math.pi * k
        gap = max(low - rep, rep - high, 0.0)
        if best is None or gap < best[0] - 1e-12:
            best = (gap, rep)
    return best[1]


def inside(theta, low, high):
    """Whether some representation of ``theta`` lies in [low, high]."""
    rep = nearest(theta, low, high)
    return low <= rep <= high


def hold(theta, low, high, previous=None):
    """(the representation read, the value held): ``theta`` read continuing from ``previous`` (a bake's frame before),
    else on the interval's side of the seam; then held to [low, high]."""
    rep = previous + _wrap(theta - previous) if previous is not None else nearest(theta, low, high)
    return rep, min(max(rep, low), high)


def clamp(order, parent, rest_rel, rotation, limits, keep=(), previous=None, left=None, follow=None, over=None,
          turned=None):
    """Turn each bone's twist back within its range, in place, in one walk root outward: each bone is measured against
    its role parent's final frame.

    ``order``: the roles parents first; ``parent``: {role: role parent or None}; ``rest_rel``: {role: the rotation
    from its role parent's rest frame to its own (quaternion)}; ``rotation``: {role: its armature rotation}; ``limits``:
    {role: (low, high) radians, low <= 0 <= high, less than a full turn apart}; ``keep``: roles whose armature rotation
    stays (only checked); ``follow``: {role: its local rotation} for roles that keep their own values and so move with
    their parent (their armature rotation is recomputed; only checked). ``previous``: {role: twist read on the frame
    before}, updated: a bake reads each frame continuing from it. ``left``: receives the roles still past their range;
    ``over``: {role: radians past its range}, for those; ``turned``: {role: the radians it was turned about its own
    length}, for the roles turned back. Returns the roles turned back."""
    held = []
    follow = follow or {}
    for role in order:
        p = parent.get(role)
        if p is None or p not in rotation or (role not in rotation and role not in follow):
            continue
        base = qmul(rotation[p], rest_rel[role])
        if role in follow:
            rotation[role] = qmul(base, follow[role])
        if role not in limits:
            continue
        local = qmul(conj(base), rotation[role])
        low, high = limits[role]
        last = previous.get(role) if previous is not None else None
        rep, wanted = hold(twist_angle(local), low, high, last)
        if previous is not None:
            previous[role] = rep
        if abs(wanted - rep) <= 1e-9:
            continue
        if role in keep or role in follow:
            if left is not None:
                left.append(role)
            if over is not None:
                over[role] = abs(wanted - rep)
            continue
        rotation[role] = qmul(base, with_twist(local, wanted))
        if turned is not None:
            turned[role] = wanted - rep
        held.append(role)
    return held


def pick_frames(held, frames, budget):
    """The bake frames to read back, at most ``budget`` (none for 0, the clip's last for 1): the clip's first and last;
    then, greedily, the
    frames that cover the most held roles not yet covered (so one frame every role was held on covers them all), while
    slots last; then each role's last held frame while they fit; then frames spread over the clip by the slots left,
    skipping ones already picked. ``held``: {role: the frames its request was held on, in order}."""
    frames = list(frames)
    if not frames or budget <= 0:
        return []
    if budget == 1:
        return [frames[-1]]
    picked = [frames[0]] if frames[0] == frames[-1] else [frames[0], frames[-1]]

    def take(frame):
        if frame not in picked and len(picked) < budget:
            picked.append(frame)
            return True
        return False
    covering = {}
    for role, at in held.items():
        for frame in at:
            covering.setdefault(frame, set()).add(role)
    uncovered = {role for role, at in held.items() if at and not set(at) & set(picked)}
    while uncovered and len(picked) < budget:
        frame = max(sorted(covering), key=lambda f: len(covering[f] & uncovered))
        if not covering[frame] & uncovered:
            break
        take(frame)
        uncovered -= covering[frame]
    for frame in sorted({at[-1] for at in held.values() if at}):
        take(frame)
    rest = [f for f in frames if f not in picked]
    room = budget - len(picked)
    if room > 0 and rest:
        for i in range(room):
            take(rest[round(i * (len(rest) - 1) / max(room - 1, 1))] if room > 1 else rest[len(rest) // 2])
    return sorted(picked)


__all__ = ("RANGE", "IDENTITY", "twist_angle", "with_twist", "ranges", "rest_supination", "forearm_range",
           "unclear_range", "nearest", "inside", "hold", "clamp", "pick_frames")
