# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' marker modal: its markers, their labels and links, its hints, and the open session's state
(``rig_auto_markers`` draws and runs it; doc/angelo/rigging.rst, "Rig from Markers")."""

import numpy as np

from . import rig_auto_hands as hands
from .ui_text import n_

LABELS = {"HEAD_TOP": n_("Head top"), "CHIN": n_("Chin"), "NECK": n_("Neck"), "GROIN": n_("Groin"),
          "SHOULDER_L": n_("Left shoulder"), "SHOULDER_R": n_("Right shoulder"), "ELBOW_L": n_("Left elbow"),
          "ELBOW_R": n_("Right elbow"), "WRIST_L": n_("Left wrist"), "WRIST_R": n_("Right wrist"),
          "HAND_TIP_L": n_("Left middle fingertip"), "HAND_TIP_R": n_("Right middle fingertip"),
          "HIP_L": n_("Left hip"),
          "HIP_R": n_("Right hip"), "KNEE_L": n_("Left knee"), "KNEE_R": n_("Right knee"),
          "ANKLE_L": n_("Left ankle"), "ANKLE_R": n_("Right ankle"), "HEEL_L": n_("Left heel"),
          "HEEL_R": n_("Right heel"), "BALL_L": n_("Left ball of foot"), "BALL_R": n_("Right ball of foot"),
          "TOE_L": n_("Left toes"), "TOE_R": n_("Right toes"), **hands.LABELS}
LINKS = [("HEAD_TOP", "CHIN"), ("CHIN", "NECK"), ("NECK", "GROIN")] + [
    (a + s, b + s) for s in ("_L", "_R") for a, b in (
        ("SHOULDER", "ELBOW"), ("ELBOW", "WRIST"), ("WRIST", "HAND_TIP"), ("HIP", "KNEE"), ("KNEE", "ANKLE"),
        ("ANKLE", "HEEL"), ("ANKLE", "BALL"), ("BALL", "TOE"))] + [
    ("NECK", "SHOULDER_L"), ("NECK", "SHOULDER_R"), ("GROIN", "HIP_L"), ("GROIN", "HIP_R")] + hands.LINKS
HINT = n_("Drag a marker; rings are fingertips to place if the fingers are spread or curled  ·  F Frame Hand  ·  "
          "M Mirror: {mirror}  ·  R Find Again  ·  Enter Build Rig  ·  Esc Cancel")
CHECK_HINT = n_("Check every marker. Hollow ones are guesses ({guessed}) or look doubtful ({doubtful}): drag each onto "
                "its joint  ·  F Frame Hand  ·  M Mirror: {mirror}  ·  R Find Again  ·  Enter Build Rig  ·  "
                "Esc Cancel")
WARN_HINT = n_("Hollow markers never moved: {count}. Press Enter again to build anyway, or drag them onto their joints "
               "first")
AWAY_HINT = n_("Point at the 3D view to use the markers' keys (Enter, Esc, F, M, R)")
BUILDING = n_("Building the rig…")
OPEN = n_("The rig markers are already open")
PICK = 14      # px at a UI scale of 1: a press this near a marker takes it
HINT_BAND = 112  # px at a UI scale of 1: kept clear at the view's bottom for the hint, above Angelo's bottom pills
HINT_Y = 64     # px at a UI scale of 1: the hint's baseline (its second line, when it wraps, goes above)
TOP_GAP = 8     # px at a UI scale of 1: between the overlays at the view's top and the nearest marker
DOT = 6        # px: a marker's radius
NAVIGATION = {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE',
              'NDOF_MOTION', 'NUMPAD_PERIOD'}


class Session:
    """The open modal's markers (world space) and what it shows."""

    def __init__(self, mesh, markers, body, region, view, guessed=(), check=(), placed=(), tips=()):
        self.mesh, self.markers, self.body = mesh, markers, body
        self.tips = set(tips)         # Fingertips set (stored, or moved here); the others follow their hands.
        self.framed = None            # The hand F framed ("L" or "R"), or None: the whole body.
        self.front = None             # The opening view, for F to come back to.
        self.guessed = set(guessed)   # Not found on the mesh, not moved yet.
        self.check = set(check)       # Doubtful, or stored by someone other than the person: not moved yet.
        self.placed = set(placed)     # The person's: moved here, or placed by them before (the ledger).
        self.region, self.view, self.area = region, view, None
        self.hover = self.drag = self.picked = None
        self.mirror = True
        self.armed = self.warned = False   # Enter builds only after the person's own pointer in the view.
        self.away = False             # The pointer is outside the view (its keys are not the modal's then).
        self.building = False         # Enter pressed: the build runs; only "Building the rig…" is drawn.

    def hollow(self):
        return (self.guessed | self.check) - self.placed

    def partner(self, name):
        if name.endswith("_L"):
            return name[:-2] + "_R"
        if name.endswith("_R"):
            return name[:-2] + "_L"
        return None

    def _placed(self, name):
        self.placed.add(name)
        if hands.is_tip(name):
            self.tips.add(name)
        self.guessed.discard(name)
        self.check.discard(name)

    def move(self, name, world):
        self.markers[name] = np.asarray(world, dtype=np.float64)
        self._placed(name)
        self.warned = False
        if not self.mirror:
            hands.follow(self)
            return
        local = self.body.from_world(world)
        other = self.partner(name)
        if other is None:   # A midline marker stays on the midline.
            local[0] = 0.0
            self.markers[name] = self.body.to_world(local)
        elif other in self.markers:
            self.markers[other] = self.body.to_world(local * np.array([-1.0, 1.0, 1.0]))
            self._placed(other)
        hands.follow(self)   # Unset fingertips go with their wrists and middle fingertips.
