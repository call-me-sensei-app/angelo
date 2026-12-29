# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Fab details footer: its one action (Add to scene, or Buy on Fab) and the note that says what that action does.

A note that commits the person to something (Add to scene also adds the asset to their Fab library, accepting its
license) is laid out whole: it wraps beside the button in as many rows as it needs, and the footer grows into the
details above it. Where it cannot be shown whole, the action is not offered and the panel asks to be enlarged; a note
is never clipped, elided or dropped while its action is enabled (2.2.0 audit of F5final16: at the 380 px library
width the German, Dutch and Russian notes did not fit two rows and were dropped, with Add to scene still enabled).
Draw-only: no browser or file work.
"""
from . import card_kit as kit, disclosure_gate, fab_ui, library_overlay_draw as look
from .ui_text import iface_, n_

NOTE_SIZE, NOTE_LINE = 11, 15   # The note's text size and row pitch, in layout pixels.
EDGE = 22                       # The footer's padding above and below the note's rows.
ENLARGE = n_('Enlarge the library to review this version.')
ADDING = n_('Adding it to your scene…')
LICENSE_NAMES = fab_ui.LICENSE_NAMES
BUY_NOTE = PAYING = n_('This asset is paid. Buy it on Fab, then add it here.')   # fab_ui.REASONS' own words.


def note_rows(paint, text, width):
    """``text`` wrapped in reading order into rows that each fit ``width``, or None where one cannot (a glyph wider
    than the room): never an elided or clipped row (``disclosure_gate.rows``)."""
    return disclosure_gate.rows(text, lambda part: paint.measure(part, NOTE_SIZE), width)


def layout(paint, rect, note, label):
    """``(rows, height, button_width)``: the note's rows beside a ``label`` button and the footer height they need
    (at least the footer's own). ``rows`` is None where the note cannot be laid out whole; ``[]`` without a note."""
    s = paint.s
    width = paint.measure(label, 11) + 28 * s
    if not note:
        return [], rect[3], width
    rows = note_rows(paint, note, rect[2] - width - 42 * s)
    if rows is None:
        return None, rect[3], width
    return rows, max(rect[3], (len(rows) * NOTE_LINE + EDGE) * s), width


def grown(rect, height):
    x, y, w, _h = rect
    return (x, y, w, height)


def note_rect(paint, rect, rows, width):
    """Where the note's rows are drawn (beside a ``width`` button): what must stay clear of anything drawn over the
    view, never the footer's padding or a corner of it a card happens to cross (review cdf40b7dbfb MUST 4)."""
    x, y, w, h = rect
    s, n = paint.s, max(1, len(rows or ()))
    drawn = max([paint.measure(row, NOTE_SIZE) for row in rows or ()] + [0.0])   # As wide as its text (r9 #4).
    return (x + 12 * s, y + h - 18 * s - (n - 1) * NOTE_LINE * s - 4 * s, min(drawn, w - width - 42 * s),
            (n - 1) * NOTE_LINE * s + 16 * s)


def clear(paint, state, rect, rows, width):
    """Whether the note is in view: no card or shelf over the panel (``state["blocked"]``, library_overlay_ghost) and
    nothing drawn over the view (``state["covers"]``: the HUD, a sidebar) meets it."""
    return not state.get('blocked') and disclosure_gate.clear_of(note_rect(paint, rect, rows, width),
                                                                   state.get('covers', ()))


def draw_note(paint, rect, rows, color=None, state=None, width=0.0):
    """The note's rows from the footer's top, each already fitting its room (``note_rows``); while a card or the shelf
    stands over the panel (``state["blocked"]``), what to move instead: the action waits, never silently."""
    x, y, w, h = rect
    s = paint.s
    color = kit.MUTED if color is None else color
    if state is not None and state.get('blocked'):
        rows, color = note_rows(paint, state['blocked'], w - width - 42 * s) or [state['blocked']], kit.TEXT
    for index, row in enumerate(rows):
        paint.text(row, x + 12 * s, y + h - 18 * s - index * NOTE_LINE * s, NOTE_SIZE, color, w)


def enlarge(paint, rect, width):
    """Where a note cannot be shown whole: the hint to enlarge the library, in place of the note."""
    x, y, w, h = rect
    s = paint.s
    room = w - width - 42 * s
    rows = note_rows(paint, iface_(ENLARGE), room) or [iface_(ENLARGE)]
    for index, row in enumerate(rows[:2]):
        paint.text(row, x + 12 * s, y + h - 18 * s - index * NOTE_LINE * s, NOTE_SIZE, kit.TEXT, room)


def note(state, view, item, variant):
    """The note beside Add to scene for this pass: what the click also does, the download's size, or None."""
    import time
    code = (view or {}).get('reason_code')
    unstated = variant is not None and type(variant.get('size_bytes')) is not int and fab_ui.size_text(variant)
    if code == 'ACQUISITION_REQUIRED':   # Its download's bound too when Fab states no size (review c20323b5aa7 MUST 7).
        return fab_ui.acquisition_note(item.get('license')) + ('\n' + unstated if unstated else '')
    notice = state.get('notice')
    if unstated:   # The bound always shows: an "Added" outcome never hides it (review e2ccbef71c4 MUST 1).
        return unstated
    if notice and time.monotonic() - notice[1] < 4.0:
        return None
    size = (variant or {}).get('size_bytes')
    return (iface_('{size} download', size=look.human_bytes(size)) if type(size) is int and size > 0
            else unstated or None) if variant else iface_('No version can be added.')


def busy(state, view, item):
    return bool(fab_ui._AUTO or state.get('progress')
                or (state.get('fab_adding') == item['id'] and (view or {}).get('lookup_status') == 'loading'))


def version_label(variant):
    """A version as its row shows it: name, format and, when stated, its size."""
    size = variant.get('size_bytes')
    return '%s · %s%s' % (variant['label'], variant.get('format', '').upper(),
                          ' · ' + look.human_bytes(size) if type(size) is int and size > 0 else '')


def plan(paint, state, rect, view, item, row_width=None):
    """The footer for ``item`` this pass: ``(rect, rows, button_width, long_name)`` with ``rect`` grown to fit the note
    whole. ``long_name``: the version Add to scene adds is wider than its row (``row_width``), so the note leads with
    its whole name, format and size, wrapped (review 3910131d48d MUST 8: a long admitted filename stayed unreviewable)."""
    if item is None or busy(state, view, item):
        return rect, [], 0.0, False
    code = (view or {}).get('reason_code')
    if code not in (None, 'ACQUISITION_REQUIRED', 'SELECTION_REQUIRED'):
        return rect, [], 0.0, False
    variant = fab_ui.will_add(view)
    text = note(state, view, item, variant)
    long_name = bool(variant and row_width is not None and paint.measure(version_label(variant), 11) > row_width)
    if long_name:
        text = version_label(variant) + ('\n' + text if text else '')
    rows, height, width = layout(paint, rect, text, iface_('Add to scene'))
    return grown(rect, height), rows, width, long_name
