# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only text selection in the chat transcript.

The renderers publish visible runs in the same coordinates as their glyphs.
Endpoints are (layout operation, run, reading-order character offset) in one
message. A changed layout retires the range, including during a streamed
reply. The draft and Blender's underlying Console have their own selections.
"""

from dataclasses import dataclass
from functools import lru_cache

from . import canvas_rtl, composer_keys, rtl_isolate, rtl_layout, rtl_text, ui_tokens
from .chat_hit_testing import contains
from .shortcuts import Shortcut, add

_keymaps = []
_font_revision = 0


def register_keymap(keyconfig, operator):
    if keyconfig:
        for key, flags, _ in composer_keys.clipboard_bindings():
            chord = {"type": key, **dict.fromkeys(flags, True)}
            _keymaps.append(add(keyconfig, Shortcut(operator, chord, "Console", 'CONSOLE')))


def unregister_keymap():
    for keymap, item in _keymaps:
        keymap.keymap_items.remove(item)
    _keymaps.clear()
    wrap.cache_clear()
    _plain_spans.cache_clear()


def fonts_changed():
    global _font_revision
    _font_revision += 1   # A reloaded font can reuse the same BLF id.
    wrap.cache_clear()


@dataclass
class Selection:
    key: object
    revision: tuple
    layout: tuple
    anchor: tuple
    caret: tuple
    origin: tuple
    origin_x: float
    session: object
    dragging: bool = True
    anchor_resolved: bool = False

    def bounds(self):
        return sorted((self.anchor, self.caret))


@dataclass(frozen=True)
class Document:
    layout: tuple
    revision: tuple
    source: str
    reply: bool


@dataclass(frozen=True)
class Run:
    key: object
    position: tuple
    value: str                # The glyphs in visual order, as handed to BLF.
    x: float
    y: float
    height: float
    size: float
    font: int
    scale: float
    axis: float | None        # The canvas mirror at draw time (None for fenced code).
    spans: tuple | None

    def width(self, measure, end=None):
        return measure(self.value[:end], self.size, self.font, self.scale, shaped=False)

    def left(self, measure):
        return self.x if self.axis is None else self.axis - self.x - self.width(measure)


@rtl_isolate.cache_by_source(maxsize=256)
def wrap(value, width, size, font, scale, *, ordered=True):
    from . import canvas_wrap
    return tuple(canvas_wrap.selectable(value, width, size, font, ordered, scale))


@lru_cache(maxsize=256)
def _plain_spans(value):
    """Glyph boundaries for text whose visual and logical orders agree."""
    return tuple((a, b, a, b, False) for a, b in rtl_layout.clusters(value))


def spans_of(run):
    return _plain_spans(run.value) if run.spans is None else run.spans


def begin(state):
    state["transcript_runs"] = []
    state["transcript_documents"] = {}


def document(state, key, layout, source, inputs, *, reply=False):
    """Identify equal layouts by the message and the inputs used to produce them."""
    if "transcript_documents" in state:
        revision = (inputs, _font_revision, canvas_rtl.axis() is not None, reply, source, rtl_isolate.source_record(source))
        selection = state.get("transcript_selection")
        if selection is not None and selection.key == key:
            if selection.revision == revision and (selection.layout is layout or selection.layout == layout):
                # Keep the selection across cache eviction when its source map still agrees.
                revision = selection.revision
                selection.layout = layout
            else:
                clear(state)
        state["transcript_documents"][key] = Document(layout, revision, source, reply)


def block(state, role, message, rows, key):
    if not isinstance(message, dict):
        return
    if "_transcript_layout" in message:
        document(state, key, message["_reply_ops"] if role == "reply" else rows,
                 message["_transcript_text"], message["_transcript_layout"], reply=role == "reply")


def draw_rows(view, state, key, rows, x, y, size, line_height, color=None):
    selectable = key in state.get("transcript_documents", {})
    for index, row in enumerate(rows):
        if selectable:
            draw_line(view, state, key, (index, 0), row.value, x, y, size, color, height=line_height, row=row)
        else:
            view.text(row[0].rstrip(), x, y, size, color)
        y -= line_height


def draw_line(view, state, key, index, value, x, y, size, color=None, font=None, *, height, row=None):
    """Paint an ordinary glyph run and remember the visible geometry for pointer input."""
    viewport = state.get("message_viewport")
    document = state.get("transcript_documents", {}).get(key)
    if document is not None and value and viewport:
        bottom = y - 3
        if bottom < viewport[1] + viewport[3] and bottom + height > viewport[1]:
            run = Run(key, index, value, x, bottom, height, size, view._font if font is None else font,
                      view._scale, canvas_rtl.axis(), row.spans if row else None)
            state["transcript_runs"].append(run)
            selection = state.get("transcript_selection")
            if (selection and selection.key == key and selection.session == state.get("session")
                    and selection.revision == document.revision):
                _paint(view, run, selection)
    # Ordered wrapping already produced the visual row, including for
    # scripts like Hebrew that have no separate presentation forms.
    view.text(value, x, y, size, color, font, shaped=False)


def _paint(view, run, selection):
    start, end = selection.bounds()
    if start == end or not start[:2] <= run.position <= end[:2]:
        return
    if start[:2] < run.position < end[:2]:
        spans = [(0, len(run.value))]
    else:
        clusters = spans_of(run)
        low = start[2] if run.position == start[:2] else 0
        high = end[2] if run.position == end[:2] else float("inf")
        spans = []
        for first, last, before, after, _ in clusters:
            if low < after and before < high:
                if spans and spans[-1][1] == first:
                    spans[-1] = spans[-1][0], last
                else:
                    spans.append((first, last))
    for first, last in spans:
        left = run.width(view.measure, first) if first else 0
        right = run.width(view.measure, last)
        x = run.x + left if run.axis is None else run.x + run.width(view.measure) - right
        view.shape(x, run.y, right - left, run.height, ui_tokens.SELECTION)


def _boundary(run, x, measure):
    """Return the visual caret and the logical points on either side of it.

    At a bidi boundary one screen position has two logical carets. Store both
    until motion says which side of the anchor and endpoint the drag crossed.
    """
    clusters = spans_of(run)
    x -= run.left(measure)
    low, high = 0, len(clusters) - 1
    while low < high:
        middle = (low + high) // 2
        if x < run.width(measure, clusters[middle][1]):
            high = middle
        else:
            low = middle + 1
    first, last, start, end, backward = clusters[low]
    before = x < (run.width(measure, first) + run.width(measure, last)) / 2
    edge = low if before else low + 1
    preferred = end if before == backward else start
    left = preferred
    right = preferred
    if edge:
        _, _, start, end, backward = clusters[edge - 1]
        left = start if backward else end
    if edge < len(clusters):
        _, _, start, end, backward = clusters[edge]
        right = end if backward else start
    return edge, (*run.position, left), (*run.position, right), (*run.position, preferred)


def _find(state, x, y, measure, key=None):
    candidates = state.get("transcript_runs", ())
    if key is None:
        for run in candidates:
            if run.y <= y < run.y + run.height:
                left = run.left(measure)
                if left <= x <= left + run.width(measure):
                    return run
        return None

    def horizontal(run):
        left = run.left(measure)
        return max(left - x, x - left - run.width(measure), 0)

    closest, distance = [], float("inf")
    for run in candidates:
        if run.key != key:
            continue
        gap = max(run.y - y, y - run.y - run.height, 0)
        if gap < distance:
            closest, distance = [run], gap
        elif gap == distance:
            closest.append(run)
    return min(closest, key=horizontal, default=None)


def press(state, x, y, measure):
    if not contains(state.get("message_viewport", (0, 0, 0, 0)), x, y):
        return False
    run = _find(state, x, y, measure)
    if run is None:
        return False
    origin = _boundary(run, x, measure)
    point = origin[-1]
    document = state["transcript_documents"][run.key]
    state["transcript_focus"] = True
    state["transcript_selection"] = Selection(run.key, document.revision, document.layout, point, point,
                                               origin, x, state.get("session"))
    invalidate_frame(state)
    return True


def invalidate_frame(state):
    state["input_serial"] = state.get("input_serial", 0) + 1


def active(state, *, session=None):
    selection = state.get("transcript_selection")
    if selection:
        document = state.get("transcript_documents", {}).get(selection.key)
        current = state.get("session") if session is None else session
        if document is not None and selection.session == current and selection.revision == document.revision:
            return selection
        clear(state)
    return None


def drag(state, x, y, measure, *, final=False):
    selection = active(state)
    if selection is None or not selection.dragging:
        return False
    selection.dragging = not final
    run = _find(state, x, y, measure, selection.key)
    if run:
        first, left, right, preferred = selection.origin
        last, to_left, to_right, caret = _boundary(run, x, measure)
        anchor = selection.anchor
        if run.position == preferred[:2]:
            if first < last:
                anchor, caret = right, to_left
            elif first > last:
                anchor, caret = left, to_right
            else:
                anchor = caret = preferred
            selection.anchor_resolved = first != last
        elif not selection.anchor_resolved:
            # A fast diagonal can skip the press row. Use the same side that a
            # move in that horizontal direction on the press row would cross.
            if x < selection.origin_x:
                anchor = left
            elif x > selection.origin_x:
                anchor = right
            else:
                anchor = max(left, right) if run.position > preferred[:2] else min(left, right)
            selection.anchor_resolved = True
        if (anchor, caret) != (selection.anchor, selection.caret):
            selection.anchor, selection.caret = anchor, caret
            invalidate_frame(state)
    return True


def clear(state):
    """Retire the range. The transcript keeps read-only focus until an explicit focus change."""
    if state.pop("transcript_selection", None) is None:
        return False
    invalidate_frame(state)
    return True


def blur(state):
    focused = state.pop("transcript_focus", False)
    return clear(state) or focused


def handle(state, event, x, y, view, operator, area):
    """A text drag can start on a link, whose pending click still owns a release without a selection."""
    final = event.type == 'LEFTMOUSE' and event.value == 'RELEASE'
    if (event.type == 'MOUSEMOVE' or final) and drag(state, x, y, view.measure, final=final):
        selection = active(state)
        if operator.pending_click and selection.anchor != selection.caret:
            operator.pending_click = None
            view.canvas_controls.release(area.tag_redraw, state)
        area.tag_redraw()
        return operator.pending_click is None
    return False


def _parts(layout, reply):
    if not reply:
        for i, row in enumerate(layout):
            yield (i, 0), row.logical, row.prefix
        return
    for i, op in enumerate(layout):
        if op[0] == "runs":
            row = op[7]
            for j, (value, _, _) in enumerate(op[3]):
                yield (i, j), row.logical if row else value, op[6] if j == 0 else ""
        elif op[0] == "code":
            for j, row in enumerate(op[7]):
                yield (i, j), row.logical, row.prefix if j else "\n"


def key(state, event, window_manager):
    """Copy and select all through the same platform bindings the draft recognizes."""
    action = composer_keys.clipboard_action(event)
    if action not in {"select_all", "copy"}:
        return False
    selection = active(state)
    if selection is None:
        return False
    document = state["transcript_documents"][selection.key]
    layout = document.layout
    if action == "select_all":
        selection.anchor, selection.caret = (0, 0, 0), (len(layout), 0, 0)
        invalidate_frame(state)
    elif selection.anchor != selection.caret:
        start, end = selection.bounds()
        if not document.reply and start == (0, 0, 0) and end == (len(layout), 0, 0):
            record = rtl_isolate.source_record(document.source)
            if record is not None:
                window_manager.clipboard = rtl_isolate.clipboard_source(record)
            elif rtl_text.is_visual(document.source):
                # Plain historical rows use the reading order of the visible layout.
                window_manager.clipboard = "".join(row.prefix + row.logical for row in layout) + layout[-1].suffix
            else:
                window_manager.clipboard = rtl_text.strip_isolates(document.source)
            return True
        text = []
        for index, logical, prefix in _parts(layout, document.reply):
            if index > end[:2]:
                break
            if index < start[:2]:
                continue
            lower = start[2] if index == start[:2] else 0
            upper = end[2] if index == end[:2] else len(logical)
            text.append((prefix if text else "") + logical[lower:upper])
        if copied := "".join(text):
            window_manager.clipboard = copied
    return True
