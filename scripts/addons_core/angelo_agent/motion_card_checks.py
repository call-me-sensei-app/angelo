# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The done card's check lines: each measured check (motion_checks) as one plain sentence, passed or not. Pure."""

from . import motion_text as T
from .ui_text import iface_


def _cm(meters):
    return "%d" % max(1, round(float(meters) * 100))


def lines(checks, place="", text=T):
    """[(ok, translated sentence)] in a fixed order: the ends (an in-between), feet, ground, path, then each place
    reached; ``text`` is the card's words (motion_text, or motion_between_text)."""
    T = text   # noqa: N806  The card's own words, under the module's name.
    out = []
    ends = checks.get("ends")
    if ends:
        out.append((ends["ok"], iface_(T.CHECK_ENDS) if ends["ok"] else iface_(T.CHECK_ENDS_BAD,
                                                                              cm=_cm(ends["worst"]))))
    slide = checks.get("foot_slide")
    if slide and slide.get("labelled_feet"):
        out.append((slide["ok"], iface_(T.CHECK_FEET) if slide["ok"] else iface_(T.CHECK_FEET_BAD,
                                                                               cm=_cm(slide["worst"]))))
    ground = checks.get("ground")
    if ground:
        if ground["ok"]:
            out.append((True, iface_(T.CHECK_GROUND)))
        elif ground.get("penetration", 0) >= ground.get("float", 0):
            out.append((False, iface_(T.CHECK_GROUND_BAD, cm=_cm(ground["penetration"]))))
        else:
            out.append((False, iface_(T.CHECK_FLOAT_BAD, cm=_cm(ground["float"]))))
    path = checks.get("path")
    if path:
        out.append((path["ok"], iface_(T.CHECK_PATH) if path["ok"] else iface_(T.CHECK_PATH_BAD,
                                                                             cm=_cm(path["mean"]))))
    for entry in checks.get("reach") or []:
        out.append((entry["ok"], iface_(T.CHECK_REACH, object=place) if entry["ok"] else iface_(
            T.CHECK_REACH_BAD, cm=_cm(entry["distance"]), object=place)))
    return out
