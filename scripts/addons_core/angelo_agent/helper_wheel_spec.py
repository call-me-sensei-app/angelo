# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Quick Helpers wheel's contents and geometry, with no Blender (doc/angelo/helpers.rst).

A wheel is a ring of up to eight choices around the pointer. The first sits straight up and the rest follow
clockwise. Point at a pill and let go of the key. A choice runs an operator with properties or opens another
wheel (``wheel``). Labels are ``n_`` constants, translated where drawn.

``layout`` places each choice's pill for a centre, a scale and a measuring function. ``helper_wheel_layout.pick``
uses the same animated rectangles as the draw code. Both are pure, so the host tests check every wheel's geometry
in every language without Blender.
"""

import math
from collections import namedtuple
from types import MappingProxyType

from .ui_text import n_

Choice = namedtuple("Choice", "id label operator properties wheel needs hint",   # i18n: field names
                    defaults=(None, (), None, None, None))
# Selection prerequisites for Blender's own wheel shortcuts, in addition to their RNA polls.
NEEDS = (None, "selected", "two")
REASONS = MappingProxyType({"selected": n_("Select an object first"),
           "two": n_("Select the source and at least one destination. Make the source active")})
OPENS = n_("Opens: {choices}")   # A choice that opens a wheel, pointed at: what that wheel holds.
HOW = n_("Point at a choice and let go, or click it. 1 to 8, the arrow keys and Tab choose too.")
COMPACT_HOW = n_("Click a choice or use its number. Esc goes back.")
TOO_SMALL = n_("Enlarge the 3D View to use Quick Helpers")
Wheel = namedtuple("Wheel", "id title choices")   # i18n: field names
Pill = namedtuple("Pill", "index rect angle")   # i18n: field names

RING = 118          # Pixels at UI scale 1 from the centre to the middle of each pill, at the least.
MAX_RING = 320      # The most it grows to keep long labels apart.
GAP = 6             # The least space between two pills.
PILL_HEIGHT = 30
PILL_PADDING = 14
LABEL_SIZE = 13.5   # ui_tokens.TYPE_BODY.
HUB = 44            # The centre disc's diameter.
CHEVRON = 12        # Extra width of a choice that opens another wheel, for its chevron.
BADGE = 16          # The choice's number (its key, 1-8) before its label.
HINT_WIDTH = 360    # The line under the wheel: what the pointed-at choice does, or why it is dimmed.
HINT_LINES = 3
HINT_SIZE = 12      # ui_tokens.TYPE_SMALL.
MIN_SCALE = 0.5     # Of the interface scale: how far the wheel shrinks to fit a small 3D view.
MAX_CHOICES = 8


def _choice(choice_id, label, op=None, wheel=None, needs=None, hint=None, **properties):
    return Choice(choice_id, label, op, tuple(sorted(properties.items())), wheel, needs, hint)


WHEELS = MappingProxyType({wheel.id: wheel for wheel in (
    Wheel("helpers", n_("Quick Helpers"), (
        _choice("focus", n_("Focus"), "view3d.localview", frame_selected=False, needs="selected"),
        _choice("set_down", n_("Set Down"), "angelo.set_down"),
        _choice("origin", n_("Origin"), wheel="origin"),
        _choice("line_up", n_("Line Up"), wheel="line_up"),
        _choice("tidy_mesh", n_("Tidy Mesh"), "angelo.tidy_mesh"),
        _choice("mirror", n_("Mirror Across"), wheel="mirror"),
        _choice("modifiers", n_("Add Modifier"), wheel="modifiers"),
        _choice("organize", n_("Organize"), wheel="organize"),
    )),
    Wheel("origin", n_("Origin"), (
        _choice("origin_bottom", n_("Bottom"), "angelo.place_origin", where="BOTTOM"),
        _choice("origin_center", n_("Center"), "angelo.place_origin", where="CENTER"),
        _choice("origin_selection", n_("Selected Points"), "angelo.place_origin", where="SELECTION"),
        _choice("origin_cursor", n_("3D Cursor"), "angelo.place_origin", where="CURSOR"),
        _choice("origin_world", n_("World Origin"), "angelo.place_origin", where="WORLD"),
        _choice("cursor_to_selected", n_("Cursor to Selected"), "view3d.snap_cursor_to_selected", needs="selected"),
    )),
    Wheel("line_up", n_("Line Up"), (
        _choice("line_up_x", n_("Line Up X"), "angelo.line_up", axis_x=True, axis_y=False, axis_z=False),
        _choice("line_up_y", n_("Line Up Y"), "angelo.line_up", axis_x=False, axis_y=True, axis_z=False),
        _choice("line_up_z", n_("Line Up Z"), "angelo.line_up", axis_x=False, axis_y=False, axis_z=True),
        _choice("line_up_all", n_("All Axes"), "angelo.line_up", axis_x=True, axis_y=True, axis_z=True),
        _choice("on_top", n_("Put on Top"), "angelo.line_up", axis_x=False, axis_y=False, axis_z=True,
                anchor="MIN", anchor_to="MAX",
                hint=n_("Set each selected object on top of the one you clicked last")),
        _choice("match_rotation", n_("Match Rotation"), "angelo.line_up",
                hint=n_("Turn each selected object to the rotation of the one you clicked last"),
                axis_x=False, axis_y=False,
                axis_z=False, rotation=True),
        _choice("distribute_x", n_("Distribute X"), "angelo.distribute", axis="X"),
        _choice("distribute_y", n_("Distribute Y"), "angelo.distribute", axis="Y"),
    )),
    Wheel("mirror", n_("Mirror Across"), (
        _choice("mirror_x", n_("Mirror X"), "angelo.mirror_across", axis="X"),
        _choice("mirror_y", n_("Mirror Y"), "angelo.mirror_across", axis="Y"),
        _choice("mirror_z", n_("Mirror Z"), "angelo.mirror_across", axis="Z"),
        _choice("copy_z", n_("Mirrored Copy Z"), "angelo.mirror_across", axis="Z", method="COPY"),
        _choice("copy_y", n_("Mirrored Copy Y"), "angelo.mirror_across", axis="Y", method="COPY"),
        _choice("copy_x", n_("Mirrored Copy X"), "angelo.mirror_across", axis="X", method="COPY"),
    )),
    Wheel("modifiers", n_("Add Modifier"), (
        _choice("mod_bevel", n_("Bevel"), "angelo.add_modifier", kind="BEVEL"),
        _choice("mod_subdivision", n_("Subdivision"), "angelo.add_modifier", kind="SUBSURF"),
        _choice("mod_mirror", n_("Mirror"), "angelo.add_modifier", kind="MIRROR"),
        _choice("mod_solidify", n_("Solidify"), "angelo.add_modifier", kind="SOLIDIFY"),
        _choice("mod_array", n_("Array"), "angelo.add_modifier", kind="ARRAY"),
        _choice("mod_weighted_normal", n_("Weighted Normal"), "angelo.add_modifier", kind="WEIGHTED_NORMAL"),
        _choice("mod_triangulate", n_("Triangulate"), "angelo.add_modifier", kind="TRIANGULATE"),
        _choice("mod_smooth", n_("Smooth by Angle"), "angelo.add_modifier", kind="SMOOTH_BY_ANGLE"),
    )),
    Wheel("organize", n_("Organize"), (
        _choice("collect", n_("New Collection"), "angelo.collect"),
        _choice("solo", n_("Solo Collection"), "angelo.solo_collection"),
        _choice("copy_materials", n_("Copy Materials"), "object.make_links_data", type="MATERIAL", needs="two"),
        _choice("copy_modifiers", n_("Copy Modifiers"), "object.make_links_data", type="MODIFIERS", needs="two"),
        _choice("save_version", n_("Save Version"), "angelo.save_version"),
    )),
)})   # Read only, like REASONS.
ROOT = "helpers"


def satisfied(needs, selected, active_selected):
    """Selection prerequisites for the native operator shortcuts."""
    return {None: True, "selected": selected >= 1, "two": selected >= 2 and active_selected}[needs]


def direction(index, count):
    """The angle (radians, counter-clockwise from +X) of choice ``index`` of ``count``: the first straight up, the rest
    clockwise, evenly spaced."""
    return math.pi / 2 - index * (2 * math.pi / count)


def _overlap(a, b, gap):
    return (a[0] < b[0] + b[2] + gap and b[0] < a[0] + a[2] + gap
            and a[1] < b[1] + b[3] + gap and b[1] < a[1] + a[3] + gap)


def _ring(wheel, centre, scale, widths, radius):
    count = len(wheel.choices)
    cx, cy = centre
    height = PILL_HEIGHT * scale
    pills = []
    for index, width in enumerate(widths):
        angle = direction(index, count)
        dx, dy = math.cos(angle), math.sin(angle)
        x = cx + dx * radius + dx * width / 2 * 0.6 - width / 2
        y = cy + dy * radius - height / 2
        pills.append(Pill(index, (x, y, width, height), angle))
    return pills


def pill_widths(wheel, scale, measure):
    return [measure(choice.label, LABEL_SIZE * scale)
            + (2 * PILL_PADDING + BADGE + (CHEVRON if choice.wheel else 0)) * scale for choice in wheel.choices]


def layout(wheel, centre, scale, measure):
    """The wheel's pills: ``[Pill(index, (x, y, w, h), angle)]`` in region pixels, y up. ``measure(label, size)``
    gives a translated label's width. Each pill sits on the ring, pushed outward along its direction by part of its
    width so a long label on the side never covers the hub; the ring grows (in steps of 6 pixels) until no two pills
    touch, so a language with long labels gets a wider wheel, never overlapping ones."""
    widths = pill_widths(wheel, scale, measure)
    radius = RING * scale
    while True:
        pills = _ring(wheel, centre, scale, widths, radius)
        crowded = any(_overlap(a.rect, b.rect, GAP * scale) for i, a in enumerate(pills) for b in pills[i + 1:])
        if not crowded or radius >= MAX_RING * scale:
            return pills
        radius += 6 * scale


def step(current, count, delta):
    """The choice the keyboard moves to: clockwise (``delta`` 1) or back, from ``current`` (None: the first)."""
    if current is None:
        return 0 if delta > 0 else count - 1
    return (current + delta) % count


def check():
    """Every wheel is well formed: at most eight choices, unique ids, each runs an operator or opens a known wheel,
    and every wheel but the root is reachable from it. Returns the problems (empty when none)."""
    problems, ids, reached = [], set(), {ROOT}
    for wheel in WHEELS.values():
        if not 2 <= len(wheel.choices) <= MAX_CHOICES:
            problems.append("%s: %d choices" % (wheel.id, len(wheel.choices)))
        for choice in wheel.choices:
            if choice.id in ids:
                problems.append("%s: id repeated" % choice.id)   # i18n: host check report
            ids.add(choice.id)
            if choice.needs not in NEEDS:
                problems.append("%s: needs %r" % (choice.id, choice.needs))
            if (choice.operator is None) == (choice.wheel is None):
                problems.append("%s: runs an operator or opens a wheel, not both or neither"   # i18n: host check report
                                % choice.id)
            if choice.wheel is not None:
                if choice.wheel not in WHEELS:
                    problems.append("%s: no wheel %s" % (choice.id, choice.wheel))   # i18n: host check report
                reached.add(choice.wheel)
    problems.extend("%s: not reachable" % name   # i18n: host check report
                    for name in WHEELS if name not in reached)
    return problems
