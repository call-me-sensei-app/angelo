# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The marker modal's fingertips (doc/angelo/rigging.rst, "Fingers"; the data rules are ``rig_auto_fingers``).

* Every hand shows its thumb, index, ring and little fingertips beside its middle fingertip (the hand's end), joined to
  the wrist. An unset fingertip (never placed) is a small open ring where the finger goes when it follows the hand,
  and follows the wrist and middle fingertip as they move; it is no guess and never stored. Dragging one sets it
  (and its mirror, with M on); a set fingertip is a marker like the others, hollow while it is to check.
* **F** frames the hand nearer the pointer, filling the view; F again frames the whole body. Orbit, pan and zoom work
  as always.
"""

import numpy as np

from . import rig_auto_fingers, rig_auto_review
from .ui_text import n_

LABELS = {"THUMB_TIP_L": n_("Left thumb tip"), "THUMB_TIP_R": n_("Right thumb tip"),
          "INDEX_TIP_L": n_("Left index fingertip"), "INDEX_TIP_R": n_("Right index fingertip"),
          "RING_TIP_L": n_("Left ring fingertip"), "RING_TIP_R": n_("Right ring fingertip"),
          "PINKY_TIP_L": n_("Left little fingertip"), "PINKY_TIP_R": n_("Right little fingertip")}
LINKS = [("WRIST" + s, d + "_TIP" + s) for s in ("_L", "_R") for d in rig_auto_fingers.DIGITS]
TIP = 0.7        # a fingertip's dot, of a marker's
HAND_FILL = 1.5  # the framed hand's points span this share of the view's shorter side, inverted (margin)


def is_tip(name):
    return name in rig_auto_fingers.MARKERS


def follow(session):
    """Put every unset fingertip where its finger goes following its hand (the session's wrists and middle
    fingertips, world space)."""
    body = session.body
    local = {n: body.from_world(p) for n, p in session.markers.items() if not is_tip(n)}
    for name, point in rig_auto_fingers.defaults(local, getattr(body, "hands", None)).items():
        if name not in session.tips:
            session.markers[name] = body.to_world(point)


def complete(stored, placed, body, world):
    """Add the fingertips to ``world`` (the body's markers, world space): stored ones as set (``stored``: the mesh's
    stored markers), the rest following their hands. Returns (set fingertips, fingertips to check): a stored one the
    person did not place is to check, as is a set one out of any hand's reach."""
    tips = {n for n in stored if is_tip(n)}
    for name in tips:
        world[name] = stored[name]
    local = {n: body.from_world(p) for n, p in world.items()}
    for name, point in rig_auto_fingers.defaults(local, getattr(body, "hands", None)).items():
        if name not in tips:
            world[name] = body.to_world(point)
    check = {n for n in tips if n not in placed}
    check |= set(rig_auto_fingers.doubtful({n: body.from_world(p) for n, p in world.items()}, tips))
    return tips, check - set(placed)


def hand_points(session, side):
    names = ["WRIST_" + side, "HAND_TIP_" + side] + ["%s_TIP_%s" % (d, side) for d in rig_auto_fingers.DIGITS]
    return [session.markers[n] for n in names if n in session.markers]


def nearer_hand(session, screen, x, y):
    """"L" or "R": the hand whose wrist is nearer the pointer on screen (``screen``: {marker: (x, y)})."""
    def distance(side):
        p = screen.get("WRIST_" + side)
        return float("inf") if p is None else (p[0] - x) ** 2 + (p[1] - y) ** 2
    return min(("L", "R"), key=distance)


def frame_hand(rv3d, session, side, region, lens, band=0.0, top=0.0):
    """Centre the view on ``side``'s hand and zoom so its markers fill it between the ``band`` and ``top`` pixels kept
    clear at the view's bottom and top (``rig_auto_review.fit_view``); the view's turn is kept."""
    from mathutils import Vector
    points = np.array(hand_points(session, side), dtype=np.float64)
    if not len(points):
        return
    centre = points.mean(axis=0)
    span = max(float(np.linalg.norm(points - centre, axis=1).max()) * 2.0, 0.02 * session.body.height)
    distance, shift = rig_auto_review.fit_view(span, span, region.width, region.height, lens, margin=HAND_FILL,
                                                band=band, top=top)
    up = rv3d.view_rotation @ Vector((0.0, 1.0, 0.0))   # The view's up, whatever its turn.
    rv3d.view_location = Vector(tuple(centre)) - shift * up
    rv3d.view_distance = distance
