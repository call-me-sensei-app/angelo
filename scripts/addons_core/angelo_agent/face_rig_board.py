# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The face control board's layout and mapping (doc/angelo/face_expressions.rst, "Controls"). No Blender.

A board of controls an animator poses: 2D pads (the jaw, the mouth, each mouth corner, each eye, both eyes together,
each brow) and 1D sliders (lids, squints, cheeks, nose, lips, tongue). Each control moves within -1..1 of its range
along its board axes (x across, y up, as the face sees it: + x towards the character's left); every ARKit shape is
driven by a sum of control terms, clamped to 0..1, plus the shape's own capture value (a recorded take keys that,
so hand animation on the controls adds to it).

``CONTROLS`` is (name, kind, (x, y) board place in eye spacings); ``TERMS`` maps each shape to
[(control, axis, sign)], axis "x" or "y"; sign +1 reads the positive half of the axis, -1 the negative half.
"""

from .face_rig_spec import SHAPES

PAD, SLIDER = "PAD", "SLIDER"

CONTROLS = (
    ("Look", PAD, (0.0, 0.55)),
    ("Eye.L", PAD, (0.55, 0.55)), ("Eye.R", PAD, (-0.55, 0.55)),
    ("Lids.L", SLIDER, (0.55, 0.2)), ("Lids.R", SLIDER, (-0.55, 0.2)),
    ("Squint.L", SLIDER, (0.85, 0.2)), ("Squint.R", SLIDER, (-0.85, 0.2)),
    ("Brow.L", PAD, (0.55, 0.95)), ("Brow.R", PAD, (-0.55, 0.95)), ("Brows.Inner", SLIDER, (0.0, 0.95)),
    ("Cheek.L", SLIDER, (0.85, -0.25)), ("Cheek.R", SLIDER, (-0.85, -0.25)), ("Cheeks.Puff", SLIDER, (0.0, -0.25)),
    ("Sneer.L", SLIDER, (0.3, -0.25)), ("Sneer.R", SLIDER, (-0.3, -0.25)),
    ("Corner.L", PAD, (0.6, -0.75)), ("Corner.R", PAD, (-0.6, -0.75)), ("Mouth", PAD, (0.0, -0.75)),
    ("UpperLip.L", SLIDER, (0.3, -0.5)), ("UpperLip.R", SLIDER, (-0.3, -0.5)),
    ("LowerLip.L", SLIDER, (0.3, -1.0)), ("LowerLip.R", SLIDER, (-0.3, -1.0)),
    ("Press.L", SLIDER, (0.85, -1.0)), ("Press.R", SLIDER, (-0.85, -1.0)),
    ("Roll", PAD, (0.0, -1.25)), ("Shrug", PAD, (0.55, -1.25)), ("Close", SLIDER, (-0.55, -1.25)),
    ("Jaw", PAD, (0.0, -1.65)), ("Jaw.Forward", SLIDER, (0.55, -1.65)), ("Tongue", SLIDER, (-0.55, -1.65)),
)


def _terms():
    t = {}
    for tag, word, out in (("L", "Left", 1), ("R", "Right", -1)):
        eye = "Eye." + tag
        t["eyeLookUp" + word] = [(eye, "y", 1), ("Look", "y", 1)]
        t["eyeLookDown" + word] = [(eye, "y", -1), ("Look", "y", -1)]
        t["eyeLookOut" + word] = [(eye, "x", out), ("Look", "x", out)]
        t["eyeLookIn" + word] = [(eye, "x", -out), ("Look", "x", -out)]
        t["eyeBlink" + word] = [("Lids." + tag, "y", -1)]
        t["eyeWide" + word] = [("Lids." + tag, "y", 1)]
        t["eyeSquint" + word] = [("Squint." + tag, "y", 1)]
        t["browOuterUp" + word] = [("Brow." + tag, "y", 1)]
        t["browDown" + word] = [("Brow." + tag, "y", -1)]
        t["cheekSquint" + word] = [("Cheek." + tag, "y", 1)]
        t["noseSneer" + word] = [("Sneer." + tag, "y", 1)]
        t["mouthSmile" + word] = [("Corner." + tag, "y", 1)]
        t["mouthFrown" + word] = [("Corner." + tag, "y", -1)]
        t["mouthStretch" + word] = [("Corner." + tag, "x", out)]
        t["mouthDimple" + word] = [("Corner." + tag, "x", -out)]
        t["mouthUpperUp" + word] = [("UpperLip." + tag, "y", 1)]
        t["mouthLowerDown" + word] = [("LowerLip." + tag, "y", -1)]
        t["mouthPress" + word] = [("Press." + tag, "y", 1)]
    t.update({
        "browInnerUp": [("Brows.Inner", "y", 1)], "cheekPuff": [("Cheeks.Puff", "y", 1)],
        "jawOpen": [("Jaw", "y", -1)], "jawLeft": [("Jaw", "x", 1)], "jawRight": [("Jaw", "x", -1)],
        "jawForward": [("Jaw.Forward", "y", 1)], "mouthLeft": [("Mouth", "x", 1)], "mouthRight": [("Mouth", "x", -1)],
        "mouthPucker": [("Mouth", "y", 1)], "mouthFunnel": [("Mouth", "y", -1)],
        "mouthRollUpper": [("Roll", "y", 1)], "mouthRollLower": [("Roll", "y", -1)],
        "mouthShrugUpper": [("Shrug", "y", 1)], "mouthShrugLower": [("Shrug", "y", -1)],
        "mouthClose": [("Close", "y", 1)], "tongueOut": [("Tongue", "y", 1)],
    })
    assert set(t) == set(SHAPES), set(SHAPES) ^ set(t)
    return t


TERMS = _terms()
NAMES = tuple(name for name, _, _ in CONTROLS)
assert all(control in NAMES for terms in TERMS.values() for control, _, _ in terms)


def expression(terms, scale, capture_var="cap"):
    """The driver's expression (Blender's simple-expression subset: no Python needed): the capture value plus each
    control term's positive part times ``scale`` (1 / the control's range), clamped to 0..1. Variables are named v0,
    v1... in ``terms`` order."""
    parts = [capture_var]
    for k, (_, _, sign) in enumerate(terms):
        parts.append("max(0, %sv%d * %.6g)" % ("-" if sign < 0 else "", k, scale))
    return "max(0, min(1, %s))" % " + ".join(parts)


def value(terms, positions, capture=0.0):
    """The same sum in Python, for tests: ``positions`` {control: (x, y)} in -1..1."""
    total = capture
    for control, axis, sign in terms:
        x, y = positions.get(control, (0.0, 0.0))
        total += max(0.0, sign * (x if axis == "x" else y))
    return max(0.0, min(1.0, total))
