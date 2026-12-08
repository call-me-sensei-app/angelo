# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measured native font rows, resumable between rows for large review layouts."""

from typing import NamedTuple

import blf

from . import canvas_rtl, rtl_isolate, rtl_layout, rtl_text, text_layout


def iter_source_rows(logical, literals, width, size, font, scale, *, filename=None):
    """Wrap a caller-owned logical source at the font's actual raster size."""
    def measure(part):
        blf.size(font, size * scale)
        return blf.dimensions(font, part)[0] / scale

    preserve = filename.contains_cut if filename is not None else None
    if literals is None:
        yield from text_layout.ltr_row_slices(logical, measure, width, preserve_space=preserve)
        return
    yield from rtl_layout.owned_rows(logical, literals, measure, width, preserve_space=preserve)


def iter_wrap(value, width, size, font, ordered=True, scale=1.0):
    """Yield exact rows so large review layouts can pause between font calls.

    ``width`` and ``size`` are layout units; text drawn at ``size * scale`` and scaled back (``chat_view.text``) is
    measured the same way here (``chat_view.measure``), or a row that fits when wrapped would overflow when drawn.
    """
    if ordered and _needs_bidi(value):
        yield from ((row, 0) for row in _bidi_rows(value, width, size, font, scale))
    else:
        record = rtl_isolate.source_record(value) if ordered else None
        source = value if record is None else record.text
        for row, offset in _plain_rows(source, width, size, font, scale):
            if record is not None:
                controls = rtl_isolate.slice_controls(record.controls, record.text, offset, offset + len(row))
                fragments = rtl_text.literal_fragments(record.fragments, offset, len(row))
                row = rtl_isolate._capture(row, row, fragments=fragments, controls=controls)
            yield row, offset


def _needs_bidi(value):
    source = rtl_isolate._source(value)
    source = value if source is None else source
    return bool(rtl_isolate.wrap_tail(value)) or canvas_rtl.has_rtl(source) or rtl_text.strip_isolates(source) != source


@rtl_isolate.cache_by_source(maxsize=512)
def wrap(value, width, size, font, ordered, scale):
    return tuple(iter_wrap(value, width, size, font, ordered, scale))


@rtl_isolate.cache_by_source(maxsize=256)
def wrap_prefix(value, width, size, font, ordered, scale, limit):
    """Cached prefix of at most ``limit`` rows so steady streaming frames reuse pending-tray wraps."""
    from itertools import islice
    return tuple(islice(iter_wrap(value, width, size, font, ordered, scale), limit))


def _bidi_rows(value, width, size, font, scale, *, source_spans=False):
    def measure(part):
        blf.size(font, size * scale)
        return blf.dimensions(font, part)[0] / scale

    return rtl_text.iter_rows_to_visual(value, measure, width, source_spans=source_spans)


def _plain_rows(value, width, size, font, scale):
    def measure(part):
        return blf.dimensions(font, part)[0] / scale

    offset = 0
    for paragraph in value.split("\n"):
        remaining = paragraph
        if not remaining:
            yield "", offset
        while remaining:
            blf.size(font, size * scale)
            lo, hi = 1, min(64, len(remaining))
            while hi < len(remaining) and measure(remaining[:hi]) <= width:
                lo, hi = hi, min(len(remaining), hi * 2)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if measure(remaining[:mid]) <= width:
                    lo = mid
                else:
                    hi = mid - 1
            cut = text_layout.line_break(remaining, lo)  # Spaces, or any boundary in Chinese and Japanese.
            yield remaining[:cut], offset
            offset += cut
            remaining = remaining[cut:]
        offset += 1


class Row(NamedTuple):
    value: str
    offset: int
    logical: str
    spans: tuple | None
    prefix: str
    trailing_glyphs: str = ""
    suffix: str = ""             # The bidi row's logical text after the last selectable character.


def selectable(value, width, size, font, ordered=True, scale=1.0):
    """The same line breaks, carrying clipboard text, source separators and glyph edges."""
    record = rtl_isolate.source_record(value) if ordered else None
    rows = _selectable(value, width, size, font, ordered, scale, record)
    yield from _with_controls(rows, record) if record is not None and record.controls else rows


def _with_controls(rows, record):
    """Map the drawn glyphs back to the clipboard offsets, including zero-width source controls."""
    plain = rtl_text.strip_isolates(record.text)
    exact = rtl_isolate.clipboard_source(record)

    def boundary(index, *, end=False):
        return index + rtl_isolate.control_cut(record.controls, plain, index, end=end)

    previous = 0
    for row in rows:
        offset = row.offset
        first = boundary(offset)
        last = boundary(offset + len(row.logical), end=True)
        end = boundary(offset + len(row.logical) + len(row.suffix), end=True)
        spans = row.spans
        if spans is None:
            spans = ((a, b, a, b, False) for a, b in rtl_layout.clusters(row.value))
        edges = tuple((a, b, boundary(offset + start) - first,
                       boundary(offset + stop, end=True) - first, backward)
                      for a, b, start, stop, backward in spans)
        yield Row(row.value, first, exact[first:last], edges, exact[previous:first], row.trailing_glyphs,
                  exact[last:end])
        # A drag into the next row takes the intervening source through its prefix.
        previous = last


def _selectable(value, width, size, font, ordered, scale, record):
    if ordered and _needs_bidi(value):
        end, separator = 0, ""
        for visual, offset, logical, spans, suffix, trailing in _bidi_rows(value, width, size, font, scale, source_spans=True):
            if offset > end:
                separator += "\n" * (offset - end)
            yield Row(visual, offset, logical, spans, separator, trailing, suffix)
            separator, end = suffix, offset + len(logical) + len(suffix)
        return
    source = value if record is None else record.text
    end = 0
    for original, offset in _plain_rows(source, width, size, font, scale):
        shown = original.rstrip() if ordered else original
        yield Row(shown, offset, shown, None, source[end:offset], original[len(shown):])
        end = offset + len(shown)
