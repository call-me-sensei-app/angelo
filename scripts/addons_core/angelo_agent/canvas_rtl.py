# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Right-to-left layout for Angelo's own canvases (the chat, its cards, the welcome screen, the showcase).

A canvas lays everything out in ordinary left-to-right pixels. In a right-to-left
interface language (Arabic) its draw runs between ``begin(width)`` and ``end()``,
which put a mirror on the GPU matrix: every shape, stroke, ring and icon lands
mirrored across the region with no change to the layout code. What must not be
mirrored is drawn *upright*: text (glyphs read left to right; ``upright`` places
the string so it ends where it began in the layout, which right-aligns it) and
pictures (thumbnails, previews, the banner). Scissor rectangles are window
pixels, so ``scissor`` mirrors them by hand, and input mirrors the pointer's x
back (``pointer_x``) before hit-testing, so a button is where it is drawn.
``unmirrored`` draws a block as laid out: the composer's text field (typed text
stays left to right, like every Blender text field) and the welcome screen's
diagrams of Blender's real, unmirrored screen.

Text needs more than a mirror: Blender draws one glyph per character left to
right, so Arabic must be shaped and in visual order (``rtl_text``). ``visual``
does that for raw Arabic (typed by a person or written by a model) in any
interface language and leaves pre-shaped catalogue text alone. No ``bpy`` at
import; ``gpu`` only while a mirrored draw is active.
"""

import math
import re
from contextlib import contextmanager
from itertools import islice

from . import rtl_isolate, rtl_text, text_layout, ui_text

# Hebrew, Arabic, Syriac, Thaana, NKo ... and the Arabic presentation forms: one C-level scan per string.
_RTL = re.compile("[֐-ࣿיִ-﷿ﹰ-ﻼ]")
_width = None  # Region width while a mirrored draw is active, else None.


def begin(width):
    """Start a region's draw: mirrored only when the interface language is right to left."""
    global _width
    _width = None
    if ui_text.is_rtl():
        import gpu
        gpu.matrix.push()
        _mirror(width)
        _width = width


def end():
    """End the draw ``begin`` started (always pair them with ``try``/``finally``)."""
    global _width
    if _width is not None:
        import gpu
        gpu.matrix.pop()
    _width = None


def _mirror(width):
    import gpu
    gpu.matrix.translate((width, 0))
    gpu.matrix.scale((-1, 1))


def mirrored():
    return _width is not None


@contextmanager
def unmirrored():
    """Draw the block in plain left-to-right region pixels, even inside a mirrored draw."""
    global _width
    width = _width
    if width is None:
        yield
        return
    import gpu
    gpu.matrix.push()
    _mirror(width)  # Mirroring twice is the identity.
    _width = None
    try:
        yield
    finally:
        _width = width
        gpu.matrix.pop()


@contextmanager
def upright(x, extent):
    """Draw something that must read left to right (text, a picture) whose layout box is ``x`` .. ``x + extent``.

    Yields the x to draw it at: ``x`` itself, or in a mirrored draw the mirrored box's left edge, unmirrored.
    """
    width = _width
    if width is None:
        yield x
        return
    with unmirrored():
        yield width - x - extent


def pixels(x, y, width, height, minimum=0):
    """A rectangle in whole pixels for ``scissor_rect.clip``: each EDGE at the nearest pixel boundary, so every edge
    stays within half a pixel of the layout's. Truncating the origin and the size separately lost up to two pixels at
    the far edges (a card section's first control cut 1.7 px at its top, Arabic with the tool header: b6edc4dae33
    rechecks 5 and 6). ``minimum``: the smallest width and height; an empty box stays empty (zero), which
    ``scissor_rect`` draws as nothing, never widened to a pixel that shows a sliver of what it clips away."""
    left, bottom = math.floor(x + 0.5), math.floor(y + 0.5)
    right, top = math.floor(x + width + 0.5), math.floor(y + height + 0.5)
    return left, bottom, max(minimum, right - left), max(minimum, top - bottom)


def scissor(x, y, width, height, scale=1.0):
    """A scissor rectangle for ``scissor_rect.clip``, mirrored like the drawing around it, then ``scale``d (a
    canvas laid out unscaled, ``chat_view``), in whole pixels (``pixels``)."""
    if _width is not None:
        x = _width - x - width
    return pixels(x * scale, y * scale, width * scale, height * scale)


def pointer_x(x, width):
    """A pointer x in a region ``width`` wide, as the left-to-right layout sees it."""
    return width - x if ui_text.is_rtl() else x


def axis():
    """The width the active draw mirrors about (``begin``'s), or None outside a mirrored draw: a surface that keeps
    its hits after its draw keeps this with them, so its input maps the pointer as that draw placed things."""
    return _width


def region_rect(rect, width):
    """A rect as on screen (region pixels), as a canvas mirrored about its region ``width`` wide in a right-to-left
    language lays it out: what such a canvas (the showcase) keeps clear of a card drawn over it (``card_room``)."""
    x, y, w, h = rect
    return (width - x - w, y, w, h) if ui_text.is_rtl() else (x, y, w, h)


def layout_x(x, mirrored_about):
    """A pointer x as a layout drawn mirrored about ``mirrored_about`` sees it (``axis()`` of that draw; None:
    unmirrored). A surface mirrored about a span, not its whole region (``begin(left + right)`` mirrors the span
    ``left`` .. ``right``), maps its pointer with this, never with ``pointer_x``."""
    return x if mirrored_about is None else mirrored_about - x


def layout_point(event, region, mirrored_about):
    """The pointer of ``event`` in ``region`` as a layout drawn mirrored about ``mirrored_about`` sees it (``axis()``
    of that draw, kept with its hits; None: unmirrored): what a surface's input hit-tests, so a click lands on the
    control drawn under it. (0, 0) without a region."""
    if region is None:
        return 0, 0
    return layout_x(event.mouse_x - region.x, mirrored_about), event.mouse_y - region.y


def drawn(rect):
    """Layout rect ``(x, y, width, height)`` where the active draw puts it on screen: mirrored in a mirrored draw.
    For a surface whose hits are read in screen pixels by input it does not own (the empty shelf's button, the Asset
    Browser's states): it hands over ``drawn`` rects, so that input needs no mirroring of its own."""
    x, y, width, height = rect
    return (x if _width is None else _width - x - width), y, width, height


def caret_offset(value, before, width, layout_mirrored=None):
    """Where a caret sits from the layout start of ``value``'s text box (``width`` wide, as drawn), with ``before``
    the width of the text before it in reading order. The text is drawn upright, so its glyphs run left to right
    on screen: the caret moves with the reading order where the text reads in the layout's direction (Latin in a
    left-to-right layout, Arabic in a mirrored one) and against it otherwise. ``layout_mirrored``: whether the
    layout was drawn mirrored, for input after the draw (a click placing the caret); None: the active draw's."""
    if has_rtl(value) == (mirrored() if layout_mirrored is None else bool(layout_mirrored)):
        return min(before, width)
    return max(0.0, width - before)


@contextmanager
def about(width):
    """Draw a block mirrored about ``width`` (a region's width) in a right-to-left language, inside a draw mirrored
    about something else or outside any: what a surface mirrored about its own rect places in its whole region (a
    tooltip, kept inside the region by its own placement). Yields ``place(rect)``: a rect of the surrounding layout
    as this block's layout sees it (where the tooltip points), so the block lands where the surrounding draw put it.
    The block begins its own mirrored draw (``begin``), so it is recorded as one."""
    outer = _width
    with unmirrored():
        begin(width)
        inner = _width

        def place(rect):
            x, y, w, h = rect
            shown = x if outer is None else outer - x - w   # Where the surrounding draw put it on screen.
            return (shown if inner is None else inner - shown - w), y, w, h
        try:
            yield place
        finally:
            end()


def has_rtl(value):
    return bool(_RTL.search(value))


def visual(value, *, remember=True, own=False):
    """``value`` ready to hand to ``blf``: raw Arabic is shaped and put in visual order; anything else is unchanged."""
    if not _RTL.search(value) or rtl_text.is_visual(value) or rtl_text.source_record(value) is not None:
        return value
    return rtl_text.display_visual(value, remember=remember, own=own)


def _whole_if_fits(value, marked, measure, width):
    draw = rtl_text.display_visual if marked else visual
    whole = draw(value, remember=False, own=True)
    if not value or measure(whole) <= width:
        return draw(value)
    return None


def elide(value, measure, width):
    """``value`` cut to fit ``width`` with "…" where it was cut: at the end of the *reading* order, so a
    right-to-left string loses its last words (on the left) rather than its first. ``measure(text)`` is a width.
    Nothing to cut stays nothing: an empty ``value`` (an icon-only button's title) never becomes a lone "…"."""
    marked = rtl_text.strip_isolates(value) != value
    whole = _whole_if_fits(value, marked, measure, width)
    if whole is not None:
        return whole
    if marked or has_rtl(value):
        logical, literals = rtl_text.logical_for_cut(value)
        return _elide_source(logical, measure, width, literals)
    return _elide_prefix(value, measure, width, lambda end, remember: value[:end] + "…")


def _elide_source(logical, measure, width, literals, offset=0, carried=""):
    def drawn(end, remember):
        return rtl_text.cut_visual(logical[:end], literals, offset, carried=carried, suffix="…", remember=remember,
                                   own=not remember)

    return _elide_prefix(logical, measure, width, drawn)


def _elide_prefix(logical, measure, width, drawn):
    lead = len(logical) - len(logical.lstrip(rtl_text._MARKS))
    def boundary(end):
        return text_layout.cluster_cut(logical, end, lead, keep_first=False)

    keep = _longest(lead, len(logical) - 1, lambda end: measure(drawn(boundary(end), False)) <= width)
    if keep is None:
        return "…" if measure("…") <= width else ""
    end = boundary(keep)
    return drawn(end, True) if end > lead else "…"


# A name a sentence quotes ("Brought in “front.png”"): what a narrow one-line row must never drop (2.2.0 audit RA-7).
# Every quote pair the interface languages put around a name (English “…”, German „…“, Polish „…”, Swedish ”…”,
# French «…», Danish »…«, Swiss ‹…›, Japanese 「…」 and 『…』, ‘…’, plain "…"); the first quoted name in a line counts.
QUOTE_PAIRS = ui_text.QUOTE_PAIRS  # A plain apostrophe can be a contraction in unstructured text.
_QUOTED = re.compile("|".join("%s([^%s]+)%s" % (re.escape(a), re.escape(a + b), re.escape(b)) for a, b in QUOTE_PAIRS))
NAME_KEEP = 3   # Characters a shortened name keeps at each end: its start and its extension or number.


def quoted_name(text, after=0):
    """``(start, name)`` of the first name ``text`` quotes (``QUOTE_PAIRS``), or ``(-1, "")``."""
    found = _QUOTED.search(text, after)
    if not found:
        return -1, ""
    group = next(i for i in range(1, len(QUOTE_PAIRS) + 1) if found.group(i) is not None)
    return found.start(group), found.group(group)


def _longest(low, high, fits):
    """The largest count in ``low`` .. ``high`` that ``fits`` (true up to some count, false after it), or None."""
    if low > high or not fits(low):
        return None
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return low


def elide_name(value, measure, width):
    """``elide`` for one line that quotes a name: when it does not fit, the quoted name loses characters from its
    middle first ("In the new collection “Attach…cket”"), so the sentence and both ends of the name survive. A name
    already down to ``NAME_KEEP`` characters at each end is never cut further: the words around it go instead, in
    reading order from the end, the words after it first, then the end of the words before it ("In the new co…
    “Att…ket”"). Only a row too narrow for the shortest quoted name alone is ``elide``'s. A line quoting no name is
    ``elide``'s."""
    marked = rtl_text.strip_isolates(value) != value
    whole = _whole_if_fits(value, marked, measure, width)
    if whole is not None:
        return whole
    if marked or has_rtl(value):
        logical, literals = rtl_text.logical_for_cut(value)
        return _elide_quoted(logical, measure, width, literals)
    return _elide_quoted(value, measure, width)


def _source_parts(logical, literals, offset, carried, parts, remember):
    """Draw retained slices with their source's isolate transitions and split quote directions."""
    if literals is None:
        return "".join(logical[begin:end] + suffix for begin, end, suffix in parts)
    text, fragments, previous = carried, [], 0
    for begin, end, suffix in parts:
        if begin != previous:
            text += rtl_isolate.splice_isolates(logical, previous, begin)
        if literals:
            fragments.extend(rtl_text.literal_fragments(literals, offset + begin, end - begin,
                                                        len(suffix.rstrip()), len(text)))
            if begin == end and suffix == "…":
                # The ellipsis can be the entire first piece of a name continued from the previous row.
                fragments.extend((len(text), len(text) + len(suffix), depth)
                                 for start, stop, depth in literals if start < offset + begin < stop)
        text += logical[begin:end] + suffix
        previous = end
    return rtl_text.display_visual(text, fragments, remember=remember)


def _elide_quoted(logical, measure, width, literals=None, offset=0, carried=""):
    # The closing edge of a continued quote cannot open a new name.
    after = max((end - offset for start, end, _ in literals or () if start < offset < end), default=0)
    after = max(after, max((end - offset for start, end, _ in getattr(literals, "retained", ())
                            if start <= offset < end), default=0))
    start, name = quoted_name(logical, after)
    long_name = len(name) > 2 * NAME_KEEP + 1
    if not long_name:
        if literals is None:
            return elide(logical, measure, width)
        return _elide_source(logical, measure, width, literals, offset, carried)
    opening, after_name = start - 1, start + len(name) + 1
    lead, tail = logical[:opening], logical[after_name:]

    def drawn(head, cut, rest, *, head_end="", rest_end="", remember=True):
        first, last = cut
        parts = [(0, head, head_end)]
        if first < last:
            parts.append((opening, start + first, "…"))
        parts.append((start + last if first < last else opening, after_name + rest, rest_end))
        return _source_parts(logical, literals, offset, carried, parts, remember)

    def shortened(keep):
        return (text_layout.cluster_cut(name, keep - keep // 2),
                text_layout.cluster_cut(name, len(name) - keep // 2))

    def fits(*args, **suffixes):
        return measure(drawn(*args, **suffixes, remember=False)) <= width

    def prefix(text, count):
        return len(text[:text_layout.cluster_cut(text, count, keep_first=False)].rstrip())

    keep = _longest(2 * NAME_KEEP, len(name) - 1, lambda k: fits(len(lead), shortened(k), len(tail)))
    if keep is not None:
        return drawn(len(lead), shortened(keep), len(tail))
    # At the shortest name the text around it gives way, starting from the reading end.
    short = shortened(2 * NAME_KEEP) if long_name else (0, 0)
    if tail:
        kept = _longest(0, len(tail) - 1, lambda k: fits(len(lead), short, prefix(tail, k), rest_end="…"))
        if kept is not None:
            return drawn(len(lead), short, prefix(tail, kept), rest_end="…")
    end = "…" if tail else ""
    kept = _longest(1, len(lead) - 1, lambda k: fits(prefix(lead, k), short, 0, head_end="… ", rest_end=end))
    if kept is not None:
        return drawn(prefix(lead, kept), short, 0, head_end="… ", rest_end=end)
    if fits(0, short, 0, rest_end=end):
        return drawn(0, short, 0, rest_end=end)
    return (_elide_source(logical, measure, width, literals, offset, carried) if literals is not None
            else elide(drawn(0, short, 0, rest_end=end), measure, width))


def rows(value, measure, width):
    """Rows of ``value`` wrapped in reading order for ``width``; each row is visual (``blf`` ready)."""
    return rtl_text.rows_to_visual(value, measure, width)


def limited_rows(value, measure, width, limit, *, keep_name=False):
    """Wrap up to ``limit`` rows and elide the last from its original logical source."""
    if limit <= 0:
        return []
    return limited_source_rows(*rtl_text.logical_for_cut(value), measure, width, limit, keep_name=keep_name)


def _elide_title_quote(logical, measure, width, literals, offset, carried, quote, *, keep_lead=False):
    """Fit the original quote edges and as much of the name's suffix as possible before fitting prose."""
    opening, start, end, close = (max(0, edge - offset) for edge in quote)
    name = logical[start:end]
    lead = opening if keep_lead else 0
    name_cut = (start, "")

    def draw(head, last, *, cut=None, head_end="", tail_end="", remember=False):
        first, gap = name_cut if cut is None else cut
        return _source_parts(logical, literals, offset, carried,
                             ((0, head, head_end), (opening, start, gap), (first, last, tail_end)), remember)

    if measure(draw(lead, close)) > width:
        boundaries = range(len(name) + 1) if name.isascii() else (0, *text_layout.cluster_ends(name))

        def suffix_cut(keep):
            return start + boundaries[-1 - keep], "…"

        kept = _longest(0, len(boundaries) - 2,
                        lambda keep: measure(draw(lead, close, cut=suffix_cut(keep))) <= width)
        name_cut = (end, "") if kept is None else suffix_cut(kept)
        if kept is None and measure(draw(lead, close)) > width:
            return None

    def cut_at(count, minimum=0):
        end = text_layout.cluster_cut(logical, count, minimum, keep_first=False)
        trimmed = max(minimum, len(logical[:end].rstrip()))
        return text_layout.cluster_cut(logical, trimmed, minimum, keep_first=False)

    head_end = ""
    if measure(draw(opening, close)) <= width:
        lead = opening
    elif not keep_lead:
        kept = _longest(1, opening - 1, lambda count: measure(draw(cut_at(count), close, head_end="… ")) <= width)
        if kept is not None:
            lead, head_end = cut_at(kept), "… "
    if measure(draw(lead, len(logical), head_end=head_end)) <= width:
        return draw(lead, len(logical), head_end=head_end, remember=True)
    kept = _longest(close, len(logical) - 1, lambda count: measure(
        draw(lead, cut_at(count, close), head_end=head_end, tail_end="…")) <= width)
    if kept is not None:
        return draw(lead, cut_at(kept, close), head_end=head_end, tail_end="…", remember=True)
    return draw(lead, close, head_end=head_end, remember=True)


def _title_quotes(logical):
    """Compatibility for titles that have only prose, without formatter-owned field offsets."""
    for match in _QUOTED.finditer(logical):
        opening, close = match.span()
        start = opening + 1
        while start < close - 1 and logical[start] in rtl_text._MARKS:
            start += 1
        yield ui_text.FilenameSpan(opening, start, close - 1, close)


def limited_source_rows(logical, literals, measure, width, limit, *, keep_name=False, filename=None):
    """Lay out resolved source. None for literals selects plain LTR; a sequence carries bidi quote directions."""
    if limit <= 0:
        return []
    quotes = (filename,) if filename is not None else tuple(_title_quotes(logical)) if keep_name else ()

    def inside_quote(position):
        return any(quote.contains_cut(position) for quote in quotes)

    if literals is None:
        slices = ((row, offset, "") for row, offset in text_layout.ltr_row_slices(
            logical, measure, width, preserve_space=inside_quote if quotes else None))
    else:
        slices = text_layout.rtl_row_slices(logical, literals, measure, width,
                                           preserve_space=inside_quote if quotes else None)
    slices = list(islice(slices, limit + 1))

    def draw(row, offset, carried, *, remember=True):
        return row if literals is None else rtl_text.cut_visual(row, literals, offset, carried=carried,
                                                               remember=remember)

    def elided(row, offset, carried):
        if literals is None:
            return _elide_prefix(row, measure, width, lambda end, _: row[:end] + "…")
        return _elide_source(row, measure, width, literals, offset, carried)

    def fitted(row, offset, carried):
        visual = draw(row, offset, carried, remember=False)
        return draw(row, offset, carried) if measure(visual) <= width else elided(row, offset, carried)

    if len(slices) <= limit:
        return [fitted(*row) for row in slices]
    shown = [fitted(*row) for row in slices[:limit - 1]]
    _, offset, carried = slices[limit - 1]
    tail = logical[offset:].replace("\n", " ")
    if literals is None:
        tail = tail.rstrip()
    if measure(draw(tail, offset, carried, remember=False)) <= width:
        return shown + [draw(tail, offset, carried)]
    remaining = (quote for quote in quotes if quote.closing > offset)
    quote = next(remaining, None)
    if quote is not None:
        # A second name can fit after a continued name, as long as the continuation stays intact.
        following = next(remaining, None) if quote.opening < offset else None
        if following is not None:
            last = _elide_title_quote(tail, measure, width, literals, offset, carried, following, keep_lead=True)
            if last is not None:
                return shown + [last]
        last = _elide_title_quote(tail, measure, width, literals, offset, carried, quote)
        if last is not None:
            return shown + [last]
    return shown + [elided(tail, offset, carried)]
