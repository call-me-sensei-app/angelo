# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Layout of Angelo's notice cards: the update notice, What's New and the crash dialog.

Same visual language as the welcome screen (``welcome_screen.py``: dark card,
teal accent, rounded shapes) but a different job: small, text-led cards with
real buttons whose hover, pressed, focus and disabled states are designed, a
checkbox, a disclosure row and a scrolling text box. This module only **lays
out**: it turns a description into a ``Plan`` (drawing operations and clickable
areas in region pixels); ``card_draw.py`` draws it and ``card_host.py`` owns
input. It never touches Blender data, so layout is host-tested with a fake view.

Layout is written top-down (``y`` grows downward from the card's top edge) and
placed into the region at the end (``Builder.place``). Text is measured with the
chat's font and wrapped, never truncated; the card is as tall as its content, at the
interface scale, and shrinks as a whole when the region is small, never below a share of that
scale; taller still, it scrolls below its heading (``card_kit_fit``). Every string reaching ``Builder``
is already translated by the caller (``ui_text.iface_``), whole sentences with
named placeholders.
"""

from dataclasses import dataclass, field

# The card palette is ui_tokens' (card code and its callers name it ``kit.CARD``): forwarded as it is read, so a card
# drawn inside ``ui_tokens.themed()`` takes the theme's variant.
from . import card_room, ui_tokens as tk


__getattr__ = tk.forward({name: name for name in tk.COLOURS}, __name__)


STYLES = ("primary", "secondary", "ghost", "destructive")   # destructive: coral, for delete/remove/sign out

from . import card_kit_header as header  # noqa: E402
from . import card_kit_rows as rows  # noqa: E402
from . import card_kit_fit  # noqa: E402
from . import card_kit_section as section  # noqa: E402
from .card_kit_fit import fit, scroll_box_at  # noqa: E402,F401  Forwarded to hosts.
from .ui_kit_select import (dismiss_popover, has_live_popover, invalidate_popover,  # noqa: E402,F401
                            popover_key)   # Forwarded to hosts.
from .ui_kit_builder import KitBuilder  # noqa: E402
from .card_kit_rhythm import Rhythm, buttons_flow, flow  # noqa: E402
from . import card_kit_focus as focus_by_place  # noqa: E402
from .card_kit_focus import tab_step  # noqa: E402,F401  Forwarded: every kit host steps Tab with ``kit.tab_step``.


@dataclass
class Plan:
    """What to draw and where to click. Coordinates are region pixels, y up."""

    ops: list = field(default_factory=list)
    hits: list = field(default_factory=list)          # [(rect, action, value)]
    focus_order: list = field(default_factory=list)   # [(action, value)] in Tab order (enabled only): tab_step
    focus_rect: tuple = None   # where the focused copy is drawn (card_kit_focus), or None
    focus_copies: list = field(default_factory=list)   # each stop's copy number in the full build order
    anchors: dict = field(default_factory=dict)       # section id -> its top, region pixels y up (AI Providers)
    scroll: dict = field(default_factory=dict)        # key -> {"rect", "content", "visible"}
    covers: list = field(default_factory=list)        # rects an open popover paints over: no hit or wheel beneath
    tips: dict = field(default_factory=dict)          # (action, value) -> message id: an icon-only control's tooltip
    card: tuple = (0, 0, 0, 0)
    scale: float = 1.0
    inset: float = 0.0   # The bottom overlay (``UiState.bottom_inset``) it was placed above; ``fit`` leaves it out.
    full_height: float = 0.0   # The card's height before it scrolled to fit (card_kit_fit), else 0.
    withheld: frozenset = frozenset()   # Whole-only controls no window here shows whole (card_kit_section.moved).
    tip_places: dict = field(default_factory=dict)   # (action, value) -> icon bounds in card/region: which hit is the icon
    peek: object = None        # The UiState, when the card hides too much of its objects (card_fold): see-through
    selects: dict = field(default_factory=dict)       # picker key -> spec for every select in this layout
    open_selects: list = field(default_factory=list)  # painted select popovers in paint order (topmost last)
    hidden_selects: list = field(default_factory=list)   # scroll/bounds-hidden open selects
    open_select: dict = None   # Displayed select popover metadata for host keyboard nav (ui_kit_select.popover_key)
    hidden_select: dict = None   # Open select hidden by scroll clipping: dismiss-only via ui_kit_select.popover_key

    def hit_actions(self):
        """The actions of every control drawn and pressable now: enabled, and not clipped wholly away."""
        return {action for _rect, action, _value in self.hits}


@dataclass
class UiState:
    """Pointer and keyboard state a card is drawn with."""
    list_keys: dict = None  # open list -> the option its arrow keys light (ui_kit_select.list_key)
    hover: tuple = None     # (action, value) under the pointer
    pressed: tuple = None   # (action, value) the pointer went down on
    pressed_select: str = None   # picker identity owning ``pressed`` (prevents cross-picker release transfer)
    focus: tuple = None     # (action, value) with keyboard focus (shown only after the keyboard was used)
    focus_at: int = None    # its place in Plan.focus_order, where a control may be listed twice (card_kit_focus)
    focus_k: int = None     # which copy of that control (0: the first the card built)
    focus_stops: tuple = ()   # the last layout's Tab order: where a folded-away focus goes (card_kit_focus.settle)
    lists_followed: dict = None   # open list -> the highlight last brought into view (card_kit_fit._list_first)
    list_highlights: dict = None  # open list -> keyboard-highlighted option value (ui_kit_select.popover_key)
    list_hover_muted: tuple = None   # pointer (x, y) where keyboard took highlight from hover
    live_selects: dict = None   # live open pickers by key (dismissal ownership, independent of Plan)
    popover_swallow: str = None   # closing key type whose repeats/release are swallowed after close
    scroll: dict = field(default_factory=dict)   # scroll box key -> offset in pixels
    time: float = 0.0       # for the spinner
    bottom_inset: float = 0.0   # region pixels a bottom overlay (the asset shelf) covers: corner cards sit above
    room: tuple = None   # (left, right) free span between the side strips over the view (card_room), or None
    covers: tuple = ()   # lower rects drawn over the view (Adjust Last Operation, shelf pills): cards stand above
    followed: tuple = None   # (focus, scale, section) last brought into view (card_kit_fit.follow_focus)
    top_inset: float = 0.0   # region pixels the headers cover at the view's top (region overlap): cards stand below
    view_w: float = 0.0   # the view's width (card_host_input.measure): without side strips, cards are no wider
    hover_since: float = None   # when the pointer came onto ``hover`` (``card_tips``: a tooltip after a rest)
    tip_seen: tuple = None      # the hover the last draw saw (``card_tips.watch``)
    hover_hit: object = None    # control identity (origin or rect) under pointer: distinguishes same-key controls


class BaseCard:
    """What ``card_host`` needs from a card. Subclasses set ``kind`` and ``priority`` and implement ``layout`` and ``act``."""

    kind = "card"
    modal = True               # Takes every event over the 3D view (False: only its own controls).
    priority = 0               # Higher shows first.
    animated = False           # True while it needs continuous redraws (a spinner).
    cancel_action = "close"    # Escape, and a click outside when ``outside_dismisses``.
    default_action = None      # Return with nothing focused.
    outside_dismisses = False
    retry_when_lost = False    # Shown again when its 3D view disappears (a layout change).
    pictures = ()              # brand_picture.Picture objects it draws: shown by card_host while the card is open.

    def lands(self, x, y):
        """Whether a press at (x, y) counts: not where one of this card's controls only just moved (a card that
        records its paints, connect_settle; each opened card its own history)."""
        settle = getattr(self, "connect_settle", None)
        return settle is None or settle.lands(x, y)

    def version(self):
        """Changes whenever the card's content does, so the host redraws its cached layout."""
        return 0

    def layout(self, view, region_w, region_h, scale, ui):
        raise NotImplementedError

    def act(self, action, value, host):
        raise NotImplementedError

    def opened(self, host):
        pass

    def closed(self, how):
        pass


def opened(card, host):
    """``card`` is shown: its pictures are read (outside drawing, unless another surface holds them), then its
    ``opened``."""
    for picture in card.pictures:
        picture.show(card)
    card.opened(host)


def closed(card, how):
    """``card`` closed: its ``closed``, then its pictures let go (the texture goes with the last surface)."""
    card.closed(how)
    for picture in card.pictures:
        picture.hide(card)


def hit_test(plan, x, y, *, raw=False):
    """The ``(action, value)`` under a point (later controls win), or None (``raw=True``: the winning hit tuple)."""
    for hit in reversed(plan.hits):
        rx, ry, rw, rh = hit[0]
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return hit if raw else (hit[1], hit[2])
    return None


def inside(rect, x, y):
    return rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]


def over(plan, x, y):
    """Whether ``(x, y)`` is on the card or on one of its open popovers, which may reach past it (``plan.covers``):
    the hosts' capture and outside-a-modal-card dismissal ask this, never ``plan.card`` alone."""
    return inside(plan.card, x, y) or any(inside(cover, x, y) for cover in getattr(plan, "covers", ()))


def clamp_scroll(plan, key, offset):
    box = plan.scroll[key]
    return max(0.0, min(offset, max(0.0, box["content"] - box["visible"])))


def turn(plan, ui, event, x, y):
    """A wheel turn or trackpad pan at ``(x, y)`` (region pixels) scrolls the box it moves (``scroll_box_at``: the
    innermost first, then a card scrolled to fit its view); whether it took the wheel (over an open popover it does even
    at a list's end, never passing it beneath). Every host that shows a kit plan routes the wheel here (``card_host``,
    the AI Providers page's sheets), so a card or sheet taller than its view scrolls wherever it shows (2.2.0)."""
    from . import scroll_input
    if event.type not in scroll_input.SCROLL_EVENTS:
        return False
    delta = -(scroll_input.view_up(event, 54 * plan.scale) or 0.0)   # Pixels down (section.WHEEL); view up is less.
    box = scroll_box_at(plan, x, y, delta) if delta else None
    if box is None:
        return any(inside(cover, x, y) for cover in getattr(plan, "covers", ()))
    # Never let a single wheel notch jump further than 75% of the visible window, or short windows at high UI scale
    # skip completely past controls between two wheel stops.
    vis = plan.scroll[box].get("visible", 0.0)
    if vis > 0.0 and event.type in ("WHEELUPMOUSE", "WHEELDOWNMOUSE"):
        cap = max(12.0 * plan.scale, vis * 0.75)
        if abs(delta) > cap:
            delta = cap if delta > 0 else -cap
    old = ui.scroll.get(box, 0.0)   # A licence group comes to rest whole (card_kit_section.snap).
    ui.scroll[box] = section.snap(plan.scroll[box], old, clamp_scroll(plan, box, old + delta))
    return True


class Builder(KitBuilder, Rhythm):
    """Collects a card's content top-down, then places it in a region (``KitBuilder`` adds ``ui_kit`` components;
    ``Rhythm`` the cursor, ``gap`` and the spacing floors between what it emits: card_kit_rhythm)."""

    def __init__(self, view, scale, width, ui=None, padding=26):
        self.view, self.s, self.ui = view, scale, ui or UiState()
        self.width = width = card_room.width(self.ui, width, scale)   # Inside the free span (card_room).
        self.pad = padding * scale
        self.inner = width - 2 * self.pad
        self.y = self.pad
        self.items = focus_by_place.Tagged(focus_by_place.item_key)   # top-down items: (kind, ...), card-relative
        self.hits = focus_by_place.Tagged(focus_by_place.hit_key)      # (x, y_top, w, h, action, value) card-relative
        self.item_copy, self.hit_copy = self.items.copy, self.hits.copy   # Copy numbers (card_kit_focus).
        self.focus = []
        self.tips = {}           # (action, value) -> message id: icon-only controls' tooltips (card_tips)
        self.boxes = {}
        self.section = None      # the scroll section: see ``scroll_begin``
        self.header_bottom = None   # where the first heading ends: an auto scroll starts below it (card_kit_fit)
        self.tip_places = {}     # (action, value) -> (x, w, h): the icon control a tip names (card_tips.due)
        self.actions = ()        # the items of the last buttons row: a footer when it ends the card (card_kit_fit)
        self.whole_only = {}     # (action, value) -> its group's height: offered only wholly in view (card_kit_section)

    # -- measuring -----------------------------------------------------------------------------
    def measure(self, text, size, mono=False):
        return self.view.measure(text, size, self.view._mono if mono else self.view._font)

    def lines(self, text, width, size, mono=False):
        font = self.view._mono if mono else self.view._font
        # Measured at the size it is drawn at (13.5 px, not 13): a translation filling the width must not overflow.
        return [line.rstrip("\n") for line, _ in self.view.wrap(text, max(40, int(width)), round(size, 2), font)]

    # -- content -------------------------------------------------------------------------------
    def paragraph(self, text, size, color=None, x=None, width=None, leading=1.5, mono=False, role=None):
        """Wrapped text at the cursor; returns the number of lines. ``role``: its kind (card_kit_rhythm.paragraph_kind)."""
        x, color = self.pad if x is None else x, tk.MUTED if color is None else color
        lines = self.lines(text, width or self.inner, size * self.s, mono)
        kind, height = self._text_settle(lines, size, color, x, role), size * self.s * leading
        for line in lines:
            if line:
                self.items.append(("text", line, x, self.y, size * self.s, height, color, mono))
            self.y += height
        self._ended(kind)
        return len(lines)

    def heading(self, text, size=21, color=None, x=None, width=None):
        count = self.paragraph(text, size, tk.TEXT if color is None else color, x, width, leading=1.3)
        if self.header_bottom is None:
            self.header_bottom = self.y
        return count

    def bullets(self, texts, size=13.5, color=None, dot=None):
        """Bulleted lines with a teal dot; the dot is drawn, not a glyph."""
        dot = tk.TEAL if dot is None else dot
        indent = 20 * self.s
        for text in texts:
            self._settle("text")   # The dot goes where the line will.
            top = self.y
            count = self.paragraph(text, size, color, x=self.pad + indent, width=self.inner - indent)
            self.items.append(("dot", self.pad + 5 * self.s, top + size * self.s * 0.75, 3.2 * self.s, dot))
            self.y += 4 * self.s if count else 0

    def icon(self, kind, x, y, size):
        self.items.append(("icon", kind, x, y, size * self.s))

    @flow("rule")
    def rule(self):
        self.items.append(("rule", self.pad, self.y, self.inner))
        self.y += 1 * self.s

    @buttons_flow
    def buttons(self, specs, align="right", size=13.5, height=36, left=()):
        """A row of buttons ``[(action, value, label, style, enabled)]``; rows wrap if they do not fit.

        ``left`` buttons start at the left edge of the same row when everything fits on one line.
        """
        s, gap, padx, h = self.s, tk.GAP_INLINE * self.s, 18 * self.s, height * self.s

        def sized(spec):   # A label wider than the card wraps, in a button as wide as the card (a translation at 4x).
            width = self.measure(spec[2], size * s) + 2 * padx
            if width <= self.inner:
                return spec, width
            return spec[:2] + ("\n".join(self.lines(spec[2], self.inner - 2 * padx, size * s)),) + spec[3:], self.inner

        def widths(group):
            return [sized(spec) for spec in group]

        def row_width(row):
            return sum(w for _, w in row) + gap * max(0, len(row) - 1)

        def wrap(group):   # Each group's rows no wider than the card: a narrowed card wraps its left group too.
            out, row = [], []
            for item in group:
                if row and row_width(row + [item]) > self.inner:
                    out, row = out + [row], []
                row.append(item)
            return out + [row] if row else out

        left_row, sized, first = widths(left), widths(specs), len(self.items)
        if left_row and row_width(left_row) + gap + row_width(sized) <= self.inner:
            rows = [(left_row, sized)]
        else:
            rows = [(row, []) for row in wrap(left_row)] + [([], row) for row in wrap(sized) or [[]]]
        for left_part, right_part in rows:
            x, tall = self.pad, max([h] + [(item[0][2].count("\n") + 1) * size * s * 1.35 + 20 * s
                                           for item in left_part + right_part if "\n" in item[0][2]])
            for item in left_part:
                x = self._button(item, x, size, tall)
            x = self.pad + (self.inner - row_width(right_part) if align == "right" else 0)
            for item in right_part:
                x = self._button(item, x, size, tall)
            self.y += tall + tk.GAP_ROW * s   # A wrapped row keeps the rhythm of stacked rows (card_kit_rhythm).
        self.y -= tk.GAP_ROW * s
        self.actions = tuple(self.items[first:])   # A footer while nothing else lies at or below it.

    def _button(self, item, x, size, h):
        (action, value, label, style, enabled), width = item
        self.items.append(("button", x, self.y, width, h, label, style, action, value, enabled, size * self.s))
        if enabled:
            self.hits.append((x, self.y, width, h, action, value))
            self.focus.append((action, value))
        return x + width + tk.GAP_INLINE * self.s

    # A checkbox and a disclosure row (card_kit_rows).
    checkbox, disclosure, covers = rows.checkbox, rows.disclosure, rows.covers

    @flow("control")
    def scrollbox(self, key, content, height, size=11.5, mono=True):
        """A clipped, wheel-scrollable text area: the crash report as it will be sent, or the full release notes.

        ``content`` is text, shown line for line (wrapped), or ``[(style, text)]`` with style ``heading`` (bright,
        a blank line before it) or ``item`` (a teal dot and a hanging indent).
        """
        s, pad = self.s, 12 * self.s
        box_h, width, line_h = height * s, self.inner - 2 * pad - 10 * s, size * s * 1.5
        if isinstance(content, str):
            rows = [(line, 0.0, tk.MUTED, False) for line in self.lines(content, width, size * s, mono)]
        else:
            rows, indent = [], 16 * s
            for style, value in content:
                if style == "heading":
                    rows += [("", 0.0, tk.MUTED, False)] if rows else []
                    rows += [(line, 0.0, tk.TEXT, False) for line in self.lines(value, width, size * s, mono)]
                else:
                    rows += [(line, indent, tk.MUTED, index == 0)
                             for index, line in enumerate(self.lines(value, width - indent, size * s, mono))]
        total = len(rows) * line_h + 2 * pad
        offset = max(0.0, min(self.ui.scroll.get(key, 0.0), max(0.0, total - box_h)))
        self.boxes[key] = {"y": self.y, "x": self.pad, "w": self.inner, "h": box_h, "content": total, "offset": offset}
        self.items.append(("scrollbox", key, self.pad, self.y, self.inner, box_h, rows, line_h, offset, size * s, mono, pad))
        self.y += box_h

    # The round header buttons and the title bar's drag handle, each naming itself (card_kit_header, card_tips).
    close_button, collapse_button = header.close_button, header.collapse_button
    title_handle, row_close_button = header.title_handle, header.row_close_button
    picture = card_kit_fit.picture   # A painter's picture at a card-relative rect (a banner, a thumbnail).

    def spinner(self, x, y, radius):
        self.items.append(("spinner", x, y, radius * self.s))

    @flow("control")
    def progress(self, fraction, height=6):
        """A full-width bar: a dark track with a teal fill for ``fraction`` (0 to 1) of it."""
        h = height * self.s
        self.items.append(("bar", self.pad, self.y, self.inner, h, max(0.0, min(1.0, fraction))))
        self.y += h

    # The scroll section (card_kit_section).
    scroll_begin, scroll_end, limit = section.scroll_begin, section.scroll_end, section.limit
    _moved, _section_edge = section.moved, section.section_edge

    # -- placing -------------------------------------------------------------------------------
    def height(self):
        return self._y + self.pad   # Raw: asking the height never commits a floor (card_kit_rhythm).

    def place(self, x0, y_top, modal, region):
        """The ``Plan`` with the card's top-left corner at ``(x0, y_top)`` (region pixels, y up), moved inside the free
        span and lifted clear of what is drawn over the view (``card_room.place``: a brush shelf, Director's shelf bar,
        Adjust Last Operation, the shelf's pills) but never past the region's top, so no card keeps a control under
        them. Taller than the room left above them, it scrolls below its heading (``card_kit_fit.auto_scroll``). Ops a
        card adds after placing read ``plan.card``."""
        self.seal()   # Content complete: no spacing floor trails it (card_kit_rhythm).
        full, s = section.natural_height(self), self.s   # Unlimited: a limited section may grow back.
        x0, y_top, inset = card_room.place(self.ui, x0, y_top, self.width, full, s, region)
        if region is not None:   # Its own scroll section if the card then fits, else all of it below its heading.
            floor = inset + card_room.GAP * s if inset else card_kit_fit.EDGE * s
            card_kit_fit.relimit(self, y_top - floor)   # Its own section to the room left here (headers, covers).
            card_kit_fit.unsection(self, y_top - floor)
            card_kit_fit.auto_scroll(self, _TOP, y_top - floor)
        height = self.height()
        plan = Plan(scale=s, card=(x0, y_top - height, self.width, height), inset=inset,
                    full_height=full if height < full else 0.0)
        plan.span = card_room.span(self.ui)   # The free span it stands in (card_room.width narrows a card to it).
        ops, ui = plan.ops, self.ui
        if modal:
            ops.append(("scrim", (0, 0, region[0], region[1])))
        for depth, alpha in ((9, 0.05), (5, 0.08), (2, 0.12)):
            d = depth * s
            ops.append(("shape", (x0 - d, y_top - height - d - 2 * s, self.width + 2 * d, height + 2 * d),
                        tk.shade(alpha), 16 * s + d))
        ops.append(("shape", (x0 - 1, y_top - height - 1, self.width + 2, height + 2), tk.EDGE, 17 * s))
        ops.append(("shape", plan.card, tk.CARD, 16 * s))

        def rect(x, top, w, h):
            return (x0 + x, y_top - top - h, w, h)

        focus_by_place.settle(list(self.focus), ui)   # The same control and copy keeps focus (card_kit_focus).
        originals = list(self.items)   # As tagged: ``_moved`` keeps their order.
        (items, hits), plan.withheld = self._moved(), frozenset(getattr(self, "withheld", ()))   # _moved sets it.
        scrolling = self.section is not None and self.section.get("shown") is not None
        copy_rects = {}   # (key, copy) -> where that copy is drawn: its ring (focus_rect) and a cover, by place.

        def mark(key, copy, drawn, state):   # A disabled control (no copy number) is no stop.
            if copy is not None:
                copy_rects[(key, copy)] = drawn
            return drawn if state[2] else plan.focus_rect
        for index, item in enumerate(items):
            kind, copy = item[0], self.item_copy.get(id(originals[index]))
            if scrolling:
                self._section_edge(plan, rect, index, True)
            if kind == "text":
                _, line, x, top, size, leading, color, mono = item
                baseline = y_top - top - leading / 2 - 0.36 * size
                ops.append(("mono" if mono else "text", line, x0 + x, baseline, size, color))
            elif kind == "dot":
                _, x, top, r, color = item
                ops.append(("shape", (x0 + x - r, y_top - top - r, 2 * r, 2 * r), color, r))
            elif kind == "icon":
                _, name, x, top, size = item
                ops.append(("icon", name, rect(x, top, size, size)))
            elif kind == "rule":
                _, x, top, w = item
                ops.append(("shape", rect(x, top, w, 1 * s), tk.LINE, 0))
            elif kind == "button":
                _, x, top, w, h, label, style, action, value, enabled, size = item
                state = _state(ui, action, value, enabled, copy)
                ops.append(("button", rect(x, top, w, h), label, style, state, size))
                plan.focus_rect = mark((action, value), copy, rect(x, top, w, h), state)
            elif kind == "closebtn":
                _, x, top, side, action = item[:5]
                value = item[5] if len(item) > 5 else None
                glyph = item[6] if len(item) > 6 else "x"   # card_kit_header: the x, or a collapse chevron.
                on_dark = bool(item[7]) if len(item) > 7 else False
                state = _state(ui, action, value, True, copy)
                ops.append(("closebtn", rect(x, top, side, side), state, glyph, True) if on_dark
                           else ("closebtn", rect(x, top, side, side), state, glyph))
                plan.focus_rect = mark((action, value), copy, rect(x, top, side, side), state)
            elif kind == "checkbox":
                _, x, top, box, checked, action, value, enabled = item
                state = _state(ui, action, value, enabled, copy)
                ops.append(("checkbox", rect(x, top, box, box), checked, state))
                plan.focus_rect = mark((action, value), copy, rect(x, top, box, box), state)
            elif kind == "disclosure":
                _, x, top, w, h, label, expanded, action, size = item
                state = _state(ui, action, None, True, copy)
                ops.append(("disclosure", rect(x, top, w, h), label, expanded, state, size))
                plan.focus_rect = mark((action, None), copy, rect(x, top, w, h), state)
            elif kind == "scrollbox":
                card_kit_fit.place_scrollbox(self, plan, item, rect)
            elif kind == "spinner":
                _, x, top, r = item
                ops.append(("spinner", x0 + x, y_top - top, r, ui.time))
            elif kind == "bar":
                _, x, top, w, h, fraction = item
                ops.append(("shape", rect(x, top, w, h), tk.PANEL, h / 2))
                if fraction > 0:
                    ops.append(("shape", rect(x, top, max(h, w * fraction), h), tk.TEAL, h / 2))
            elif kind == "paint":
                ops.append(("paint", item[1], rect(*item[2:6])))
            elif kind == "kit":
                _, name, x, top, w, h, params = item
                ops.append(("kit", name, rect(x, top, w, h), dict(params, **self._kit_live(name, ui)),
                            _kit_snapshot(ui), s))
            if scrolling:
                self._section_edge(plan, rect, index, False)
        card_kit_fit.apply_overlays(self, plan, rect, region, hits, copy_rects, _kit_snapshot)
        return plan


# Where each item kind keeps its card-relative top (``Builder._moved``).
_TOP = {"text": 3, "dot": 2, "icon": 3, "rule": 2, "button": 2, "closebtn": 2, "checkbox": 2, "disclosure": 2,
        "scrollbox": 3, "spinner": 2, "bar": 2, "kit": 3, "paint": 3}


def _kit_snapshot(ui):
    from .ui_kit import snapshot
    return snapshot(ui)


def _state(ui, action, value, enabled, copy=0):
    """``(hover, pressed, focus, enabled)`` flags for the control ``(action, value)``; the focus ring only on the
    focused copy of a control the card lists twice (``card_kit_focus``)."""
    key = (action, value)
    return (enabled and ui.hover == key, enabled and ui.pressed == key and ui.hover == key,
            enabled and focus_by_place.focused(ui, key, copy), enabled)

