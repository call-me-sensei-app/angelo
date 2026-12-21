# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Isolated units in right-to-left text: the isolate marks, and the lines laid out with them (``rtl_text``).

A filled-in value (a share, a path, a file or model name) is wrapped in FIRST STRONG ISOLATE ... POP DIRECTIONAL
ISOLATE (``isolate``) so ``rtl_text.to_visual`` lays it out as one unit in its own first strong direction.
``_explicit`` turns every isolate in a line into balanced LEFT-TO-RIGHT or RIGHT-TO-LEFT ISOLATE (or unwraps one with
no strong letter), and wrapping reopens a unit cut between two rows (``open_isolates``, ``carry_isolates``,
``isolated_tail``, ``marked_index``).

Formatter results carry their own marked reading order and retained ranges. The bounded display history
still tracks drawn isolates and split quotes (``_remember``, ``_recall``). Speculative layout leaves it read-only
(``probing``). No ``bpy``; no import of ``rtl_text`` (it imports this module).
"""

import re
import threading
_unicodedata = None
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache, wraps
from operator import itemgetter
from typing import NamedTuple

_LRI, _RLI, _FSI, _PDI = "\u2066", "\u2067", "\u2068", "\u2069"
_MARKS = _LRI + _RLI + _FSI + _PDI
_MARK_PATTERN = re.compile(f"[{_MARKS}]")
_NO_MARKS = {ord(mark): None for mark in _MARKS}
_BIDI_CONTROL = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_CONTROL_OPENERS = "\u202a\u202b\u202d\u202e" + _LRI + _RLI + _FSI
_ISOLATED = {}  # Visual line -> (reading order with explicit isolates, split quote fragments).
_ISOLATED_LIMIT = 2048   # Lines, least recently used first out: a line drawn and read back each frame stays.
_ISOLATED_LOCK = threading.Lock()
_PROBING = threading.local()   # ``probing`` depth on this thread.
_SOURCES = ContextVar("rtl_sources", default=False)


def strip_isolates(text):
    """``text`` without isolate marks (U+2066 to U+2069)."""
    return text.translate(_NO_MARKS) if any(mark in text for mark in _MARKS) else text


def isolate(value):
    """``value`` marked to be laid out as one unit in its own first strong direction (each line on its own).

    Marks already in ``value`` are removed first, so text from a person, a model or a file system can never
    unbalance the units around it.
    """
    return "\n".join(_FSI + line + _PDI for line in strip_isolates(str(value)).split("\n"))


# A file-system path ("/ملف/test/", "C:\\مشاريع\\a.blend", "~/x"): its separators order its segments left to right
# whatever script they are in, so a filled path is laid out as LEFT-TO-RIGHT ISOLATE, never by its first letter (which
# would reverse an Arabic folder's segments). Path syntax only: a leading root, drive, home or relative mark, or two
# separators in one word; "نعم/لا" (yes/no) is a phrase and keeps its own direction.
_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|~[\\/]|\.{0,2}/)|^[^\s\\/]*(?:[\\/][^\s\\/]*){2,}$")


def is_path(value):
    """True when the string ``value`` is written as a file-system path (``_PATH``)."""
    return bool(_PATH.search(value))


def isolate_left_to_right(value):
    """``value`` marked to be laid out as one LEFT-TO-RIGHT ISOLATE (a path: ``is_path``), each line on its own."""
    return "\n".join(_LRI + line + _PDI for line in strip_isolates(str(value)).split("\n"))


def _first_strong(text):
    """``"L"``, ``"R"`` or ``None``: the direction of the first strong character outside nested isolates."""
    global _unicodedata
    depth = 0
    for ch in text:
        if ch in (_LRI, _RLI, _FSI):
            depth += 1
        elif ch == _PDI:
            depth = max(0, depth - 1)
        elif not depth:
            if ch.isascii():
                if ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
                    return "L"
                continue
            if _unicodedata is None:
                import unicodedata as _mod
                _unicodedata = _mod
            bidi = _unicodedata.bidirectional(ch)
            if bidi == "L":
                return "L"
            if bidi in ("R", "AL"):
                return "R"
    return None


def _explicit(line, *, offsets=None):
    """``line`` with balanced, explicit isolates: each FIRST STRONG ISOLATE becomes LEFT-TO-RIGHT or RIGHT-TO-LEFT
    ISOLATE by its content, one with no strong character is unwrapped (laid out as without it), an unmatched POP is
    dropped and an isolate left open is closed at the end of the line."""
    if not any(mark in line for mark in _MARKS):
        if offsets is not None:
            offsets.extend((index, 0) for index in range(len(line) + 1))
        return line
    out, opened = list(line), []
    for position, ch in enumerate(line):
        if ch in (_LRI, _RLI, _FSI):
            opened.append(position)
        elif ch == _PDI:
            if opened:
                _settle(line, out, opened.pop(), position)
            else:
                out[position] = ""
    tail = []
    for start in reversed(opened):
        if _settle(line, out, start, len(line)):
            tail.append(_PDI)
    if offsets is not None:
        _explicit_offsets(line, out, offsets)
    return "".join(out) + "".join(tail)


def _explicit_offsets(line, out, offsets):
    """Map each original boundary to the explicit line and its removed enclosing marks."""
    index = removed = 0
    stack = []
    offsets.append((index, removed))
    for ch, shown in zip(line, out):
        if ch in (_LRI, _RLI, _FSI):
            stack.append(not shown)
            removed += stack[-1]
        elif ch == _PDI and stack:
            removed -= stack.pop()
        index += bool(shown)
        offsets.append((index, removed))


def explicit_source(source, fragments=(), controls=()):
    """Resolve each paragraph's marks and map retained ranges through that change."""
    if not fragments:
        return Source("\n".join(map(_explicit, source.split("\n"))), controls=controls)
    records, offset = [], 0
    for line in source.split("\n"):
        spans = [(start - offset, end - offset, depth) for start, end, depth in fragments
                 if offset <= start < end <= offset + len(line)]
        edges = []
        explicit = _explicit(line, offsets=edges if spans else None)
        records.append(Source(explicit, tuple((edges[start][0], edges[end][0], depth - edges[start][1])
                                              for start, end, depth in spans if edges[start][0] < edges[end][0])))
        offset += len(line) + 1
    return join_sources(records, "\n")._replace(controls=controls)


def _settle(line, out, start, end):
    """Resolve the isolate opened at ``start`` and closed at ``end``; False when it is unwrapped."""
    mark = line[start]
    if mark == _FSI:
        direction = _first_strong(line[start + 1:end])
        mark = None if direction is None else _LRI if direction == "L" else _RLI
    out[start] = mark or ""
    if end < len(line):
        out[end] = _PDI if mark else ""
    return mark is not None


def open_isolates(logical):
    """The explicit isolate marks still open at the end of ``logical`` (to start the next wrapped row with)."""
    opened = []
    for ch in logical:
        if ch in (_LRI, _RLI):
            opened.append(ch)
        elif ch == _PDI and opened:
            opened.pop()
    return "".join(opened)


def splice_isolates(logical, start, stop):
    """The isolate transitions left when a span of explicit reading-order text is removed."""
    closed, opened = 0, []
    for mark in _MARK_PATTERN.finditer(logical, start, stop):
        ch = mark[0]
        if ch in (_LRI, _RLI):
            opened.append(ch)
        elif ch == _PDI:
            if opened:
                opened.pop()
            else:
                closed += 1
    return _PDI * closed + "".join(opened)


def carry_isolates(rows):
    """Reading-order ``rows`` cut from one marked paragraph, each after the first opening the isolates the row
    before it left open, so a unit cut over two rows is a unit on each."""
    carried, out = "", []
    for row in rows:
        row = carried + row
        out.append(row)
        carried = open_isolates(row)
    return out


def isolated_tail(marked, length):
    """The last ``length`` characters (isolate marks not counted) of the marked reading-order ``marked``, opening
    first the isolates still open where it starts, so a tail cut from a unit is laid out as that unit."""
    index, kept = len(marked), 0
    while index > 0 and kept < length:
        index -= 1
        kept += marked[index] not in _MARKS
    return open_isolates(marked[:index]) + marked[index:]


def marked_index(marked, count):
    """The index in ``marked`` after its first ``count`` characters that are not isolate marks (``count`` itself when
    ``marked`` has no mark), to place a cut counted in drawn characters on marked reading-order text."""
    if count <= 0 or not any(mark in marked for mark in _MARKS):
        return count
    seen = 0
    for index, ch in enumerate(marked):
        if seen == count:
            return index
        seen += ch not in _MARKS
    return len(marked) + count - seen


@contextmanager
def probing():
    """Keep cache lookups read-only while a candidate is being measured."""
    _PROBING.depth = getattr(_PROBING, "depth", 0) + 1
    try:
        yield
    finally:
        _PROBING.depth -= 1


@contextmanager
def capture_sources():
    """Keep one approval's formatter reads independent of legacy visual history."""
    token = _SOURCES.set(True)
    try:
        yield
    finally:
        _SOURCES.reset(token)


class Source(NamedTuple):
    """Layout text, retained ranges in marked offsets, and literal controls in unmarked offsets."""

    text: str
    fragments: tuple = ()
    controls: tuple = ()


def literal_source(value):
    """Hold authored bidi controls outside the shaping input, keeping their exact source positions."""
    controls = tuple((match.start() - count, match[0]) for count, match in enumerate(_BIDI_CONTROL.finditer(value)))
    return Source(_BIDI_CONTROL.sub("", value), controls=controls)


def clipboard_source(record):
    """Recover the authored text without the synthetic layout isolates."""
    value = strip_isolates(record.text)
    parts, start = [], 0
    for end, control in record.controls:
        parts.extend((value[start:end], control))
        start = end
    return "".join([*parts, value[start:]]) if record.controls else value


def control_cut(controls, plain, index, *, end=False):
    """Partition controls at a glyph edge, in their original order.

    Paragraph edges belong to the paragraph. Inside it, leading closers and
    direction marks stay with the preceding glyph. The first opener and any
    following controls stay with the next glyph. An empty paragraph has two
    edges at the same unmarked offset.
    """
    first = bisect_left(controls, index, key=itemgetter(0))
    at_start = index == 0 or plain[index - 1] == "\n"
    if at_start and not end:
        return first
    if index == len(plain) or plain[index] == "\n":
        return bisect_right(controls, index, lo=first, key=itemgetter(0))
    if at_start:
        return first
    while first < len(controls) and controls[first][0] == index and controls[first][1] not in _CONTROL_OPENERS:
        first += 1
    return first


def slice_controls(controls, plain, start, stop):
    """Keep the controls owned by a row's entire consumed source slice."""
    if not controls:
        return ()
    first = control_cut(controls, plain, start)
    last = control_cut(controls, plain, stop, end=True)
    return tuple((index - start, mark) for index, mark in controls[first:last])


def directed(record, opening):
    """Put each paragraph in an isolate and shift retained ranges into it."""
    text = opening + record.text.replace("\n", _PDI + "\n" + opening) + _PDI
    fragments = tuple((start + (shift := 1 + 2 * record.text.count("\n", 0, start)), end + shift, depth + 1)
                      for start, end, depth in record.fragments)
    return Source(text, fragments, record.controls)


class _VisualText(str):
    """Draw-ready text with the logical input and retained directions owned by this result."""

    __slots__ = ("record", "filename", "wrap_tail")

    def __new__(cls, visual, record, filename=None, wrap_tail=0):
        value = super().__new__(cls, visual)
        value.record = record
        value.filename = filename
        value.wrap_tail = wrap_tail
        return value

    def __getnewargs__(self):
        return str(self), self.record, self.filename, self.wrap_tail


def _capture(visual, logical, filename=None, *, fragments=(), controls=(), wrap_tail=0):
    return _VisualText(visual, Source(logical, tuple(fragments), tuple(controls)), filename, wrap_tail)


def source_record(visual):
    return visual.record if isinstance(visual, _VisualText) else None


def wrap_tail(visual):
    """Count unmarked source characters consumed past the end of a derived row's display slice."""
    return visual.wrap_tail if isinstance(visual, _VisualText) else 0


def join_sources(records, separator=""):
    """Compose marked source records, shifting each retained span by its source offset."""
    parts, fragments, controls = [], [], []
    offset = clean_offset = depth = 0
    clean_separator = len(strip_isolates(separator))
    for logical, spans, marks in records:
        parts.append(logical)
        first_break = logical.find("\n")
        fragments.extend((offset + start, offset + end, owner + (depth if first_break < 0 or start < first_break else 0))
                         for start, end, owner in spans)
        offset += len(logical) + len(separator)
        controls.extend((clean_offset + index, mark) for index, mark in marks)
        clean_offset += len(strip_isolates(logical)) + clean_separator
        if "\n" in separator:
            depth = 0
        else:
            last_line = logical.rsplit("\n", 1)[-1]
            if first_break >= 0:
                depth = 0
            for ch in _MARK_PATTERN.findall(last_line + separator):
                depth = depth + 1 if ch != _PDI else max(0, depth - 1)
    return Source(separator.join(parts), tuple(fragments), tuple(controls))


def _source(visual):
    record = source_record(visual)
    return record[0] if record is not None else None


def filename_span(visual):
    return visual.filename if isinstance(visual, _VisualText) else None


def cache_by_source(maxsize):
    """Cache layout by the glyph string and its caller-owned provenance."""
    def decorate(layout):
        @lru_cache(maxsize=maxsize)
        def cached(record, tail, value, *args, **kwargs):
            return layout(value, *args, **kwargs)

        @wraps(layout)
        def call(value, *args, **kwargs):
            if getattr(_PROBING, "depth", 0):
                return layout(value, *args, **kwargs)
            return cached(source_record(value), wrap_tail(value), value, *args, **kwargs)

        call.cache_clear = cached.cache_clear
        call.cache_info = cached.cache_info
        return call
    return decorate


def _recall(visual):
    """Look up marked reading order and split quotes, promoting a hit outside width probes."""
    if _SOURCES.get():
        return None   # A catalogue template or a raw field cannot inherit an equal string's layout.
    with _ISOLATED_LOCK:
        if getattr(_PROBING, "depth", 0):
            return _ISOLATED.get(visual)
        record = _ISOLATED.pop(visual, None)
        if record is not None:
            _ISOLATED[visual] = record
        return record


def _remember(visual, logical, fragments=(), *, replace=True):
    if getattr(_PROBING, "depth", 0):
        return
    with _ISOLATED_LOCK:
        record = _ISOLATED.pop(visual, None)
        _ISOLATED[visual] = (logical, tuple(fragments)) if replace or record is None else record
        while len(_ISOLATED) > _ISOLATED_LIMIT:   # Oldest first; past the limit there is always one.
            _ISOLATED.pop(next(iter(_ISOLATED), None), None)
