# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Words and sentences as the chat's wrapper (``text_layout.line_break``) breaks them: the widest unbreakable run, lines
that never break inside a word (a word too wide for any line is shortened with "…"), each word's span and where each
sentence ends. Split from ``text_layout`` for its size; ``text_layout`` still answers these names. No Blender."""

from itertools import chain

from . import rtl_text
from .text_layout import (_break_space, _label_breaks, _label_row, _line_edge, _tight_break, _trim_break_end,
                          _trim_break_start, cluster_ends)


def longest_word(text, measure):
    """The widest run of ``text`` no line may break inside (``two_lines``' breaks: a space, a ZERO WIDTH SPACE, after
    a hyphen; a Chinese or Japanese character is a run of its own), ``measure``-d: the least width that shows ``text``
    without breaking a word."""
    text, draw = _source(text)
    with rtl_text.probing():
        return max((measure(draw(start, end)) for offset, paragraph in _paragraphs(text)
                    for start, end in _runs(paragraph, offset)), default=0)


ELLIPSIS = "…"


def word_lines(text, measure, width):
    """``text`` as lines ``measure``-d at most ``width`` that break only where a line may (``two_lines``' breaks),
    never inside a word; a word wider than ``width`` on its own is shortened with "…" on its line (2.2.0: at
    Resolution Scale 4 "Anhängen" broke into "Anhäng|en"). Returns (lines, elided): ``elided`` says a word was
    shortened, so the caller shows the whole text where it is pointed at. Right-to-left text is broken in reading
    order and each line comes back in its visual form. A newline always starts a line."""
    text, draw = _source(text)
    lines, elided = [], False
    for offset, paragraph in _paragraphs(text):
        with rtl_text.probing():
            rows, shortened = _word_lines(paragraph, offset, draw, measure, width)
        lines.extend(draw(start, end, suffix, remember=True) for start, end, suffix in rows)
        elided |= shortened
    return lines, elided


def _source(text):
    """Reading-order source and a renderer for its slices, shared by fitting and drawing."""
    if (rtl_text.source_record(text) is None and not rtl_text.has_rtl(text)
            and rtl_text.strip_isolates(text) == text):
        return text, lambda start, end, suffix="", remember=False: (
            _trim_break_end(_trim_break_start(text[start:end])) + suffix)
    logical, literals = rtl_text.logical_for_cut(text)
    carried_at = {}

    def draw(start, end, suffix="", remember=False):
        if start not in carried_at:
            paragraph = logical.rfind("\n", 0, start) + 1
            carried_at[start] = rtl_text.open_isolates(logical[paragraph:start])
        return _label_row(logical[start:end], literals, start, carried=carried_at[start], suffix=suffix,
                          remember=remember)

    return logical, draw


def _paragraphs(text):
    offset = 0
    for paragraph in text.split("\n"):
        yield offset, paragraph
        offset += len(paragraph) + 1


def _runs(text, offset):
    """Source ranges between the label's legal breaks. Keep separators between ranges for joined rows."""
    start = 0
    for cut in chain(_label_breaks(text), (len(text),)):
        run = text[start:cut]
        word = _trim_break_start(run)
        end = _trim_break_end(word)
        if end:
            first = offset + cut - len(word)
            yield first, first + len(end)
        start = cut


def word_spans(text):
    """``(start, end)`` of each word of ``text`` as ``line_break`` wraps it (the chat's and composer's wrapper,
    ``canvas_wrap``): runs between its break opportunities, a space or a ZWSP (Thai), or a boundary beside a Chinese
    or Japanese character (``_tight_break``: an opening bracket stays with the word after it, a closing mark with the
    one before). A hyphen is no break there, so a hyphenated word is one word. 2.2.0 review C-S3: words split at
    spaces alone took a Thai phrase for one word, shortened where the wrapper wraps it at its ZWSP."""
    cluster_boundaries = range(1, len(text) + 1) if text.isascii() else set(cluster_ends(text))
    spans, start = [], 0
    for index, character in enumerate(text):
        if _break_space(character) and index + 1 in cluster_boundaries and _line_edge(text, index + 1):
            spans.append((start, index))
            start = index + 1
        elif index > start and _tight_break(text, index) and index in cluster_boundaries:
            spans.append((start, index))
            start = index
    spans.append((start, len(text)))
    return [(begin, end) for begin, end in spans if end > begin]


def _shortened(word, start, draw, measure, width):
    if measure(ELLIPSIS) > width:
        return start, start, ""
    ends = [0, *cluster_ends(word)]
    low, high = 0, len(ends) - 2
    while low < high:
        middle = (low + high + 1) // 2
        if measure(draw(start, start + ends[middle], ELLIPSIS)) <= width:
            low = middle
        else:
            high = middle - 1
    return start, start + ends[low], ELLIPSIS


def _word_lines(text, offset, draw, measure, width):
    lines, line, elided = [], None, False
    for start, end in _runs(text, offset):
        if line is not None:
            if measure(draw(line[0], end)) <= width:
                line = (line[0], end, "")
                continue
            lines.append(line)
            line = None
        if measure(draw(start, end)) <= width:
            line = (start, end, "")
        else:
            lines.append(_shortened(text[start - offset:end - offset], start, draw, measure, width))
            elided = True
    if line is not None:
        lines.append(line)
    return lines or [(offset, offset, "")], elided


_STOPS = ".!?\u061f\u0964"   # A sentence's end before a space, in the scripts Angelo ships (Latin, Arabic, Hindi).
_FULL_STOPS = "\u3002\uff01\uff1f"   # Full-width ends (Chinese, Japanese): the next sentence follows unspaced.


def sentence_ends(text):
    """Where each sentence of ``text`` (reading order) ends: after its terminator and any closing quotes or brackets,
    where a space or the end follows, or anywhere after a full-width terminator."""
    import unicodedata
    ends = []
    for index, char in enumerate(text):
        if char not in _STOPS and char not in _FULL_STOPS:
            continue
        end = index + 1
        while end < len(text) and (text[end] in "\"'" or unicodedata.category(text[end]) in ("Pe", "Pf")):
            end += 1
        if char in _FULL_STOPS or end == len(text) or text[end].isspace():
            ends.append(end)
    return ends
