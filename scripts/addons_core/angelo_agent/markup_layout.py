# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The picture viewer's chrome, laid out: the bar of modes or tools, the colour and width palette, the instructions
field with its send button, and Close (2.1.0, doc/angelo/attachment_markup.rst).

``layout`` returns rectangles in region pixels (x, y, w, h; y up) as written left to right (``canvas_rtl`` mirrors the
chrome for a right-to-left language at draw and hit time; the picture never mirrors), every control's action, value,
glyph and tooltip label, the hit list (the open palette first) and the margins the picture keeps clear of. Labels are
``n_`` constants or (template, fields) pairs, translated where drawn. Text is measured by the caller's ``measure``.
No Blender here.
"""

from . import canvas_focus, canvas_rtl, disclosure_gate, markup_doc as md, markup_tools as mt
from .ui_text import iface_, n_

MODES = mt.MODES
EDGE, BUTTON, PAD, GAP, SEPARATOR = 16, 36, 4, 4, 12
FIELD_H, FIELD_W, ROW_GAP = 40, 560, 12
LABEL_SIZE, GLYPH_W = 13, 20

MODE_LABELS = {"markup": n_("Markup"), "comment": n_("Comment"), "remove_bg": n_("Remove BG"), "erase": n_("Erase"),
               "resize": n_("Resize")}
SCALE_LABEL = n_("{percent}%")
CARD_W, CARD_TITLE, CARD_LINE, CARD_BUTTONS = 420, 44, 22, 60
CARD_TITLE_SIZE, CARD_TEXT_SIZE, CARD_TITLE_LINE = 16, 12, 22   # ui_tokens.TYPE_HEADING / TYPE_SMALL; title row pitch.
CARD_ENLARGE = n_("Make this view larger to read what this edit does and costs.")
TOOL_NAMES = {"select": n_("Select and move"), "pen": n_("Pen"), "lasso": n_("Lasso"), "arrow": n_("Arrow"),
              "ellipse": n_("Ellipse"), "rect": n_("Rectangle"), "text": n_("Text"), "eraser": n_("Eraser"),
              "comment": n_("Comment")}
COLOUR_NAMES = {"red": n_("Red"), "amber": n_("Amber"), "teal": n_("Teal"), "blue": n_("Blue"), "white": n_("White"),
                "black": n_("Black")}
WIDTH_NAMES = {1: n_("Thin"), 2: n_("Medium"), 3: n_("Thick")}
KEYED = n_("{name} ({key})")
LABELS = {"palette": n_("Colour and width"), "undo": n_("Undo"), "redo": n_("Redo"), "done": n_("Done marking up"),
          "close": n_("Close"), "send": n_("Send to Angelo"), "placeholder": n_("Add instructions…"),
          "comment_hint": n_("Click to pin a comment, or drag over a region"),
          "erase_hint": n_("Brush over what to erase"), "resize_hint": n_("Drag on the picture to crop"),
          "clear": n_("Clear the brushed areas"), "erase_run": n_("Erase the brushed areas…"),
          "apply_resize": n_("Make the resized picture"), "cancel": n_("Cancel"), "remove_bg": n_("Remove BG"),
          # The viewer's fields take no input method yet (re-review of 4e712847d3b, N4): said where the person types.
          "paste_hint": n_("To write Chinese, Japanese or Korean here, paste it: input methods don't type here yet")}
KEYS = {tool: key for key, tool in mt.TOOL_KEYS.items()}
# The markup bar, left to right; None is a separator.
MARKUP_BAR = (("tool", "select"), ("tool", "pen"), ("tool", "lasso"), ("tool", "text"), ("tool", "arrow"),
              ("tool", "ellipse"), ("tool", "rect"), None, ("palette", None), ("tool", "eraser"), None,
              ("undo", None), ("redo", None), None, ("mode", "view"))
COMMENT_BAR = (("undo", None), ("redo", None), None, ("mode", "view"))
VIEW_BAR = (("mode", "markup"), ("mode", "comment"), ("ask", "remove_bg"), ("mode", "erase"), ("mode", "resize"))
ERASE_BAR = (("width", 1), ("width", 2), ("width", 3), None, ("undo", None), ("clear", None), None, ("ask", "erase"),
             None, ("mode", "view"))
RESIZE_BAR = (("scale", 100), ("scale", 75), ("scale", 50), ("scale", 25), None, ("apply_resize", None), None,
              ("mode", "view"))
HINTS = {"comment": "comment_hint", "erase": "erase_hint", "resize": "resize_hint"}


def _label(action, value):
    if action == "tool":
        return (KEYED, {"name": TOOL_NAMES[value], "key": KEYS[value]}) if value in KEYS else TOOL_NAMES[value]
    if action == "mode":
        return LABELS["done"] if value == "view" else MODE_LABELS[value]
    if action == "colour":
        return COLOUR_NAMES[value]
    if action == "width":
        return WIDTH_NAMES[value]
    if action == "scale":
        return (SCALE_LABEL, {"percent": value})
    if action == "ask":
        return LABELS["remove_bg"] if value == "remove_bg" else LABELS["erase_run"]
    return LABELS[action]


def _row(entries, scale, measure, labelled=False):
    """Items of a bar laid out from x = 0: ``[{"rect", "action", "value", "glyph", "label"}]`` and its width."""
    items, x = [], PAD * scale
    for entry in entries:
        if entry is None:
            x += SEPARATOR * scale - GAP * scale
            continue
        action, value = entry
        width = BUTTON * scale
        from .ui_text import iface_
        if labelled:   # A mode button shows its name beside its glyph.
            width = max(width, (GLYPH_W + 3 * PAD) * scale + measure(iface_(MODE_LABELS[value]), LABEL_SIZE * scale))
        elif action == "scale":   # A scale is its number.
            width = max(width, 2 * PAD * scale + measure(iface_(SCALE_LABEL, percent=value), LABEL_SIZE * scale))
        items.append({"rect": [x, PAD * scale, width, BUTTON * scale], "action": action, "value": value,
                      "glyph": value if action in ("tool", "colour", "width", "mode", "ask") else action,
                      "label": _label(action, value)})
        x += width + GAP * scale
    return items, x - GAP * scale + PAD * scale


def _place(items, x, y):
    for item in items:
        item["rect"] = [item["rect"][0] + x, item["rect"][1] + y, item["rect"][2], item["rect"][3]]
    return items


def layout(width, height, scale, mode, palette_open, measure, card=None, insets=(0, 0, 0)):
    """``card``: an open question (a paid edit's card), whose two answers then take every hit: its translated
    ``(title, lines)``, or a number of one-row lines (``card_text``). ``insets``: the (left, right, bottom) pixels other regions draw over the view (``chat_launcher.insets``: the
    toolbar, the sidebar, the asset shelf and its header); every control stays in the frame they leave free."""
    if mode not in MODES:
        raise ValueError(mode)
    s = scale
    cover_left, cover_right, cover_bottom = insets
    x0, width, height = cover_left, width - cover_left - cover_right, height - cover_bottom
    field = send = None
    bottom = cover_bottom + EDGE * s
    if mode in ("markup", "comment"):
        field_w = min(FIELD_W * s, width - 2 * EDGE * s)
        field = [x0 + (width - field_w) / 2.0, bottom, field_w, FIELD_H * s]
        send = [field[0] + field_w - BUTTON * s - 2 * s, bottom + (FIELD_H - BUTTON) / 2.0 * s, BUTTON * s, BUTTON * s]
        bottom += (FIELD_H + ROW_GAP) * s
    view_bar = VIEW_BAR if mt.AI_EDITS else tuple(entry for entry in VIEW_BAR
                                                   if entry not in (("ask", "remove_bg"), ("mode", "erase")))
    entries = {"view": view_bar, "markup": MARKUP_BAR, "comment": COMMENT_BAR, "erase": ERASE_BAR,
               "resize": RESIZE_BAR}[mode]
    bar, bar_w = _row(entries, s, measure, labelled=(mode == "view"))
    bar_h = BUTTON * s + 2 * PAD * s
    bar_rect = [x0 + (width - bar_w) / 2.0, bottom, bar_w, bar_h]
    _place(bar, bar_rect[0], bar_rect[1])
    palette = palette_rect = None
    if mode == "markup" and palette_open:
        palette, palette_w = _row([("colour", c) for c in md.COLOURS] + [None] + [("width", w) for w in md.WIDTHS], s,
                                  measure)
        anchor = next(i["rect"] for i in bar if i["action"] == "palette")
        left = min(max(x0 + EDGE * s, anchor[0] + anchor[2] / 2.0 - palette_w / 2.0), x0 + width - EDGE * s - palette_w)
        palette_rect = [left, bar_rect[1] + bar_h + ROW_GAP / 2.0 * s, palette_w, bar_h]
        _place(palette, palette_rect[0], palette_rect[1])
    close = [x0 + width - (EDGE + BUTTON) * s, cover_bottom + height - (EDGE + BUTTON) * s, BUTTON * s, BUTTON * s]
    card_rect = answers = text = None
    whole = True
    if card is not None:   # A question over everything: only its answers take a press.
        card_w = min(CARD_W * s, width - 2 * EDGE * s)
        text = card_text(card, card_w - 2 * EDGE * s, height - 2 * EDGE * s, s, measure)
        whole = disclosure_gate.Gate('markup_paid_answer').part(text["whole"])   # Run's hit below follows it.
        card_h = (CARD_TITLE + CARD_TITLE_LINE * (len(text["title"]) - 1) + CARD_LINE * len(text["lines"])
                  + CARD_BUTTONS) * s
        card_rect = [x0 + (width - card_w) / 2.0, cover_bottom + max(EDGE * s, (height - card_h) / 2.0), card_w, card_h]
        button_w = (card_w - 3 * EDGE * s) / 2.0
        y = card_rect[1] + EDGE * s
        answers = [{"rect": [card_rect[0] + EDGE * s, y, button_w, BUTTON * s], "action": "answer", "value": False,
                    "label": LABELS["cancel"]},
                   {"rect": [card_rect[0] + 2 * EDGE * s + button_w, y, button_w, BUTTON * s], "action": "answer",
                    "value": True, "label": None, "enabled": whole}]
    hits = [(tuple(i["rect"]), i["action"], i["value"]) for i in bar]
    if field:
        hits += [(tuple(send), "send", None), (tuple(field), "instructions", None)]
    hits.append((tuple(close), "close", None))
    if palette:   # Painted over the bar and the field: it takes what it covers (a narrow window), then its own.
        hits = [(tuple(i["rect"]), i["action"], i["value"]) for i in palette] + \
            canvas_focus.occlude(hits, tuple(palette_rect))
    if answers:   # Run takes no press while the card can't show all it does and costs (``card_text``).
        hits = [(tuple(a["rect"]), a["action"], a["value"]) for a in answers if a.get("enabled", True)]
    top = cover_bottom + height - close[1] + EDGE * s
    covers = [bar_rect] + ([palette_rect] if palette_rect else [])   # Drawn panels: their padding is theirs.
    if card_rect:   # The question's veil is over everything: only its answers take a press.
        covers = [[0, 0, width + cover_left + cover_right, height + cover_bottom]]
    return {"covers": covers, "bar": bar, "bar_rect": bar_rect, "palette": palette, "palette_rect": palette_rect, "field": field,
            "send": send, "close": close, "close_label": LABELS["close"], "hits": hits,
            "margins": (cover_left + 2 * EDGE * s, cover_right + 2 * EDGE * s, top, bar_rect[1] + bar_h + EDGE * s),
            "hint": LABELS[HINTS[mode]] if mode in HINTS else None, "card": card_rect, "answers": answers,
            "card_text": text}


def covered(plan, ui, x, y):
    """Whether (x, y) is on a drawn piece of chrome (a bar's or the palette's panel, a notice or hint chip the draw
    recorded in ``ui["chips"]``, an open question's veil): a drawn overlay takes every press, wheel and gesture inside
    it, its controls' or nobody's, never the picture's beneath (2.2.0 final audit, overlay click-through: a press on
    the palette's padding dismissed it and drew a mark on the image, and the wheel zoomed the image through the palette
    and the question card)."""
    rects = list(plan.get("covers", ())) + list(ui.get("chips", ()))
    return any(rx <= x <= rx + rw and ry <= y <= ry + rh for rx, ry, rw, rh in rects)


def hit_at(plan, x, y):
    """The first control under (x, y), as ``(action, value)``, or None (the picture or the scrim)."""
    for (rx, ry, rw, rh), action, value in plan["hits"]:
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return action, value
    return None


def card_text(card, room, height, s, measure):
    """The card's rows: ``{"title", "lines", "whole"}``. ``card`` is its translated ``(title, lines)`` (a bare count:
    that many one-row lines, for layout-only callers). Every title and line wraps in reading order to ``room`` and is
    drawn whole, never elided; where one cannot (a word wider than the card) or the card would be taller than
    ``height``, the lines give way to a request to enlarge the view and ``whole`` is False, so Run is withheld: a paid
    edit is never offered beside a clipped price, account or effect (2.2.0 audit of F5final16: at a narrow viewer the
    Remove Background and Erase price lines were elided while Run stayed enabled)."""
    if isinstance(card, int):
        return {"title": [""], "lines": [""] * card, "whole": True}
    title, lines = card

    def wrapped(value, size):
        rows = canvas_rtl.rows(value, lambda part: measure(part, size * s), room) if value else [""]
        return rows if rows and all(measure(row, size * s) <= room + 0.5 for row in rows) else None

    heading = wrapped(title, CARD_TITLE_SIZE)
    body = [wrapped(line, CARD_TEXT_SIZE) for line in lines]
    rows = [row for part in body if part is not None for row in part]
    tall = (CARD_TITLE + CARD_TITLE_LINE * (len(heading or [""]) - 1) + CARD_LINE * len(rows) + CARD_BUTTONS) * s
    if heading is not None and None not in body and tall <= height + 0.5:
        return {"title": heading, "lines": rows, "whole": True}
    hint = wrapped(iface_(CARD_ENLARGE), CARD_TEXT_SIZE) or [iface_(CARD_ENLARGE)]
    return {"title": heading or [""], "lines": hint, "whole": False}


def overlaps(a, b):
    """Whether rectangles ``a`` and ``b`` (x, y, w, h) overlap."""
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]
