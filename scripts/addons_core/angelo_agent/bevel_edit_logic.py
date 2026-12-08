# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Edit Bevels card's choices and words, without Blender (doc/angelo/bevel_edit.rst, "The card").

The card offers each value as a few steps the person can see at once (segmented controls) plus an exact width typed
in the scene's units. Steps are relative to what the bevels measure, so they mean the same on a ring and on a
building: the width's steps scale each bevel's own width (a mesh's narrow and wide bevels keep their proportion), the
segment counts include the measured count, and the shapes include **As Now** (each bevel's own profile) when the
measured profile is none of the named ones or the bevels differ. A value the person has not chosen is sent as "each
bevel's own", never as an average.
"""

import re
from struct import pack, unpack
from dataclasses import dataclass, field

from .ui_text import n_

# Width: multiples of each bevel's own width. 1 is "as they are".
WIDTH_STEPS = (0.5, 0.75, 1.0, 1.5, 2.0)
WIDTH_LABELS = {0.5: "½×", 0.75: "¾×", 1.0: "1×", 1.5: "1½×", 2.0: "2×"}   # i18n: numbers, the same in every language
SEGMENT_STEPS = (1, 2, 3, 4, 6, 8, 12)
# Shapes: Blender's bevel profile values, by what they look like.
# The Shape control's choices, in the Angelo context: Blender's own "Round" reads as rounding a number in some
# languages (German "Rund/Runden"), and Blender's catalogue answers first (i18n/shadowing.py).
SHAPE_CONTEXT = "Angelo"
SHAPES = ((0.25, n_("Chamfer", "Angelo")), (0.5, n_("Round", "Angelo")), (0.75, n_("Square", "Angelo")))
OWN_SHAPE = n_("As Now", "Angelo")
OWN = -1.0                  # The operator's "each bevel's own" for a profile (and 0 for segments and width).
MAX_WIDTH = 1e6            # mesh.bevel_edit's RNA hard maximum, in mesh units.

TITLE = n_("Edit Bevels")
WHY = n_("Change, rebuild or remove the bevels already in a mesh")
NO_MESH = n_("Select a mesh to edit its bevels")
NONE_FOUND = n_("No bevels found on {name}")
NONE_FOUND_HELP = n_("Edit Bevels finds chamfers and fillets: rows of faces that turn between two wider faces. "
                     "A bevel as wide as the faces beside it is not found.")
SOFTEN = n_("Bevel the Sharp Edges")
SOFTEN_HELP = n_("Edges where faces meet at more than 30° get a round bevel, which you can then change here.")
NOTHING_SHARP = n_("This mesh has no sharp edges to bevel")
REFUSED = n_("Some bevels can't be changed: their faces don't meet at a clear edge")
REBUILD_SETTINGS = n_("Some bevels need a shared segment count or profile. Choose Segments or Shape to rebuild them.")
NOT_REPRODUCED = n_("Some bevels can't be rebuilt exactly as they are, so they were left unchanged. "
                    "Remove them and bevel the edges again.")
ALL_REFUSED = n_("The bevels on {name} can't be changed")
ALL_REFUSED_HELP = n_("The faces beside them no longer meet along one edge (often because they were moved after "
                      "beveling), so there is no sharp edge to rebuild them from.")
WIDTH = n_("Width")
WIDTH_FIELD = n_("Exact Width")
SEGMENTS = n_("Segments")
SHAPE = n_("Shape")
REMOVE = n_("Remove Bevels")
APPLY, CANCEL = n_("Apply"), n_("Cancel")
BAD_WIDTH = n_("Type a width such as 2 mm, 0.5 cm or 0.002")

_UNITS = {"mm": 0.001, "cm": 0.01, "dm": 0.1, "m": 1.0, "km": 1000.0, "in": 0.0254, '"': 0.0254, "ft": 0.3048,
          "'": 0.3048, "µm": 1e-6, "um": 1e-6, "thou": 2.54e-5, "mil": 2.54e-5, "yd": 0.9144, "mi": 1609.344}
# Blender's scene length units (unit_settings.length_unit): what a bare typed number means there, in metres.
LENGTH_UNITS = {"MICROMETERS": 1e-6, "MILLIMETERS": 0.001, "CENTIMETERS": 0.01, "METERS": 1.0, "KILOMETERS": 1000.0,
                "THOU": 2.54e-5, "INCHES": 0.0254, "FEET": 0.3048, "YARDS": 0.9144, "MILES": 1609.344}
_NUMBER = re.compile(r"^\s*([0-9]*[.,]?[0-9]+(?:[eE][-+]?[0-9]+)?)\s*([a-zA-Zµ\"']*)\s*$")


def bare_unit(system, length_unit, unit_scale=1.0):
    """Metres one bare typed number means in a scene, as Blender's own fields read it: the scene's length unit when it
    names one, else a scene unit (metric: the unit scale's metres; imperial: feet)."""
    if system == 'NONE':
        return unit_scale
    if length_unit in LENGTH_UNITS:
        return LENGTH_UNITS[length_unit]
    return 0.3048 if system == 'IMPERIAL' else unit_scale


def parse_width(text, unit_scale=1.0, bare=None, maximum=MAX_WIDTH):
    """Mesh units from what the person typed, or None. A bare number is in ``bare`` metres (``bare_unit``; by
    default a scene unit: the scene unit scale says how many metres one of them is)."""
    match = _NUMBER.match(text or "")
    if not match:
        return None
    value = float(match.group(1).replace(",", "."))
    unit = match.group(2).lower()
    if unit and unit not in _UNITS:
        return None
    metres = value * _UNITS[unit] if unit else value * (unit_scale if bare is None else bare)
    width = metres / unit_scale if unit_scale > 0 else 0.0
    if not 0.0 < width <= maximum:
        return None
    # RNA passes float32 to the native operator. Zero means "keep each bevel's width" there.
    converted = unpack("f", pack("f", width))[0]
    return converted if 0.0 < converted <= maximum else None


def format_width(value, unit_scale=1.0, imperial=False):
    """A width for the field: millimetres below 1 cm, centimetres below 1 m, else metres (imperial scenes: inches
    below 1 ft, else feet)."""
    metres = value * unit_scale
    if imperial:
        return "%s in" % _short(metres / 0.0254) if metres < 0.3048 else "%s ft" % _short(metres / 0.3048)
    for unit, size in (("mm", 0.001), ("cm", 0.01)):
        if metres < size * (10 if unit == "mm" else 100):
            return "%s %s" % (_short(metres / size), unit)
    return "%s m" % _short(metres)


def _short(number):
    """Three significant digits, no trailing zeros: 12, 3.46, 0.5."""
    text = "%.3g" % number
    return text if "e" in text else (text.rstrip("0").rstrip(".") if "." in text else text)


def format_range(low, high, unit_scale=1.0, imperial=False):
    """One width, or "low–high" when a mesh's bevels differ by more than one percent."""
    if high <= low * 1.01:
        return format_width(high, unit_scale, imperial)
    return "%s–%s" % (format_width(low, unit_scale, imperial), format_width(high, unit_scale, imperial))


def count_range(low, high):
    return str(high) if low >= high else "%d–%d" % (low, high)


def _named(profile):
    return next((value for value, _ in SHAPES if profile == value), None)


def shape_steps(measured_profile, mixed=False):
    """``[(value, label)]`` for the Shape control: the named shapes, and **As Now** (``OWN``: each bevel's own
    profile) when the measured profile is none of them or the bevels' profiles differ, so the person can always
    return to what the bevels were."""
    steps = [(value, label) for value, label in SHAPES]
    measured = measured_profile is not None and measured_profile >= 0
    if mixed or (measured and _named(measured_profile) is None):
        steps.append((OWN, OWN_SHAPE))
    return steps


def shape_selected(profile, steps, measured_profile, mixed=False, segments=1):
    """The step shown as selected: the chosen profile's nearest named shape, else (each bevel's own) the named shape
    the bevels all have, else **As Now**. None when multi-segment bevels' profile could not be read: no shape is
    claimed, and a rebuild asks for one."""
    if profile is not None and profile >= 0:
        return min((value for value, _ in steps if value >= 0), key=lambda value: abs(value - profile))
    if not mixed and measured_profile is not None and measured_profile >= 0:
        named = _named(measured_profile)
        if named is not None:
            return named
    if any(value == OWN for value, _ in steps):
        return OWN
    if segments > 1 and (measured_profile is None or measured_profile < 0):
        return None
    return 0.5   # One-segment bevels have no profile: they rebuild round.


def segment_steps(measured):
    return sorted(set(SEGMENT_STEPS) | ({measured} if measured and measured > 0 else set()))


def segments_selected(segments, measured_min, measured_max):
    """The chosen count or the control that restores the measured counts."""
    if segments and segments > 0:
        return segments
    return measured_max if measured_min == measured_max and measured_max > 0 else 0


@dataclass
class Snapshot:
    """What the card shows, read from the live source."""
    name: str = ""
    mesh: bool = False
    strips: int = 0
    refused: int = 0
    refused_settings: int = 0
    refused_unreproduced: int = 0   # Groups the rebuild could not give back as they are.
    measured_width: float = 0.0
    measured_segments: int = 0
    measured_profile: float = -1.0
    measured_width_min: float = 0.0
    measured_width_max: float = 0.0
    measured_segments_min: int = 0
    measured_segments_max: int = 0
    measured_profile_min: float = -1.0
    measured_profile_max: float = -1.0
    width: float = 0.0          # The width the bevels come out at, on average (mesh units).
    width_scale: float = 1.0    # Each bevel's own width times this, unless an exact width was typed.
    width_exact: float = 0.0    # A typed width for every bevel, mesh units; 0 for none.
    segments: int = 0           # The chosen count; 0: each bevel's own.
    profile: float = -1.0       # The chosen profile; OWN (-1): each bevel's own.
    unit_scale: float = 1.0
    bare_unit: float = 1.0      # Metres one bare typed number means (``bare_unit``).
    imperial: bool = False
    changed: bool = False       # The preview differs from the mesh as it was.
    softened: bool = False      # Sharp edges were beveled in this card (or there were none to bevel).
    scaled: bool = False
    faces: tuple = field(default=(0, 0))   # (before, now)

    @property
    def mixed_segments(self):
        return self.measured_segments_min != self.measured_segments_max

    @property
    def mixed_profile(self):
        return self.measured_profile_min != self.measured_profile_max
