# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A step row's title in the room its chip and Show Report leave it.

``form``: Show Report's form for the whole chat, chosen once per layout from the chat's width (2.2.0 UI/UX audit
FX-11): the words where every report step's title fits beside them and its chip, else a page icon on every row, so
two rows of one kind never look different. ``lay_out``: the title wrapped to two lines where one would cut it, the
second elided only past that, and the extra height the row takes. Both measure as ``chat_rows.draw`` draws: the
chip at ``chat_rows.chip``'s size, the link at ``step_reports``', the title from the row's icon, with a grouped
row's indent, since a step may be folded into a work group after it is laid out (``chat_rows.group_blocks``).
"""

from . import activity_text, step_reports

TEXT, ICON = "text", "icon"
LINES = 2          # A title wraps to this many lines, then elides.
INDENT = 18        # chat_rows.INDENT: a step inside an open group.


def _chip_width(view, status):
    from . import ui_kit_status
    from .ui_text import iface_
    kind, label = activity_text.CHIP.get(status, ("done", None))
    return ui_kit_status.chip_size(view, kind, 1.0, iface_(label) if label else None)[0]


def _title_room(view, message, width, size, form, indent=INDENT):
    """The width the title has: the row less its margins, ``indent``, the icon, the chip and the link."""
    right = width - 16 - _chip_width(view, activity_text.step_status(message)) - 10
    if step_reports.card_name(message) is not None:
        right -= step_reports.link_width(view, size, form) + 12
    return right - (16 + indent + 24)


def form(messages, width, size, view=None):
    """``TEXT`` where every finished report step in ``messages`` keeps its whole title beside the words, else
    ``ICON``: one form for the chat at this width. Measured with ``view`` (the chat's, loaded only when a report
    step is there)."""
    for message in messages:
        if isinstance(message, dict) and message.get("role") == "activity" \
                and step_reports.card_name(message) is not None:
            if view is None:
                from . import chat_view as view
            title = activity_text.step_title(message)
            if view.measure(title, size) > _title_room(view, message, width, size, TEXT):
                return ICON
    return TEXT


def _lines(view, title, room, size):
    """``title`` in at most ``LINES`` logical rows of ``room`` (each drawn shaped, as a one-line title is), the last
    the rest of it elided; None when it fits on one."""
    if view.measure(title, size) <= room:
        return None
    rows = list(view.wrap(title, room, size, view._font, False))
    lines = [value.strip() for value, _ in rows[:LINES - 1]]
    lines.append(view.elide(title[rows[LINES - 1][1]:].strip(), room, size) if len(rows) > LINES else
                 rows[-1][0].strip())
    return lines


def lay_out(view, message, width, size, line_height, state):
    """``message`` with its title's lines (``_title_lines``) and the height they add (``_title_extra``) where its
    room would cut it, and the same inside an open work group (``_title_grouped``: lines and height, which
    ``chat_rows.group_blocks`` takes when it folds the step in); unchanged where the title fits both ways."""
    title, chosen = activity_text.step_title(message), state.get("step_report_form", TEXT)
    laid = [_lines(view, title, max(40, _title_room(view, message, width, size, chosen, indent)), size)
            for indent in (0, INDENT)]
    if laid == [None, None]:
        return message
    extra = [(len(lines) - 1) * (line_height - 2) if lines else 0 for lines in laid]
    return dict(message, _title_lines=laid[0], _title_extra=extra[0], _title_grouped=(laid[1], extra[1]))


def grouped(message, height):
    """``(message, height)`` for a step folded into an open work group: its title laid out for the group's indent."""
    if "_title_grouped" not in message:
        return dict(message, _grouped=True), height
    lines, extra = message["_title_grouped"]
    return (dict(message, _grouped=True, _title_lines=lines, _title_extra=extra),
            height - message.get("_title_extra", 0) + extra)


def draw_title(view, message, label, x, right, baseline, size, colour, line_height):
    """The title from its first baseline: its laid-out lines, else one line elided to ``right``."""
    lines = message.get("_title_lines")
    if not lines:
        view.text(view.elide_name(label, max(20, right - x), size), x, baseline, size, colour)   # Both ends of a quoted name.
        return
    for index, line in enumerate(lines):
        view.text(view.elide(line, max(20, right - x), size), x, baseline - index * (line_height - 2), size, colour)
