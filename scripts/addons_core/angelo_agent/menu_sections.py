# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's sections in Blender's own menus, drawn in one stated order whatever order the modules register in.

Blender draws the functions appended to a menu in the order they were appended, so two Angelo modules adding to the
same menu got whatever order the add-on's registration happened to give. On the 2.2.0 candidate d6c1755433d, Edit
Bevels registered after Loops and drew below it in the Edge menu, though Loops is that menu's last entry
(doc/angelo/features.rst), and End then reached Edit Bevels instead of Loops.

A module adds its section here with a rank. Each section stays an ordinary function in Blender's draw list (Blender's
own owner filter, error isolation and operator context reset apply to it as to any appended function), but adding one
takes that menu end's sections out and puts them back in rank order with Blender's ``append``/``prepend``, lowest rank
first; equal ranks keep the order they were added in. ``LAST`` is for the section a document keeps at the end of its
menu, ``FIRST`` for the one it keeps at the top. Another add-on's functions keep their order among themselves; one
appended before Angelo's last ``add`` draws above Angelo's bottom sections, but one appended or prepended later still
takes the last or first slot, as Blender gives it.
A menu used here takes no direct ``append`` or ``prepend`` from Angelo's modules (``test_native_menu_sections``).
"""

import bpy

FIRST = 0
DEFAULT = 100
LAST = 1000   # The section a document keeps last: Loops in the Edge menu (doc/angelo/features.rst).

ENDS = ("bottom", "top")   # Appended after Blender's own items, or prepended before them.

# (menu idname, end) -> [(rank, section)] in drawing order. Kept across importlib.reload, which re-runs this module in
# the same namespace while Blender still holds the sections.
_placed = globals().get("_placed", {})


def _checked(end, rank=DEFAULT):
    """``end`` and ``rank`` as ``add`` and ``remove`` take them, or ``ValueError`` before anything changes."""
    if end not in ENDS:
        raise ValueError("end must be one of %s, not %r" % (ENDS, end))
    if isinstance(rank, bool) or not isinstance(rank, (int, float)) or rank != rank:   # rank != rank: NaN.
        raise ValueError("rank must be a number, not %r" % (rank,))


def add(menu, section, rank=DEFAULT, *, end="bottom"):
    """Draw ``section(self, context)`` in Blender's menu ``menu`` (its idname), at ``end``, ordered by ``rank``.
    All or nothing: a refused ``end``, ``rank`` or ``menu`` raises before any section leaves the menu (2.2.0 final
    audit: an unorderable rank raised in the sort after the menu end's sections were taken out)."""
    _checked(end, rank)
    menu_type = getattr(bpy.types, menu)
    if not all(callable(getattr(menu_type, name, None)) for name in ("append" if end == "bottom" else "prepend", "remove")):
        raise ValueError("%s draws no appended sections (not a menu, header or panel)" % menu)
    old = _placed.get((menu, end), [])
    # Added again: moves, never doubles. A stable sort: equal ranks stay in the order they were added.
    placed = sorted([entry for entry in old if entry[1] is not section] + [(rank, section)], key=lambda e: e[0])
    for _rank, drawn in old:
        menu_type.remove(drawn)
    _placed[(menu, end)] = placed
    if end == "bottom":
        for _rank, drawn in placed:
            menu_type.append(drawn)
    else:
        for _rank, drawn in reversed(placed):
            menu_type.prepend(drawn)


def remove(menu, section, *, end="bottom"):
    """Stop drawing ``section``; the other sections keep their places. An ``end`` not in ``ENDS`` raises, as for
    ``add`` (it named no place a section could be)."""
    _checked(end)
    placed = _placed.get((menu, end))
    if not placed or not any(entry[1] is section for entry in placed):
        return
    placed[:] = [entry for entry in placed if entry[1] is not section]
    menu_type = getattr(bpy.types, menu, None)
    if menu_type is not None:
        menu_type.remove(section)
    if not placed:
        del _placed[(menu, end)]
