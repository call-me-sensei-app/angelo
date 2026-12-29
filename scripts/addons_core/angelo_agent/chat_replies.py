# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Assistant replies in the chat transcript: markdown drawn natively, laid out once per reply.

API (``chat_view.draw`` calls these for every ``assistant`` row; error rows go to ``chat_notices``):
    block(message, key, text, width, size, line_height) -> the transcript block ("reply", message, (), height, key, 0)
    draw(state, message, key, top, bottom, width, size, line_height, clip)

A reply is parsed by ``markdown_blocks`` and laid out by ``_layout``, which is cached by its text, width, size and
fonts, so a long chat does not re-wrap every frame and a streaming reply re-lays out only when a fragment
arrives. Paragraphs, headings, bullet and numbered lists, block quotes, inline code (a mono chip), links (teal,
clickable through the chat's ``url`` action, which opens only http(s)), fenced code blocks (a dark panel with
its language and a Copy action) and tables (a grid that wraps its cells, or one "Header: value" record per row in
a chat too narrow for it: ``chat_tables``) are drawn. A fence still streaming is an open code block. In a
right-to-left language the canvas mirrors the layout (``canvas_rtl``); code blocks stay left to right. The reply's
Copy copies its markdown source, tables included.
"""

from functools import lru_cache


from . import canvas_controls, canvas_rtl, chat_selection, chat_tables, message_time, rtl_isolate, ui_tokens
from .chat_tables import row_runs
from .markdown_blocks import inline, parse
from .ui_text import iface_

_CODE_WRAP = 0.86                         # A paragraph with inline code wraps a little narrower: mono is wider.


def __getattr__(name):
    """Legacy colour constants resolved dynamically from ``ui_tokens`` so every draw follows ``themed()``."""
    roles = {"CODE_FILL": "DETAIL_FILL", "CODE_EDGE": "EDGE", "CHIP_FILL": "NEUTRAL_SOFT",
             "CODE_TEXT": "SUBTITLE", "LINK": "TEAL", "LINK_HOVER": "TEAL_HOVER"}
    if name in roles:
        return getattr(ui_tokens, roles[name])
    if name == "QUOTE_BAR":
        return ui_tokens.alpha(ui_tokens.TEAL, 0.55)
    if name == "TABLE_HEADER":
        return ui_tokens.veil(0.05)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def _view():
    from . import chat_view
    return chat_view


def _measure(font, size, value):
    """Width as drawn (``chat_view.measure``), so runs on one row join without gaps."""
    return _view().measure(value, size, font)


@lru_cache(maxsize=256)
def _layout(text, width, size, line_height, font, mono, scale=1.0):  # ``scale``: rows are measured at it (wrap).
    """Draw ops for a reply, top down: ``(kind, x, dy, ...)`` with ``dy`` below the block's top; and its height."""
    ops, dy = [], 0

    def wrap(value, limit, font_size=size, face=font, ordered=True):
        return chat_selection.wrap(value, limit, font_size, face, scale, ordered=ordered)

    body = size
    for index, block in enumerate(parse(text)):
        if block.kind == "heading":
            heading = {1: body + 7, 2: body + 5}.get(block.level, body + 2)
            dy += 14 if index else 0
            plain, _ = inline(block.text)
            rows = wrap(plain, max(40, width), heading)
            for i, row in enumerate(rows):
                dy += heading + 9
                ops.append(("runs", 0, dy, ((row.value, "", ""),), heading, "heading", row.prefix if i else "\n\n", row))
            dy += 8
            continue
        if block.kind == "rule":
            dy += 12
            ops.append(("rule", 0, dy, width))
            dy += 8
            continue
        if block.kind == "code":
            mono_size = body - 1
            rows = wrap(block.text, max(40, width - 28), mono_size, mono, ordered=False)
            header = 26
            height = header + len(rows) * (mono_size + 7) + 14
            dy += 6 if index else 0
            ops.append(("code", 0, dy, width, height, block.lang, block.text, rows,
                        block.closed, mono_size))
            dy += height + 8
            continue
        if block.kind == "table":
            dy += 6 if index else 0
            table, height = chat_tables.layout(
                block.cells, block.aligns, width, body, line_height,
                lambda value: _measure(font, body, value), wrap)
            ops.extend((op[0], op[1], dy + op[2]) + tuple(op[3:]) for op in table)
            dy += height + 10
            continue
        indent = 0
        prefix = ""
        if block.kind in {"bullet", "number"}:
            indent = 18 + block.level * 18
            prefix = block.marker
        elif block.kind == "quote":
            indent = 14
        plain, spans = chat_tables.inline_styled(block.text)
        rtl = canvas_rtl.has_rtl(plain)
        wrap_width = max(40, (width - indent) * (_CODE_WRAP if any(s[2] == "code" for s in spans) else 1))
        rows = wrap(plain, wrap_width)
        first_dy = dy
        for i, row in enumerate(rows):
            dy += line_height
            runs = row_runs(row.value, row.offset, spans) if not rtl else ()
            runs = runs or ((row.value, "", ""),)
            ops.append(("runs", indent, dy - 6, runs, body, "quote" if block.kind == "quote" else "body",
                        row.prefix if i else "\n" if block.kind in {"bullet", "number"} else "\n\n", row if rtl else None))
            if i == 0 and prefix:
                ops.append(("marker", indent - 14 if block.kind == "bullet" else indent - 18, dy - 6, prefix, body))
        if block.kind == "quote" and rows:
            ops.append(("bar", 0, first_dy + 2, dy - first_dy + 2))
        dy += 1 if block.kind in {"bullet", "number"} else 10
    return tuple(ops), max(line_height, dy)


def block(message, key, text, width, size, line_height):
    """The transcript block of a reply: its cached layout and height (with room for its hover Copy)."""
    view = _view()
    inputs = (max(40, width - 32), size, line_height, view._font, view._mono or view._font, getattr(view, "_scale", 1.0))
    # Parse markdown in the field's reading order, before splitting it into plain strings.
    source = rtl_isolate._source(text)
    ops, height = _layout(text if source is None else source, *inputs)
    clock = message_time.format_sent(message)
    return ("reply", dict(message, _reply_ops=ops, _transcript_text=text, _transcript_layout=inputs,
                          _message_time=clock), (), height + 26 + (18 if clock else 0), key, 0)


def _draw_runs(state, key, index, runs, x, y, size, role, line_height, row):
    view = _view()
    font, mono = view._font, view._mono or view._font
    color = ui_tokens.TEXT if role in {"body", "heading"} else ui_tokens.MUTED
    if len(runs) == 1 and not runs[0][1]:
        if runs[0][0]:
            chat_selection.draw_line(view, state, key, (index, 0), runs[0][0], x, y, size, color, height=line_height, row=row)
        return
    widths = [_measure(mono, size - 1, value) + 10 if kind == "code" else _measure(font, size, value)
              for value, kind, _ in runs]
    total, advance, mirrored = sum(widths), 0, canvas_rtl.mirrored()
    for j, ((value, kind, url), width) in enumerate(zip(runs, widths)):
        # Runs of a left-to-right row keep their order in a mirrored (right-to-left) canvas too.
        rx = x + total - advance - width if mirrored else x + advance
        advance += width
        if kind == "code":
            view.shape(rx, y - 4, width - 2, size + 6, ui_tokens.NEUTRAL_SOFT, 4)
            chat_selection.draw_line(view, state, key, (index, j), value, rx + 4, y, size - 1, ui_tokens.SUBTITLE, mono,
                                     height=line_height)
            continue
        if kind == "label":   # A stacked table cell's header (chat_tables).
            ink = ui_tokens.MUTED
        elif kind == "link":
            lit = canvas_controls.state_of(state, "url", url) in {"hover", "pressed"}
            link = ui_tokens.TEAL
            ink = ui_tokens.TEAL_HOVER if lit else link
            view.stroke(rx, y - 3, rx + width, y - 3, ui_tokens.TEAL_HOVER if lit else ui_tokens.alpha(link, 0.45), 1.0)
            state["hits"].append(((rx, y - 5, width, line_height), "url", url))
            canvas_controls.style(state, "url", url, "link")
        else:
            ink = color
        chat_selection.draw_line(view, state, key, (index, j), value, rx, y, size, ink, height=line_height)


def _draw_code(state, key, index, x, top, op, clip):
    view = _view()
    _, _, dy, width, height, lang, code, rows, closed, mono_size = op
    y0 = top - dy - height
    edge = ui_tokens.EDGE
    view.shape(x, y0, width, height, edge, 9)
    view.shape(x + 1, y0 + 1, width - 2, height - 2, ui_tokens.DETAIL_FILL, 8)
    label = lang or iface_("Code")
    view.text(label, x + 14, top - dy - 18, 11, ui_tokens.MUTED)
    if closed:
        copy = iface_("Copy")
        copy_width = _measure(view._font, 11, copy)
        rect = (x + width - copy_width - 30, top - dy - 24, copy_width + 20, 20)
        lit = canvas_controls.state_of(state, "copy", code) in {"hover", "pressed"}
        if lit:
            view.shape(*rect, ui_tokens.veil(0.08), 6)
        view.text(copy, rect[0] + 10, rect[1] + 6, 11, ui_tokens.TEXT if lit else ui_tokens.MUTED)
        state["hits"].append((rect, "copy", code))
    else:
        view.text("…", x + width - 26, top - dy - 18, 11, ui_tokens.MUTED)
    view.stroke(x + 1, top - dy - 26, x + width - 1, top - dy - 26, edge, 1)
    y = top - dy - 26 - mono_size - 6
    low, high = clip
    with canvas_rtl.unmirrored():  # Code reads left to right in every language; the panel is centred, so x holds.
        for j, row in enumerate(rows):
            if low - mono_size <= y <= high:
                chat_selection.draw_line(view, state, key, (index, j), row.value, x + 14, y, mono_size, ui_tokens.SUBTITLE,
                                         view._mono or view._font, height=mono_size + 7)
            y -= mono_size + 7


def _draw_table(x, top, op):
    """A table's frame: its outline, the header's fill and the lines between rows and columns."""
    view = _view()
    _, _, dy, width, height, columns, rows, header = op
    y_top, y_bottom = top - dy, top - dy - height
    if header:
        view.shape(x, y_top - header, width, header, ui_tokens.veil(0.05))
    for y in (y_top, y_bottom) + tuple(top - dy - edge for edge in rows):
        view.stroke(x, y, x + width, y, ui_tokens.LINE, 1)
    for edge in (0, width) + tuple(columns):
        view.stroke(x + edge, y_top, x + edge, y_bottom, ui_tokens.LINE, 1)


def draw(state, message, key, top, bottom, width, size, line_height, clip):
    """Draw a laid-out reply between ``top`` and ``bottom``; ``clip`` is the transcript's (low, high) y range."""
    view, x0 = _view(), 16
    low, high = clip
    ops = message["_reply_ops"]
    for index, op in enumerate(ops):
        kind, dx, dy = op[0], op[1], op[2]
        y = top - dy
        if kind == "code":
            if top - dy - op[4] <= high and top - dy >= low:
                _draw_code(state, key, index, x0 + dx, top, op, clip)
            continue
        if kind == "table":
            if top - dy - op[4] <= high and top - dy >= low:
                _draw_table(x0 + dx, top, op)
            continue
        if not low - line_height <= y <= high + line_height:
            continue
        if kind == "runs":
            _draw_runs(state, key, index, op[3], x0 + dx, y, op[4],
                       "muted" if message.get("_superseded") else op[5], line_height, op[7])
        elif kind == "marker":
            view.text(op[3], x0 + dx, y, op[4], ui_tokens.MUTED)
        elif kind == "bar":
            view.shape(x0, top - dy - op[3], 3, op[3], ui_tokens.alpha(ui_tokens.TEAL, 0.55), 1.5)
        elif kind == "rule":
            view.stroke(x0, y, x0 + op[3], y, ui_tokens.LINE, 1)
    clock = message.get("_message_time")
    if clock and low - 14 <= bottom + 28 <= high + 14:
        view.text(view.elide(clock, max(0, width - 32), 11), 16, bottom + 28, 11, ui_tokens.MUTED)
    if state.get("hover_message") == key:  # Copy the whole reply: shown on hover, as in Codex.
        view.text(iface_("Copy"), 16, bottom + 8, 11, ui_tokens.MUTED)
        state["hits"].append(((16, bottom + 3, 42, 20), "copy", message["text"]))
    state.setdefault("message_rects", {})[key] = (16, bottom, width - 32, top - bottom)
    if message.get("restore_checkpoint"):
        view.text(iface_("Undo restore"), 40, bottom + 4, 11, ui_tokens.MUTED)
        state["hits"].append(((32, bottom, 116, 24), "restore", message["restore_checkpoint"]))
