# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Angelo Library footer's item: the one double-click or Return adds, with its source, licence and size drawn whole.

Its subject is the selected item, else the first result: Return's own default, so a single Return adds what the footer
shows (review ce3a73892c5 MUST 5). Its title row (or a download / "Added" status in its place) and every licence row
fit together: the footer grows by what they need and the grid gives that height up (MUST 8). The proof a pass leaves
(``state["disclosed"]``) is the item, its catalogue licence and the files it would fetch at the shown resolution and
size: a refresh that changes any of them is drawn again before a direct add (MUST 3; disclosure_gate).
"""

from . import card_kit as kit, disclosure_gate, hidden_text
from .library_catalog import source_name
from .ui_text import iface_

MAX_ROWS = 4   # Licence rows the footer grows for; more is not a disclosure that fits a footer.


def subject(state, library):
    """The item double-click and Return add: the selected one, else the first Angelo result shown."""
    if state.get("selected"):
        return library.get(state["selected"])
    if state.get("source") != "angelo":
        return None   # All: Return searches Fab until an item is chosen (review 3910131d48d MUST 10).
    first = next(iter(state.get("shown") or ()), None)
    return library.get(first) if isinstance(first, str) and not first.startswith("fab:") else None


def disclosure(item, state):
    """What a pass disclosed for ``item``: id, licence, and the files' resolution and size it would fetch."""
    from . import library_catalog
    resolution = state.get("resolution", {}).get(item["id"])
    files, used = library_catalog.files_for(item, resolution)
    return (item["id"], item.get("source"), item.get("license"), used,   # Each file by name, url, size and checksum.
            tuple((f.get("name"), f.get("url"), f.get("size"), f.get("sha256") or f.get("md5")) for f in files))


def proved(state, item, window, area, region):
    """Whether a direct add of ``item`` may run now: a pass drew its licence whole, and nothing stands over the panel
    at this press (library_overlay_ghost.held)."""
    from . import library_overlay_ghost
    return (state.get("disclosed") == disclosure(item, state)
            and not library_overlay_ghost.held(window, area, region, state))


def _chips(item):
    return [item.get("resolution")] + list(item.get("resolutions") or {}) if item.get("resolutions") else []


def _detail(item, library, state):
    from . import library_catalog
    from .library_overlay_draw import human_bytes
    resolution = state.get("resolution", {}).get(item["id"])
    size = iface_("on this computer") if library.cached(item, resolution) else human_bytes(
        library_catalog.item_bytes(item, resolution))
    return "%s · %s · %s" % (source_name(item["source"]), item["license"] or iface_("licence not stated"), size)


def room(paint, rect, item, pad, credits_w):
    """The detail rows' width beside Credits and the resolution chips."""
    s = paint.s
    return rect[2] - 2 * pad * s - credits_w - 8 * s - len(_chips(item)) * 38 * s - 8 * s


def rows(paint, state, rect, library, pad, credits_w):
    """``(item, rows)``: the footer's item and its detail rows whole (None: they cannot be)."""
    item = subject(state, library)
    if item is None:
        return None, None
    width = room(paint, rect, item, pad, credits_w)
    return item, disclosure_gate.rows(_detail(item, library, state), lambda part: paint.measure(part, 11), width)


def extra(paint, state, rect, library, pad, credits_w):
    """How much taller the footer must be for the item's title (or status) row and all its licence rows."""
    item, lines = rows(paint, state, rect, library, pad, credits_w)
    if item is None or not lines or len(lines) > MAX_ROWS:
        return 0.0
    return max(0.0, (42 + 15 * (len(lines) - 1)) * paint.s - rect[3])


def draw(paint, state, rect, library, status, x, top, right, pad, credits_w, hit, draw_progress):
    """The item: its resolution chips, its title or the status, and its licence rows whole; leaves the proof."""
    s = paint.s
    item, lines = rows(paint, state, rect, library, pad, credits_w)
    resolution = state.get("resolution", {}).get(item["id"])
    chip_w = 34 * s
    for label in reversed(_chips(item)):
        chip = (right - chip_w, rect[1] + rect[3] - 36 * s, chip_w, 24 * s)
        active = (resolution or item.get("resolution")) == label
        paint.shape(chip, kit.TEAL_SOFT if active else kit.PANEL, 7 * s)
        paint.text(label.upper(), chip[0] + 7 * s, chip[1] + 8 * s, 10, kit.TEXT if active else kit.MUTED)
        hit(state, chip, "resolution", label)
        right -= chip_w + 4 * s
    gate = disclosure_gate.Gate("library_direct_add")
    fits = lines is not None and len(lines) <= MAX_ROWS and top - (18 + 15 * (len(lines) - 1)) * s >= rect[1] + 3 * s
    count = len(lines or [None])   # Where its title (or status) and licence rows are drawn, as wide as their text.
    drawn_w = max([paint.measure(row, 11) for row in lines or ()] + [   # A status track hides no licence (r10 #4).
        0.0 if status else paint.measure(state["blocked"] if state.get("blocked") else item["title"], 12)])
    shown = (x, top - 18 * s - 15 * s * (count - 1) - 4 * s, min(drawn_w, right - x - 8 * s),
             18 * s + 15 * s * (count - 1) + 16 * s)
    gate.part(hidden_text.visible(item["license"]) and fits and not state.get("blocked")
              and disclosure_gate.clear_of(shown, state.get("covers", ())))
    if state.get("blocked"):   # A card or the shelf over the panel: what to move, in the title's row (never silent).
        paint.text(state["blocked"], x, top, 11, kit.TEXT, right - x - 8 * s)
    elif status:   # The download or "Added" in the title's row: the licence stays in view, the next add is not held up.
        draw_progress(paint, (x, top - 6 * s, right - x - 8 * s, 18 * s), *status)
    else:
        paint.text(item["title"], x, top, 12, kit.TEXT, right - x - 8 * s)
    for index, row in enumerate((lines or [_detail(item, library, state)])[:MAX_ROWS]):
        paint.text(row, x, top - 18 * s - 15 * s * index, 11, kit.MUTED, right - x - 8 * s)
    state["disclosed"] = disclosure(item, state) if gate.offered() else None   # Only once it drew.
