# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``card_kit.Builder`` methods for the ``ui_kit`` components (a mixin, so card_kit stays small).

Each method lays a component out at the Builder's cursor (top-down, card-relative), registers its clickable
parts as hits and focus stops, and advances the cursor. Drawing happens later from the plan (``card_draw``
dispatches ``("kit", ...)`` ops to ``ui_kit.draw_op``) with the pointer and focus state of that frame.

API (all sizes at UI scale 1; strings already translated):

    b.chip(kind, label=None, x=None) -> width                     status chip at the cursor (no hit)
    b.chips([(kind, label_or_None)], gap=8)                         a wrapping row of status chips
    b.notice(kind, title, body="", actions=(), details=None, details_action=None, expanded=False, details_value=None)
    b.code_block(code, line_numbers=False, label="", copy_action=None, copy_value=None, copied=False)
    b.toggle(action, value, label, on, caption="", enabled=True)  a settings row: label start, switch end
    b.segmented(action, segments, selected, width=None, enabled=True, x=None)
                                                                    segments [(value, label[, swatch])]
    b.text_field(action, value, fs, placeholder="", label=None, enabled=True, reveal_action="reveal",
                 paste_action="paste")             fs: ui_kit_field.FieldState (the card keeps it; secret via fs.secret)
    b.select(action, value, options, selected, open=False, highlighted=None, label=None, placeholder="",
             option_action="option", enabled=True)      the popover (when open) is drawn last and opens below
    b.list_row(action, value, title, subtitle="", lead=None, trailing=None, selected=False, enabled=True)
    b.provider_tiles(action, tiles, selected, columns=None, enabled=True)   tiles [(value, letter, name, caption)]
    b.kit(name, height, params, hits=(), x=None, width=None)       any registered component, full width
"""

from .card_kit_rhythm import flow, kit_flow


class KitBuilder:
    """Mixed into ``card_kit.Builder``; uses its ``view``, ``s``, ``pad``, ``inner``, ``y``, ``items``, ``hits``, ``focus``."""

    def tip(self, action, value, message, place=None):
        """Name the control ``(action, value)`` for its tooltip (``card_tips``): a message id, translated where drawn
        (or ``(message id, context[, fields])``). Every control that is only an icon has one. ``place``, its
        ``(x, w, h)`` in the card: another control can share its action (a card's x and its Done), and only the hit
        there names itself."""
        self.tips[(action, value)] = message
        if place is not None:
            self.tip_places[(action, value)] = place

    @kit_flow
    def kit(self, name, height, params, hits=(), x=None, width=None):
        """Place component ``name`` (``height`` in pixels, already scaled) and its ``[(rect, action, value)]`` hits.

        Hit rects are relative to the component's top-left corner, y down: ``(dx, dtop, w, h)``.
        """
        x = self.pad if x is None else x
        width = self.inner if width is None else width
        self.items.append(("kit", name, x, self.y, width, height, dict(params)))
        for (dx, dtop, w, h), action, value in hits:
            self.hits.append((x + dx, self.y + dtop, w, h, action, value))
            self.focus.append((action, value))
        self.y += height

    @staticmethod
    def _relative(hits, x0, top0):
        """Region-style hits laid out at ``(x0, top0)`` (y up) as component-relative ``(dx, dtop, w, h)``."""
        return [((rx - x0, top0 - (ry + rh), rw, rh), action, value) for (rx, ry, rw, rh), action, value in hits]

    def _kit_live(self, name, ui):
        """Per-frame parameters a placed component reads from the card's state (the running chip's pulse)."""
        return {"time": ui.time} if name in {"chip", "text_field", "list_row"} else {}

    def chip(self, kind, label=None, x=None):
        from . import ui_kit_status as status
        room = self.pad + self.inner - (self.pad if x is None else x)   # Never past the card's inner edge.
        label = status.chip_label(self.view, kind, self.s, label, room)
        w, h = status.chip_size(self.view, kind, self.s, label)
        self.kit("chip", h, {"kind": kind, "label": label}, x=x, width=w)
        return w

    @flow("chips")
    def chips(self, specs, gap=8):
        from . import ui_kit_status as status
        x, top, row_h, gap = self.pad, self.y, 0, gap * self.s
        for kind, label in specs:
            label = status.chip_label(self.view, kind, self.s, label, self.inner)   # A row of its own at most.
            w, h = status.chip_size(self.view, kind, self.s, label)
            if x > self.pad and x + w > self.pad + self.inner:
                x, top = self.pad, top + h + gap
            self.items.append(("kit", "chip", x, top, w, h, {"kind": kind, "label": label}))
            x, row_h = x + w + gap, h
        self.y = top + row_h

    def notice(self, kind, title, body="", actions=(), details=None, details_action=None, expanded=False,
               details_value=None):
        from . import ui_kit_status as status
        params = {"kind": kind, "title": title, "body": body, "actions": tuple(actions), "details": details,
                  "expanded": expanded, "details_action": details_action, "details_value": details_value}
        height, hits = status.notice(self.view, 0, 0, self.inner, self.s, None, False, **params)
        self.kit("notice", height, params, self._relative(hits, 0, 0))

    def code_block(self, code, line_numbers=False, label="", copy_action=None, copy_value=None, copied=False):
        from . import ui_kit_status as status
        header = bool(copy_action or label)
        height = status.code_block_height(self.view, code, self.s, header)
        hits = status.code_block_hits((0, -height, self.inner, height), self.s, copy_action, copy_value, self.view)
        self.kit("code_block", height, {"code": code, "line_numbers": line_numbers, "label": label,
                                        "copy_action": copy_action, "copy_value": copy_value, "copied": copied},
                 self._relative(hits, 0, 0))

    def toggle(self, action, value, label, on, caption="", enabled=True):
        from . import ui_kit_controls as controls
        height = controls.toggle_row_height(self.view, self.inner, self.s, label, caption)
        hits = [((0, 0, self.inner, height), action, value)] if enabled else []
        self.kit("toggle", height, {"label": label, "caption": caption, "on": on, "action": action, "value": value,
                                    "enabled": enabled}, hits)

    def segmented(self, action, segments, selected, width=None, enabled=True, x=None):
        """``x``: card-relative left edge (default the padding), e.g. a control column beside its label."""
        from . import ui_kit_controls as controls, ui_tokens as tokens
        height = tokens.SEGMENTED_HEIGHT * self.s
        width = min(self.inner, width or controls.segmented_width(self.view, self.s, segments))
        hits = (controls.segmented_hits((0, -height, width, height), segments, action, self.view, self.s)
                if enabled else [])
        self.kit("segmented", height, {"segments": tuple(segments), "selected": selected, "action": action,
                                       "enabled": enabled}, self._relative(hits, 0, 0), x=x, width=width)

    def segments_fit(self, segments, width=None):
        """Every label fits its segment at ``width`` (default the inner width), with no ellipsis."""
        from . import ui_kit_controls as controls
        return controls.segmented_width(self.view, self.s, segments) <= (width or self.inner) + 0.5

    def choice(self, action, segments, selected, open_action, open=False, width=None, enabled=True,
               close_action=None, available=None):
        """A one-of-few choice: segmented while every label fits its segment, else a select (``open_action`` toggles
        its list, sent with ``action`` as its value; picking sends ``action`` as the segments do). A long translation
        or a narrow view never cuts a label (2.2.0 UI/UX audit, LS-2). Returns True when it drew segments."""
        if self.segments_fit(segments, width):
            self.segmented(action, segments, selected, width=width or self.inner, enabled=enabled)
            return True
        self.select(open_action, action, segments, selected, open=open, option_action=action, enabled=enabled,
                    close_action=close_action, close_value=action, available=available)
        return False

    def text_field(self, action, value, fs, placeholder="", label=None, enabled=True, reveal_action="reveal",
                   paste_action="paste"):
        from . import ui_kit_field as field
        if label:
            self.paragraph(label, 12.5, x=self.pad + 2 * self.s, role="label")
            self.gap(4)
        height = field.field_height(self.s, fs.error)
        hits = field.field_hits((0, -height, self.inner, height), self.s, action, value, fs.secret, reveal_action,
                                paste_action, fs.error) if enabled else []
        if fs.secret and enabled:   # The show/hide eye is only an icon: it says what it does (card_tips).
            from . import card_tips
            self.tip(reveal_action, value, card_tips.HIDE if fs.revealed else card_tips.SHOW)
        self.kit("text_field", height, {"fs": fs, "placeholder": placeholder, "action": action, "value": value,
                                        "enabled": enabled, "reveal_action": reveal_action,
                                        "paste_action": paste_action},
                 self._relative(hits[::-1], 0, 0))   # card_kit: the last hit wins; canvases: the first.
        if len(hits) > 1:   # Tab in reading order (the field, Paste, then Show), not in the hits' priority order.
            self.focus[-len(hits):] = [(action_, value_) for *_rect, action_, value_
                                       in sorted(self.hits[-len(hits):], key=lambda hit: hit[0])]

    def register_picker(self, open_action, open_value, option_action, open=False, close_action=None, close_value=None, *,
                        enabled=True, available=None, key=None):
        """Register a picker trigger in ``kit_selects()`` so opening it owns Escape/Tab/click-away immediately before
        first draw, and clear transient scroll/highlight state while closed. Returns ``(key, opened)``."""
        from . import card_kit_fit
        is_open = open if callable(open) else None
        is_avail = available if callable(available) else None
        raw_open = bool(is_open()) if is_open is not None else bool(open)
        avail = is_avail() is not False if is_avail else True
        opened = bool(enabled) and raw_open and avail
        selects = self.kit_selects()
        key = key or card_kit_fit.list_key(option_action, open_value, open_action)
        if key in selects:
            idx = 2
            while f"{key}#{idx}" in selects:
                idx += 1
            key = f"{key}#{idx}"
        spec = {"key": key, "open_action": open_action, "open_value": open_value, "option_action": option_action,
                "close_action": close_action, "close_value": close_value, "is_open": is_open, "available": is_avail}
        if enabled or opened:
            selects[key] = spec
        ui = getattr(self, "ui", None)
        if not opened and ui is not None:   # Closed: reopened, it starts at its choice (card_kit_fit._list_first).
            for name in ("scroll", "list_highlights", "lists_followed", "list_keys"):
                if (store := getattr(ui, name, None)) is not None:
                    store.pop(key, None)
        return key, opened

    def select_popover(self, key, x, top, width, height, options, selected, highlighted=None):
        """Append the shared ``select_popover`` overlay for a picker already registered via ``register_picker``."""
        from . import ui_kit_select as select
        spec = self.kit_selects().get(key)
        if spec is None:
            raise ValueError(f"Picker {key!r} must be registered via register_picker before opening its popover")
        ui = getattr(self, "ui", None)
        highlights = getattr(ui, "list_highlights", None) or {}
        lit = getattr(ui, "list_keys", None) or {}
        kit_keys = highlighted is None
        if key in highlights:
            highlighted, has_lit = highlights[key], True
        elif kit_keys and key in lit:
            highlighted, has_lit = lit[key], True
        else:
            has_lit = not kit_keys
        hits = select.popover_hits((0, -height, width, height), options, self.s, spec["option_action"], flip=False)
        self.kit_overlays().append((("kit", "select_popover", x, top, width, height,
                                     {"options": tuple(options), "selected": selected, "highlighted": highlighted,
                                      "has_lit": has_lit, "action": spec["option_action"], "flip": False,
                                      "opener": (spec["open_action"], spec["open_value"]), "list": key,
                                      "kit_keys": kit_keys,
                                      "open_action": spec["open_action"], "open_value": spec["open_value"],
                                      "close_action": spec["close_action"], "close_value": spec["close_value"],
                                      "list_key": key, "is_open": spec["is_open"],
                                      "available": spec.get("available")}),
                                    [(x + dx, top + dtop, w, h, a, v)
                                     for (dx, dtop, w, h), a, v in self._relative(hits, 0, 0)]))

    def select(self, action, value, options, selected, open=False, highlighted=None, label=None, placeholder="",
               option_action="option", enabled=True, x=None, width=None, close_action=None, close_value=None,
               available=None):
        """``x``/``width``: a column of the card (default the whole inner width); ``open``: bool or live ``() -> bool``."""
        raw_open = bool(open()) if callable(open) else bool(open)
        enabled = bool(enabled) and bool(options)
        key, opened = self.register_picker(action, value, option_action, open=open, close_action=close_action,
                                           close_value=close_value, enabled=enabled, available=available)
        x = self.pad if x is None else x
        width = self.inner if width is None else width
        if label:
            self.paragraph(label, 12.5, x=x + 2 * self.s, width=width, role="label")
            self.gap(4)
        height = 36 * self.s
        text = next((option[1] for option in options if option[0] == selected), "")
        top = self.y
        self.kit("select", height, {"text": text, "placeholder": placeholder, "open": opened,
                                    "card_open": raw_open, "action": action, "value": value,
                                    "enabled": enabled, "list": key},
                 [((0, 0, width, height), action, value)] if enabled else [], x=x, width=width)
        if opened:
            self.select_popover(key, x, top, width, height, options, selected, highlighted=highlighted)

    def kit_selects(self):
        """Select descriptors built in this layout (open or closed), keyed by picker identity."""
        if not hasattr(self, "_selects"):
            self._selects = {}
        return self._selects

    def kit_overlays(self):
        """Items drawn after everything else (open popovers), with their hits, which win over the content's."""
        if not hasattr(self, "_overlays"):
            self._overlays = []
        return self._overlays

    def list_row(self, action, value, title, subtitle="", lead=None, trailing=None, selected=False, enabled=True,
                 clickable=True):
        """``clickable`` False: the row is drawn as enabled but takes no click (a control inside it does)."""
        from . import ui_kit_rows as rows
        height = rows.row_height(self.s, bool(subtitle))
        self.kit("list_row", height, {"title": title, "subtitle": subtitle, "lead": lead, "trailing": trailing,
                                      "selected": selected, "action": action, "value": value, "enabled": enabled},
                 [((0, 0, self.inner, height), action, value)] if enabled and clickable else [])
        return height

    @flow("control")
    def picture_tiles(self, action, values, selected, painters, columns, enabled=True):
        """A grid of square picture tiles, ``columns`` across the card's width; ``painters[value]`` draws each one's
        picture (missing: an empty tile). Each tile is a hit and a Tab stop."""
        gap = 8 * self.s
        side = (self.inner - gap * (columns - 1)) / columns
        for index, value in enumerate(values):
            x = self.pad + (index % columns) * (side + gap)
            top = self.y + (index // columns) * (side + gap)
            self.items.append(("kit", "picture_tile", x, top, side, side,
                               {"painter": painters.get(value), "selected": value == selected, "action": action,
                                "value": value, "enabled": enabled}))
            if enabled:
                self.hits.append((x, top, side, side, action, value))
                self.focus.append((action, value))
        rows = -(-len(values) // columns)
        self.y += rows * side + max(0, rows - 1) * gap

    @flow("control")
    def provider_tiles(self, action, tiles, selected, columns=None, enabled=True):
        from . import ui_kit_rows as rows
        tile_w, tile_h = rows.tile_size(self.s)
        gap = 10 * self.s
        columns = columns or max(1, min(3, int((self.inner + gap) // (tile_w + gap))))
        width = (self.inner - gap * (columns - 1)) / columns
        for index, (value, letter, name, caption) in enumerate(tiles):
            x = self.pad + (index % columns) * (width + gap)
            top = self.y + (index // columns) * (tile_h + gap)
            self.items.append(("kit", "provider_tile", x, top, width, tile_h,
                               {"letter": letter, "name": name, "caption": caption, "selected": value == selected,
                                "action": action, "value": value, "enabled": enabled}))
            if enabled:
                self.hits.append((x, top, width, tile_h, action, value))
                self.focus.append((action, value))
        count = -(-len(tiles) // columns)
        self.y += count * tile_h + max(0, count - 1) * gap

    def slider(self, action, key, label, value, lo, hi, unit="", enabled=True):
        """Scrubbable/steppable numeric studio slider with -/+ fine-nudge and track jump hits."""
        from . import ui_kit_studio
        s = self.s
        h, bar_top, bar_h = (v * s for v in (ui_kit_studio.SLIDER_H, ui_kit_studio.BAR_TOP, ui_kit_studio.BAR_H))
        btn_w = ui_kit_studio.STEP_W * s
        tw = max(24.0 * s, self.inner - 2.0 * btn_w - 12.0 * s)
        hits = []
        if enabled:
            hits = [((0.0, bar_top, btn_w, bar_h), f"{action}_dec", key)]
            buckets = 11
            bw_seg = tw / float(buckets)
            for idx in range(buckets):
                frac = idx / float(buckets - 1)
                hits.append(((btn_w + 6.0 * s + idx * bw_seg, bar_top, bw_seg, bar_h), f"{action}_set", (key, frac)))
            hits.append(((self.inner - btn_w, bar_top, btn_w, bar_h), f"{action}_inc", key))
        self.kit("slider", h, {"label": label, "value": value, "lo": lo, "hi": hi, "unit": unit,
                               "action": action, "key": key, "enabled": enabled}, hits)

    def stack_row(self, key, title, subtitle="", visible=True, blend_label="", opacity=1.0, selected=False,
                  vis_action="layer_vis", up_action="layer_up", down_action="layer_down",
                  remove_action="layer_remove", select_action="layer_select"):
        """Reorderable studio layer/stack row with visibility toggle, blend/opacity display & up/down/remove."""
        from . import ui_kit_studio  # noqa: F401
        s = self.s
        h = 34.0 * s
        vis_w, bw, gap = 22.0 * s, 18.0 * s, 3.0 * s
        bx = self.inner - (bw * 3.0 + gap * 2.0 + 6.0 * s)
        hits = [
            ((5.0 * s, 4.0 * s, vis_w, h - 8.0 * s), vis_action, key),
            ((vis_w + 8.0 * s, 2.0 * s, max(20.0 * s, bx - vis_w - 12.0 * s), h - 4.0 * s), select_action, key),
            ((bx, 4.0 * s, bw, h - 8.0 * s), up_action, key),
            ((bx + bw + gap, 4.0 * s, bw, h - 8.0 * s), down_action, key),
            ((bx + 2.0 * (bw + gap), 4.0 * s, bw, h - 8.0 * s), remove_action, key),
        ]
        self.kit("stack_row", h, {"key": key, "title": title, "subtitle": subtitle, "visible": visible,
                                  "blend_label": blend_label, "opacity": opacity, "selected": selected}, hits)

    def swatch_strip(self, action, items, selected):
        """Horizontal row of live clickable material/color swatches ``[(value, label, rgba)]``."""
        from . import ui_kit_studio  # noqa: F401
        s = self.s
        h = 34.0 * s
        n = max(1, len(items))
        gap = 6.0 * s
        sw = max(24.0 * s, (self.inner - gap * (n - 1)) / n)
        hits = [((idx * (sw + gap), 0.0, sw, h), action, item[0]) for idx, item in enumerate(items)]
        self.kit("swatch_strip", h, {"items": tuple(items), "selected": selected, "action": action}, hits)

    def progress_bar(self, label, fraction, cancel_action=None):
        """Non-blocking progress bar with % readout and optional Cancel button."""
        from . import ui_kit_studio  # noqa: F401
        s = self.s
        h = 32.0 * s
        hits = [((self.inner - 48.0 * s, h - 16.0 * s, 48.0 * s, 16.0 * s), cancel_action, None)] if cancel_action else []
        self.kit("progress_bar", h, {"label": label, "fraction": fraction, "cancel_action": cancel_action}, hits)
