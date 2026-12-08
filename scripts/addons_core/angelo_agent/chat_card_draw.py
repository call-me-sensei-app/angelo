# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat's decision cards: approvals, a native preview, a native job on a copy, the changes pill and the pointer
to an approval card out of view.

``chat_view`` builds a transcript block for each card with ``approval_block``,
``preview_block`` and ``job_block`` and hands drawing back to ``draw``. The
hits keep the actions ``chat_view.dispatch_action`` already routes (``approve``,
``decline``, ``review``, ``script_always_allow``, ``accept_native_preview``,
``discard_native_preview``, ``expand``, ``stop_native_job``): this module is
presentation only and never decides what is approved.

Cards share a measured layout for chips, title, body, Details and actions.
The approval height and draw share the title's prepared visual rows.
Details keep the exact review, including handles, and open on request.
Arabic mirrors the canvas and uses the proportional font for Details.
"""

from . import approval_disclosure, canvas_rtl, chat_card_chips, chat_selection, rtl_text, ui_tokens as tk
from .approval_families import PAID_TOOLS   # Approvals that spend API credits get the kit's paid chip.
from .chat_card_chips import CHIP_GAP, CHIP_H, LEFT
from .ui_text import iface_, join, n_, plural_

BUTTON_Y, BUTTON_H, ALWAYS_GAP = 26, 30, 40
REVIEW_INSET = 64  # approval_review prepares a program's rows at the region width less this.
UNAVAILABLE = n_("This preview is no longer available. Open Details to see what it did.")


def _view():
    from . import chat_view
    return chat_view


def _measure(value, size, font=None):
    """Width as drawn: the canvas lays out unscaled and draws under one scale factor (``chat_view._scale``)."""
    import blf
    view = _view()
    font = view._font if font is None else font
    scale = getattr(view, "_scale", 1.0) or 1.0
    blf.size(font, size * scale)
    return blf.dimensions(font, canvas_rtl.visual(value, remember=False))[0] / scale


def detail_font():
    """Mono for detail text, except in a right-to-left language: the mono font has no Arabic forms."""
    from .approval_review import detail_font as review_font
    view = _view()
    return review_font(view._font, view._mono)


def _body_height(rows, details, notes, size, line_height):
    """From the block top to the bottom of the last body row, including one title row."""
    height = 12 + 14 + CHIP_H + 12 + round(size * 1.9) + len(rows) * line_height
    if details:
        height += 12 + 16 + len(details) * line_height
    if notes:
        height += 10 + len(notes) * line_height
    return height


def _footer(always):
    """The card's button area: Run once / Approve and Decline, and ``always`` rows of standing-consent buttons above
    them (a count, or a truth value for one row)."""
    return 16 + BUTTON_Y + BUTTON_H + ALWAYS_GAP * int(always or 0)


def approval_block(controller, pending, area, width, size, line_height, expanded, state):
    """The transcript block for a pending approval (or None while its rows are being prepared)."""
    from . import approval_wait, chat_cards
    from .approval_review import details_preparing, review_card, review_token
    view = _view()
    opened = ("approval", pending.id) in expanded
    mono = detail_font()
    note_width = max(40, width - REVIEW_INSET)
    card = {}
    title, rows, detail_rows = review_card(pending, area.session_uid, note_width, size, view._font, view._mono,
                                          view.wrap, opened, scale=view._scale, transcript=card)
    if title is None:
        return None
    state["approval_review"] = review_token(pending)
    preparing = opened and not detail_rows and details_preparing(pending, area.session_uid)
    # Its muted notes: why it asks although the chat is in Auto (approval_wait), then a script's standing consent.
    from .review_again import note_rows
    always = (note_rows(pending, view.wrap, note_width, size - 1, view._font)   # Asked again: what changed.
              + approval_wait.reason_rows(controller, pending, view.wrap, note_width, size - 1, view._font)
              + approval_wait.until_rows(pending, view.wrap, note_width, size - 1, view._font)
              + tuple(chat_cards.always_allow_rows(controller, pending, view.wrap, note_width, size - 1, view._font)))
    buttons = chat_cards.standing_rows(chat_cards.always_allow_button(controller, pending), max(92, width - 64))
    script = pending.name == "angelo_execute_python"
    paid = pending.name in PAID_TOOLS
    attachment = pending.name == "angelo_attachment_file"
    picture = None
    if attachment:
        from .attachment_approvals import picture_path
        picture = picture_path(controller, pending.arguments)
    from .approval_families import approval_kind
    chip = approval_kind(pending.name, pending.arguments)   # What the card does; None: no kind chip.
    kind = (iface_("Script") if script else iface_("Background job") if pending.name.startswith("angelo_job_")
            else iface_(chip) if chip else None)
    card.update(detail_rows=detail_rows, script=script, preparing=preparing, always_rows=always, mono=mono, paid=paid,
                asked_again=bool(vars(pending).get("review_generation")), kind=kind, always_button=buttons,
                picture=picture, attachment=attachment, footer=approval_disclosure.footer_rows(   # Above Approve.
                    view, card.get("disclosure"), note_width, size))
    if "_transcript_text" in card:
        card["_transcript_layout"] = (note_width, size, view._font, view._scale, line_height)
    height = (_body_height(rows, detail_rows, always, size, line_height) + _footer(len(buttons))
              + approval_header(card, title, width, size) + approval_disclosure.footer_height(card, line_height))
    return ("approval", card, rows, height, pending.id, 0)


PREVIEW_TITLE = n_("Built on a copy of your scene")
JOB_TITLE = n_("Building your change")
PICTURE = 56   # The attached picture on a card that brings it in (2.2.0 audit RA-1): what the person approves.


def approval_header(card, title, width, size):
    """Store the prepared title and room shared by approval height and draw."""
    chips = _approval_chips(card)
    room = max(0, width - 2 * LEFT)
    picture = min(PICTURE, room) if card["picture"] and room > 2 else 0
    reserve = picture + 12 if picture else 0
    offset = picture if reserve and any(_chip_width(chip) > room - reserve for chip in chips) else 0
    reserve = 0 if offset else reserve
    if card["attachment"]:
        chips = chat_card_chips.fit(chips, room - reserve, _chip_width)
    header = card["title_rows"] = title.rows(_view(), width, size, reserve)
    card["picture_size"], card["header_chips"] = picture, chips
    card["header_offset"], card["header_reserve"] = offset, reserve
    return offset + title_extra(header, width, size, reserve) + chips_extra(chips, width, reserve)


def _plain_summary(descriptor):
    """A preview's result in plain words: what changes, how the checks went, what Accept does."""
    changes = descriptor.get("changes") or {}
    counts = {group: len(changes.get(group) or ()) for group in ("added", "modified", "removed")}
    parts = [plural_(counts["added"], "{count} object added", "{count} objects added") if counts["added"] else "",
             plural_(counts["modified"], "{count} object changed", "{count} objects changed") if counts["modified"] else "",
             plural_(counts["removed"], "{count} object removed", "{count} objects removed") if counts["removed"] else ""]
    lines = [join(part for part in parts if part) or iface_("No objects change.")]
    names = [str(entry.get("name")) for entry in changes.get("added") or () if isinstance(entry, dict) and entry.get("name")]
    if names:
        shown = rtl_text.literal(", ".join("“" + name + "”" for name in names[:3]))
        lines.append(iface_("New: {names}", names=shown) if len(names) <= 3
                     else iface_("New: {names} and {count} more", names=shown, count=len(names) - 3))
    checks = descriptor.get("checks") or ()
    if isinstance(checks, dict):
        checks = [value if isinstance(value, dict) else {"status": value} for value in checks.values()]
    statuses = [check.get("status", check.get("passed")) for check in checks if isinstance(check, dict)]
    passed = sum(1 for status in statuses if status is True or str(status).lower() in {"pass", "passed", "ok"})
    if statuses:
        lines.append(plural_(len(statuses), "The check passed", "All {count} checks passed") if passed == len(statuses)
                     else iface_("{passed} of {total} checks passed", passed=passed, total=len(statuses)))
    if changes.get("truncated") or changes.get("uncertain"):
        lines.append(iface_("Some changes could not be read back. Open Details before you accept."))
    lines.append(iface_("Accept applies it as one Undo step. Nothing in your scene changes until then."))
    return rtl_text.join_lines(*lines), counts


def preview_block(descriptor, key, width, size, line_height, expanded, available):
    from .agent_workspace_ui import control_lines
    view = _view()
    summary, counts = _plain_summary(descriptor)
    inputs = (max(40, width - REVIEW_INSET), size, view._font, view._scale)
    rows = chat_selection.wrap(summary, *inputs)
    detail_rows = ()
    if key in expanded:
        detail = "\n".join(control_lines(descriptor.get("arguments", {}), iface_("Exact submitted controls"),
                                         target_labels=descriptor.get("target_labels")))
        detail_rows = view.wrap(detail, max(40, width - REVIEW_INSET), size - 1, view._mono)
    image = 0
    if (descriptor.get("changes") or {}).get("views"):
        image = round(min(260, (width - 64) * 9 / 16)) + 34
    card = dict(descriptor, detail_rows=detail_rows, available=available, image_height=image, counts=counts,
                mono=detail_font(), _transcript_text=summary, _transcript_layout=(*inputs, line_height))
    height = (_body_height(rows, detail_rows, (), size, line_height) + image + _footer(False)
              + title_extra(iface_(PREVIEW_TITLE), width, size) + chips_extra(_preview_chips(card), width))
    return ("native_preview", card, rows, height, key, 0)


def _step(descriptor):
    progress = descriptor.get("progress")
    if isinstance(progress, dict):
        done = progress.get("completed", progress.get("completed_units"))
        total = progress.get("total", progress.get("total_units"))
        if type(done) in (int, float) and type(total) in (int, float) and total > 0:
            return max(0.0, min(1.0, done / total)), iface_("Step {current} of {total}", current=int(done), total=int(total))
    elif type(progress) in (int, float) and 0 <= progress <= 100:
        return progress / 100, iface_("{percent}% done", percent=int(progress))
    return None, iface_("Getting ready")


def job_block(descriptor, width, size, line_height):
    view = _view()
    fraction, step = _step(descriptor)
    body = iface_("Nothing in your scene changes until you apply the result. Stop takes effect between steps.")
    rows = view.wrap(step + "\n" + body, max(40, width - REVIEW_INSET), size, view._font)
    card = dict(descriptor, fraction=fraction)
    height = (_body_height(rows, (), (), size, line_height) + 18 + _footer(False)
              + title_extra(iface_(JOB_TITLE), width, size) + chips_extra(_job_chips(), width))
    return ("native_job", card, rows, height, descriptor["call_id"], 0)


def _over(color, base=None):
    """A translucent token composited over the card: the canvas draws its shapes without blending."""
    base = tk.PANEL if base is None else base
    alpha = color[3]
    return tuple(color[i] * alpha + base[i] * (1 - alpha) for i in range(3)) + (1,)


def _chip(x, y, label, fill, color):
    view = _view()
    w = _measure(label, 11) + 20
    view.shape(x, y, w, CHIP_H, _over(fill), CHIP_H / 2)
    view.text(label, x + 10, y + 6, 11, color)
    return x + w + CHIP_GAP


def _card(bottom, top, width, rail):
    view = _view()
    view.shape(16, bottom + 12, width - 32, top - bottom - 24, tk.LINE, 13)
    view.shape(17, bottom + 13, width - 34, top - bottom - 26, tk.PANEL, 12)
    if rail:  # "Needs you": the amber rail on the reading-start edge (mirrored with the canvas).
        view.shape(17, bottom + 13, 4, top - bottom - 26, rail, 2)


def _rows(rows, x, y, size, line_height, band, color=None, font=None, *, shaped=True, selection=None):
    color = tk.TEXT if color is None else color
    for index, row in enumerate(rows):
        if band[0] - line_height <= y <= band[1]:
            if selection and selection[1] in selection[0].get("transcript_documents", {}):
                chat_selection.draw_line(_view(), *selection, (index, 0), row.value, x, y, size, color, font,
                                         height=line_height, row=row)
            else:
                _view().text(row[0].rstrip(), x, y, size, color, font, shaped=shaped)
        y -= line_height
    return y


def _code(rows, y, width, size, line_height, band, font):
    """Detail rows in a framed block; ``y`` is the block's top. Returns the cursor below it."""
    view = _view()
    height = 16 + len(rows) * line_height
    view.shape(24, y - height, width - 48, height, tk.LINE, 9)
    view.shape(25, y - height + 1, width - 50, height - 2, tk.DETAIL_FILL, 8)
    first = max(0, int((y - 8 - band[1]) // line_height))  # Rows above the viewport are skipped, not drawn.
    _rows(rows[first:first + int(band[1] / line_height) + 2], 32, y - 8 - line_height + 6 - first * line_height,
          size - 1, line_height, band, tk.MUTED, font, shaped=False)
    return y - height


def _button(state, x, y, label, action, value, kind, size=13):
    """A primary (teal), secondary (panel) or ghost (text) button; returns its right edge."""
    view = _view()
    w = max(92 if kind != "ghost" else 0, _measure(label, size) + 28)
    rect = (x, y, w, BUTTON_H)
    if kind == "primary":
        view.shape(*rect, tk.TEAL, 8)
        view.text(label, x + 14, y + 10, size, tk.INK)
    elif kind == "secondary":
        view.shape(*rect, tk.LINE, 8)
        view.shape(x + 1, y + 1, w - 2, BUTTON_H - 2, tk.PANEL_HOVER, 7)
        view.text(label, x + 14, y + 10, size, tk.TEXT)
    elif kind == "disabled":
        view.shape(*rect, tk.PANEL_HOVER, 8)
        view.text(label, x + 14, y + 10, size, tk.DISABLED_TEXT)
    else:
        view.text(label, x + 14, y + 10, size - 1, tk.MUTED)
    state["hits"].append((rect, action, value))
    return x + w + 10


def _status(x, y, kind, label):
    return chat_card_chips.draw_status(_view(), x, y, kind, label)


TITLE_ROWS = 2   # A card's title wraps onto a second row in a narrow chat rather than losing its words (audit RA-7).

def title_room(width, reserve):
    room = max(40, width - 72 - reserve)
    return min(room, max(0, width - 64 - reserve))


def title_rows(title, width, size, reserve=0, *, source=None, filename=None):
    """The measured title in at most ``TITLE_ROWS``, retaining a quoted name when possible."""
    view = _view()
    room = title_room(width, reserve)
    if room <= 0:
        return ("",)

    def measure(part):
        return view.measure(part, size + 3, shaped=False)
    if source is None and (canvas_rtl.has_rtl(title) or canvas_rtl.rtl_text.strip_isolates(title) != title):
        source = canvas_rtl.rtl_text.logical_for_cut(title)
    logical, literals = source if source is not None else (title.rstrip(), None)
    return tuple(canvas_rtl.limited_source_rows(logical, literals, measure, room, TITLE_ROWS, keep_name=True, filename=filename))


def chip_rows(chips, width, reserve=0):
    """A card's chips in rows that end before its picture (``chat_card_chips.rows``)."""
    from .chat_card_chips import rows
    return rows(chips, width, reserve, _chip_width)


def _chip_width(chip):
    """``(kind, label)``: the kit's status chip; ``(label, fill, color)``: a count/kind tag (``_chip``)."""
    from . import ui_kit_status
    return ui_kit_status.chip_size(_view(), chip[0], 1.0, chip[1])[0] if len(chip) == 2 else _measure(chip[0], 11) + 20


def chips_extra(chips, width, reserve=0):
    """The height a card gains for its chip rows past the first."""
    return (len(chip_rows(chips, width, reserve)) - 1) * (CHIP_H + CHIP_GAP)


def title_extra(title, width, size, reserve=0):
    """The height a card gains for its title's rows past the first."""
    rows = title if isinstance(title, tuple) else title_rows(title, width, size, reserve)
    return (len(rows) - 1) * round((size + 3) * 1.3)


def _header(top, chips, title, width, size, reserve=0):
    """Draw chips and the title (prepared visual rows or a label). Return the y below it."""
    view = _view()
    lines = chip_rows(chips, width, reserve)
    for index, line in enumerate(lines):
        x = 32
        for chip in line:
            y = top - 26 - CHIP_H - index * (CHIP_H + CHIP_GAP)
            x = _status(x, y, *chip) if len(chip) == 2 else _chip(x, y, *chip)
    top -= (len(lines) - 1) * (CHIP_H + CHIP_GAP)
    title_size = size + 3
    baseline = top - 26 - CHIP_H - 12 - round(size * 1.9) + (round(size * 1.9) - title_size) / 2 + 3
    rows = title if isinstance(title, tuple) else title_rows(title, width, size, reserve)
    for row in rows:
        view.text(row, 32, baseline, title_size, tk.TEXT, shaped=False)
        baseline -= round(title_size * 1.3)
    return top - 26 - CHIP_H - 12 - round(size * 1.9) - (len(rows) - 1) * round(title_size * 1.3)


def _approval_chips(card):
    asked = iface_("Asked again") if card.get("asked_again") else iface_("Needs your approval")
    kind = (("paid", iface_("Uses API credits")),) if card.get("paid") else (
        ((card["kind"], tk.PANEL_HOVER, tk.MUTED),) if card["kind"] else ())
    return (("needs_you", asked),) + kind


def _preview_chips(card):
    return (("preview", iface_("Preview · not applied")), *_count_chips(card["counts"]))


def _job_chips():
    return (("running", iface_("Working on a copy")),)


def draw(role, message, rows, key, top, bottom, ctx):
    {"approval": _draw_approval, "native_preview": _draw_preview, "native_job": _draw_job}[role](
        message, rows, key, top, bottom, ctx)


def _draw_approval(message, rows, key, top, bottom, ctx):
    from . import chat_cards
    state, controller, width, size, line_height = ctx["state"], ctx["controller"], ctx["width"], ctx["size"], ctx["line_height"]
    band = ctx["band"]
    _card(bottom, top, width, tk.AMBER)
    picture, extent = message.get("picture"), message.get("picture_size", 0)
    if extent:   # At the right of the chips and the title, framed as every picture in the chat.
        from .studio_media_tiles import picture as draw_picture
        x, y = width - LEFT - extent, top - 22 - extent
        _view().shape(x, y, extent, extent, tk.PANEL_HOVER, min(8, extent / 2))
        draw_picture(picture, (x + 1, y + 1, extent - 2, extent - 2))
    chips = message["header_chips"] if "header_chips" in message else _approval_chips(message)
    y = _header(top - message.get("header_offset", 0), chips, message["title_rows"],
                width, size, message.get("header_reserve", 0))
    y = _rows(rows, 32, y - line_height + 6, size, line_height, band, tk.SUBTITLE,
              shaped="_transcript_text" not in message, selection=(state, key)) + line_height - 6
    # What the card shows, for QA state asserts (the rows' text and the font they are drawn in).
    state["last_detail_rows"] = tuple(row[0] for row in message["detail_rows"])
    state["last_detail_font"] = message["mono"]
    if message["detail_rows"]:
        y = _code(message["detail_rows"], y - 12, width, size, line_height, band, message["mono"])
    if message["always_rows"]:
        y = _rows(message["always_rows"], 32, y - 10 - line_height + 6, size - 1, line_height, band, tk.MUTED)
    standing = message.get("always_button") or ()
    for index, row in enumerate(standing):   # Top row first, each ALWAYS_GAP above the next.
        for button, offset in row:
            chat_cards.draw_always_allow(key, state, 32 + offset, bottom + BUTTON_Y + ALWAYS_GAP * (len(standing) - index)
                                         + approval_disclosure.footer_height(message, line_height), button)
    # Approve, under its disclosure's copy, disabled while that is not whole on screen (approval_disclosure).
    review_first = message["script"] and key not in controller.reviewed_calls
    primary = ((iface_("Review & run once") if review_first else iface_("Run once")) if message["script"]
               else iface_("Approve"))
    x = (_button(state, 32, bottom + BUTTON_Y, primary, "approve", key, "primary")
         if approval_disclosure.footer(message, state, key, bottom + BUTTON_Y + BUTTON_H, line_height, size, _view()) and not state.get("approval_pointer")   # The pill holds every grant (chat_covers).
         else approval_disclosure.withheld(_view(), 32, bottom, BUTTON_Y, BUTTON_H, primary, _measure, width))
    x = _button(state, x, bottom + BUTTON_Y, iface_("Decline"), "decline", key, "secondary")
    shown = ("approval", key) in ctx["expanded"]
    if message["script"]:
        toggle = iface_("Hide code") if shown else iface_("Show code")
    else:  # Opened Details that are still being prepared say so; partial rows are never drawn.
        toggle = (iface_("Preparing details…") if message["preparing"] else iface_("Hide details")) if shown else iface_("Show details")
    _button(state, x, bottom + BUTTON_Y, toggle, "review", key, "ghost")


def _count_chips(counts):
    chips = []
    for group, label, color in (("added", n_("+{count} added"), tk.TEAL), ("modified", n_("~{count} changed"), tk.AMBER),
                                ("removed", n_("−{count} removed"), tk.CORAL)):
        if counts.get(group):
            chips.append((iface_(label, count=counts[group]), (*color[:3], 0.16), color))
    return chips


def _draw_preview(message, rows, key, top, bottom, ctx):
    state, controller, width, size, line_height = ctx["state"], ctx["controller"], ctx["width"], ctx["size"], ctx["line_height"]
    band = ctx["band"]
    view = _view()
    _card(bottom, top, width, None)
    y = _header(top, _preview_chips(message), iface_(PREVIEW_TITLE), width, size)
    if message["image_height"]:
        h = message["image_height"] - 34
        rect = (32, y - 10 - h, width - 64, h)
        view.shape(*rect, tk.DETAIL_FILL, 10)
        if not ctx["draw_image"](message, rect, controller):
            view.text(iface_("The picture of this preview is not available. Open Details for the result."),
                      44, y - 10 - h / 2, 11, tk.MUTED)
        view.text(iface_("Solid shading · final materials may look different"), 32, y - h - 26, 10, tk.MUTED)
        y -= message["image_height"]
    y = _rows(rows, 32, y - line_height + 6, size, line_height, band, tk.SUBTITLE,
              shaped="_transcript_text" not in message, selection=(state, key)) + line_height - 6
    if message["detail_rows"]:
        _code(message["detail_rows"], y - 12, width, size, line_height, band, message["mono"])
    value = (controller.state["id"], message["preview_id"])
    available = message["available"]
    x = 32
    for label, action, kind in ((iface_("Accept"), "accept_native_preview", "primary"),
                                (iface_("Discard"), "discard_native_preview", "secondary")):
        if available:
            x = _button(state, x, bottom + BUTTON_Y, label, action, value, kind)
        else:  # Disabled with its reason, never a dead control.
            x = _button(state, x, bottom + BUTTON_Y, label, "disabled", UNAVAILABLE, "disabled")
    _button(state, x, bottom + BUTTON_Y, iface_("Hide details") if message["detail_rows"] else iface_("Details"),
            "expand", key, "ghost")


def _draw_job(message, rows, key, top, bottom, ctx):
    state, controller, width, size, line_height = ctx["state"], ctx["controller"], ctx["width"], ctx["size"], ctx["line_height"]
    view = _view()
    _card(bottom, top, width, None)
    y = _header(top, _job_chips(), iface_(JOB_TITLE), width, size)
    track = (32, y - 8, width - 64, 4)
    view.shape(*track, tk.LINE, 2)
    if message["fraction"] is not None and message["fraction"] > 0:
        view.shape(track[0], track[1], max(4, track[2] * message["fraction"]), 4, tk.TEAL, 2)
    _rows(rows, 32, y - 18 - line_height + 6, size, line_height, ctx["band"], tk.SUBTITLE)
    _button(state, 32, bottom + BUTTON_Y, iface_("Stop"), "stop_native_job", controller.state["id"], "secondary")


PILL_TOP, PILL_STEP, PILL_H = 8, 43, 35   # The pills over the composer (draw_pills): first top, spacing, height.


def pills_room(changes, consent):
    """The room the transcript leaves over the composer for the pills ``draw_pills`` stacks there, each when shown:
    the standing consent's line and the changes pill (break-it review of ca6f5ff137d, S4: the line lay over the
    transcript's last rows and took their presses)."""
    shown = int(bool(changes)) + int(bool(consent))
    return PILL_TOP + PILL_STEP * (shown - 1) + PILL_H + 23 if shown else 28


def draw_pills(state, width, y, transcript_top, changed, changed_files, added, removed, consent=None):
    """The chat's pills: the standing script consent's line over the composer at ``y`` while one runs this chat's
    scripts unasked (``consent``: ``chat_cards.standing_line``), the changes pill above it (or at ``y``) when
    anything changed, and the pointer to an approval card scrolled out of view under ``transcript_top``
    (``approval_wait.draw_pointer``)."""
    from . import approval_wait, chat_cards
    if consent:
        chat_cards.draw_standing_line(state, width, y, *consent)
        y += PILL_STEP
    if changed or changed_files:
        draw_changes_pill(state, width, y, changed, changed_files, added, removed)
    approval_wait.draw_pointer(state, width, transcript_top)


def draw_changes_pill(state, width, y, changed, changed_files, added, removed):
    """The "N objects changed  +A −R" pill above the composer; every part is measured, never offset by guesswork."""
    view = _view()
    label = (iface_("{objects} · {files} changed", objects=plural_(changed, "{count} object", "{count} objects"),
                    files=plural_(changed_files, "{count} file", "{count} files")) if changed and changed_files
             else plural_(changed, "{count} object changed", "{count} objects changed") if changed
             else plural_(changed_files, "{count} file changed", "{count} files changed"))
    plus, minus = "+" + str(added), "−" + str(removed)
    label_width, plus_width, minus_width = _measure(label, 14), _measure(plus, 13), _measure(minus, 13)
    pill_width = min(width - 32, 12 + label_width + 10 + plus_width + 8 + minus_width + 14)
    x = (width - pill_width) / 2
    view.shape(x, y, pill_width, 35, tk.LINE, 14)
    view.shape(x + 1, y + 1, pill_width - 2, 33, tk.PANEL, 13)
    view.text(view.elide(label, max(20, pill_width - plus_width - minus_width - 44), 14), x + 12, y + 12, 14, tk.MUTED)
    right = x + pill_width - 14
    view.text(minus, right - minus_width, y + 12, 13, tk.CORAL)
    view.text(plus, right - minus_width - 8 - plus_width, y + 12, 13, tk.TEAL)
    state["hits"].append(((x, y, pill_width, 35), "changes", None))
