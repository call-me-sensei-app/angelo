# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tooltips for card controls that draw no words of their own (doc/angelo/ui_kit.rst, "Tooltips").

A control that is only an icon (the card's close x, a field's show/hide eye, the providers page's edit, menu and
refresh buttons) names itself: the builder that makes it registers a message id in the plan's ``tips``, and no
builder makes one without (``test_native_card_tips``). A tooltip shows in Angelo's bubble (``canvas_controls.tip``:
its colours, placement and right-to-left reading) once the pointer has rested on the control
``canvas_controls.TIP_DELAY`` seconds, as Blender's own tooltips do, or at once on keyboard focus. A hover tip may
go to the window when the canvas is too small. The text is a message id translated where drawn (``ui_text.iface_``).

Hosts (``card_host``, the providers page) call ``draw`` after the plan: it notices a new hovered control (hosts
redraw when the hover changes), starts the rest and asks for the one redraw that shows the tip. Input and placement
import no GPU module, so host tests exercise them without Blender.
"""

import time

from . import canvas_controls
from .ui_text import n_

ICON_ONLY = frozenset({"closebtn", "iconbtn"})   # Plan item kinds that are only an icon: each needs a tip.
CLOSE = n_("Close")   # Blender's own word: its catalogue translates it.
SHOW = n_("Show what you typed")
HIDE = n_("Hide what you typed")


_OTHER = object()   # Sentinel distinguishing a non-tip control sharing a tip action from the icon itself.
_UNSET = object()


def _hit_identity(hit):
    """Identity of a drawn hit: its split ``origin`` if occluded, else its rect."""
    if hit is None:
        return None
    from . import canvas_focus
    origin = canvas_focus.hit_origin(hit)
    return ("origin", origin) if origin is not None else hit[0]


def _hit_id(plan, x, y):
    """Identity of the drawn control at ``(x, y)`` (later hits win), when caller did not supply the winning hit."""
    for hit in reversed(plan.hits):
        rx, ry, rw, rh = hit[0]
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return _hit_identity(hit)
    return None


def track_hover(plan, ui, x, y, target, hit=None):
    """Update ``ui.hover`` and ``ui.hover_hit`` for ``target`` at ``(x, y)``; True when the hovered control changed."""
    hit_id = None if target is None else (_hit_identity(hit) if hit is not None else _hit_id(plan, x, y))
    if target == ui.hover and hit_id == getattr(ui, "hover_hit", None):
        return False
    ui.hover, ui.hover_hit = target, hit_id
    return True


def hover_key(plan, ui, target=_UNSET, hit=_UNSET):
    """Identity of the hovered control for tooltip timing: distinguishes an icon from a worded control sharing its
    action (a connection's pencil and its Replace key button, or a card's x and its Done), and distinguishes separate
    controls sharing an action by hit identity."""
    key = ui.hover if target is _UNSET else target
    if plan is None or key is None:
        return key
    if hit is not _UNSET:
        return (key, _hit_identity(hit))
    tips = getattr(plan, "tips", None) or {}
    hit_id = getattr(ui, "hover_hit", None)
    if key in tips:
        pointer = getattr(ui, "pointer", None)
        if pointer is not None:
            matched = [h for h in plan.hits if (h[1], h[2]) == key and _at(h[0], plan, key)]
            if not any(_inside(h[0], pointer) for h in matched):
                return (_OTHER, key)
    return (key, hit_id) if hit_id is not None else key


def watch(ui, now, redraw=None, plan=None):
    """Restart the rest timer when the hovered control changed since the last draw, and ask for the one redraw that
    shows its tip (``redraw``: tags the region; hosts already redraw when the hover changes, so the draw notices)."""
    if plan is not None:
        seen = hover_key(plan, ui)
    else:
        hit_id = getattr(ui, "hover_hit", None)
        seen = (ui.hover, hit_id) if hit_id is not None else ui.hover
    if seen == ui.tip_seen:
        return
    ui.tip_seen = seen
    on_other = isinstance(seen, tuple) and len(seen) == 2 and seen[0] is _OTHER
    wants_tip = ui.hover is not None and not on_other and (plan is None or ui.hover in (getattr(plan, "tips", None) or {}))
    ui.hover_since = now if wants_tip else None
    if wants_tip and redraw is not None:
        canvas_controls._redraw_later(canvas_controls.TIP_DELAY + 0.02, redraw)


def due(plan, ui, now=None):
    """``(rect, message id)`` of the tip to show now, or None."""
    shown = _due(plan, ui, now)
    return shown[:2] if shown else None


def _tip_rect(plan, key):
    return next((rect for rect, action, value in reversed(plan.hits) if (action, value) == key
                 and _at(rect, plan, key)), None)


def _due(plan, ui, now):
    """The due tip and whether the keyboard selected it. Give focus priority over hover."""
    tips = getattr(plan, "tips", None) or {}
    if not tips or ui is None:
        return None
    now = time.monotonic() if now is None else now
    from_focus = ui.focus is not None and ui.focus in tips
    if from_focus:
        key = ui.focus
    elif ui.hover is not None and ui.hover in tips and getattr(ui, "hover_since", None) is not None \
            and now - ui.hover_since >= canvas_controls.TIP_DELAY:
        key = ui.hover
    else:
        return None
    matched = [hit for hit in plan.hits if (hit[1], hit[2]) == key and _at(hit[0], plan, key)]
    if not matched:
        return None
    pointer = getattr(ui, "pointer", None)
    from . import canvas_focus
    if not from_focus and pointer:
        under = next((hit for hit in reversed(matched) if _inside(hit[0], pointer)), None)
        if under is None:
            return None   # The pointer is on another control with the same action (a card's worded Done, not its x).
        origin = canvas_focus.hit_origin(under)
        if origin is not None:
            rects = [hit[0] for hit in matched if canvas_focus.hit_origin(hit) == origin]
            rect = rects[0] if len(rects) == 1 else canvas_focus.union_rect(rects)
        else:
            rect = under[0]
    else:
        rect = canvas_focus.control_rect(matched, getattr(ui, "focus_k", None) or 0)
    return (rect, tips[key], from_focus) if rect is not None else None


def _at(rect, plan, key):
    """Whether ``rect`` is (or is a fragment of) the hit of the icon control the tip names (``Plan.tip_places``: its
    exact region rect ``(x, y, w, h)`` resolved before covers, or card-relative ``(x, w, h)``), or any hit of ``key``
    when it has no place."""
    place = (getattr(plan, "tip_places", None) or {}).get(key)
    if place is None:
        return True
    if len(place) == 4:
        px, py, pw, ph = place
        return (rect[0] >= px - 0.5 and rect[1] >= py - 0.5
                and rect[0] + rect[2] <= px + pw + 0.5 and rect[1] + rect[3] <= py + ph + 0.5)
    x, w, h = place
    left = plan.card[0] + x
    return (rect[0] >= left - 0.5 and rect[0] + rect[2] <= left + w + 0.5
            and rect[2] <= w + 0.5 and rect[3] <= h + 0.5)


def _inside(rect, point):
    return rect[0] <= point[0] <= rect[0] + rect[2] and rect[1] <= point[1] <= rect[1] + rect[3]


def text(message):
    """A tip's words, translated: a message id, or ``(message id, context[, fields])``."""
    from .ui_text import iface_
    if isinstance(message, tuple):
        message, context, *fields = message
        return iface_(message, context, **(fields[0] if fields else {}))
    return iface_(message)


def draw(view, plan, ui, region_width, region_height, now=None):
    """The due tip over the plan (GPU, inside the host's draw)."""
    if ui is None:
        return
    now = time.monotonic() if now is None else now
    try:
        import bpy
        area = bpy.context.area
        redraw = area.tag_redraw if area is not None else None
    except ImportError:
        redraw = None
    watch(ui, now, redraw, plan=plan)
    shown = _due(plan, ui, now)
    if shown is None:
        return
    from . import canvas_rtl
    rect, message, from_focus = shown
    if canvas_rtl.mirrored():   # Where the control is drawn, unmirrored: it keeps inside the view on screen.
        rect = (canvas_rtl.axis() - rect[0] - rect[2], rect[1], rect[2], rect[3])
    with canvas_rtl.unmirrored():
        canvas_controls.tip(view, rect, text(message), plan.scale, region_width, region_height,
                            allow_window=not from_focus)
