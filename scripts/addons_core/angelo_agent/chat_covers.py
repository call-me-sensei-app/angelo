# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the chat canvas draws over its own controls takes every interaction inside its rectangle.

A cover is a rectangle the chat paints over controls already laid out (the @-mention list over the transcript and the
Changes pill, the blocked-tool notice over the pills, the approval pointer over transcript rows, the Rules page, a
tooltip). The rule is one, for every cover (2.2.0 final audit of F5final16:
the @ list let a press through to Changes; the blocked notice, the pointer and the shields left the controls beneath
them live in C's consent regions):

* ``cover`` takes the rectangle out of every hit drawn before it (``canvas_focus.occlude``), so a press, a hover, the
  keyboard's Tab order and C's consent regions (``grant_guard.canvas_regions`` reads the same hits) find nothing
  beneath it; then the cover's own controls go first, and an ``INERT`` hit over the whole rectangle takes the press on
  the rest of it (padding, a notice's sentence), doing nothing. Draw order is z-order: what is drawn later lies over
  what came before, so each cover occludes exactly what it is painted over.
* A timed shield (an approval's reveal, a renewed card) is no cover: as before covers its inert hit takes the press in
  Python and the grants under it stay C's regions, whose own second of arming runs with the shield's.
* ``at`` says whether the pointer is on a live cover: the chat's input handler (``chat_view``) then gives the event to
  the cover alone (a press to its hits, a move to its hover) and consumes the wheel, the trackpad and a right press,
  so nothing scrolls, selects or hovers beneath it.
* A timed cover (live until a moment) hides its controls only while it lasts: ``redraw_at_lapse`` redraws the chat
  when it ends, so they come back without the person moving.
* ``paint_over``: something opaque painted later (the composer) takes its rectangle out of the hits and covers before
  it: input follows paint order.

Coordinates are the chat canvas's layout points (``chat_view``: unscaled, unmirrored), as its hits are. Pure: no
Blender at import.
"""

import math

from .canvas_focus import INERT, occlude

FOREVER = math.inf
_FIELDS = {
    "hits": ("covers", "covered_controls", "occluded", "gone_grants", "origin", "grants_held", "under_pointer"),
    "popup_hits": ("popup_covers", "popup_covered_controls", "popup_occluded", "popup_gone_grants",
                   "popup_origin", "popup_grants_held", "popup_under_pointer"),
}


def _fields(key):
    return _FIELDS.get(key, _FIELDS["hits"])


def begin_popover(state):
    """A new popover draw: no popover covers yet, and none of its controls taken."""
    state["popup_covers"] = []
    state["popup_covered_controls"] = 0
    state["popup_occluded"] = []
    state["popup_gone_grants"] = set()
    state["popup_origin"] = {}
    state["popup_grants_held"] = False


def begin(state):
    """A new frame: no covers yet (``chat_view`` calls it where it clears the hits), and none of its controls taken."""
    state["covers"] = []
    state["covered_controls"] = 0   # Controls a cover took whole this frame (``consent_cap.base_bounded``).
    state["occluded"] = []   # Controls a cover cut or took this frame, as drawn before (grants_clear_of_covers).
    state["gone_grants"] = set()   # (action, repr(value)) of each grant a cover took this frame.
    state["origin"] = {}   # A strip's own rect, action and value -> its control's rect before any cover.
    state["grants_held"] = False   # A cover other than a tooltip is on the chat: no grant takes a press this frame.
    begin_popover(state)


def beneath(state, hits, rect, whole=False, key="hits"):
    """``hits`` with ``rect`` taken out (``canvas_focus.occlude``), but a grant (``grant_guard.SHIELDED``: Approve, a
    script allowance, Plan's Go) a cover touches at all is dropped whole, never cut to a strip: a grant keeps exactly
    the footprint, edges and aim it had without covers, or none (Codex r4: a strip of it took pixels and aim the frame
    without covers never gave it). Records each control it cuts or takes (``covered_controls``, ``occluded``)."""
    from .canvas_focus import controls
    from .grant_guard import SHIELDED
    _, count_key, occluded_key, gone_key, origin_key, _, _ = _fields(key)
    kept, origin = [], state.setdefault(origin_key, {})
    for hit in hits:
        first = origin.get((tuple(hit[0]), hit[1], repr(hit[2])), tuple(hit[0]))   # As drawn before any cover.
        pieces = occlude([hit], rect)
        if whole and occlude([(first,) + tuple(hit[1:])], rect) != [(first,) + tuple(hit[1:])]:
            pieces = []   # A strip whose control touched it goes whole, as the control did before covers.
        if (whole or hit[1] in SHIELDED) and pieces != [hit]:   # ``whole``: a cover that takes what it touches.
            pieces = []
            if hit[1] in SHIELDED:   # Its copies go too (grants_clear_of_covers); under the pointer: needs an exit.
                state.setdefault(gone_key, set()).add((hit[1], repr(hit[2])))
                suspended(state, hit, key=key)
        if pieces != [hit] and controls([hit]):   # Cut or taken: as drawn before, for the cap and C's overlaps.
            state[count_key] = state.get(count_key, 0) + 1
        if pieces != [hit] and hit[1] != INERT:   # A disabled or info hit took a press first, before (Codex r8).
            state.setdefault(occluded_key, []).append(hit[0])
        for piece in pieces:
            if piece is not hit:
                origin[(tuple(piece[0]), piece[1], repr(piece[2]))] = first
        kept += pieces
    return kept


def cover(state, rect, own=(), until=FOREVER, key="hits", whole=False, tip=False):
    """Paint-over ``rect`` (``(x, y, w, h)``): the hits beneath it go, ``own`` (its controls) win over it, and an
    inert hit takes the rest of it, live ``until`` (a ``time.monotonic()`` moment; forever by default). ``key``
    ``"hits"``: the canvas, looked up first match first (its own hits, then the inert hit, go first); ``"popup_hits"``:
    an open popover, looked up last match first (they go last). Only the canvas's covers gate the input handler (an
    open popover takes every event itself)."""
    x, y, w, h = rect
    if w <= 0 or h <= 0:
        state[key][:0] = list(own)
        return
    rect = (x, y, w, h)
    covers_key, _, _, _, _, held_key, _ = _fields(key)
    if not tip:   # Any panel but a tooltip holds every grant of the surface for the frame (grants_clear_of_covers).
        state[held_key] = True
    near = (x - 2, y - 2, w + 4, h + 4) if whole else rect   # ``whole``: what it touches or edges on goes whole.
    under = (beneath(state, state.get(key, []), near, whole, key=key) if whole
             else beneath(state, state.get(key, []), rect, key=key))
    own = stacked(own, state, key=key)
    if key == "hits":
        state[key] = list(reversed(own)) + [(rect, INERT, until)] + under   # The topmost of its own first.
    else:
        state[key] = under + [(rect, INERT, until)] + list(own)
    state.setdefault(covers_key, []).append((rect, until))


def suspended(state, hit, key="hits"):
    """A grant ``hit`` that this frame leaves out (a panel, a cover, an overlap): when the frame before published it
    under the pointer and the pointer is still on it, it needs an exit (``state["needs_exit"]``, kept across frames):
    it stays out, hit and C region, until a pointer move in the chat lands outside its rectangle (``exited``). One the
    content moved under a still pointer is not marked: as before covers, C's own arming asks for a move in. C keeps
    a cursor warped onto a grant refused until the pointer leaves it, a record that goes with the grant's region
    while it is out; this keeps that refusal, stricter by construction (orchestrator, 12-03 10:0x; a confined agent
    script can warp the cursor)."""
    point = state.get("pointer")
    under_key = _fields(key)[6]
    if point is None or (hit[1], repr(hit[2])) not in state.get(under_key, ()):
        return   # Only a grant C already had under the pointer: one the content moved under a still pointer is new.
    x, y, w, h = hit[0]
    if x <= point[0] <= x + w and y <= point[1] <= y + h:
        state.setdefault("needs_exit", {})[(hit[1], repr(hit[2]))] = tuple(hit[0])


def exited(state, point):
    """A pointer move in the chat at ``point`` (layout): every grant that needs an exit and lies clear of it no longer
    does. True when one came back (the chat redraws)."""
    waiting = state.get("needs_exit")
    if not waiting:
        return False
    x, y = point
    gone = [key for key, (rx, ry, rw, rh) in waiting.items() if not (rx <= x <= rx + rw and ry <= y <= ry + rh)]
    for key in gone:
        del waiting[key]
    return bool(gone)


def stacked(hits, state=None, key="hits"):
    """A cover's own ``hits`` in the order it painted them, each taking its rectangle out of those painted before it
    (``canvas_focus.occlude``): where two overlap (the Rules page's tabs and footer in a short viewport) the one painted
    on top owns the spot, for the pointer and for C."""
    kept = []
    for hit in hits:
        kept = beneath(state if state is not None else {}, kept, hit[0], key=key) + [hit]
    return kept


def paint_over(state, rect):
    """Something opaque painted next over ``rect`` that is no cover (the composer): the hits drawn before it lose that
    rectangle, and so do the covers before it, so a cover never outranks what is painted above it."""
    if rect[2] <= 0 or rect[3] <= 0:
        return
    state["hits"] = beneath(state, state.get("hits", []), rect)
    pieces = occlude([(r, "cover", until) for r, until in state.get("covers", ())], rect)
    state["covers"] = [(r, until) for r, _a, until in pieces]


def ahead(state, rects):
    """Covers known before what they cover is drawn (``rects``: the Rules page, the @ list, the blocked notice, each
    from the layout its own draw uses): a commit drawn beneath one is gated on them (approval_disclosure), and they
    take input as their draw's own ``cover`` does (which occludes the hits beneath when it is drawn). None skipped."""
    for rect in rects:
        if rect is not None and rect[2] > 0 and rect[3] > 0:
            state.setdefault("covers", []).append((tuple(rect[:4]), FOREVER))


def live(state, now=None, key="hits"):
    """The covers that still take input now."""
    import time
    now = time.monotonic() if now is None else now
    covers_key = _fields(key)[0]
    return [rect for rect, until in state.get(covers_key, ()) if now <= until]


def at(state, x, y, now=None):
    """Whether ``(x, y)`` (canvas points) lies on a live cover."""
    return any(rx <= x <= rx + rw and ry <= y <= ry + rh for rx, ry, rw, rh in live(state, now))


def next_lapse(state, now=None):
    """The earliest moment a timed cover still live now ends, else None."""
    import time
    now = time.monotonic() if now is None else now
    ends = [until for _rect, until in state.get("covers", ()) if now <= until < FOREVER]
    return min(ends) if ends else None


def redraw_at_lapse(state, area_uid, owns=None, now=None):
    """Redraw the chat in the area ``area_uid`` (``session_uid``) once the first timed cover of this frame ends: the
    controls it hid are drawn and hit again. One callback per view: a newer deadline unregisters the old one
    (``cancel_lapse``, also when the view goes); when it fires the area is looked up through ``live_windows`` and
    redrawn only while ``owns(area)`` (it still shows this chat: an area switched to another editor, nothing); a cover
    already past redraws on the next tick. A timer through ``edit_tool_hold.guarded``, as every Angelo timer."""
    import time
    ends = [until for _rect, until in state.get("covers", ()) if until < FOREVER]
    if not ends:
        cancel_lapse(state)
        return
    end = min(ends)
    if (state.get("lapse_redraw") or (None,))[0] == end:
        return
    cancel_lapse(state)
    import bpy
    from . import edit_tool_hold

    def fire():
        if (state.get("lapse_redraw") or (None, None))[1] is not timer:   # Superseded or cancelled.
            return None
        state.pop("lapse_redraw", None)
        from . import live_windows
        for _window, area in live_windows.window_areas(bpy.context.window_manager):
            if area.session_uid == area_uid and (owns is None or owns(area)):
                area.tag_redraw()
        return None
    timer = edit_tool_hold.guarded(fire)
    state["lapse_redraw"] = (end, timer)
    now = time.monotonic() if now is None else now
    bpy.app.timers.register(timer, first_interval=max(0.0, end - now) + (0.02 if end > now else 0.0))


def cancel_lapse(state):
    """Unregister the view's pending lapse redraw, if any (a newer deadline, the view pruned or gone, the add-on)."""
    entry = state.pop("lapse_redraw", None)
    if entry is None:
        return
    import bpy
    if bpy.app.timers.is_registered(entry[1]):
        bpy.app.timers.unregister(entry[1])


def shown_focus(state):
    """The keyboard focus C may hold for the chat this frame (``chat_popovers.key_focus``), only while its control is
    one of this frame's: an open popover's among its drawn hits (a model row wheeled out of view: none), the canvas's
    among its controls (a cover took it whole: none). C mints no key ticket for a control no longer shown."""
    from .canvas_focus import focus_order
    from .chat_popovers import key_focus
    focus = key_focus(state)
    if not focus or not focus[0]:
        return focus
    if popup := state.get("popover"):   # The popover's cursor row, slider or item: only while it is one of its drawn hits.
        layout = popup.get("layout") or {}
        if popup.get("kind") == "add" and "drawn_scroll" in layout and abs(popup.get("scroll", 0) - layout["drawn_scroll"]) > 0.5:
            return ("", None)
        return focus if focus in [(hit[1], hit[2]) for hit in state.get("popup_hits", ())] else ("", None)
    return focus if focus in focus_order(state.get("hits", [])) else ("", None)


class Painted:
    """A drawing view (``chat_view``'s module API) that also records where it paints: ``bounds`` is the union of the
    shapes and text drawn through it (text measured as drawn), ``start`` and the given rects, so a surface's cover is
    where it is seen (the Rules page in a short viewport paints its tabs and text below its panel)."""

    def __init__(self, view, start):
        self._view, self._box = view, list(start)

    def __getattr__(self, name):
        return getattr(self._view, name)

    def _add(self, x, y, w, h):
        x0, y0 = min(self._box[0], x), min(self._box[1], y)
        x1 = max(self._box[0] + self._box[2], x + w)
        y1 = max(self._box[1] + self._box[3], y + h)
        self._box = [x0, y0, x1 - x0, y1 - y0]

    def shape(self, x, y, w, h, *args, **kwargs):
        self._add(x, y, w, h)
        return self._view.shape(x, y, w, h, *args, **kwargs)

    def text(self, value, x, y, size=14, *args, **kwargs):
        self._add(x, y - size * 0.3, self._view.measure(value, size), size * 1.3)   # Descenders and ascenders.
        return self._view.text(value, x, y, size, *args, **kwargs)

    def bounds(self, rects=()):
        for x, y, w, h in rects:
            self._add(x, y, w, h)
        return tuple(self._box)


def grants_clear_of_covers(state, scale, rtl, region_x, region_width, region_height=1e9, now=None, region_y=0,
                           key="hits"):
    """The frame's hits without a grant (``grant_guard.SHIELDED``) C could now accept a press on where the frame without
    covers could not, in device pixels as ``grant_guard.canvas_regions`` places them (a grant's own region is its base
    truncation, ``consent_cap.inward(exact)``):

    * on a pixel a live cover paints (at a fractional scale a grant can start on a panel's last row: Codex r5b);
    * overlapping, as C placed them before covers, a control whose region is now gone or changed: one a cover cut or
      took (clipped to the canvas, as before), one whose own rounding moved (``consent_cap.inward``), or a grant this
      rule left out. C refused a press where two regions met; without the other region the grant would take it
      (Codex r6, r7). Repeats until no grant is left out, so a dropped grant's own overlaps count too.

    While a panel other than a tooltip is on the surface (the @ list, a notice, the approval pointer, the Rules page),
    no grant anywhere on it is a hit or a region (``grants_held``): what a panel cuts, adds or moves can then
    never change which grant C would accept a press on. Stricter than before covers, never wider: a grant left out
    takes no press until the next frame without a panel, where C asks for a fresh move onto it."""
    import math
    import time
    from .chat_hit_testing import clip_rect
    from .consent_cap import inward
    from .grant_guard import SHIELDED
    _, count_key, occluded_key, gone_key, _, held_key, under_key = _fields(key)
    now = time.monotonic() if now is None else now
    if state.get(held_key):   # A panel is on the surface: no grant anywhere takes a press this frame (Codex r9b).
        held = [hit for hit in state.get(key, []) if hit[1] in SHIELDED]
        for hit in held:
            suspended(state, hit, key=key)
        state[key] = [hit for hit in state.get(key, []) if hit[1] not in SHIELDED]
        state[count_key] = state.get(count_key, 0) + len(held)
        state[under_key] = set()
        return
    waiting = state.get("needs_exit") or {}
    for hit in list(state.get(key, [])):   # Suspended under the pointer: out until the pointer has left it once.
        if hit[1] in SHIELDED and (hit[1], repr(hit[2])) in waiting:
            waiting[(hit[1], repr(hit[2]))] = tuple(hit[0])
            state[key].remove(hit)
            state[count_key] = state.get(count_key, 0) + 1

    def device(rect):   # Window pixels, both origins included, as canvas_regions converts before it truncates.
        x, y, w, h = rect
        return (region_x + (region_width - (x + w) * scale if rtl else x * scale), region_y + y * scale,
                w * scale, h * scale)

    def base_box(rect):   # As canvas_regions placed every region before covers: int of the start and of the size.
        x0, y0, w, h = inward(*device(rect), exact=True)
        return x0, x0 + w, y0, y0 + h
    blocked = []
    for rect in live(state, now, key=key):   # Every pixel a cover paints, partly or whole.
        x, y, w, h = device(rect)
        blocked.append((math.floor(x), math.ceil(x + w), math.floor(y), math.ceil(y + h)))
    canvas = (0, 0, region_width / scale, region_height / scale)
    for rect in state.get(occluded_key, ()):
        shown = clip_rect(rect, canvas)
        if shown is not None:
            blocked.append(base_box(shown))
    for rect, action, _value in state.get(key, ()):
        if action not in SHIELDED and action not in (INERT, "disabled", "info"):
            box = inward(*device(rect)) or (0, 0, 0, 0)
            if (box[0], box[0] + box[2], box[1], box[1] + box[3]) != base_box(rect):   # Moved: its overlap is gone.
                blocked.append(base_box(rect))

    removed = [clip_rect(rect, canvas) for rect in state.get(occluded_key, ())]
    removed = [rect for rect in removed if rect is not None]

    def touches(rect):
        x0, x1, y0, y1 = base_box(rect)
        if any(x0 < bx1 and bx0 < x1 and y0 < by1 and by0 < y1 for bx0, bx1, by0, by1 in blocked):
            return True
        x, y, w, h = rect   # Python's press test is inclusive: a removed hit's edge took the press first before.
        return any(x <= rx + rw and rx <= x + w and y <= ry + rh and ry <= y + h for rx, ry, rw, rh in removed)
    from .canvas_focus import controls
    from .consent_cap import base_bounded
    from .grant_guard import MAX_REGIONS
    kept, gone = list(state.get(key, [])), set(state.get(gone_key, ()))
    while True:
        listed = controls(kept)   # Ordinary controls past C's cap are no region either: their overlaps go too.
        for hit in listed[max(0, MAX_REGIONS - state.get(count_key, 0)):]:
            if hit[1] not in SHIELDED and base_box(hit[0]) not in blocked:
                blocked.append(base_box(hit[0]))
        out = [hit for hit in kept if hit[1] in SHIELDED and (touches(hit[0]) or (hit[1], repr(hit[2])) in gone)]
        bounded = {id(hit) for hit in base_bounded(kept, state.get(count_key, 0), SHIELDED, MAX_REGIONS)}
        out += [hit for hit in kept if id(hit) not in bounded and hit not in out]   # Past the cap: each occurrence.
        if not out:
            break
        for hit in out:   # A copy of a grant left out (same action and value) goes too: C may reuse its record.
            kept.remove(hit)
            suspended(state, hit, key=key)
            gone.add((hit[1], repr(hit[2])))
            blocked.append(base_box(hit[0]))
            state[count_key] = state.get(count_key, 0) + 1
    state[key] = kept
    point = state.get("pointer")   # The grants this frame publishes under the pointer (``suspended`` reads them).
    state[under_key] = {(hit[1], repr(hit[2])) for hit in kept if hit[1] in SHIELDED and point is not None
                        and hit[0][0] <= point[0] <= hit[0][0] + hit[0][2]
                        and hit[0][1] <= point[1] <= hit[0][1] + hit[0][3]}
