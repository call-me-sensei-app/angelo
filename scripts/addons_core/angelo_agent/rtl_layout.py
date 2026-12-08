# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Visual placement of shaped RTL glyphs and source spans for wrapped transcript rows."""

from itertools import groupby

from . import rtl_text as rtl
from .rtl_isolate import (_LRI, _MARKS, _PDI, _RLI, _capture, _explicit, explicit_source, marked_index,
                          open_isolates, slice_controls, source_record, strip_isolates, wrap_tail)


def clusters(text):
    """Visit complete glyph clusters in logical order."""
    from .text_layout import cluster_ends

    start = 0
    for end in cluster_ends(text):
        yield start, end
        start = end


def reversed_clusters(text):
    """Visit complete glyph clusters in reverse order, keeping the order inside each."""
    return reversed(list(clusters(text)))


def _line_units(text, start, end):
    """Flatten one isolate level, keeping the source index and bounds of each child."""
    positions, flat, units = [], [], {}
    index = start
    while index < end:
        ch = text[index]
        if ch == _PDI:
            index += 1
            continue
        positions.append(index)
        if ch not in (_LRI, _RLI):
            flat.append(ch)
            index += 1
            continue
        opened, close = 1, index + 1
        while close < end and opened:
            opened += text[close] in (_LRI, _RLI)
            opened -= text[close] == _PDI
            close += 1
        inner = "L" if ch == _LRI else "R"
        units[len(flat)] = (inner, index + 1, close - 1 if not opened else close)
        flat.append(rtl._UNIT)
        index = close
    return "".join(flat), positions, units


def _line_classes(flat, positions, units, direction, ranges, *, fixed=None, cut_spans=None, depth=0):
    directions = {i: fixed[pos] for i, pos in enumerate(positions) if pos in fixed} if fixed else {}
    directions.update({i: unit[0] for i, unit in units.items()})
    protected = [] if cut_spans is not None else None
    classes = rtl._classify(flat, direction, directions, protected, ranges)
    if protected is not None:
        cut_spans.extend((positions[first], positions[last - 1] + 1, depth) for first, last in protected)
    return classes


def _runs(text, start, end, direction, *, fixed=None, cut_spans=None, depth=0, resolved=None):
    """Lay out isolates as atomic units, using paragraph classes when supplied."""
    flat, positions, units = _line_units(text, start, end)
    ranges = list(clusters(flat))
    if resolved is None:
        classes = _line_classes(flat, positions, units, direction, ranges,
                                fixed=fixed, cut_spans=cut_spans, depth=depth)
    else:
        classes = [resolved[index] for index in positions]
    runs = [(kind, list(items)) for kind, items in groupby(ranges, key=lambda span: classes[span[0]])]
    if direction == "R":
        runs.reverse()
    else:
        ordered, stretch = [], []
        for kind, run in runs + [("L", None)]:
            if kind != "L":
                stretch.append((kind, run))
            else:
                ordered.extend(reversed(stretch))
                stretch.clear()
                if run is not None:
                    ordered.append((kind, run))
        runs = ordered
    for kind, run in runs:
        backward = kind == "R"
        for first, last in reversed(run) if backward else run:
            if first in units:
                inner, first, last = units[first]
                yield from _runs(text, first, last, inner, fixed=fixed, cut_spans=cut_spans,
                                 depth=depth + 1, resolved=resolved)
            else:
                glyphs = flat[first:last]
                yield rtl._mirror(glyphs) if backward else glyphs, positions[first:last], backward


def visual(shaped, *, fixed=None, resolved=None):
    """Visual form of a shaped line that can contain explicit isolates."""
    return "".join(cluster for cluster, _, _ in _runs(shaped, 0, len(shaped), "R", fixed=fixed, resolved=resolved))


def collect(logical, spans, *, fixed=None):
    """Collect complete protections in the logical line at their owning isolate depth."""
    for _ in _runs(logical, 0, len(logical), "R", cut_spans=spans, fixed=fixed):
        pass


def _paragraph_classes(logical, fragments):
    """Resolve directions in paragraph context and index them by logical source character."""
    origins = []
    shaped, fixed = rtl._shape_for_layout(logical, fragments, origins=origins)
    resolved = [None] * len(logical)

    def assign(start, end, direction):
        flat, positions, units = _line_units(shaped, start, end)
        classes = _line_classes(flat, positions, units, direction, list(clusters(flat)), fixed=fixed)
        for index, kind in zip(positions, classes):
            first, last = origins[index]
            # A line break can separate the letters that shared a ligature in the paragraph.
            resolved[first:last] = [kind] * (last - first)
        for inner, first, last in units.values():
            assign(first, last, inner)

    assign(0, len(shaped), "R")
    return resolved


def _visible_spans(source, fragments):
    """The drawn glyph clusters and their logical edges, including Arabic ligatures."""
    logical = strip_isolates(source)
    if not rtl.has_rtl(source):
        shown = logical.rstrip()
        return shown, shown, None, logical[len(shown):]
    origins = []
    explicit = _explicit(source)
    shaped, fixed = rtl._shape_for_layout(explicit, fragments, origins=origins)
    # Shaping's input may include invisible controls. Count only clipboard characters.
    offsets = [0]
    for ch in explicit:
        offsets.append(offsets[-1] + (ch not in _MARKS))
    placed, glyphs, column = [], [], 0
    for cluster, indices, backward in _runs(shaped, 0, len(shaped), "R", fixed=fixed):
        before = min(origins[index][0] for index in indices)
        after = max(origins[index][1] for index in indices)
        end = column + len(cluster)
        placed.append((column, end, offsets[before], offsets[after], backward))
        glyphs.append(cluster)
        column = end
    visual = "".join(glyphs)
    value = visual.rstrip()
    return value, logical, tuple(span for span in placed if span[1] <= len(value)), visual[len(value):]


def _paragraphs(logical):
    offset = 0
    for paragraph in logical.split("\n"):
        yield paragraph, offset
        offset += len(paragraph) + 1


def _paragraph_rows(paragraph, offset, draw, measure, width, preserve_space):
    from .text_layout import cluster_cut, space_break

    remaining, carry = paragraph, ""
    if not strip_isolates(remaining):
        yield "", offset, "", ""
        return
    while remaining:
        prefix = carry + remaining
        lead = len(prefix) - len(prefix.lstrip(_MARKS))

        def cut_at(end):
            return cluster_cut(prefix, end, lead) - len(carry)

        def probe(end):
            return measure(draw(remaining[:cut_at(end)], offset, carry))

        low, high = lead + 1, min(lead + 64, len(prefix))
        while high < len(prefix) and probe(high) <= width:
            low, high = high, min(len(prefix), high * 2)
        while low < high:
            middle = (low + high + 1) // 2
            if probe(middle) <= width:
                low = middle
            else:
                high = middle - 1
        cut = cut_at(space_break(prefix, low, lead) if low < len(prefix) else low)
        kept = preserve_space is not None and preserve_space(offset + cut)
        if kept:
            cut = min(cut, cut_at(low))
        row, remaining = remaining[:cut], remaining[cut:]
        yield row if kept else row.rstrip(), offset, carry, row
        offset += cut
        carry = open_isolates(carry + row)
        if not strip_isolates(remaining):
            return


def source_rows(logical, spans, measure, width, *, preserve_space=None):
    """Yield display slices, offsets in the marked source, reopened isolates and consumed source."""
    def draw(row, offset, carry):
        return rtl.cut_visual(row, spans, offset, carried=carry, remember=False)

    for paragraph, start in _paragraphs(logical):
        yield from _paragraph_rows(paragraph, start, draw, measure, width, preserve_space)


def owned_rows(logical, spans, measure, width, *, preserve_space=None):
    """Wrap logical source with explicit isolates, preserving paragraph directions and marked offsets."""
    for paragraph, start in _paragraphs(logical):
        fragments = rtl.literal_fragments(spans, start, len(paragraph))
        resolved = _paragraph_classes(paragraph, fragments) if rtl.has_rtl(paragraph) else None

        def draw(row, offset, carry):
            if resolved is None:
                return strip_isolates(row)
            first = offset - start
            # Reopened isolates keep their explicit direction. Shape the row at its own joining boundaries.
            classes = ["L" if mark == _LRI else "R" for mark in carry] + resolved[first:first + len(row)]
            origins = []
            shaped = rtl.shape(carry + row, origins)
            return visual(shaped, resolved=[classes[origin] for origin, _ in origins])

        for row, offset, carry, _ in _paragraph_rows(paragraph, start, draw, measure, width, preserve_space):
            retained = rtl.literal_fragments(spans, offset, len(row), prefix=len(carry), split_only=True)
            source = explicit_source(carry + row, retained)
            # Visual glyphs alone cannot tell whether a lone mirrored mark was an opener or a closer.
            yield _capture(draw(row, offset, carry), source.text, fragments=source.fragments), offset


def rows(value, measure, width, *, source_spans=False):
    """Break in reading order. Reopened isolates do not count as clipboard characters."""
    logical, spans = rtl.logical_for_cut(value)
    record = source_record(value)
    owned = record is not None and not source_spans
    tail = wrap_tail(value)
    plain = strip_isolates(logical) if tail or (owned and record.controls) else ""
    # Width probes see only the display slice. Offsets and control ownership still use the full source.
    visible_end = marked_index(logical, len(plain) - tail) if tail else len(logical)
    wrap_end = visible_end
    if tail and visible_end:
        # Closers ahead of the consumed tail still enclose any authored padding inside the display slice.
        while wrap_end < len(logical) and logical[wrap_end] in _MARKS:
            wrap_end += 1
    source_end = offset = 0
    for shown, start, carry, consumed in source_rows(logical[:wrap_end], spans, measure, width):
        if tail and start + len(consumed) >= visible_end:
            # The final child row owns the original tail, including its isolate closures.
            consumed = logical[start:]
        if source_spans or owned:
            offset += len(strip_isolates(logical[source_end:start]))
            consumed_text = strip_isolates(consumed)
        if source_spans:
            fragments = rtl.literal_fragments(spans, start, len(shown), prefix=len(carry))
            visual, source, edges, trailing = _visible_spans(carry + shown, fragments)
            yield visual, offset, source, edges, consumed_text[len(source):], trailing
        else:
            visual = rtl.cut_visual(shown, spans, start, carried=carry)
            if owned:
                controls = slice_controls(record.controls, plain, offset, offset + len(consumed_text))
                retained = rtl.literal_fragments(spans, start, len(consumed), prefix=len(carry), split_only=True)
                row = explicit_source(carry + consumed, retained, controls)
                hidden = len(consumed_text) - len(strip_isolates(shown))
                visual = _capture(visual, row.text, fragments=row.fragments, controls=row.controls, wrap_tail=hidden)
            yield visual
        if source_spans or owned:
            offset += len(consumed_text)
            source_end = start + len(consumed)
