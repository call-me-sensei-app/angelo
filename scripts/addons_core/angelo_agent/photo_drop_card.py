# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The photo drop card: what a photo dropped on the 3D view becomes (1.0.8), an Angelo card (``card_host``).

It stands beside the point the photo landed on, marked with a teal ring, and lists ``photo_drop_choices.rows``: Make
a 3D model (the model, its account and the estimated price on the row, the confirmation the Media Studio Generate
dialog asks for), Use as a reference, Use as a material, Add as a picture. With several 3D models ready a picker
chooses which one bills. A choice that fails keeps the card open and says why; Cancel, Escape and the close button
leave the scene untouched. The card only presents and collects: ``photo_drop`` does the work (``run``).
"""

from . import card_kit as kit, disclosure_cards, disclosure_gate, photo_drop_choices as choices
from . import ui_tokens as tk
from .ui_text import iface_, join, language, n_

TITLE = n_("What should this photo become?")
SEVERAL = n_("{count} photos dropped: this card uses the first one")
SEVERAL_DECALS = n_("{count} photos dropped: Use as decals takes them all, the other choices the first one")
MODEL = n_("3D model")
COULD_NOT = n_("That didn't work")
CANCEL = n_("Cancel")
MAKE_HIDDEN = n_("To make a 3D model, scroll this choice fully into view or widen the view.")
WIDTH, THUMB, GAP_FROM_POINT = 460, 50, 22
ERROR_KIND, WARN_KIND = "error", "warn"   # ui_kit_status.NOTICE_KINDS
PART_DONE = n_("Some pictures weren't placed")


class PhotoDropCard(kit.BaseCard):
    kind, modal, priority = "photo_drop", True, 85
    cancel_action, default_action, outside_dismisses = "cancel", None, True   # Return never bills by itself.
    # Choices that change the scene the photo landed in, or bill and later place a model into it: only while the
    # card's window shows that scene (card_scene; ``photo_drop.Drop`` checks the drop's own view again).
    scene_actions = frozenset({choices.MAKE_3D, choices.MATERIAL, choices.PBR_MATERIAL, choices.PICTURE, choices.DECAL})

    def __init__(self, facts, point, run, count=1, area=None, preview=None, release=None, busy=None, scope_of=None):
        """``point``: where the photo landed, region pixels of ``area`` (its pointer), or None to stand centred and
        unmarked (a drop on another quadrant of Quad View: ``card_host`` draws in the first); ``run(action, card)``
        does a choice and returns an error text or None; ``preview()`` gives the thumbnail painter (or None) when
        the card opens and ``release()`` frees it; ``busy()`` reads whether the chat is mid-turn, so Use as a
        reference comes back when the turn ends. ``scope_of(model)``: the key a model row shows, kept as the card
        shows it (``connection_access.scope_of``); Make a 3D model sends only on it (Codex r2 MUST 4)."""
        self.facts, self.point, self.run, self.count, self._busy = facts, point, run, count, busy
        self.area_pointer, self._preview, self._release, self.painter = area, preview, release, None
        self.picking = False   # The model picker is open.
        self._scope_of = scope_of or (lambda model: None)
        self.scope = self._scope_of(facts.model) if facts.model else None   # The key its model row shows.
        self.error = ""
        self.done = None       # The action that closed the card, None for a cancel.
        self.warning = ""      # A choice that did part of its work (Use as decals: some pictures found no surface).
        self.consumed = set()  # Choices done here that the card keeps open to report: drawn off.

    def target_area(self, window):
        from . import live_windows
        return next((a for a in live_windows.areas(window) if a.session_uid == self.area_pointer), None)

    def version(self):
        if self._busy is not None:
            self.facts.chat_busy = bool(self._busy())
        model = self.facts.model
        return (choices.key(model) if model else "", self.picking, self.error, self.warning,
                tuple(sorted(self.consumed)), self.facts.chat_busy, language(),
                self.painter is not None)

    def opened(self, host):
        self.painter = self._preview() if self._preview else None

    def closed(self, how):
        self.free_preview()

    def free_preview(self):
        """Before a choice changes the file, so the thumbnail's image never lands in an Undo step."""
        self.painter = None
        if self._release:
            self._release()
            self._release = None

    # -- layout ------------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        from .ui_text import is_rtl
        px, py = self.point if self.point is not None else (region_w / 2, region_h / 2)   # Where it landed, on screen:
        before = is_rtl()   # a card is mirrored about itself (card_room), so it stands before it in reading order.

        def place(b):
            s, height, gap = b.s, b.height(), GAP_FROM_POINT * b.s
            if self.point is None:
                x, top = (region_w - b.width) / 2, min((region_h + height) / 2, region_h - 12 * s)
            else:
                sides = (px - gap - b.width, px + gap) if before else (px + gap, px - gap - b.width)
                x = next((x for x in sides if 12 * s <= x <= region_w - b.width - 12 * s), sides[1])
                x = max(12 * s, min(x, region_w - b.width - 12 * s))
                top = max(height + 12 * s, min(py + height / 2, region_h - 12 * s))
            placed = b.place(x, top, True, (region_w, region_h))
            if self.point is not None:   # At the point in every language: never mirrored with the card.
                # Beneath the card (after only the scrim), so where they meet the card's rows and price stay on top
                # (Codex review r5: the marker's opaque center could paint over the price beside a live Make).
                at = next((index for index, op in enumerate(placed.ops) if op[0] != "scrim"), len(placed.ops))
                placed.ops[at:at] = [("screen", op) for op in marker(px, py, s)]
            return placed

        def plan(size):   # Make a 3D model only while its row is wholly in view once placed (disclosure_cards).
            self._apart = False
            placed = disclosure_cards.plan(lambda shown: self._build(view, size, region_w, ui, shown), place, ui)
            if self._apart and not getattr(self, "_make_offered", False):
                # No scroll window here holds the row and its line whole: withheld, with its hint (as a licence is).
                placed.withheld = frozenset(placed.withheld) | {(choices.MAKE_3D, None)}
            return placed
        return kit.fit(plan, region_w, region_h, scale)

    def _build(self, view, scale, region_w, ui, shown=True):
        """``(builder, in_view)``: the card, offering Make a 3D model only when ``shown`` (its row, model, account and
        price were wholly in view where the card was last placed) and ``in_view()`` saying whether they are where this
        builder is placed. Its line wraps under the row when one line can't hold it; the 2.2.0 audit of F5final16
        found it elided to one line while the row stayed clickable."""
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=18)
        make = None
        s, facts = b.s, self.facts
        top, text_x = b.y, b.pad + THUMB * s + 14 * s
        if self.painter is not None:   # An item of the card: it moves with it (card_kit_fit.picture).
            b.picture(self.painter, b.pad, top, THUMB * s, THUMB * s)
        text_w = b.width - text_x - b.pad - 30 * s
        b.paragraph(iface_(TITLE), 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
        b.paragraph(facts.name, 12.5, kit.MUTED, x=text_x, width=text_w, leading=1.4)
        b.y = max(b.y, top + THUMB * s)
        if self.count > 1:
            b.gap(8)
            decals = facts.decal_photo and bool(facts.decal_target)   # Only when that row can take them.
            b.paragraph(iface_(SEVERAL_DECALS if decals else SEVERAL, count=self.count), 12.5, kit.MUTED)
        rows = choices.rows(facts)
        if facts.model_photo and len([m for m in facts.models if m.get("ready")]) > 1:
            b.gap(14)
            options = [(choices.key(m), iface_("{model} · {account}", model=m["name"], account=m["account"]))
                       for m in facts.models if m.get("ready")]
            b.select("model_open", None, options, choices.key(facts.model), open=lambda: self.picking,
                     label=iface_(MODEL), option_action="model_pick", close_action="model_close")
        b.gap(8)
        for row in rows:
            enabled = row.enabled and row.action not in self.consumed
            title, subtitle, trailing = iface_(row.title), iface_(row.subtitle, **dict(row.fields)), _trailing(row)
            if row.action == choices.MAKE_3D and enabled:
                make = self._make_row(b, title, subtitle, trailing, shown)
            else:
                b.list_row(row.action, None, title, subtitle, trailing=trailing, enabled=enabled)
            b.gap(1)
        if self.error:
            b.gap(8)
            b.notice(ERROR_KIND, iface_(COULD_NOT), self.error)
        elif self.warning:
            b.gap(8)
            b.notice(WARN_KIND, iface_(PART_DONE), self.warning)
        b.gap(10)
        b.buttons([("cancel", None, iface_(CANCEL), "secondary", True)])
        b.close_button("cancel")
        def in_view():
            if make is None:
                return True
            section = b.section
            if section and section.get("shown") is not None and section["top"] <= make[0] < section["bottom"]:
                self._apart = self._apart or section["shown"] < make[1] - make[0] - 0.5
            return disclosure_gate.inside(*disclosure_cards.span(b, *make), scale=1.0)   # Card kit: region pixels.
        return b, in_view

    def _make_row(self, b, title, subtitle, trailing, shown):
        """Make a 3D model, the one row that bills: its title, its model, account and placement line and its price,
        each drawn whole, offered only when ``shown``. Where the line doesn't fit beside the price, the row keeps its
        title alone and the line and price wrap under it; only a title that can't fit the row withholds it. Returns
        the span it took."""
        s, top = b.s, b.y
        gate = disclosure_gate.Gate('photo_drop_3d')
        price = trailing[1] if trailing and trailing[0] == "meta" else ""
        full = b.inner - 24 * s   # ui_kit_rows.draw_list_row's text room with nothing at its trailing edge.
        beside = full - (b.measure(price, tk.TYPE_SMALL * s) + 12 * s if price else 0)
        fits = lambda text, size, room: b.measure(text, size * s) <= room + 0.5   # noqa: E731
        one_row = fits(title, tk.TYPE_BODY, beside) and fits(subtitle, tk.TYPE_SMALL, beside)
        gate.part(one_row or fits(title, tk.TYPE_BODY, full))
        gate.part(shown and not self.picking)   # An open model picker is drawn over the row (Codex MUST 7).
        self._make_offered = gate.offered()
        if one_row:
            b.list_row(choices.MAKE_3D, None, title, subtitle, trailing=trailing, enabled=gate.offered())
        else:
            b.list_row(choices.MAKE_3D, None, title, "", enabled=gate.offered())
            b.paragraph(join([part for part in (subtitle, price) if part]), tk.TYPE_SMALL, kit.MUTED, x=b.pad + 12 * s,
                        width=full, leading=1.4)
        from .media_disclosure import transfer   # Who receives the photo, inside the row's span (Codex r2 MUST 5).
        for text, _icon in transfer((self.facts.model or {}).get("mode"), 1):
            b.paragraph(text, tk.TYPE_SMALL, kit.MUTED, x=b.pad + 12 * s, width=full, leading=1.4)
        if not gate.offered():
            b.paragraph(iface_(MAKE_HIDDEN), tk.TYPE_SMALL, kit.TEXT, x=b.pad + 12 * s, width=full, leading=1.4)
        return top, b.y

    # -- input -------------------------------------------------------------------------------------------------
    def act(self, action, value, host):
        if action == "model_open":
            self.picking, self._make_offered = not self.picking, False
        elif action == "model_close":
            self.picking = False
        elif action == "model_pick":   # Another account bills now: Make waits for a pass that shows it.
            self.picking, self._make_offered = False, False
            self.facts.model = next((m for m in self.facts.models if choices.key(m) == value), self.facts.model)
            self.scope = self._scope_of(self.facts.model) if self.facts.model else None
        elif action in {"cancel", "close", "dismiss"}:
            if self.picking:   # Escape or a click beside the picker closes the picker first.
                self.picking = False
                return
            host.close("done")
        elif action in {choices.MAKE_3D, choices.CONNECT, choices.REFERENCE, choices.MATERIAL, choices.PBR_MATERIAL,
                        choices.PICTURE, choices.DECAL}:
            if action in self.consumed or action == choices.MAKE_3D and not getattr(self, "_make_offered", False):
                return   # Done already, or Make a 3D model while its last pass didn't show it whole: nothing changes.
            if action == choices.MAKE_3D:
                self._make_offered = False   # One press per pass that showed it.
            self.picking = False
            self.free_preview()
            self.warning = ""
            self.error = self.run(action, self) or ""
            if self.warning:   # Done in part: the card says what, and that row is done (never a second placement).
                self.consumed.add(action)
            elif not self.error:
                self.done = action
                host.close("done")


def _trailing(row):
    if row.action == choices.CONNECT:
        return ("chevron",)
    label = choices.price_label(row)
    if label is None:
        return None
    template, fields = label
    return ("meta", iface_(template, **dict(fields)))


def marker(x, y, scale):
    """Where the photo landed: a soft teal disc, a teal ring and a dot, drawn over the scrim (card ops)."""
    r, dot = 14 * scale, 2.6 * scale
    disc = (x - r, y - r, 2 * r, 2 * r)
    return [("shape", disc, kit.TEAL_SOFT, r), ("paint", _ring, disc),
            ("shape", (x - dot, y - dot, 2 * dot, 2 * dot), kit.TEAL, dot)]


def _ring(rect):
    from . import canvas_controls
    x, y, w, h = rect
    canvas_controls.ring(x, y, w, h, w / 2, max(1.5, w / 14), kit.TEAL)
