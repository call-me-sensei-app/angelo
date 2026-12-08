# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's one scroll section: ``card_kit.Builder`` methods, split from ``card_kit`` (500-line rule). What a card adds
between ``scroll_begin`` and ``scroll_end`` scrolls inside the card when ``limit`` gives it a window shorter than its
content (a card with none gets one below its title: ``card_kit_fit.auto_scroll``). ``moved`` applies the offset as the
card is placed, ``section_edge`` opens and closes its clip (tagged ``"section"``: mirrored with the card) and draws
its scroll bar."""

import math

from . import card_kit_fit, ui_tokens as tk
from .ui_text import iface_, n_

LICENCE_ROOM = n_("Enlarge this view to accept the license.")


def scroll_begin(b, key):
    """Starts the card's one scroll section: what is added until ``scroll_end`` scrolls inside the card when
    ``limit`` makes the card shorter than its content (no ``scrollbox`` inside it: its clip would end this one)."""
    b.section = {"key": key, "items": len(b.items), "hits": len(b.hits), "top": b.y}

def scroll_end(b):
    b.section.update(items_end=len(b.items), hits_end=len(b.hits), bottom=b.y, shown=None)

WHEEL = 54   # A wheel notch over a card, in unscaled pixels (card_kit.turn).


def extent(b, action, value, h):
    """A whole-only control's group height (its terms summary included: ``card_kit_rows.covers``), at least its own."""
    groups = getattr(b, "whole_only", ())
    return max(h, groups.get((action, value), 0.0)) if isinstance(groups, dict) else h


def whole_floor(b, section):
    """The tallest whole-only control in the section (a licence to accept, card_kit_rows.checkbox ``whole``) and one
    wheel notch: no window is made shorter, so some offset the wheel reaches shows it whole, and Tab does too
    (review c20323b5aa7)."""
    tallest = max((extent(b, action, value, h) for x, y, w, h, action, value in b.hits[section["hits"]:section["hits_end"]]
                   if (action, value) in getattr(b, "whole_only", ())), default=0.0)
    return tallest + WHEEL * b.s if tallest else 0.0

def limit(b, max_height, minimum=120, step=None):
    """Caps the card at ``max_height`` by giving the scroll section a window shorter than its content. The window
    never gets below ``minimum`` (unscaled pixels); a card still too tall then is the caller's to scale. ``step``
    (unscaled pixels: a list's row height): the window shows whole steps and scrolls by them, so no row is ever cut in
    half at its edge (2.2.0 UI/UX audit, LS-11); the wheel's offset is kept as it comes and drawn at the nearest step,
    and Tab's follow lands on a step past the focused row."""
    section, excess = b.section, b.height() - max_height
    if not section:
        return
    # Kept even when this window is not needed: a later one (card_kit_fit.relimit, an overlay's room) keeps whole steps
    # (review of d8fad66c626, SHOULD-4: a list that fit its bare view was cut mid-row under an overlay).
    section["step"] = step * b.s if step else None
    if excess <= 0:
        return
    content = section["bottom"] - section["top"]
    floor = whole_floor(b, section)   # Only where it fits the room: else that acceptance is withheld (moved).
    floor = floor if floor <= content - excess else 0.0
    shown = whole_steps(section, max(min(content, max(minimum * b.s, floor)), content - excess))
    if shown >= content:
        return
    section["shown"] = shown
    most = content - shown
    settle_offset(b, section, most)
    b.y -= most


def whole_steps(section, shown):
    """``shown`` cut to whole steps of the section's ``step`` (at least one), or as it is without one."""
    step = section.get("step")
    return max(step, step * int(shown / step + 1e-6)) if step else shown


def settle_offset(b, section, most):
    """The section's offset in a window ``most`` shorter than its content: the wheel's, on whole steps when it has
    them, then following Tab (``card_kit_fit.follow_focus``) to a step past the focused row, never cutting it."""
    step = section.get("step")
    offset = max(0.0, min(b.ui.scroll.get(section["key"], 0.0), most))
    if step:
        offset = _on_steps(step * round(offset / step), step, most)
    section["offset"] = offset
    followed = card_kit_fit.follow_focus(b, section, most)   # Tab scrolls to a control.
    if step and followed != offset:   # Still whole steps: past the focused row, never cutting it.
        whole = math.floor if followed < offset else math.ceil
        followed = _on_steps(step * whole(followed / step + (1e-6 if followed < offset else -1e-6)), step, most)
        b.ui.scroll[section["key"]] = followed
    section["offset"] = followed


def _on_steps(offset, step, most):
    """``offset`` on the whole-step grid, or the section's end (``most``) once within half a step of it: a section
    whose content is no whole number of steps still scrolls to its last row, so a wheel turned there passes on."""
    return most if offset > most - step / 2 else max(0.0, offset)

def natural_height(b):
    """The card's height with its scroll section at full length: what it would take if nothing limited it
    (``card_room.place`` finds it room by this, so a card that limited its own section is not put in a slot only
    that short)."""
    section = b.section
    if section and section.get("shown") is not None:
        return b.height() + section["bottom"] - section["top"] - section["shown"]
    return b.height()

def moved(b):
    """Items and hits with the scroll section's offset applied, and what follows it moved up to its window's
    end. Hits are cut to the window; a control scrolled out of it is not clickable."""
    from .card_kit import _TOP as kinds   # Where each item kind keeps its top.
    section = b.section
    b.withheld = set()   # Whole-only controls (a licence to accept) taller than the window: offered nowhere here.
    if not section or section.get("shown") is None:
        return b.items, b.hits
    top, shown, offset = section["top"], section["shown"], section["offset"]
    shift = section["bottom"] - top - shown
    from . import disclosure_gate
    whole_only = getattr(b, "whole_only", ())
    b.withheld = {(a, v) for x, y, w, h, a, v in b.hits[section["hits"]:section["hits_end"]]
                  if (a, v) in whole_only and extent(b, a, v, h) > shown + 0.5}
    # Not wholly in view this pass (scrolled partly away, or withheld): drawn as not available, never a live-looking box.
    cut = {(a, v) for x, y, w, h, a, v in b.hits[section["hits"]:section["hits_end"]]
           if (a, v) in whole_only   # Card kit lays out in region pixels: scale 1 (disclosure_gate.inside).
           and not disclosure_gate.inside((x, y - offset, w, extent(b, a, v, h)), (x, top, w, shown), scale=1.0)}
    items, hits = [], []
    for index, item in enumerate(b.items):
        if item[0] == "checkbox" and (item[5], item[6]) in cut:
            item = item[:7] + (False,)
        at = kinds.get(item[0])
        if at is None:
            items.append(item)
            continue
        inside = section["items"] <= index < section["items_end"]
        dy = -offset if inside else -shift if item[at] >= section["bottom"] else 0
        items.append(item[:at] + (item[at] + dy,) + item[at + 1:])
    end = top + shown
    for index, (x, hit_top, w, h, action, value) in enumerate(b.hits):
        if section["hits"] <= index < section["hits_end"]:
            hit_top -= offset
            cut_top, cut_bottom = max(hit_top, top), min(hit_top + h, end)
            if (action, value) in whole_only and not disclosure_gate.inside((x, hit_top, w, extent(b, action, value, h)),
                                                                            (x, top, w, shown), scale=1.0):
                continue   # Accepting a licence with its words partly scrolled away: never (disclosure_gate, 2.2.0).
            if cut_bottom - cut_top > 0.5:   # A sliver left by rounding is no row to click.
                hits.append((x, cut_top, w, cut_bottom - cut_top, action, value))
        else:
            hits.append((x, hit_top - (shift if hit_top >= section["bottom"] else 0), w, h, action, value))
    return items, hits

def section_edge(b, plan, rect, index, before):
    """Opens the clip around a scrolling section before its first item and, after its last, closes it and draws
    its scroll bar. Called only while the section scrolls (``limit`` gave it a window)."""
    section = b.section
    content, h = section["bottom"] - section["top"], section["shown"]
    if before and index == section["items"]:
        box = rect(0, section["top"], b.width, h)
        plan.ops.append(("clip", box, "section"))   # Mirrored with the card (card_draw.unmirrors), cut inside.
        seen = h
        plan.scroll[section["key"]] = {"rect": box, "content": content, "visible": seen, "offset": section["offset"],
                                       "whole": section["top"] <= b.pad + 0.5,   # Its title scrolls too (too short).
                                       "wholes": [(y - section["top"] + extent(b, a, v, gh) - seen, y - section["top"])
                                                  for x, y, w, gh, a, v in b.hits[section["hits"]:section["hits_end"]]
                                                  if (a, v) in getattr(b, "whole_only", ()) and extent(b, a, v, gh) <= seen]}
    elif not before and index == section["items_end"] - 1:
        plan.ops.append(("unclip",))
        track = rect(b.width - 12 * b.s, section["top"] + 4 * b.s, 4 * b.s, h - 8 * b.s)
        thumb_h = max(24 * b.s, track[3] * h / content)
        thumb_y = track[1] + (track[3] - thumb_h) * (1 - section["offset"] / max(1.0, content - h))
        plan.ops.append(("shape", track, tk.SCROLL_TRACK, 2 * b.s))
        plan.ops.append(("shape", (track[0], thumb_y, track[2], thumb_h), tk.SCROLL_THUMB, 2 * b.s))


def hint_lines(b):
    size = 12 * b.s
    return [line for line in b.lines(iface_(LICENCE_ROOM), b.inner, size) if line] or [iface_(LICENCE_ROOM)]


def hint_height(b):
    return len(hint_lines(b)) * 12 * b.s * 1.5 + 10 * b.s


def withheld_hint(b, plan, rect):
    """Where a licence to accept cannot be shown whole at this size (``Plan.withheld``): over the part of that licence
    group in view, a line says how to make room. It covers only the group it explains (which cannot be accepted here),
    never another licence still offered nor any other control (review ce3a73892c5 MUST 1); never a silent box. First,
    a licence the card places partly under a side strip (no wider host) is withheld too, scrolled away or not."""
    span, x0 = getattr(plan, "span", None), plan.card[0]
    plan.withheld |= {(a, v) for x, top, w, h, a, v in b.hits if span and (a, v) in b.whole_only
                      and not span[0] - 0.5 <= x0 + x <= x0 + x + w <= span[1] + 0.5}
    if not plan.withheld:
        return
    section = b.section if b.section and b.section.get("shown") is not None else None   # Else the whole card is shown.
    size, s = 12 * b.s, b.s
    leading = size * 1.5
    lines = hint_lines(b)
    top, shown, offset = (section["top"], section["shown"], section["offset"]) if section else (0.0, b.height(), 0.0)
    for x, y, w, h, action, value in (b.hits[section["hits"]:section["hits_end"]] if section else b.hits):
        if (action, value) not in plan.withheld:
            continue
        if span:   # Inside the usable span, never under a side strip (review a2ced042bb9 MUST 5).
            x, w = max(x, span[0] - x0), min(x + w, span[1] - x0) - max(x, span[0] - x0)
            if w <= 8 * s:
                continue   # Wholly under a strip: its card says nothing there; the person scrolls it into the span.
            lines = [line for line in b.lines(iface_(LICENCE_ROOM), max(40.0, w - 8 * s), size) if line] or lines
        h = extent(b, action, value, h)   # The whole group, its summary included.
        start, stop = max(y - offset, top), min(y - offset + h, top + shown)   # Its part in the window.
        fit = [line for index, line in enumerate(lines) if 5 * s + (index + 1) * leading <= stop - start]
        if not fit:
            continue
        height = min(stop - start, len(fit) * leading + 10 * s)
        plan.ops.append(("shape", rect(x, start, w, height), tk.CARD, 0))
        for index, line in enumerate(fit):
            box = rect(x + 4 * s, start + 5 * s + index * leading, 0, leading)
            plan.ops.append(("text", line, box[0], box[1] + leading / 2 - 0.36 * size, size, tk.TEXT))


def snap(box, old, new):
    """A wheel turn from ``old`` to ``new`` that would carry a licence group past every offset showing it whole stops
    at the first such offset on the way (review e2ccbef71c4 MUST 9: a group fitting with less than a notch to spare)."""
    if new > old:
        passed = [low for low, high in box.get("wholes", ()) if old < low and new > high]
        return min(passed) if passed else new
    passed = [high for low, high in box.get("wholes", ()) if old > high and new < low]
    return max(passed) if passed else new
