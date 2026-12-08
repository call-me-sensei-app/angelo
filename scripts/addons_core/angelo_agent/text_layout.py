# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Line breaking for translated text, on canvases and in Blender's native labels. No ``bpy``.

English breaks at spaces. Chinese and Japanese are written without them: a line
may end between any two characters, but not before closing punctuation (。、」)
or after opening punctuation (「（), so breaking at the last space would push a
whole sentence onto the next line after a lone Latin word ("Blender"). A line
never starts with a combining mark (Thai vowels and tone marks, Devanagari
vowel signs), which belongs to the character before it. Korean and every other
script with spaces break at spaces. Thai writes words without spaces and Blender
has no dictionary to find them, so the Thai catalogue marks word boundaries with
ZERO WIDTH SPACE (U+200B, drawn as nothing by every bundled font), and a line may
break after one as after a space. Right-to-left text is wrapped in reading order
by ``rtl_text.rows_to_visual``.
"""

import unicodedata

from . import rtl_text
from .hidden_text import ZWJ, ZWNJ, _emoji

_NO_START = set("、。，．・：；？！）〕］｝〉》」』】〙〗ー…‥々ゝゞヽヾぁぃぅぇぉっゃゅょァィゥェォッャュョ%,.:;!?)]}")
_NO_END = set("（〔［｛〈《「『【〘〖([{")
BREAK = "\u200b"  # ZERO WIDTH SPACE: an invisible break opportunity between Thai words.
_CLUSTER_BOUNDARIES = rtl_text._MARKS + rtl_text._UNIT + BREAK


def _tight(character):
    """Characters of scripts written without spaces between words (CJK ideographs, kana, full-width forms)."""
    code = ord(character)
    return (0x3000 <= code <= 0x30FF or 0x3400 <= code <= 0x4DBF or 0x4E00 <= code <= 0x9FFF
            or 0xF900 <= code <= 0xFAFF or 0xFF00 <= code <= 0xFFEF or 0x20000 <= code <= 0x2FA1F)


def breaks_anywhere(character):
    """May a line break on either side of ``character``? Chinese and Japanese characters (no word spaces)."""
    return _tight(character)


def _mark(character):
    return unicodedata.category(character) in ("Mn", "Mc", "Me")


def _tight_break(text, index):
    """May a line break before ``text[index]`` by Chinese and Japanese rules: a tight character on either side, no
    closing mark starting the line, no opening one ending it, never before a combining mark."""
    return (_tight(text[index - 1]) or _tight(text[index])) and _line_edge(text, index)


def _line_edge(text, cut):
    if cut == len(text):
        return True
    # Separators and isolate marks do not get between punctuation and its text at a line edge.
    left, right = _separator_start(text, cut) - 1, cut
    while right < len(text) and _edge_separator(text[right]) and not _joins_cluster(text, right + 1):
        right += 1
    before, after = text[left] if left >= 0 else " ", text[right] if right < len(text) else " "
    return (after not in _NO_START and before not in _NO_END
            and (after.isascii() or unicodedata.category(after) not in ("Mn", "Mc", "Me", "Pe"))
            and (before.isascii() or unicodedata.category(before) != "Ps"))


def _break_space(character):
    return (character in (" ", BREAK)
            or (character.isspace() and unicodedata.category(character) == "Zs"
                and not unicodedata.decomposition(character).startswith("<noBreak>")))


def _edge_separator(character):
    return _break_space(character) or character in rtl_text._MARKS


def _separator_start(text, cut):
    while cut and _edge_separator(text[cut - 1]):
        cut -= 1
    return cut


def space_break(text, cut, first=0):
    """Prefer the last breakable space, including the separator the bidi wrapper can trim after the fit."""
    return _space_cut(text, min(cut + 1, len(text)), first) or cut


def _space_cut(text, cut, first=0):
    """A break after a space at or before the fit, or 0 when no such boundary exists."""
    if text.isascii():
        space = text.rfind(" ", first + 1, cut)
        while space >= 0:
            if _line_edge(text, space + 1):
                return space + 1
            space = text.rfind(" ", first + 1, _separator_start(text, space + 1))
        return 0
    while cut > first + 1:
        if _break_space(text[cut - 1]):
            if _line_edge(text, cut) and not _joins_cluster(text, cut):
                return cut
            cut = _separator_start(text, cut)
        else:
            cut -= 1
    return 0


def line_break(text, fits):
    """Source offset after a line whose measured prefix ends at ``fits``.

    Soft separators just beyond the fit are consumed with the row's trailing whitespace. Otherwise prefer a legal
    break within the fit. If no complete grapheme fits, keep the first one whole to advance.
    """
    cut = max(0, min(fits, len(text)))
    if cut == 0 or cut == len(text):
        return cut
    # The run belongs to this row's source without taking any of its drawn width.
    if _break_space(text[cut]) and cluster_cut(text, cut, keep_first=False) == cut:
        end = cut
        while end < len(text) and _break_space(text[end]) and not _joins_cluster(text, end + 1):
            end += 1
        if end > cut and _line_edge(text, end):
            return end
    space = _space_cut(text, cut)
    tight = next((index for index in range(cut, space, -1)
                  if _tight_break(text, index) and cluster_cut(text, index, keep_first=False) == index), 0)
    return _fit_boundary(text, tight or space or cut)


def _fit_boundary(text, cut):
    """Prefer a punctuation-safe cut within the fit, then the last complete grapheme there."""
    boundary = cluster_cut(text, cut, keep_first=False)
    safe = boundary
    while safe and not _line_edge(text, safe):
        safe = cluster_cut(text, max(0, _separator_start(text, safe) - 1), keep_first=False)
    return safe or boundary or cluster_cut(text, cut)


def two_lines(text, measure, width):
    """A short label (a menu tile's title) as one line, or as two balanced lines, each ``measure``-d at most ``width``;
    None when it cannot be two lines without cutting a word, so the caller gives it more room, never an ellipsis.

    A line breaks at a space, after a hyphen or at a ZERO WIDTH SPACE. Unmarked Chinese and Japanese titles
    may also break between characters (never before closing punctuation, ー or small kana, never
    after opening punctuation); a title that marks its word boundaries (U+200B) breaks only there, so
    "ライブ​ブラウザー​プレビュー" never splits inside "ブラウザー". Of the breaks that fit, the one with the
    shorter longer line wins."""
    trimmed = _trim_break_end(_trim_break_start(text))
    record = rtl_text.source_record(text)
    owned = record is not None
    marked = rtl_text.strip_isolates(text) != text
    if not owned:
        text = trimmed
    rtl = rtl_text.has_rtl(text)
    convert = not owned and (marked or (rtl and not rtl_text.is_visual(text)))
    layout = None
    with rtl_text.probing():
        whole = rtl_text.cut_visual(text, (), remember=False, own=True) if convert else text
        source = record[0] if owned else text
        if (owned or marked) and _label_padding(source):
            logical, literals = rtl_text.logical_for_cut(text)
            layout = _trim_label(logical, literals)
            whole = rtl_text.cut_visual(*layout, remember=False, own=True)
        fits = measure(whole) <= width
        if not fits:
            if not (rtl or marked or owned):
                return _balanced(text, measure, width)
            logical, literals = rtl_text.logical_for_cut(text) if layout is None else layout

            def draw(first, second, *, remember=False):
                return [_label_row(first, literals, remember=remember),
                        _label_row(second, literals, len(first), carried=rtl_text.open_isolates(first),
                                   remember=remember)]

            lines = _balanced(logical, measure, width, draw=draw)
    if fits:
        if layout is not None:
            return [rtl_text.cut_visual(*layout)]
        if convert:
            return [rtl_text.cut_visual(text, ())]
        if rtl:
            rtl_text._recall(whole)
        return [text]
    return draw(*lines, remember=True) if lines else None


def _balanced(text, measure, width, draw=None):
    """``two_lines``' choice of break, on reading-order text that does not fit one line."""
    best = None
    for cut in _label_breaks(text):
        first, second = text[:cut], text[cut:]
        if draw is None:
            first, second = _trim_break_end(first), _trim_break_start(second)
        shown = draw(first, second) if draw else (first, second)
        if all(shown):
            widest = max(map(measure, shown))
            if widest <= width and (best is None or widest < best[0]):
                best = (widest, [first, second])
    return best[1] if best else None


def _label_breaks(text):
    """Breaks shared by balanced and greedy labels, in reading order."""
    marked = BREAK in text
    tight = not marked and not text.isascii()
    for cut in range(1, len(text)):
        before, after = text[cut - 1], text[cut]
        if _break_space(before) and _break_space(after) and not _joins_cluster(text, cut + 1):
            continue   # One candidate at the end of a separator run is enough for the label's trimmed rows.
        hyphen = not marked and before == "-" and cut > 1 and after != "-" and not _break_space(after)
        if (_break_space(before) or hyphen or tight and (_tight(before) or _tight(after))) and _line_edge(text, cut):
            if cluster_cut(text, cut, keep_first=False) == cut:
                yield cut


def _label_padding(text):
    """Find breakable edge padding, looking through invisible isolate marks."""
    padding = set()
    for indices, leading in ((range(len(text)), True), (range(len(text) - 1, -1, -1), False)):
        for index in indices:
            ch = text[index]
            if ch in rtl_text._MARKS:
                continue
            if not _break_space(ch) or (leading and _joins_cluster(text, index + 1)):
                break
            padding.add(index)
    return padding


def _trim_label(text, literals, padding=None):
    """Remove edge padding and map protected ranges through the source edits."""
    if padding is None:
        padding = _label_padding(text)
    if not padding:
        return text, literals
    parts, edges = [], [0]
    for index, ch in enumerate(text):
        if index not in padding:
            parts.append(ch)
        edges.append(len(parts))
    spans = rtl_text.CutSpans()
    for ranges, target in ((literals, spans), (literals.retained, spans.retained)):
        target.extend((edges[start], edges[end], depth) for start, end, depth in ranges
                      if edges[start] < edges[end])
    return "".join(parts), spans


def _label_row(text, literals, offset=0, *, carried="", suffix="", remember):
    padding = _label_padding(text)
    if padding:
        spans = rtl_text.CutSpans()
        spans.extend(rtl_text.literal_fragments(literals, offset, len(text)))
        spans.retained = rtl_text.literal_fragments(literals, offset, len(text), split_only=True)
        text, literals = _trim_label(text, spans, padding)
        offset = 0
    # Probe slices are already visual, even with no Arabic presentation forms to identify them.
    return rtl_text.cut_visual(text, literals, offset, carried=carried, suffix=suffix, remember=remember,
                               own=not remember)


def _trim_break_start(text):
    start = 0
    while start < len(text) and _break_space(text[start]) and not _joins_cluster(text, start + 1):
        start += 1
    return text[start:]


def _trim_break_end(text):
    end = len(text)
    while end and _break_space(text[end - 1]):
        end -= 1
    return text[:end]


def _joins_cluster(text, index):
    if index >= len(text):
        return False
    before, after = text[index - 1], text[index]
    if before.isascii() and after.isascii():
        return before == "\r" and after == "\n"
    if _cluster_boundary(before) or _cluster_boundary(after):
        return False
    # GB9/9a: a mark or joiner stays with the preceding base, including a space.
    # Only a pictographic sequence or a conjunct continues past ZWJ.
    return (
        _mark(after) or after in (ZWJ, ZWNJ) or _emoji_modifier(after)
        or ("\u1100" <= before <= "\ud7fb" and _joins_hangul(before, after))
        or ((before == ZWJ or _mark(before)) and _joins_virama(text, index))
        or (before == ZWJ and _joins_emoji(text, index)))


def _cluster_boundary(character):
    return (character in _CLUSTER_BOUNDARIES
            or (character not in (ZWJ, ZWNJ) and unicodedata.category(character) in ("Cc", "Cf", "Zl", "Zp")))


def _emoji_modifier(character):
    return 0x1F3FB <= ord(character) <= 0x1F3FF


def _pictograph(character):
    # Use the project's existing pictographic approximation. Flags and modifiers are separate classes.
    return _emoji(character) and not (character == rtl_text._UNIT or _regional(character) or _emoji_modifier(character))


def _joins_emoji(text, index):
    if not _pictograph(text[index]):
        return False
    previous = index - 2
    while previous >= 0 and (_mark(text[previous]) or _emoji_modifier(text[previous])):
        previous -= 1
    return previous >= 0 and _pictograph(text[previous])


def _joins_virama(text, index):
    """Keep virama conjuncts together using Python's bundled Unicode data.

    This is a conservative cut rule for scripts with canonical Virama (CCC 9), not an Indic shaping engine.
    A linker must follow a letter, can carry marks or ZWJ, and joins only to another Lo letter. ZWNJ stops it.
    """
    if unicodedata.category(text[index]) != "Lo":
        return False
    linked = False
    index -= 1
    while index >= 0 and (_mark(text[index]) or text[index] == ZWJ):
        linked |= unicodedata.combining(text[index]) == 9
        index -= 1
    return linked and index >= 0 and unicodedata.category(text[index]) == "Lo"


def _hangul_class(code):
    if 0x1100 <= code <= 0x115F or 0xA960 <= code <= 0xA97C:
        return "L"
    if 0x1160 <= code <= 0x11A7 or 0xD7B0 <= code <= 0xD7C6:
        return "V"
    if 0x11A8 <= code <= 0x11FF or 0xD7CB <= code <= 0xD7FB:
        return "T"
    if 0xAC00 <= code <= 0xD7A3:
        return "LVT" if (code - 0xAC00) % 28 else "LV"
    return ""


_HANGUL_FOLLOWS = {"L": {"L", "V", "LV", "LVT"}, "LV": {"V", "T"}, "V": {"V", "T"},
                   "LVT": {"T"}, "T": {"T"}}


def _joins_hangul(before, after):
    """Join conjoining jamo and syllables according to the Hangul grapheme rules (GB6–GB8)."""
    following = _HANGUL_FOLLOWS.get(_hangul_class(ord(before)))
    return following is not None and _hangul_class(ord(after)) in following


def _regional(character):
    return 0x1F1E6 <= ord(character) <= 0x1F1FF


def _cluster_end(text, start):
    end = start + 1
    if end < len(text) and _regional(text[start]) and _regional(text[end]):
        end += 1
    while _joins_cluster(text, end):
        end += 1
    return end


def cluster_ends(text):
    """Boundaries for combining marks, joined emoji, flags and Hangul syllables that move as units."""
    if text.isascii() and "\r\n" not in text:
        yield from range(1, len(text) + 1)
        return
    end = 0
    while end < len(text):
        end = _cluster_end(text, end)
        yield end


def cluster_cut(text, cut, first=0, *, keep_first=True):
    """Snap a cut back to a cluster boundary. Wrapping can keep one whole cluster to advance."""
    if cut <= first:
        return cut
    while cut > first and _joins_cluster(text, cut):
        cut -= 1
    if first < cut < len(text) and _regional(text[cut - 1]) and _regional(text[cut]):
        start = cut - 1
        while start > first and _regional(text[start - 1]):
            start -= 1
        cut -= (cut - start) % 2
    if cut == first and keep_first:
        return _cluster_end(text, first)
    return cut


def ltr_row_slices(value, measure, width, *, preserve_space=None):
    """Yield left-to-right rows and source offsets. At protected cuts a space belongs to one of the rows."""
    offset = 0
    for paragraph in value.split("\n"):
        remaining = paragraph
        if not remaining:
            yield "", offset
        while remaining:
            low, high = 1, min(64, len(remaining))
            while measure(remaining[:high]) <= width:
                low = high
                if high == len(remaining):
                    break
                high = min(len(remaining), high * 2)
            while low < high:
                middle = (low + high + 1) // 2
                if measure(remaining[:middle]) <= width:
                    low = middle
                else:
                    high = middle - 1
            cut = line_break(remaining, low)
            kept = preserve_space is not None and preserve_space(offset + cut)
            if kept:
                cut = min(cut, cluster_cut(remaining, low))
            row = remaining[:cut]
            yield row if kept else _trim_break_end(row.rstrip()), offset
            remaining = remaining[cut:]
            offset += cut
        offset += 1


def rtl_row_slices(logical, literals, measure, width, *, preserve_space=None):
    """Yield logical rows, source offsets and carried isolate openers. Protected cuts keep separator spaces."""
    from .rtl_layout import source_rows

    for row, offset, carried, _ in source_rows(logical, literals, measure, width, preserve_space=preserve_space):
        yield row, offset, carried


def columns(text):
    """Width in Latin character columns: an East Asian wide character takes two, a combining mark none."""
    return sum(0 if _mark(ch) or ch == BREAK else 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
               for ch in text)


def label_rows(text, width=96):
    """``text`` as rows of about ``width`` columns, for consecutive Blender labels (which never wrap).

    Right-to-left text wraps in reading order and comes back in Blender's visual form.
    """
    if rtl_text.has_rtl(text):
        return rtl_text.rows_to_visual(text, columns, width)
    rows = []
    for paragraph in text.split("\n"):
        remaining = paragraph
        while columns(remaining) > width:
            low, high = 1, len(remaining)
            while low < high:
                middle = (low + high + 1) // 2
                if columns(remaining[:middle]) <= width:
                    low = middle
                else:
                    high = middle - 1
            cut = line_break(remaining, low)
            rows.append(remaining[:cut].rstrip())
            remaining = _trim_break_start(remaining[cut:])
        rows.append(remaining)
    return rows


_WORDS = {"ELLIPSIS", "longest_word", "word_lines", "word_spans", "sentence_ends"}


def __getattr__(name):
    """Word and sentence helpers live in ``text_words`` (this module's size); their callers still name them here."""
    if name in _WORDS:
        from . import text_words
        return getattr(text_words, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))
