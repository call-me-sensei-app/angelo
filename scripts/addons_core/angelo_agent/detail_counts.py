# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit's counted results, in every language's plural forms (``ui_text.plural_``): one count per phrase,
joined by a template. The card's result line and the operators' reports share them."""

from .ui_text import iface_, n_, plural_, rpt_

PANELS_DONE = n_("{panels} and {greebles} on {name}")
CABLES_DONE = n_("{runs} between {anchors}")
CABLES_IN = n_("{runs} in {name}")
KIT_DONE = n_("{added} added; already in this file: {present}")
PIECES_DONE = n_("{pieces} on {name}")
DEEPENED = n_("By Add's estimate, openings are made at least a hundredth of their cell deep: Depth {depth} is raised "
              "where it is less, to at most {floor}")
# Node data the modifier shows (Blender translates a modifier's warning and a socket's description).
PIECES_WARNING = n_("Over the limit or instanced input: nothing added")
FRAME_NOTE = n_("The object's world axis when the detail was added (kept through Apply)")


def panels(count, greebles, name):
    return iface_(PANELS_DONE, panels=plural_(count, "{count} panel", "{count} panels"),
                  greebles=plural_(greebles, "{count} greeble", "{count} greebles"), name=name)


def _runs(count):
    return plural_(count, "{count} run", "{count} runs")


def cables(runs, anchors):
    # The anchors phrase follows "between" only, so each language words it in the case that takes.
    return iface_(CABLES_DONE, runs=_runs(runs),
                  anchors=plural_(anchors, "{count} anchor point", "{count} anchor points"))


def cables_in(runs, name):
    return iface_(CABLES_IN, runs=_runs(runs), name=name)


def kit(added, present):
    return iface_(KIT_DONE, added=plural_(added, "{count} node group", "{count} node groups"),
                  present=plural_(present, "{count} node group", "{count} node groups"))


def pieces(kind, count, name):
    """Fasteners' heads, or a grille's or cloth's cells, on ``name``."""
    if kind == "FASTENERS":
        counted = plural_(count, "{count} fastener", "{count} fasteners")
    elif kind == "GRILLE":
        counted = plural_(count, "{count} grille opening", "{count} grille openings")
    else:
        counted = plural_(count, "{count} cloth cell", "{count} cloth cells")
    return iface_(PIECES_DONE, pieces=counted, name=name)


def deepened(depth, floor):
    """A grille Depth under the openings' floor (``detail_pieces_spec.depth_floor``), both lengths already written
    in the scene's units; an operator report, so translated as reports are."""
    return rpt_(DEEPENED, depth=depth, floor=floor)
