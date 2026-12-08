# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the composer's + menu (the launcher) draws everything. Pure geometry, no Blender: host-tested in every language.

The menu is Angelo's main navigation, so every feature must be in view without scrolling (1.0.8: a list of two-line
rows with groups opening inline showed 10 of 19 features at 1440 x 900, 6 with a group open). The launcher puts the
features in a two-column grid of tiles (``CELL``) under their section headings, Attach beside the search field and the
footer's features (Report a bug) as text buttons under one strip that describes the pointed-at tile; a group opens as
a page in the same list area, never inline, so nothing can push a feature out of view. The menu is as tall as its
content, up to the chat's height above the composer, and never wider than the chat.

When the grid does not fit (a small window, a large interface scale: 1024 x 700 put the Model tile below the fold in
2.2.0), ``fit`` collapses denser rows first, then the footer's links into one More link, then sections into one tile each, largest first and only as many as it takes: a collapsed
section's tile opens its tiles as a page (``chat_destinations.section_rows``), so every feature stays reachable without
scrolling, in one click where there is room and two where there is not. Only a window too small even for every
section collapsed, or a page's own list, scrolls.

Text is never cut: a title takes one line or two balanced lines (``text_layout.two_lines``), a title that cannot fit
two lines in half a row takes the whole row, and the strip is as tall as the longest description in the person's
language. Callers pass the text as shown (translated), ``measure(text, size)`` and ``wrap(text, width, size)``.
Coordinates are the canvas's: region pixels, y up; the popup's bottom sits at ``bottom`` (above the composer).
"""

from itertools import islice

from . import canvas_rtl, rtl_text, text_layout

MAX_WIDTH, MARGIN, TOP_MARGIN = 480, 12, 12
SNUG = 4                   # The margin where a word of a title would not fit beside its picture: the chat's width.
TWO_COLUMNS = 300          # A narrower menu has one column. A title too long for half a row takes the whole row.
PAD, BAR, BAR_GAP = 8, 34, 6
HEAD, CELL, GAP = 18, 38, 6
DENSE_HEAD, DENSE_CELL = 15, 35   # ``fit``'s first step when the grid is a little short of room: every tile one click.
TILE, TITLE_X, CHEVRON, END = 28, 42, 18, 8
BARE_X = 8                 # A tile's title without its picture or chevron: one column too narrow for a word beside
                           # them (the whole tile opens its page).
TITLE, TITLE_LINE = 12.5, 14.5
WHY, WHY_LINE, STRIP_PAD = 11.5, 14, 16
LINK, LINK_ICON, LINK_GAP = 28, 18, 18
LINK_WRAPPED = 24          # A footer row's height when its links take more than one row (three links in a long
                           # language): two rows then cost 48, which still fits every language at 1280 x 800.
ATTACH_PAD = 42            # The Attach button: its + and padding beside its label.
SEARCH_SIZE, SEARCH_PAD = 12.5, 44   # The search field's text size and its icon and padding (chat_add_draw).
SEARCH_LEAST = 60   # The search field's least width when the bar's buttons take the rest.
PAGE_HEADER, RESULT, PAGE_ROW = 36, 38, 46   # PAGE_ROW: a page's row (chat_add_menu.HEIGHTS["row"]).
COLLAPSED = object()   # The block of collapsed sections' tiles: no heading of its own.
LEAST_ROWS = 3   # The menu opens above the composer only where that room shows this many rows of tiles (with their
                 # headings) or all of them; else it covers the composer (uiux CW-9: at 1024 x 700 x2 the room above
                 # the composer showed one row in English while German, a row taller, covered it and showed five).


def columns(width):
    return 2 if min(MAX_WIDTH, width - 2 * MARGIN) >= TWO_COLUMNS else 1


def popup_width(width, snug=False):
    """The popup's width in a chat ``width`` wide: never past the chat's edges (2.2.0: at a 177-unit chat the popup's
    least width of 200 ran past both); ``snug``: with ``SNUG`` margins (``room``)."""
    return min(MAX_WIDTH, max(1, width - 2 * (SNUG if snug else MARGIN)))


def _end(group, title_x):
    """The room a tile keeps after its title: its chevron (a group), else its end padding; a bare tile has neither."""
    return CHEVRON if group and title_x == TITLE_X else END


def _whole(title, measure, room, shortened, index):
    """A title that cannot take two balanced lines: lines broken between words only, a word wider than the tile
    shortened (``text_layout.word_lines``; its whole title shows where the tile is pointed at). Records ``index`` in
    ``shortened`` when a word was (a title's own "…", "More…", is no sign either way)."""
    lines, elided = text_layout.word_lines(title, lambda part: measure(part, TITLE), room)
    if elided:
        shortened.add(index)
    return lines


def _title_lines(title, measure, width, group, title_x=TITLE_X):
    room = width - title_x - _end(group, title_x)
    return text_layout.two_lines(title, lambda part: measure(part, TITLE), room)


def _short(items, measure, full):
    """Has some grid title a word wider than the room beside its picture in a popup ``full`` wide inside its pad?"""
    return any(text_layout.longest_word(item["title"], lambda part: measure(part, TITLE))
               > full - TITLE_X - _end(item["kind"] == "group", TITLE_X)
               for item in items if item.get("placement", "grid") == "grid")


def room(items, measure, width):
    """What a one-column menu gives up so that no word of a title breaks, in this order and only as far as it takes:
    its side margins (``snug``: the chat's width), then the tiles' pictures and chevrons (``bare``). Returns
    (snug, bare). 2.2.0: at Resolution Scale 4 "Anhängen" broke into a letter a line beside its picture."""
    if columns(width) != 1 or not _short(items, measure, popup_width(width) - 2 * PAD):
        return False, False
    return True, _short(items, measure, popup_width(width, True) - 2 * PAD)


def joined(first, second, *, logical=False):
    """Join two labels in reading order, retaining their source for later wrapping."""
    def visual(part):
        return rtl_text.is_visual(part) or rtl_text.source_record(part) is not None

    if not (visual(first) or visual(second)):
        return "%s · %s" % (first, second)
    source = rtl_text.join_sources(map(rtl_text.inline_source, (first, second)), " · ")
    if logical:
        return rtl_text._capture(source.text, source.text, fragments=source.fragments, controls=source.controls)
    return rtl_text.display_visual(*source, own=True)


def describe(item, *, logical=False):
    """The strip's text for a tile: its title, then what it does."""
    return joined(item["title"], item["why"], logical=logical) if item["why"] else item["title"]


def place(items, measure, wrap, width, height, bottom, hint="", scroll=0, notes=(), search_label="", dense=False,
          strip=True, search_short="", page_least=0, compact_height=None):
    """The top level's geometry. ``items``: the menu's entries in order, each with ``title``, ``why``, ``section``
    (text as shown), ``placement`` and ``kind``. Returns the popup ``rect``, the ``search`` field, ``attach`` buttons,
    section ``headings``, grid ``cells`` (each with its title ``lines``), the footer ``strip`` and ``links``, the grid's
    ``list_rect`` and its clamped ``scroll`` / ``max_scroll`` (0 whenever the menu fits). The strip is as tall as the
    longest text it may show: any entry's description, the ``hint`` and the other ``notes`` the caller shows there.
    ``dense``: shorter tiles and headings (``DENSE_CELL``, ``DENSE_HEAD``); ``strip`` False: no describing strip (its
    height 0, ``strip_lines`` 0). ``page_least``: the list room an open page (or the search results) needs for its
    header and tallest row; the menu grows for it as it does for its own rows."""
    head, cell_height = (DENSE_HEAD, DENSE_CELL) if dense else (HEAD, CELL)
    snug, bare = room(items, measure, width)
    w, title_x = popup_width(width, snug), BARE_X if bare else TITLE_X
    cols = columns(width)
    cw = (w - 2 * PAD - (cols - 1) * GAP) / cols
    full = w - 2 * PAD
    grid = [(i, item) for i, item in enumerate(items) if item.get("placement", "grid") == "grid"]
    # Grid rows: (heading or None, [(index, column, span, lines)], row height).
    rows, section, current, column, blocks, shortened = [], None, None, 0, [], set()
    for index, item in grid:
        block = COLLAPSED if item.get("collapsed") else item["section"]
        if block and block != section:   # A heading starts each section; collapsed sections' tiles share rows.
            section, current, column = block, None, 0
            if block is not COLLAPSED:
                rows.append((section, [], head))
                blocks.append(None)
        group = item["kind"] == "group"
        mode = item.get("compact_identify")
        if mode in ("one", "two"):
            from . import chat_band_overflow
            span, room_w = True, full - title_x - _end(group, title_x)
            line = (chat_band_overflow.inline_identify(item["title"], item["identify"], lambda part: measure(part, TITLE), room_w)
                    if mode == "one" else canvas_rtl.elide(item["title"], lambda part: measure(part, TITLE), room_w))
            lines = [line]
            if mode == "one" or line != item["title"]:
                shortened.add(index)
        else:
            lines = None if cols == 1 else _title_lines(item["title"], measure, cw, group, title_x)
            span = lines is None
            if span:
                lines = (_title_lines(item["title"], measure, full, group, title_x)
                         or _whole(item["title"], measure, full - title_x - _end(group, title_x), shortened, index))
        if current is None or column + (cols if span else 1) > cols:
            current, column = [], 0
            rows.append((None, current, cell_height))
            blocks.append(block)
        current.append((index, column, span, lines))
        column = cols if span else column + 1
    for n, (heading, cells, rh) in enumerate(rows):   # A collapsed tile alone on its row spans it (2.2.0: a lone
        if blocks[n] is COLLAPSED and len(cells) == 1 and not cells[0][2]:   # Create tile left half a row empty).
            index = cells[0][0]
            group = items[index]["kind"] == "group"
            shortened.discard(index)   # Laid out again across the row.
            lines = (_title_lines(items[index]["title"], measure, full, group, title_x)
                     or _whole(items[index]["title"], measure, full - title_x - _end(group, title_x), shortened,
                               index))
            rows[n] = (heading, [(index, 0, True, lines)], rh)
    # A tile with a value line (``value_line``) has one more, only while its title shows whole: a shortened title
    # leaves its choice to the tooltip and accessible name (uiux CW-10: "Appro… / Approv…" at Resolution Scale 4).
    chosen = {index for index, item in grid if item.get("value_line") and item.get("compact_identify") != "one"
              and (index not in shortened or item.get("identify"))}
    grid_height = 0
    for n, (heading, cells, _) in enumerate(rows):
        tallest = max([len(lines) + (index in chosen) for index, *_, lines in cells] or [1])
        rh = head if heading else max(cell_height, tallest * TITLE_LINE + 10)
        if not heading and compact_height is not None and any(items[i].get("compact_identify") for i, *_ in cells):
            floor = TITLE_LINE + 2 if all(items[i].get("compact_identify") == "one" for i, *_ in cells) else 2 * TITLE_LINE + 2
            rh = max(floor, min(rh, compact_height))
        rows[n] = (heading, cells, rh)
        grid_height += rows[n][2]
    # Footer: the strip as tall as the longest description (or the hint), then the footer's text buttons.
    with rtl_text.probing():
        texts = [describe(item, logical=True) for item in items] + [hint, *notes]
        # One row beyond the editor proves the strip cannot fit. A folded draft can be thousands of rows.
        limit = max(1, int((height - STRIP_PAD) // WHY_LINE) + 1)
        strip_lines = max((sum(1 for _ in islice(wrap(text, w - 28, WHY), limit)) for text in texts if text),
                          default=1) if strip else 0
    strip_height = STRIP_PAD + WHY_LINE * strip_lines if strip else 0
    link_rows, lx = [[]], 0
    for index, item in enumerate(items):
        if item.get("placement") == "footer":
            lw = LINK_ICON + 6 + measure(item["title"], WHY) + 4
            if link_rows[-1] and lx + LINK_GAP + lw > w - 2 * 12:
                link_rows.append([])
                lx = 0
            lx += (LINK_GAP if link_rows[-1] else 0) + lw
            link_rows[-1].append((index, lw))
    link_height = LINK if len(link_rows) == 1 else LINK_WRAPPED
    links_height = link_height * len(link_rows) if link_rows[0] else 0
    footer = strip_height + links_height
    content = PAD + BAR + BAR_GAP + grid_height + footer + PAD
    # The menu opens above the composer while that room shows the bar, its first ``LEAST_ROWS`` rows of tiles with
    # their headings (all of them where there are fewer; never less than its tallest row), the fold cue's band when
    # the rest scrolls, and the footer. In less, it covers the composer, as much of the chat as its content takes,
    # never past the chat's top (2.2.0: at Resolution Scale 4 a floor of one row put the menu past the chat's top with
    # less than a row in view). Covering it, the menu keeps only a ``SNUG`` margin to the chat's top.
    available = height - bottom - TOP_MARGIN
    tallest = max([rh for *_, rh in rows] or [cell_height])
    first, counted = 0, 0
    for heading, _, rh in rows:
        if counted == LEAST_ROWS:
            break
        first += rh
        counted += not heading
    least = (PAD + BAR + BAR_GAP + max(first, tallest, page_least) + footer + PAD
             + (CUE_BAND if content > available else 0))
    content = max(content, PAD + BAR + BAR_GAP + page_least + footer + PAD)   # A page is never cut to the top's size.
    above = available >= least
    h = min(available, content) if above else max(1, min(content, height - 2 * SNUG))
    x, y = SNUG if snug else MARGIN, bottom if above else max(SNUG, height - SNUG - h)
    page_rect = (x + PAD, y + PAD + footer, full, h - 2 * PAD - BAR - BAR_GAP - footer)   # A page's or results'.
    list_rect = cue_room(page_rect, grid_height, tallest)
    max_scroll = max(0, grid_height - list_rect[3])
    scroll = max(0, min(max_scroll, scroll))
    # The bar: Attach buttons at its end, the search field taking the rest. When their labels would leave the field
    # too narrow for its own placeholder (a one-column chat, a large interface scale, a long translation), the buttons
    # are their icons alone (``attach_compact``), so the field's label is never cut. With no placeholder measured, the
    # field keeps its own least width: labels never push a button off the bar (plan-first, 2.1.0: three bar buttons in
    # Vietnamese at 1280 x 800 started Plan first 11 px left of the popup).
    bar_y, bar = y + h - PAD - BAR, [index for index, item in enumerate(items) if item.get("placement") == "bar"]
    labelled = sum(measure(items[index]["title"], TITLE) + ATTACH_PAD + 6 for index in bar)
    compact = full - labelled < max(measure(search_label, SEARCH_SIZE) + SEARCH_PAD if search_label else 0,
                                    search_least(measure, search_short))
    end, attach = x + w - PAD, []
    for index in bar:
        bw = BAR if compact else measure(items[index]["title"], TITLE) + ATTACH_PAD
        end -= bw
        attach.append((index, (end, bar_y, bw, BAR)))
        end -= 6
    search = (x + PAD, bar_y, min(full, max(search_least(measure, search_short), end - x - PAD)), BAR)
    headings, cells, top = [], [], list_rect[1] + list_rect[3] + scroll
    for heading, row_cells, rh in rows:
        top -= rh
        if heading:
            headings.append((heading, (x + PAD, top, full, rh)))
        for index, column, span, lines in row_cells:
            cx = x + PAD + column * (cw + GAP)
            cells.append({"index": index, "rect": (cx, top + 1, full if span else cw, rh - 2), "lines": lines,
                          "spans": span, "elided": index in shortened,
                          "inline_identify": items[index].get("compact_identify") == "one"})
            if index in chosen:   # Its current choice under its whole title, elided where it is longer.
                choice_room = (full if span else cw) - title_x - _end(items[index]["kind"] == "group", title_x)
                value = items[index].get("why", "")
                measure_why = lambda part: measure(part, WHY)   # noqa: E731
                if tag := items[index].get("identify"):
                    from . import chat_band_overflow
                    choice = chat_band_overflow.identify_line(value, tag, measure_why, choice_room)
                else:
                    choice = canvas_rtl.elide(value, measure_why, choice_room)
                cells[-1]["choice"] = choice
                cells[-1]["elided"] = cells[-1]["elided"] or choice != value
    links, ly = [], y + PAD + links_height
    for line in link_rows:
        ly -= link_height
        lx = x + 12
        for index, lw in line:
            links.append((index, (lx, ly, lw, link_height)))
            lx += lw + LINK_GAP
    return {"rect": (x, y, w, h), "columns": cols, "search": search, "attach": attach, "attach_compact": compact,
            "headings": headings, "title_x": title_x, "bare": bare, "snug": snug, "covers_composer": not above,
            "cue": list_rect != page_rect or grid_height <= page_rect[3],
            "cells": cells, "list_rect": list_rect, "page_rect": page_rect, "scroll": scroll, "max_scroll": max_scroll,
            "content_height": grid_height, "strip": (x, y + PAD + links_height, w, strip_height),
            "strip_lines": strip_lines, "links": links, "footer_top": y + PAD + footer, "fits": content <= available}


PAGE_TITLE_LINE = 15   # A page title's second line, when the header's width cannot hold it on one.


def page_header(title, measure, width):
    """A page's title as lines in a header ``width`` wide (beside its Back button), and the header's height: one line,
    two balanced ones, else as many as its words take, a word shortened only when it alone is wider than the header
    (``text_layout.word_lines``; 2.2.0: "Generierungs-…" in a narrow menu)."""
    room = max(1, width - 44 - END)
    if not title:
        return [""], PAGE_HEADER
    lines = (text_layout.two_lines(title, lambda part: measure(part, 13), room)
             or text_layout.word_lines(title, lambda part: measure(part, 13), room)[0])
    return lines, PAGE_HEADER + PAGE_TITLE_LINE * (len(lines) - 1)


def search_least(measure, short=""):
    """The search field's least width: room for its short placeholder (``short``, e.g. "Search") whole, and never
    less than ``SEARCH_LEAST``. 2.2.0: at 1024 x 700 and scale 1.25 the Arabic field kept 60 units, too narrow for
    any placeholder, and showed an empty box."""
    return max(SEARCH_LEAST, measure(short, SEARCH_SIZE) + SEARCH_PAD if short else 0)


def fit(items, measure, wrap, width, height, bottom, collapse, **options):
    """``place`` for the first top level that fits. First, by width alone: a bar whose buttons, even as icons, would
    leave the search field less than ``search_least`` becomes one tile (``collapse(section, bar items)``, opening a
    page of them). Then, by height: ``items`` as they are; then denser rows (``dense``: every tile
    still one click; 2.2.0: a 1280 x 800 laptop on a 100-dpi display was 8 to 26 units short in every language); then
    the footer's links as one link (``collapse(None, members)``: the least used go first); then the section of the
    most tiles as one tile (``collapse(section, members)``; earlier sections first on a tie), and so on until it fits
    or nothing is left to collapse; last, beyond every promised size, without the describing strip (2.2.0: at scale 2
    the strip's lines and one row of tiles pushed the popup under the chat's header), then with More as a tile of
    the grid instead of a footer link, so the bar and a row of tiles stay inside the chat. Returns the items placed and their geometry, whose ``dense`` says whether rows are
    dense, ``strip`` whether the strip is shown and ``collapsed`` lists what was collapsed, in order (None: the
    footer). Grid items carry ``section_id``, the section's own (untranslated) name."""
    items, collapsed, dense, strip = list(items), [], False, True
    bar = [item for item in items if item.get("placement") == "bar"]
    full = popup_width(width) - 2 * PAD
    if bar and full - len(bar) * (BAR + 6) < search_least(measure, options.get("search_short", "")):   # Not even icons leave the search field room (2.2.0,
        first, ids = items.index(bar[0]), {id(item) for item in bar}   # scale 2: the bar ran past the popup's left).
        items = [item for item in items if id(item) not in ids]
        items.insert(first, collapse(bar[0].get("section_id") or bar[0]["section"], bar))
        collapsed.append(bar[0].get("section_id") or bar[0]["section"])
        items = _collapsed_first(items)
    while True:
        geometry = place(items, measure, wrap, width, height, bottom, dense=dense, strip=strip, **options)
        if geometry["fits"]:
            break
        if not dense:
            dense = True
            continue
        footer = [item for item in items if item.get("placement") == "footer" and not item.get("collapsed")]
        sections = {}
        for item in items:
            if (item.get("placement", "grid") == "grid" and item.get("section_id") and not item.get("collapsed")
                    and not item.get("lead")):   # A lead row (a folded composer control) is never collapsed.
                sections.setdefault(item["section_id"], []).append(item)
        sections = [(name, found) for name, found in sections.items() if len(found) > 1]
        if len(footer) > 1:
            name, members = None, footer
        elif sections:
            name, members = max(sections, key=lambda pair: len(pair[1]))   # max keeps the earliest of equals.
        elif strip:
            strip = False
            continue
        elif any(item.get("placement") == "footer" for item in items):   # Last: More becomes a tile of the grid.
            items = _collapsed_first([dict(item, placement="grid") if item.get("placement") == "footer" else item
                                      for item in items])
            continue
        else:
            break
        first, ids = items.index(members[0]), {id(member) for member in members}
        items = [item for item in items if id(item) not in ids]
        items.insert(first, collapse(name, members))
        collapsed.append(name)
        items = _collapsed_first(items)
    tallest = max((cell["rect"][3] + 2 for cell in geometry["cells"]), default=0)
    dropped = False
    if tallest > geometry["list_rect"][3] + 0.5 and any(item.get("value_line") and not item.get("identify") for item in items):
        # Not even one whole row with a choice under its title: non-identifying choices go to the tooltip and accessible
        # name (2.2.0: 1024 x 700 at Resolution Scale 4, Arabic), while pending identifiers stay visible.
        items = [dict(item, value_line=False) if item.get("value_line") and not item.get("identify") else item
                 for item in items]
        geometry = place(items, measure, wrap, width, height, bottom, dense=dense, strip=strip, **options)
        dropped = True
    avail_h = geometry["list_rect"][3]
    over = {cell["index"] for cell in geometry["cells"]
            if items[cell["index"]].get("identify") and cell["rect"][3] + 2 > avail_h + 0.5}
    if over and avail_h >= TITLE_LINE:
        mode = "two" if avail_h >= 2 * TITLE_LINE + 2 else "one"
        items = [dict(item, compact_identify=mode) if i in over else item for i, item in enumerate(items)]
        geometry = place(items, measure, wrap, width, height, bottom, dense=dense, strip=strip,
                         compact_height=avail_h, **options)
    if dropped:
        for cell in geometry["cells"]:   # Pointed at or focused, such a tile shows its title and choice whole.
            it = items[cell["index"]]
            cell["elided"] = cell["elided"] or ("value_line" in it and not it.get("identify"))
    geometry.update(collapsed=collapsed, dense=dense, strip_shown=strip)
    return items, geometry


def _collapsed_first(items):
    """The grid's lead rows first (``lead``: the composer's controls a narrow chat folded into the menu,
    ``chat_destinations.folded_rows``: never collapsed, never below what was a click away on the toolbar), then its
    collapsed tiles, in their sections' order, then the sections still shown under their headings (2.2.0: a collapsed
    Share after Tools' tiles read as one of Tools'). Bar and footer items keep their places."""
    grid = [index for index, item in enumerate(items) if item.get("placement", "grid") == "grid"]
    ordered = sorted((items[index] for index in grid),   # Stable.
                     key=lambda item: (not item.get("lead"), not item.get("collapsed")))
    result = list(items)
    for index, item in zip(grid, ordered):
        result[index] = item
    return result


def stack(heights, list_rect, scroll, header=0):
    """A page's or the search results' rows, one under another in the list area below a ``header`` of that height:
    each row's rect, the area they scroll in, and the clamped scroll."""
    lx, ly, lw, lh = list_rect
    tallest = max(heights, default=0)
    # The header stays pinned while a whole row still shows under it; in less room it scrolls with the rows, the
    # first of them (2.2.0: at Resolution Scale 4 a pinned page header left no room for any row).
    scrolls = bool(header) and lh - header < tallest
    if scrolls:
        heights, header = [header] + list(heights), 0
    content = sum(heights)
    area = cue_room((lx, ly, lw, max(0, lh - header)), content, tallest)
    max_scroll = max(0, content - area[3])
    scroll = max(0, min(max_scroll, scroll))
    rects, top = [], area[1] + area[3] + scroll
    for rh in heights:
        top -= rh
        rects.append((lx, top, lw, rh))
    if scrolls:
        return {"rows": rects[1:], "area": area, "scroll": scroll, "max_scroll": max_scroll, "content_height": content,
                "header": rects[0], "header_scrolls": True, "cue": area[3] < lh or content <= lh}
    return {"rows": rects, "area": area, "scroll": scroll, "max_scroll": max_scroll, "content_height": content,
            "header": (lx, area[1] + area[3], lw, header) if header else None, "header_scrolls": False,
            "cue": area[3] < lh - header or content <= lh - header}


CUE_W, CUE_H, CUE_INSET = 40, 18, 3   # The fold cue: a badge with a chevron at a scrolling list's edge.
CUE_BAND = CUE_H + 2 * CUE_INSET   # The room a list that scrolls keeps under its rows for the cue below.


def cue_room(area, content, least=0):
    """``area`` less a band at its bottom for the fold cue when ``content`` is taller than it: no row is ever drawn
    under a cue (2.2.0: at scale 2, with one row in view, the badge covered its title). Never where the band would
    leave less than ``least`` (the tallest row): there the list's thumb alone says it scrolls (2.2.0: at Resolution
    Scale 4 in a 1024 x 700 window the band left the list 21 units, less than any row)."""
    x, y, w, h = area
    return (x, y + CUE_BAND, w, max(0, h - CUE_BAND)) if content > h and h - CUE_BAND >= least else area


def fold_cue(area, scroll, max_scroll):
    """Where a list that scrolls says there is more, in the band under it (``cue_room``): a badge pointing down while
    rows are below the fold, one pointing up while rows are scrolled above it, side by side when both
    (``"below"``, ``"above"``: a rect, else None). None for both when nothing scrolls."""
    x, y, w, h = area
    shown = [side for side, on in (("above", scroll > 0.5), ("below", scroll < max_scroll - 0.5))
             if on and max_scroll > 0]
    found = {"above": None, "below": None}
    total = len(shown) * CUE_W + (len(shown) - 1) * 4
    for n, side in enumerate(shown):
        found[side] = (x + (w - total) / 2 + n * (CUE_W + 4), y - CUE_BAND + CUE_INSET, CUE_W, CUE_H)
    return found


def in_view(rect, area):
    """Is all of ``rect`` inside ``area`` (a tile a person can click without scrolling)?"""
    return (rect[1] >= area[1] - 0.5 and rect[1] + rect[3] <= area[1] + area[3] + 0.5
            and rect[0] >= area[0] - 0.5 and rect[0] + rect[2] <= area[0] + area[2] + 0.5)
