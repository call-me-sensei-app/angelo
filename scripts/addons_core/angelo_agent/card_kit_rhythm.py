# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's vertical rhythm: the least space between two things, by what they are (``card_kit.Builder``'s mixin).

Cards ask for space with ``b.gap(px)``, mostly a few pixels, so every row sat as close to the one above as to the one
below and a field's label read as part of the row over it (\"WTF are they so crunched up\", the Animator Pack's Jiggle
tab, 4.1.0). Grouping is said by distance (Gestalt proximity), so the kit owns it: every emitter (a paragraph, a
control, a row, a strip, a section header, a rule) names its kind, and before it is laid out the space since the last
emitter's bottom is topped **up** to ``floor(previous, next)`` (``ui_tokens.GAP_*``): a label hugs the control it
names, controls in one group keep a row's rhythm, the next group's label stands clear of the row above it, and a tab
bar, a status strip and a section header get room to breathe. A larger authored gap keeps its size; nothing moves up.

``gap`` still moves the cursor at once, so ``b.y`` reads stay true. Reading ``b.y`` after a gap commits the generous
floor (an icon or a side column placed there lines up with what follows), and rewinding to a row whose first emitter
was topped up lands on its settled top (``y`` setter), so columns stay level. A rewind or a negative gap turns the
top-up off until the next emitter (columns, intended overlaps); ``gap(px, exact=True)`` does too. ``Builder.place``
seals the flow, so no floor trails the last emitter. Hits are laid out from the settled cursor, as the drawing is.
"""

import functools

from . import ui_tokens as tk

KIT_KINDS = {"segmented": "strip", "chip": "chips", "toggle": "row", "slider": "row", "stack_row": "row",
             "list_row": "list", "notice": "notice"}   # Any other component (and a checkbox) is a control.
_TEXTISH = frozenset({"text", "label", "caption"})
_HEADERS = frozenset({"disclosure", "folded"})   # A section header, open or folded.
_STRIPS = frozenset({"strip", "chips"})          # A segmented bar, a strip of status chips.
FULL_STOPS = (".", "\u3002", "\uff0e", "\uff61", "\u0964", "\u06d4", "\u1362", "\u0589")   # Latin, CJK, Hindi, Urdu...


def floor(prev, nxt):
    """Least pixels (at scale 1) between an emitter of kind ``prev`` and the next, of kind ``nxt``."""
    if prev is None or nxt == "header":
        return 0
    if prev == "header" and nxt != "rule":   # A card's title block to its first content.
        return tk.GAP_LABEL if nxt == "caption" else tk.GAP_GROUP
    if nxt == "rule":
        return 6 if prev in _HEADERS or prev == "rule" else tk.GAP_RULE
    if prev == "rule":
        return 6 if nxt in _HEADERS else tk.GAP_RULE if nxt == "title" else tk.GAP_ROW
    if nxt in _HEADERS:
        return 4 if prev in _HEADERS else tk.GAP_SECTION
    if prev == "disclosure":
        return tk.GAP_HEADER
    if prev == "folded":               # A folded header: what follows is not its content.
        return tk.GAP_SECTION if nxt == "action" else tk.GAP_GROUP
    if nxt == "title":                # A sub-section's title stands clear of what is above, close to its own.
        return 0 if prev == "title" else tk.GAP_SECTION
    if prev == "title":
        return tk.GAP_HEADER
    if prev in _TEXTISH and nxt in _TEXTISH and nxt != "label" or prev == nxt == "label":
        return 0                       # Lines of one passage, labels in a run: the author's spacing.
    if prev == "label":
        return tk.GAP_LABEL
    if nxt == "caption":
        return tk.GAP_LABEL            # A caption explains what is just above it.
    if prev in _STRIPS:                # Bars of one choice split in two rows keep a row's rhythm.
        return tk.GAP_ROW if prev == nxt == "strip" else tk.GAP_STRIP
    if nxt == "action":               # A row with the primary action: its own group (a notice keeps its fix).
        return tk.GAP_ROW if prev in ("action", "notice") else tk.GAP_SECTION
    if nxt in _STRIPS:                # A tab bar or a status strip opens a region of its own.
        return tk.GAP_GROUP
    if nxt == "label":   # A toggle's or slider's row carries its own air below its text: a row's rhythm is enough.
        return tk.GAP_ROW if prev in ("row", "list") else tk.GAP_GROUP
    if prev == nxt == "list":
        return 0                       # A list's rows meet: their highlights tile.
    if prev in ("row", "list") and nxt in ("row", "list"):
        return tk.SPACE_1
    return tk.GAP_ROW


def floor_any(prev):
    """The floor a read of the cursor commits: generous enough for whatever follows (a label or a control)."""
    return max(floor(prev, "label"), floor(prev, "control"))


def is_sentence(line):
    """Whether ``line`` ends as a sentence does (a full stop of any script, not an ellipsis): no field label does."""
    line = line.rstrip()
    return line.endswith(FULL_STOPS) and not line.endswith("..")


def paragraph_kind(size, color, role=None, single=True, indent=False, prev=None, sentence=False):
    """A paragraph's kind: ``role`` when given; one line of TEXT-colour type at 12-17 px at the margin, a sub-section's
    title; small and muted, a caption when clearly indented under a row or control (a licence's summary under its
    box), a label when one line (whatever its leading: cards' own ``_label`` helpers set it at 1.5), else text (a
    description or a hint of several lines, or of one ``sentence``, keeps a passage's spacing, as does an indented
    line under text: a panel row's note under its title)."""
    if role:
        return role
    quiet = color is None or color in (tk.MUTED, tk.DISABLED_TEXT)
    if not quiet and single and not indent and 12 <= size <= 17 and color != tk.SUBTITLE:
        return "title"
    if not (quiet and size <= 12.5):
        return "text"
    if indent and prev in ("row", "control", "list"):
        return "caption"
    return "label" if single and not sentence and not (indent and prev == "text") else "text"


def flow(kind):
    """Decorate an emitter ``fn(b, ...)``: settle the space above it, then mark its bottom. ``kind``: a kind, or
    ``kind(b, args, kwargs)`` for one that depends on the call."""
    def wrap(fn):
        @functools.wraps(fn)
        def emit(b, *args, **kwargs):
            k = kind(b, args, kwargs) if callable(kind) else kind
            b._settle(k)
            result = fn(b, *args, **kwargs)
            b._ended(k)
            return result
        return emit
    return wrap


def _kit_kind(b, args, kwargs):
    return KIT_KINDS.get(args[0] if args else kwargs.get("name"), "control")


def _buttons_kind(b, args, kwargs):
    """A row holding the primary action, or split into a leading and a trailing group (a footer), is an ``action``
    (its own group); any other row of buttons, a control."""
    rows = (args[0] if args else kwargs.get("specs", ()), args[4] if len(args) > 4 else kwargs.get("left", ()))
    if isinstance(rows[1], (list, tuple)) and rows[1]:
        return "action"
    return "action" if any(isinstance(row, (list, tuple)) and any(len(spec) > 3 and spec[3] == "primary"
                                                                  for spec in row) for row in rows) else "control"


kit_flow, buttons_flow = flow(_kit_kind), flow(_buttons_kind)
disclosure_flow = flow(lambda b, args, kwargs: "disclosure" if (args[2] if len(args) > 2 else kwargs.get("expanded"))
                       else "folded")


class Rhythm:
    """The cursor ``y`` and the spacing floors (mixed into ``card_kit.Builder``; uses its ``s``)."""

    _y = 0.0
    _end = None        # The last emitter's bottom (card-relative, y down), or None before the first.
    _prev = None       # Its kind.
    _open = False      # Whether the next emitter may top the space above it up.
    _gapped = False    # Whether a gap was asked for since that emitter.
    _lifts = None      # Cursor before a top-up -> after it: a rewind to the first lands on the second.
    _rewound = None    # The bottom a rewind left (a taller first column): the row ends there, not at a shorter one.
    _header_bottom = None
    _above = 0.0       # The space the last emitter was given above it (a pinned footer keeps it: card_kit_fit).

    @property
    def header_bottom(self):
        """Where the card's title block ends (card_kit_fit scrolls below it). Setting it marks the block's end, so
        the first content keeps a header's room below it (``b.y = b.header_bottom + 4 * b.s`` keeps the floor)."""
        return self._header_bottom

    @header_bottom.setter
    def header_bottom(self, value):
        self._header_bottom = value
        if value is not None:
            self._end, self._prev, self._open, self._gapped = value, "header", True, False

    @property
    def y(self):
        if self._open and self._gapped:
            self._settle(None)
        return self._y

    @y.setter
    def y(self, value):
        if value < self._y - 1e-6:   # A rewind (a second column): level with the settled row, no top-up after.
            value = (self._lifts or {}).get(round(value, 3), value)
            self._open = False
            if self._end is not None:
                self._rewound = max(self._rewound or self._end, self._end)
        self._y = value

    def gap(self, pixels, exact=False):
        """``pixels`` (at scale 1) of space; ``exact``: and no floor for the next emitter."""
        self._y += pixels * self.s
        if exact or pixels < 0:
            self._open = False
        self._gapped = True

    def _settle(self, kind):
        """Top the space since the last emitter up to its floor before ``kind`` (None: any kind)."""
        if self._open and self._end is not None and self._y >= self._end - 1e-6:
            want = self._end + (floor_any(self._prev) if kind is None else floor(self._prev, kind)) * self.s
            if want > self._y + 1e-6:
                if self._lifts is None:
                    self._lifts = {}
                self._lifts[round(self._y, 3)] = want
                self._y = want
        if kind is not None:
            self._above = self._y - self._end if self._open and self._end is not None else 0.0
        self._open = self._gapped = False

    def _text_settle(self, lines, size, color, x, role):
        """Settle the space above a paragraph of wrapped ``lines`` at ``x``; returns its kind."""
        indent = x > self.pad + 8 * self.s
        if indent and not role and self._open and self._prev == "header":
            kind = "header"   # A subtitle beside the card's icon: still its title block.
        else:
            kind = paragraph_kind(size, color, role, len(lines) <= 1, indent, self._prev if self._open else None,
                                  bool(lines) and is_sentence(lines[-1]))
        self._settle(kind)
        return kind

    def _ended(self, kind):
        end = self._y
        if self._rewound is not None:   # In a column beside a taller one, the row's bottom is the taller one's.
            if end >= self._rewound - 1e-6:
                self._rewound = None
            else:
                end = self._rewound
        if kind == "header" and self._header_bottom is not None:   # The title block ends below its icon too.
            end = max(end, self._header_bottom)
        self._end, self._prev, self._open, self._gapped = end, kind, True, False

    def seal(self):
        """The content is complete: no floor after the last emitter, no rewind mapping (``Builder.place``)."""
        self._open, self._lifts, self._rewound = False, None, None

    # -- semantic helpers ---------------------------------------------------------------------
    def label(self, text, size=None, color=None, x=None, width=None):
        """A field label: small and muted, tight above the control it names, clear of the group above."""
        return self.paragraph(text, tk.TYPE_LABEL if size is None else size, color, x=x, width=width, leading=1.2,
                              role="label")

    def caption(self, text, size=None, color=None, x=None, width=None):
        """A hint under a control: hugs the control above it, as a label hugs the one below."""
        return self.paragraph(text, tk.TYPE_MICRO if size is None else size, color, x=x, width=width, leading=1.25,
                              role="caption")

    def pills(self, action, choices, selected, enabled=True, height=None):
        """A left-aligned row of choice pills ``[(value, label)]``; ``selected`` a value, or a set of them."""
        many = isinstance(selected, (set, frozenset))
        self.buttons([(action, value, label, "selected" if (value in selected if many else value == selected)
                       else "secondary", enabled) for value, label in choices],
                     align="left", height=tk.PILL_HEIGHT if height is None else height)
