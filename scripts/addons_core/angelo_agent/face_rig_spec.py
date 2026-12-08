# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions' one description of a face: its landmarks and the expression shapes made from them. No Blender.

The expression names are Apple ARKit's public blend-shape list (52 coefficients, ``ARFaceAnchor.BlendShapeLocation``),
which face-tracking apps record and engines read; Angelo writes them with ARKit's own spelling so a recording or an
engine finds them without a mapping. "Left" and "Right" are the character's own sides, as in ARKit (``eyeBlinkLeft``
closes the character's left eye, which is on the viewer's right).

Landmarks are points in the head's space (the face mesh's object space): the hand tool shows each as a marker the
person confirms or moves, the agent passes them or accepts the proposed ones, and ``validate`` checks them the same
way for both. doc/angelo/face_expressions.rst is the contract.
"""

import math
from types import MappingProxyType

from . import lazy_import
from .display_text import Text
from .ui_text import n_

np = lazy_import.module("numpy", globals(), "np")   # The registry's bare-python import (lazy_import).

EYES = ("eyeBlinkLeft", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft", "eyeSquintLeft",
        "eyeWideLeft", "eyeBlinkRight", "eyeLookDownRight", "eyeLookInRight", "eyeLookOutRight", "eyeLookUpRight",
        "eyeSquintRight", "eyeWideRight")
JAW = ("jawForward", "jawLeft", "jawRight", "jawOpen")
MOUTH = ("mouthClose", "mouthFunnel", "mouthPucker", "mouthLeft", "mouthRight", "mouthSmileLeft", "mouthSmileRight",
         "mouthFrownLeft", "mouthFrownRight", "mouthDimpleLeft", "mouthDimpleRight", "mouthStretchLeft",
         "mouthStretchRight", "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
         "mouthPressLeft", "mouthPressRight", "mouthLowerDownLeft", "mouthLowerDownRight", "mouthUpperUpLeft",
         "mouthUpperUpRight")
BROWS = ("browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight")
CHEEKS = ("cheekPuff", "cheekSquintLeft", "cheekSquintRight")
NOSE = ("noseSneerLeft", "noseSneerRight")
TONGUE = ("tongueOut",)
SHAPES = EYES + JAW + MOUTH + BROWS + CHEEKS + NOSE + TONGUE   # ARKit's 52, in its documentation's groups.
# Vertices of the chosen meshes together past which the operators refuse before any work (unless the caller allows
# large meshes): the largest measured size whose landmarks (9.3 s) and expressions (6.8 s) each fit the agent's turn
# budget (wrapped_op_budget.TURN_BUDGET_S, 10 s) on the Linux build VM (c2d, 2026-11-27, synthetic heads, max of 3);
# 500,000 took 15.0 s and 11.6 s. Slower machines take longer: the shared typed-operation bound comes from Mac 1 and
# Windows timings (wrapped_op_budget.bound_from_timings).
MAX_VERTICES = 300_000
GROUPS = (("EYES", EYES), ("JAW", JAW), ("MOUTH", MOUTH), ("BROWS", BROWS), ("CHEEKS", CHEEKS), ("NOSE", NOSE),
          ("TONGUE", TONGUE))

# Landmarks: (name, required). A missing optional one is derived from the others and named in the notes.
LANDMARKS = (
    ("EYE_L", True), ("EYE_R", True),            # Eye centres: the eyeball's centre when the eye has one.
    ("NOSE_TIP", True),
    ("MOUTH_L", True), ("MOUTH_R", True),        # The mouth's corners.
    ("LIP_UPPER", False), ("LIP_LOWER", False),  # The lips' front-most points on the middle line.
    ("CHIN", True),
    ("BROW_L", False), ("BROW_R", False),        # The middle of each brow, on the skin.
    ("JAW", False),                              # The jaw's hinge, on the middle line (its axis runs side to side).
    ("TONGUE", False),                           # A point on the tongue: the loose part nearest it is the tongue.
)
NAMES = tuple(name for name, _ in LANDMARKS)
# What the person reads for each landmark and check (the card's rows, the operators' reports), in their language.
LANDMARK_NAMES = MappingProxyType({
    "EYE_L": n_("Left eye"), "EYE_R": n_("Right eye"), "NOSE_TIP": n_("Nose tip"), "MOUTH_L": n_("Left mouth corner"),
    "MOUTH_R": n_("Right mouth corner"), "LIP_UPPER": n_("Upper lip"), "LIP_LOWER": n_("Lower lip"), "CHIN": n_("Chin"),
    "BROW_L": n_("Left brow"), "BROW_R": n_("Right brow"), "JAW": n_("Jaw hinge"), "TONGUE": n_("Tongue")})
CHECK_NAMES = MappingProxyType({
    "all_shapes": n_("All 52 shapes"), "every_shape_moves": n_("Every shape moves"), "no_folds": n_("No folds"),
    "face_only": n_("Only the face moves"), "sides_mirror": n_("Left and right mirror"),
    "landmarks_trusted": n_("Landmarks found on the face")})
REQUIRED = tuple(name for name, required in LANDMARKS if required)
FACE_REACH = 50.0   # Eye spacings from the eyes' midpoint within which every landmark lies (a face spans about 3).
MIN_EYE_SPACING = 1.0e-4   # Metres in head space: closer eyes are one point, not two.


def mirror_name(shape):
    """The other side's shape (``eyeBlinkLeft`` <-> ``eyeBlinkRight``); a middle shape is its own."""
    if shape.endswith("Left"):
        return shape[:-4] + "Right"
    if shape.endswith("Right"):
        return shape[:-5] + "Left"
    return shape


def side_of(shape):
    """+1 for the character's left, -1 for its right, 0 for a middle shape."""
    return 1 if shape.endswith("Left") else -1 if shape.endswith("Right") else 0


def normalized(name):
    """A shape or channel name reduced for matching: lower case, letters and digits only; ``_L``/``.L``/``L``
    suffixes read as Left and ``_R`` as Right (``eye_blink_L``, ``EyeBlinkLeft``, ``eyeBlink.L`` all match)."""
    text = "".join(ch for ch in str(name) if ch.isalnum() or ch in "_.- ").strip()
    lowered = text.lower()
    for marks, word in ((("_l", ".l", "-l", " l"), "left"), (("_r", ".r", "-r", " r"), "right")):
        for mark in marks:
            if lowered.endswith(mark):
                lowered = lowered[:-len(mark)] + word
                break
    return "".join(ch for ch in lowered if ch.isalnum())


# Read-only, as every table a validator reads (read_only).
CANONICAL = MappingProxyType({normalized(shape): shape for shape in SHAPES})


def canonical(name):
    """The ARKit shape a name stands for, or None (``EyeBlinkLeft`` and ``eye_blink_L`` are ``eyeBlinkLeft``)."""
    return CANONICAL.get(normalized(name))


def _named(name):
    """A landmark in a refusal: its ID in the English the agent reads, its name in the person's language where shown
    (``display_text.shown`` translates a ``Text`` field by its template; v5 break-it review, N5)."""
    text = str.__new__(Text, name)
    text.template, text.fields = LANDMARK_NAMES.get(name, name), {}
    return text


def _point(value, what):
    if (not isinstance(value, (list, tuple)) or len(value) != 3 or
            any(isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) for c in value)):
        raise ValueError(Text(n_("{name} must be [x, y, z] in the head's space"), name=_named(what)))
    return (float(value[0]), float(value[1]), float(value[2]))


def validate(landmarks):
    """The canonical landmarks: ``{name: (x, y, z)}``; ValueError naming the first thing wrong.

    Checks what any face shares, whatever its proportions: both eyes and both mouth corners on their own sides of the
    middle, the eyes above the mouth, the chin below the mouth and the nose between, read in the face's own frame so
    a tilted or turned head passes as well as an upright one."""
    if not isinstance(landmarks, dict):
        raise ValueError(Text(n_("The landmarks must be an object of named points")))
    extra = set(landmarks) - set(NAMES)
    if extra:
        raise ValueError(Text(n_("Unknown landmarks: {names}"), names=", ".join(sorted(map(str, extra)))))
    missing = [name for name in REQUIRED if landmarks.get(name) is None]
    if missing:
        raise ValueError(Text(n_("Missing landmarks: {names}"), names=", ".join(missing)))
    out = {name: _point(value, name) for name, value in landmarks.items() if value is not None}
    # Within reach of the face, measured by the face itself (a millimetre mesh far from its origin is fine).
    centre = 0.5 * (np.asarray(out["EYE_L"]) + np.asarray(out["EYE_R"]))
    spacing = float(np.linalg.norm(np.subtract(out["EYE_L"], out["EYE_R"])))
    for name, point in out.items():
        if spacing > 0.0 and np.linalg.norm(np.asarray(point) - centre) > FACE_REACH * spacing:
            raise ValueError(Text(n_("{name} is far off the face: more than {reach} eye spacings from the eyes"),
                                  name=_named(name), reach="%g" % FACE_REACH))
    from . import face_rig_frame   # Local: the frame module imports this one.
    frame = face_rig_frame.Frame.from_landmarks(out)
    local = {name: frame.to_local(point) for name, point in out.items()}
    if local["MOUTH_L"][0] <= 0.0 or local["MOUTH_R"][0] >= 0.0:
        raise ValueError(Text(n_("{left} must be on the character's left of the face's middle and {right} on its "
                                 "right"), left=_named("MOUTH_L"), right=_named("MOUTH_R")))
    mouth_y = 0.5 * (local["MOUTH_L"][1] + local["MOUTH_R"][1])
    if not local["CHIN"][1] < mouth_y < 0.0:
        raise ValueError(Text(n_("The mouth must be below the eyes and the chin below the mouth")))
    if not mouth_y < local["NOSE_TIP"][1] < 0.0:
        raise ValueError(Text(n_("The nose tip must be between the eyes and the mouth")))
    if local["NOSE_TIP"][2] <= 0.0:
        raise ValueError(Text(n_("The nose tip must be in front of the eyes")))
    for name in ("LIP_UPPER", "LIP_LOWER"):
        if name in local and not local["CHIN"][1] < local[name][1] < local["NOSE_TIP"][1]:
            raise ValueError(Text(n_("{name} must be between the nose tip and the chin"), name=_named(name)))
    if "LIP_UPPER" in local and "LIP_LOWER" in local and local["LIP_UPPER"][1] < local["LIP_LOWER"][1]:
        raise ValueError(Text(n_("{upper} must be above {lower}"), upper=_named("LIP_UPPER"),
                              lower=_named("LIP_LOWER")))
    for name, sign in (("BROW_L", 1), ("BROW_R", -1)):
        if name in local and (local[name][1] <= 0.0 or local[name][0] * sign <= 0.0):
            raise ValueError(Text(n_("{name} must be above the eyes on its own side"), name=_named(name)))
    return out
