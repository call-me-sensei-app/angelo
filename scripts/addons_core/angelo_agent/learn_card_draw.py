# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A how-to card as drawn under its step in the chat (learn mode): layout without Blender, drawing with the canvas.

``layout(steps, width, size, line_height, measure, wrap)`` places a card's parts (``learn_cards.Step``) and returns
``(height, items)``; ``draw(view, items, x, top, width, height)`` draws them with the chat canvas's own primitives
(``chat_view``), so right-to-left mirroring, scaling and both themes are the canvas's. Colours are roles of
``ui_tokens``. Nothing here looks anything up: every text arrives ready (``learn_resolver``).

No text is cut or overflows at narrow panel widths (240–360 px across all locales and RTL): long titles, "no shortcut"
notices, breadcrumb segments, key caps, setting pairs, target names and prerequisite pills all wrap cleanly inside the
card's padding. Items are ``(kind, x, y, ...)`` with ``x`` from the card's left and ``y`` down from its top:
``("text", x, baseline, value, size, role)``, ``("cap" | "pill", x, y, width, height, value, size)``,
``("cap_box" | "pill_box", x, y, width, height)``, ``("next", x, centre)``, ``("toggle", x, centre, expanded)``, and
``("rule", x, y, width)``.

``plan(steps, ...)`` keeps the last ``MAX_PLANS`` (256) layouts by the card, size, scale, font and collapse state, so
transcripts with dozens of open cards never thrash the layout cache; ``forget()`` drops them (unregister, font reload).
"""

from collections import OrderedDict

from .ui_text import iface_, join, n_, plural_

HEADING = n_("How to do this yourself")
NO_KEY = n_("No shortcut in your keymap")
OPENS = n_("{key} opens {menu}")
OR = n_("or")
PAD, GAP = 12, 6
CAP, CAP_PAD = 20, 7          # A key cap's height and its padding either side of the key's text.
PILL, PILL_PAD = 20, 8
NEXT = 14                     # The room a breadcrumb's chevron takes.
BETWEEN = 16                  # Between two settings.
TOGGLE_ROOM = 20              # Room reserved at the end of the heading for the collapse/expand chevron.
MAX_PLANS = 256
_plans = OrderedDict()        # (id(steps), width, size, line_height, scale, font, collapsed) -> (steps, (h, items)).


class _Flow:
    """Pieces placed left to right on lines of one height, wrapping at the right edge."""

    def __init__(self, left, right, top, line):
        self.left, self.right, self.line = left, right, line
        self.x, self.y = left, top

    def place(self, width, gap=0):
        """The x of a piece ``width`` wide (after ``gap`` when it follows another on its line), on a new line when
        it does not fit."""
        if self.x > self.left and self.x + gap + width > self.right:
            self.x, self.y = self.left, self.y + self.line
        elif self.x > self.left:
            self.x += gap
        x, self.x = self.x, self.x + width
        return x

    @property
    def bottom(self):
        return self.y + self.line


def _base(top, line, size):
    """The baseline of text centred on a line that starts at ``top`` (y grows downwards)."""
    return top + line / 2 + size * 0.36


def _split_token(token, room, text_size, measure):
    """Split an over-wide line into pieces that each fit ``room`` without dropping any character."""
    parts, rest = [], token
    while rest:
        if measure(rest, text_size) <= room + 0.5 or len(rest) <= 1:
            parts.append(rest)
            break
        low, high = 1, len(rest) - 1
        while low < high:
            mid = (low + high + 1) // 2
            if measure(rest[:mid], text_size) <= room + 0.5:
                low = mid
            else:
                high = mid - 1
        parts.append(rest[:low])
        rest = rest[low:].lstrip(" ") if rest[low:low + 1] == " " else rest[low:]
    return parts


def _wrap_fit(text, room, text_size, measure, wrap):
    """Wrap ``text`` to ``room``, splitting any single unbreakable run that still exceeds ``room``."""
    if not text:
        return []
    room = max(16, room)
    raw = [line for line in (wrap(text, room, text_size) or ()) if line]
    if not raw:
        raw = [text]
    fitted = []
    for line in raw:
        if measure(line, text_size) <= room + 0.5 or len(line) <= 1:
            fitted.append(line)
        else:
            fitted.extend(_split_token(line, room, text_size, measure))
    return fitted


def header_height(items, line_height, height):
    """Clickable header height covering the heading line(s) and disclosure chevron."""
    toggle_y = next((item[2] for item in items if item[0] == "toggle"), None)
    if toggle_y is None:
        return min(height, PAD + line_height + 2)
    return min(height, max(PAD + line_height + 2, toggle_y + line_height / 2 + 4))


def layout(steps, width, size, line_height, measure, wrap, *, collapsed=False):
    """``(height, items)`` of a card ``width`` wide. ``measure(text, size)`` gives a text's width and
    ``wrap(text, width, size)`` its lines as the canvas would draw them."""
    items, small = [], size - 1
    pill_size = max(11, small - 1) if size >= 12 else max(9, small - 1)
    left, right = PAD, width - PAD
    inner = max(40, right - left)
    header_room = max(24, inner - TOGGLE_ROOM)
    row = max(line_height, CAP + 6)

    def lines(value, role, text_size, top, room=inner):
        for line in _wrap_fit(value, room, text_size, measure, wrap):
            items.append(("text", left, _base(top, line_height, text_size), line, text_size, role))
            top += line_height
        return top

    if collapsed:
        summary = iface_(HEADING)
        if len(steps) > 1:
            summary = join([summary, plural_(len(steps), "{count} step", "{count} steps")])
        y = lines(summary, "muted", small, PAD - 2, room=header_room)
        items.append(("toggle", right - 8, (PAD - 2) + line_height / 2, False))
        return max(line_height + 2 * PAD - 4, y + PAD - 2), tuple(items)

    y = lines(iface_(HEADING), "muted", small, PAD - 2, room=header_room) + 2
    items.append(("toggle", right - 8, (PAD - 2) + line_height / 2, True))

    for number, step in enumerate(steps):
        if number:
            items.append(("rule", left, y + GAP, inner))
            y += 2 * GAP + 1
        titles = _wrap_fit(step.title, inner, size, measure, wrap) or [step.title]
        for line in titles[:-1]:
            items.append(("text", left, _base(y, line_height, size), line, size, "text"))
            y += line_height
        flow = _Flow(left, right, y, row)
        x = flow.place(measure(titles[-1], size))
        items.append(("text", x, _base(flow.y, row, size), titles[-1], size, "text"))
        or_text = iface_(OR) if len(step.keys) > 1 else ""
        or_w = measure(or_text, small) if or_text else 0
        for key_idx, key in enumerate(step.keys):
            cap = measure(key, small) + 2 * CAP_PAD
            if key_idx:
                next_need = or_w + 6 + min(cap, inner)
                if flow.x > flow.left and flow.x + 6 + next_need > flow.right:
                    flow.x, flow.y = flow.left, flow.y + row
                ox = flow.place(or_w, 6)
                items.append(("text", ox, _base(flow.y, row, small), or_text, small, "muted"))
            if cap <= inner:
                x = flow.place(cap, 10 if key_idx == 0 else 6)
                items.append(("cap", x, flow.y + (row - CAP) / 2, cap, CAP, key, small))
            else:
                if flow.x > flow.left:
                    flow.x, flow.y = flow.left, flow.y + row
                klines = _wrap_fit(key, max(16, inner - 2 * CAP_PAD), small, measure, wrap)
                box_w = min(inner, max(measure(line, small) for line in klines) + 2 * CAP_PAD)
                k_line = max(small + 5, line_height - 2)
                box_h = max(CAP, len(klines) * k_line + 4)
                box_y = flow.y + 2
                items.append(("cap_box", left, box_y, box_w, box_h))
                for line_idx, line in enumerate(klines):
                    line_top = box_y + 2 + line_idx * k_line
                    items.append(("text", left + CAP_PAD, _base(line_top, k_line, small), line, small, "text"))
                flow.y = box_y + box_h + 2 - row
                flow.x = right
        if step.command and not step.keys and not step.opens:
            text = iface_(NO_KEY)
            text_w = measure(text, small)
            if text_w <= inner:
                x = flow.place(text_w, 10)
                items.append(("text", x, _base(flow.y, row, small), text, small, "muted"))
            else:
                y = lines(text, "muted", small, flow.bottom)
                flow = None
        if flow is not None:
            y = flow.bottom
        if step.opens:
            y = lines(iface_(OPENS, key=step.opens[1], menu=step.opens[0]), "muted", small, y)
        if step.path:
            flow = _Flow(left, right, y, line_height)
            for index, part in enumerate(step.path):
                last = index == len(step.path) - 1
                role = "text" if last else "muted"
                prefix = NEXT if index else 0
                part_w = measure(part, small)
                if prefix + part_w <= inner:
                    x = flow.place(prefix + part_w)
                    if index:
                        items.append(("next", x + NEXT / 2 - 1, flow.y + line_height / 2))
                        x += NEXT
                    items.append(("text", x, _base(flow.y, line_height, small), part, small, role))
                else:
                    if flow.x > flow.left:
                        flow.x, flow.y = flow.left, flow.y + line_height
                    text_left = left + prefix
                    if index:
                        items.append(("next", left + NEXT / 2 - 1, flow.y + line_height / 2))
                    wrapped = _wrap_fit(part, max(20, inner - prefix), small, measure, wrap)
                    for line_idx, line in enumerate(wrapped):
                        if line_idx:
                            flow.y += line_height
                        items.append(("text", text_left, _base(flow.y, line_height, small), line, small, role))
                    flow.x = text_left + measure(wrapped[-1], small)
            y = flow.bottom
        if step.settings:
            flow = _Flow(left, right, y, line_height)
            for label, value in step.settings:
                lw, vw = measure(label, small), measure(value, small)
                wide = lw + 6 + vw
                if wide <= inner:
                    x = flow.place(wide, BETWEEN)
                    items.append(("text", x, _base(flow.y, line_height, small), label, small, "muted"))
                    items.append(("text", x + lw + 6, _base(flow.y, line_height, small), value, small, "text"))
                else:
                    if flow.x > flow.left:
                        flow.x, flow.y = flow.left, flow.y + line_height
                    label_lines = _wrap_fit(label, inner, small, measure, wrap)
                    for line_idx, line in enumerate(label_lines):
                        if line_idx:
                            flow.y += line_height
                        items.append(("text", left, _base(flow.y, line_height, small), line, small, "muted"))
                    last_lw = measure(label_lines[-1], small)
                    if last_lw + 6 + vw <= inner:
                        items.append(("text", left + last_lw + 6, _base(flow.y, line_height, small),
                                      value, small, "text"))
                        flow.x = left + last_lw + 6 + vw
                    else:
                        value_lines = _wrap_fit(value, inner, small, measure, wrap)
                        for line in value_lines:
                            flow.y += line_height
                            items.append(("text", left, _base(flow.y, line_height, small), line, small, "text"))
                        flow.x = left + measure(value_lines[-1], small)
            y = flow.bottom
        needs = list(step.needs)
        target = getattr(step, "target", "")
        if target and not any(target in item for item in needs):
            needs.insert(0, target)
        if needs:
            pill_step = PILL + 4
            flow = _Flow(left, right, y + 2, pill_step)
            pill_inner = max(20, inner - 2 * PILL_PAD)
            for need in needs:
                wide = measure(need, pill_size) + 2 * PILL_PAD
                if wide <= inner:
                    x = flow.place(wide, 6)
                    items.append(("pill", x, flow.y + 2, wide, PILL, need, pill_size))
                else:
                    if flow.x > flow.left:
                        flow.x, flow.y = flow.left, flow.y + pill_step
                    wrapped = _wrap_fit(need, pill_inner, pill_size, measure, wrap)
                    box_w = min(inner, max(measure(line, pill_size) for line in wrapped) + 2 * PILL_PAD)
                    pill_line = max(pill_size + 5, line_height - 2)
                    box_h = max(PILL, len(wrapped) * pill_line + 4)
                    box_y = flow.y + 2
                    items.append(("pill_box", left, box_y, box_w, box_h))
                    for line_idx, line in enumerate(wrapped):
                        line_top = box_y + 2 + line_idx * pill_line
                        items.append(("text", left + PILL_PAD, _base(line_top, pill_line, pill_size),
                                      line, pill_size, "muted"))
                    flow.y = box_y + box_h + 2 - pill_step
                    flow.x = right
            y = flow.bottom
        if step.note:
            y = lines(step.note, "muted", small, y + 2)
    return y + PAD - 2, tuple(items)


def plan(steps, width, size, line_height, measure, wrap, *, scale=None, font=None, collapsed=False):
    """``layout`` of ``steps``, kept while the same card is drawn at the same size, scale, font and collapse state."""
    key = (id(steps), width, size, line_height, scale, font, bool(collapsed))
    kept = _plans.get(key)
    if kept is not None and kept[0] is steps:
        _plans.move_to_end(key)
        return kept[1]
    made = layout(steps, width, size, line_height, measure, wrap, collapsed=collapsed)
    _plans[key] = (steps, made)
    while len(_plans) > MAX_PLANS:
        _plans.popitem(last=False)
    return made


def forget():
    _plans.clear()


def draw(view, items, x, top, width, height):
    """Draw a laid-out card with its top left corner at (``x``, ``top``) on the canvas (y grows upwards there)."""
    from . import ui_tokens as tk
    roles = {"text": tk.TEXT, "muted": tk.MUTED}
    view.shape(x, top - height, width, height, tk.LINE, 9)             # A 1 px rim,
    view.shape(x + 1, top - height + 1, width - 2, height - 2, tk.PANEL, 8)   # around the card's own ground.
    for item in items:
        kind = item[0]
        if kind == "text":
            _, left, base, value, size, role = item
            view.text(value, x + left, top - base, size, roles[role])
        elif kind == "cap":   # A key cap: a raised key with its rim, the key's own text on it.
            _, left, y, wide, high, value, size = item
            view.shape(x + left, top - y - high, wide, high, tk.LINE_HOVER, 6)
            view.shape(x + left + 1, top - y - high + 2, wide - 2, high - 3, tk.INSET_RAISED, 5)
            view.text(value, x + left + CAP_PAD, top - (y + high / 2 + size * 0.36) + 0.5, size, tk.TEXT)
        elif kind == "cap_box":   # Multi-line wrapped key cap background (extreme narrow panels).
            _, left, y, wide, high = item
            view.shape(x + left, top - y - high, wide, high, tk.LINE_HOVER, 6)
            view.shape(x + left + 1, top - y - high + 2, wide - 2, high - 3, tk.INSET_RAISED, 5)
        elif kind == "pill":
            _, left, y, wide, high, value, size = item
            view.shape(x + left, top - y - high, wide, high, tk.NEUTRAL_SOFT, high / 2)
            view.text(value, x + left + PILL_PAD, top - (y + high / 2 + size * 0.36), size, tk.MUTED)
        elif kind == "pill_box":   # Multi-line wrapped prerequisite pill background (narrow panels).
            _, left, y, wide, high = item
            view.shape(x + left, top - y - high, wide, high, tk.NEUTRAL_SOFT, min(PILL / 2, high / 2))
        elif kind == "next":
            view.icon("next", x + item[1], top - item[2], tk.MUTED)
        elif kind == "toggle":
            view.icon("chevron" if item[3] else "next", x + item[1], top - item[2], tk.MUTED)
        elif kind == "rule":
            view.shape(x + item[1], top - item[2] - 1, item[3], 1, tk.LINE)
