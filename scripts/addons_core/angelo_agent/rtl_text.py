# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Right-to-left text for Blender's left-to-right text engine (Arabic).

Blender 5.2 draws text left to right with one glyph per character: it does no
bidirectional reordering and no contextual shaping (its ``WITH_FRIBIDI`` and
``WITH_HARFBUZZ`` options are not used by any source file). Its own Arabic
catalogue is therefore stored *pre-shaped and in visual order* (joined
presentation forms, characters reversed), and so is Angelo's.

* ``to_visual(logical)`` turns typed or authored text into that visual form.
* ``to_logical(visual)`` reads back the source carried by a formatter result,
  or recovers reading order from historical visual bytes. The canvas needs it because a
  paragraph must be *wrapped in reading order* and only then put in visual
  order, row by row; wrapping a visual string would put the end of the
  sentence on the first row.
* ``is_visual`` tells pre-shaped catalogue text (presentation forms, U+FB50
  to U+FEFF) from raw Arabic (base letters, U+0600 to U+06FF).

This is a deliberately small subset of the Unicode bidirectional algorithm: a
right-to-left paragraph made of right-to-left runs and left-to-right runs
(Latin names, numbers, ``{placeholders}``, shortcuts), with neutral characters
between two runs of the same direction joining them and every other neutral
taking the paragraph direction. No ``bpy`` and no third-party packages.

A filled-in value (a path, a share, a file or model name) is laid out as one
unit, as Unicode's isolates are: ``isolate(value)`` wraps it in FIRST STRONG
ISOLATE ... POP DIRECTIONAL ISOLATE (U+2068 ... U+2069), and ``to_visual``
gives its neutral characters the value's own first strong direction, so
"\\\\server\\share" or "/srv/a/b.blend" keeps its leading and trailing marks
in place inside an Arabic sentence. To the sentence around it the unit is one
character of that direction; a value with no strong character is not isolated
(it is laid out as before). Explicit LEFT-TO-RIGHT and RIGHT-TO-LEFT ISOLATE
(U+2066, U+2067) are honoured too. No isolate mark ever reaches the drawn text.
The formatter result carries the reading order with its isolates. Wrapping
reopens a unit cut over two rows so it stays one unit on each. Isolate marks
and source capture are implemented in ``rtl_isolate``.
"""

import re
_unicodedata, _tables_built = None, False

from . import rtl_layout
from .format_tokens import spans as _format_spans
from .hidden_text import ZWJ
from .rtl_isolate import (_FSI, _LRI, _MARKS, _PDI, _RLI, _explicit, _recall, _remember, carry_isolates,  # noqa: F401
                          Source, clipboard_source, directed, explicit_source, join_sources, literal_source,
                          _capture, _source, is_path, isolate, isolate_left_to_right, isolated_tail, marked_index, open_isolates,
                          probing, source_record, strip_isolates)
from .rtl_resolve import LITERAL_QUOTES, _numbers_by_latin, _pair_brackets, _signs_by_latin, sign_start

# A format field stays whole, including a sign or unit written onto a brace field.
_UNIT_AFTER_END = " \t\n.,:;!?)]}»”\"'،؛…"
_MIRRORED = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{", "<": ">", ">": "<", "«": "»", "»": "«"}
_NUMBER_JOINERS = ".,:/×–-"  # Between digits they stay with the number: 3.5, 12:30, 1,000, 1920×1080, 1–240.
_UNITS = "%°‰"
_FORMS = {}  # base letter -> {"isolated"|"final"|"initial"|"medial": presentation form}
_BASE_OF = {}  # presentation form -> base letters
_JOINS_NEXT = set()  # dual-joining letters: connect to the following letter
_JOINS_PREV = set()  # dual- and right-joining letters: connect to the preceding letter
_LAM_ALEF = {}
_UNIT = "￼"  # Stands for one laid-out isolate while the text around it is classified (its class is fixed).
_CUT_SYNTAX = LITERAL_QUOTES + "{%"
# Tags, rooted paths, calls and truncated words have recognizable edges without a display marker.
_PATH_SEGMENT = r"[\w-]+(?:\.[\w-]+)*"
_LATIN_LITERAL = re.compile(
    r"(?<![\w/#])(?:#[0-9]*[A-Za-z]\w*\b"
    r"|(?:[A-Za-z]:[\\/]|~[\\/]|\.{0,2}/|\\\\)"
    rf"{_PATH_SEGMENT}(?:[\\/]{_PATH_SEGMENT})*[\\/]*"
    r"|\w+\([A-Za-z0-9_.,]*\)|[A-Za-z]\w*(?:-\w+)*-…)", re.ASCII)
_PRESENTATION = re.compile("[\ufb50-\ufdff\ufe70-\ufefc]")   # Arabic Presentation Forms-A and -B, nothing else.


def _placeholders(text, spans):
    """``(start, end)`` of each format field of ``text`` with the signs and unit written onto it (``sign_start``)."""
    found = []
    edges = frozenset(index for start, end, _ in spans for index in (start, end - 1))
    for start, end, kind in spans:
        if kind == "brace":
            if end < len(text) and text[end] in _UNITS and (end + 1 == len(text) or text[end + 1] in _UNIT_AFTER_END):
                end += 1
            start = sign_start(text, start, end, inside=edges, ellipsis_boundary=True)
        found.append((start, end))
    return found


def bound_fields(text):
    """``(start, end)`` of each brace field of the reading-order ``text`` that has a sign or unit written onto it
    ("−{count}", "{degrees}°"): ``ui_text`` fills it as one left-to-right unit, the layout the template was built with."""
    spans = _format_spans(text)
    return [(start, end) for (start, end), (first, last, kind) in zip(_placeholders(text, spans), spans)
            if kind == "brace" and (start, end) != (first, last)]


def _ud():
    global _unicodedata
    if _unicodedata is None:
        import unicodedata as _mod; _unicodedata = _mod
    return _unicodedata

def _build_tables():
    global _tables_built
    if _tables_built: return
    ud = _ud()
    for code in list(range(0xFB50, 0xFDFF)) + list(range(0xFE70, 0xFEFD)):
        decomposition = ud.decomposition(chr(code))
        if not decomposition.startswith("<"):
            continue
        tag, _, rest = decomposition.partition("> ")
        tag = tag[1:]
        bases = "".join(chr(int(part, 16)) for part in rest.split())
        if tag not in ("isolated", "final", "initial", "medial"):
            continue
        _BASE_OF[chr(code)] = bases
        if len(bases) == 1:
            _FORMS.setdefault(bases, {}).setdefault(tag, chr(code))
        elif bases[0] == "ل" and bases[1] in "آأإا":
            _LAM_ALEF.setdefault(bases[1], {})[tag] = chr(code)
    for base, forms in _FORMS.items():
        if "initial" in forms and "medial" in forms:
            _JOINS_NEXT.add(base)
            _JOINS_PREV.add(base)
        elif "final" in forms:
            _JOINS_PREV.add(base)
    # Tatweel (kashida) and ZWJ cause joining on both sides and have no presentation forms. Blender's own catalogue,
    # shaped with fribidi, also leaves the standalone hamza (U+0621) unshaped.
    _JOINS_NEXT.update(("\u0640", ZWJ))
    _JOINS_PREV.update(("\u0640", ZWJ))
    _FORMS.pop("\u0621", None)
    _tables_built = True


def is_visual(text):
    """True when ``text`` holds pre-shaped Arabic presentation forms (U+FB50-U+FDFF, U+FE70-U+FEFC).

    Only those blocks: variation selectors ("❤️"), vertical, half-mark, compatibility and small forms and the byte
    order mark (U+FE00-U+FE6F, U+FEFF) sit between them and are not Arabic.
    """
    return bool(text) and not text.isascii() and _PRESENTATION.search(text) is not None


def has_rtl(text):
    """True when ``text`` has right-to-left letters, raw or pre-shaped."""
    return bool(text) and not text.isascii() and any(_ud().bidirectional(ch) in ("R", "AL") for ch in text)

def _transparent(ch):
    # Unicode nonspacing and enclosing marks are transparent to joining. Format controls keep their boundary behavior.
    return _ud().category(ch) in ("Mn", "Me")

def shape(text, origins=None):
    """Shape in logical order, optionally recording the source span of each emitted glyph."""
    if not _tables_built: _build_tables()
    out, count, skip = [], len(text), set()
    for index, ch in enumerate(text):
        if index in skip:
            continue
        if origins is not None:
            origins.append((index, index + 1))
        if ch not in _FORMS or ch in _BASE_OF:
            out.append(ch)
            continue
        previous = next((text[i] for i in range(index - 1, -1, -1) if not _transparent(text[i])), "")
        after = next((i for i in range(index + 1, count) if not _transparent(text[i])), None)
        following = text[after] if after is not None else ""
        joined_before = previous in _JOINS_NEXT
        if ch == "ل" and following in _LAM_ALEF:  # Lam + alef is one ligature glyph.
            out.append(_LAM_ALEF[following]["final" if joined_before else "isolated"])
            # The alef is in the ligature; a vowel mark between them ("اتصالًا") stays after it, on the glyph.
            alef = after   # The letter after it is the alef (following is in _LAM_ALEF).
            skip.add(alef)
            if origins is not None:
                origins[-1] = (index, alef + 1)
            continue
        joined_after = ch in _JOINS_NEXT and following in _JOINS_PREV
        forms = _FORMS[ch]
        if joined_before and joined_after and "medial" in forms:
            form = "medial"
        elif joined_before and "final" in forms:
            form = "final"
        elif joined_after and "initial" in forms:
            form = "initial"
        else:
            form = "isolated"
        out.append(forms.get(form) or forms.get("isolated") or ch)
    return "".join(out)


def unshape(text):
    """Inverse of ``shape``: presentation forms back to base letters.

    Marks after a lam-alef ligature belong to the lam (``shape`` keeps them there), so they go back
    between the two letters. Text that put a mark after the alef ("ـلاً") comes back as "ـلًا", the same
    word drawn the same way.
    """
    if not _tables_built: _build_tables()
    out, index, count = [], 0, len(text)
    while index < count:
        ch = text[index]
        base = _BASE_OF.get(ch, ch)
        if len(base) == 2 and base[0] == "ل":
            end = index + 1
            while end < count and _transparent(text[end]):
                end += 1
            out.append(base[0] + text[index + 1:end] + base[1])
            index = end
            continue
        if ch != "﻿":
            out.append(base)
        index += 1
    return "".join(out)


def _classify(text, paragraph="R", fixed=None, cut_spans=None, clusters=None):
    """Per-character direction class: ``R`` right-to-left, ``L`` left-to-right, ``D`` a number.

    ``paragraph`` is the direction neutrals take at the ends and between runs of different directions; ``fixed``
    maps positions to a class decided beforehand (a laid-out isolate, ``_UNIT``). Collect complete fields and
    quote pairs in ``cut_spans`` when a caller will wrap or elide the line.
    """
    classes, protected = [None] * len(text), set()
    for position, direction in (fixed or {}).items():
        classes[position] = direction
        protected.add(position)
    for start, end in _placeholders(text, _format_spans(text)):
        if _UNIT in text[start:end]:
            continue   # A field cannot cross from the surrounding text into an isolate.
        if cut_spans is not None:
            cut_spans.append((start, end))
        for position in range(start, end):
            if position not in protected:
                classes[position] = "L"
                protected.add(position)
    for position, ch in enumerate(text):
        if classes[position] is not None:
            continue
        bidi = _ud().bidirectional(ch)
        if bidi in ("R", "AL"):
            classes[position] = "R"
        elif bidi == "L":
            classes[position] = "L"
        elif bidi in ("EN", "AN"):
            classes[position] = "D"
        else:
            classes[position] = "N"
    for match in _LATIN_LITERAL.finditer(text):
        start, end = match.span()
        if not protected.intersection(range(start, end)):
            classes[start:end] = ["L"] * (end - start)
    for position, ch in enumerate(text):  # Numbers keep their separators and signs.
        if (classes[position] == "N" and ch in _NUMBER_JOINERS and 0 < position < len(text) - 1
                and text[position - 1].isdigit() and text[position + 1].isdigit()):
            classes[position] = "D"
        elif classes[position] == "N" and ch in "%+-" and position + 1 < len(text) and text[position + 1].isdigit() \
                and (position == 0 or classes[position - 1] != "R" or ch != "-"):
            classes[position] = "D" if ch != "-" else "N"
        elif classes[position] == "N" and ch in _UNITS and position and text[position - 1].isdigit():
            classes[position] = "D"
    edges = rtl_layout.clusters(text) if clusters is None else clusters
    joined = [(start, end, next((i for i in range(start, end) if i in protected), start))
              for start, end in edges if end - start > 1]
    # A protected field keeps its class. Else the base owns the cluster's marks and joiners.
    for start, end, owner in joined:
        classes[start:end] = [classes[owner]] * (end - start)
    _signs_by_latin(text, classes)
    _numbers_by_latin(classes)
    _pair_brackets(text, classes, protected, cut_spans)
    for start, end, owner in joined:
        classes[start:end] = [classes[owner]] * (end - start)
    resolved, count = list(classes), len(text)
    position = 0
    while position < count:
        if resolved[position] != "N":
            position += 1
            continue
        end = position
        while end < count and resolved[end] == "N":
            end += 1
        # A number counts as right to left for the neutrals around it (as in the Unicode algorithm, N1).
        before = ("R" if resolved[position - 1] == "D" else resolved[position - 1]) if position else paragraph
        after = ("R" if resolved[end] == "D" else resolved[end]) if end < count else paragraph
        direction = before if before == after else paragraph
        for index in range(position, end):
            resolved[index] = direction
        position = end
    return resolved


def _runs(text, classes):
    runs, start = [], 0
    for position in range(1, len(text) + 1):
        if position == len(text) or classes[position] != classes[start]:
            runs.append((classes[start], text[start:position]))
            start = position
    return runs


def _mirror(text):
    return "".join(_MIRRORED.get(ch, ch) for ch in text)


def _reverse(run):
    """A right-to-left run in the other order, with clusters intact for visual readback.

    Blender draws a combining mark over the glyph before it, so a vowel mark or shadda must follow its
    letter in visual order too (as fribidi's REORDER_NSM stores Blender's own catalogue).
    """
    return "".join(run[start:end] for start, end in rtl_layout.reversed_clusters(run))


def to_visual(logical):
    """Reading-order text to Blender's visual form, carrying the supplied source."""
    visual = _to_visual(logical, True)
    return logical if visual is logical else _capture(visual, logical)


def literal(value, *, path=False):
    """Draw freshly authored text while keeping its exact source, including literal bidi controls."""
    source = literal_source(value)
    if path or has_rtl(source.text):
        source = directed(source, _LRI if path else _FSI)
    return display_visual(*source, own=True)


def display_visual(logical, fragments=(), controls=(), *, remember=True, retained=None, own=False):
    """Draw a derived form with its own source and directions for subsequent cuts."""
    if fragments and retained is None:
        logical, fragments, controls = explicit_source(logical, fragments, controls)
    visual = _to_visual(logical, remember, fragments, retained=retained, preserve_source=True)
    if own or (remember and (visual is not logical or fragments or controls)):
        return _capture(visual, logical, fragments=fragments if retained is None else retained, controls=controls)
    return visual


def _to_visual(logical, remember, fragments=(), *, retained=None, preserve_source=False):
    """``to_visual``; ``remember=False`` for a form only measured, never drawn or read back (a wrapping probe)."""
    if not has_rtl(logical) and not any(ch in logical for ch in "٠١"):
        return strip_isolates(logical)
    if retained is None:
        retained = fragments
    lines, offset = [], 0
    for line in logical.split("\n"):
        previous, offset = offset, offset + len(line) + 1
        if not has_rtl(line):
            lines.append(strip_isolates(line))
            continue
        explicit = _explicit(line)   # Unchanged without isolate marks; an isolate with no strong letter is unwrapped.
        fragments_here = [(start - previous, end - previous, depth) for start, end, depth in fragments
                          if previous <= start < end < offset]
        shaped, fixed = _shape_for_layout(explicit, fragments_here)
        visual = rtl_layout.visual(shaped, fixed=fixed)
        if remember:
            retained_here = [(start - previous, end - previous, depth) for start, end, depth in retained
                             if previous <= start < end < offset]
            if retained_here or any(mark in explicit for mark in _MARKS):
                _remember(visual, explicit, retained_here, replace=not preserve_source)
            elif preserve_source:
                _recall(visual)
        lines.append(visual)
    return "\n".join(lines)


def _shape_for_layout(line, fragments, *, origins=None):
    """Map retained source fragments to glyph indices at their owning isolate depth."""
    if not fragments:
        return shape(line, origins), None
    if origins is None:
        origins = []
    shaped = shape(line, origins)
    return shaped, _fixed_fragments(shaped, (first for first, _ in origins), fragments)


def _fixed_fragments(line, origins, fragments):
    fixed, depth = {}, 0
    by_depth = {}
    for start, end, owner in fragments:
        by_depth.setdefault(owner, []).append((start, end))
    for spans in by_depth.values():
        spans.sort()
    next_span = dict.fromkeys(by_depth, 0)
    for index, (glyph, first) in enumerate(zip(line, origins)):
        if glyph in (_LRI, _RLI):
            depth += 1
        elif glyph == _PDI:
            depth -= 1
        elif depth in by_depth:
            spans, cursor = by_depth[depth], next_span[depth]
            while cursor < len(spans) and spans[cursor][1] <= first:
                cursor += 1
            next_span[depth] = cursor
            if cursor < len(spans) and spans[cursor][0] <= first:
                fixed[index] = "L"
    return fixed


def to_logical(visual, isolates=False):
    """Read back visual text. ``isolates=True`` keeps explicit isolate marks for re-layout.

    A formatter result carries its source. Plain historical glyphs use the same deterministic
    inverse for every caller. It attaches a trailing ZWJ to its glyph cluster, puts a lam-alef's
    following marks between lam and alef, and infers bidirectional runs from the bytes. Original
    isolate boundaries, ambiguous neutral placement and some older ZWJ orders require the source.
    """
    record = source_record(visual)
    if record is not None:
        return explicit_source(record.text).text if isolates else clipboard_source(record)
    return "\n".join(map(_read_visual_line, visual.split("\n")))


def join_lines(*values, separator="\n"):
    """Append independently drawn lines while keeping any formatter-owned source."""
    visual = separator.join(values)
    records = [source_record(value) for value in values]
    if not any(record is not None for record in records):
        return visual
    source = join_sources((record if record is not None else Source(reading_source(value))
                           for value, record in zip(values, records)), separator)
    return _capture(visual, source.text, fragments=source.fragments, controls=source.controls)


def reading_source(value):
    """Read plain historical paragraphs by glyph bytes, leaving raw paragraphs in place."""
    return "\n".join(_read_visual_line(line) if is_visual(line) else line for line in value.split("\n"))


def inline_source(value):
    """A visual piece as a self-contained marked source record for inline composition."""
    record = source_record(value)
    return explicit_source(*record) if record is not None else Source(reading_source(value))


def _read_visual_line(line):
    if not has_rtl(line):
        return line
    runs = _runs(line, _classify(line))
    return unshape("".join(_mirror(_reverse(run)) if direction == "R" else run
                           for direction, run in reversed(runs)))


class CutSpans(list):
    """Source triples with the retained fragments of a previously cut visual row."""

    def __init__(self):
        super().__init__()
        self.retained = []


def logical_for_cut(value):
    """Resolve each paragraph's logical source and collect protections at their isolate depths."""
    record = source_record(value)
    source, fragments, _ = record if record is not None else Source(value)
    if fragments:
        source, fragments, _ = explicit_source(source, fragments)
    lines, cut_spans, offset, source_offset = [], CutSpans(), 0, 0
    for paragraph in source.split("\n"):
        line = _read_visual_line(paragraph) if record is None and is_visual(paragraph) else _explicit(paragraph)
        retained = [(start - source_offset, end - source_offset, depth) for start, end, depth in fragments
                    if source_offset <= start < end <= source_offset + len(paragraph)]
        lines.append(line)
        spans = list(retained)
        cut_spans.retained.extend((offset + start, offset + end, depth) for start, end, depth in retained)
        if any(ch in line for ch in _CUT_SYNTAX) and has_rtl(line):
            fixed = _fixed_fragments(line, range(len(line)), retained) if retained else None
            rtl_layout.collect(line, spans, fixed=fixed)
        cut_spans.extend((offset + start, offset + end, depth) for start, end, depth in spans)
        offset += len(line) + 1
        source_offset += len(paragraph) + 1
    return "\n".join(lines), cut_spans


def literal_fragments(spans, offset, length, suffix=0, prefix=0, *, split_only=False):
    """Clip source triples into one slice, after any reopened isolates."""
    stop = offset + length
    retained = set(getattr(spans, "retained", ())) if split_only else ()
    return [(prefix + max(start, offset) - offset,
             prefix + (end - offset if end <= stop else length + suffix), depth)
            for start, end, depth in spans if length and start < stop and end > offset
            and (not split_only or start < offset or end > stop or (start, end, depth) in retained)]


def cut_visual(text, cut_spans, offset=0, *, carried="", suffix="", remember=True, own=False):
    """Lay out a slice with its protected edges. ``own`` carries source even for a measurement probe."""
    fragments = literal_fragments(cut_spans, offset, len(text), len(suffix), len(carried))
    # Complete ranges affect glyph edges. Only split ranges need to travel with the derived row.
    retained = (literal_fragments(cut_spans, offset, len(text), len(suffix), len(carried), split_only=True)
                if (remember or own) and fragments else ())
    return display_visual(carried + text + suffix, fragments, remember=remember, retained=retained, own=own)


def rows_to_visual(value, measure, width):
    """Wrap ``value`` (raw or pre-shaped) in reading order within ``width``; rows come back visual.

    ``measure(text)`` is the width of drawn (visual) text. Returns a list of rows.
    """
    return list(iter_rows_to_visual(value, measure, width))


def iter_rows_to_visual(value, measure, width, *, source_spans=False):
    """Yield visual rows, optionally with source offsets, logical text and glyph edges."""
    yield from rtl_layout.rows(value, measure, width, source_spans=source_spans)
