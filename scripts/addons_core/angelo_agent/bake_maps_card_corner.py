# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card's corner phases (running, done, stopping and stopped, failed), split from ``bake_maps_card``
(500-line rule): kept clear of what it bakes, folded when no corner is (doc/angelo/ui_kit.rst, "Cards that act on
objects"; 2.2.0 UI/UX audit CK-1).

The card acts on the objects it bakes, so it stands in the corner that hides least of them
(``card_keep_clear.place_corner``, through ``card_fold.layout``). Where every corner would hide more than a quarter of
them (a 1024 x 700 window), it opens folded to its title bar, the title saying what it holds ("Baking the texture
set · 30% · Crate_low"), and the whole title row opens it, as the chevron does; the person's choice stands. Its title
bar drags it, and it stays where it is let go (``BakeMapsCard.drag``). Main thread only (layout)."""

from . import card_fold, card_kit as kit
from .bake_maps_text import folder_text
from .ui_text import iface_, plural_

TITLE_BUTTONS = 2   # The chevron and the x, right of the title.


def heading(b, icon, title, subtitle, buttons=1):
    """The card's icon, title and subtitle, the text clear of its ``buttons`` round header buttons."""
    top = b.y
    b.icon(icon, b.pad, b.y, 40)
    text_x = b.pad + 54 * b.s
    text_w = b.width - text_x - (buttons * 32 + 16) * b.s
    b.paragraph(title, 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
    if subtitle:
        b.paragraph(subtitle, 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
    b.y = max(b.y, top + 40 * b.s) + 14 * b.s


def layout(card, view, region_w, region_h, scale, ui):
    """The corner phases' plan: where the person dragged it (``card.anchor``), else its keep-clear corner, folded or
    open by ``card_fold``'s rule."""
    from .ui_text import is_rtl

    def build(size, folded):
        return result(card, view, size, region_w, ui, folded)
    if card.anchor is not None:
        return kit.fit(lambda size: build(size, bool(card.fold.folded)).place(
            card.anchor[0], card.anchor[1], False, (region_w, region_h)), region_w, region_h, scale)
    return card_fold.layout(card.fold, build, region_w, region_h, scale, card.screen, is_rtl())


def phase_text(card):
    """``(icon, title, subtitle, parts)`` of the card's phase, translated: ``parts`` is what a folded title adds (its
    progress or files, then the objects it bakes)."""
    from . import bake_maps_card as text
    from .job_chat import STATUS_LABELS
    record = card.record or {}
    names = ", ".join(card.held.label(key) for key in card.objects[:3]) + (" …" if len(card.objects) > 3 else "")
    if card.phase == "running":
        files = record.get("detail", {}).get("files", 0)
        percent = int(100 * float(record.get("progress") or 0.0))
        return ("maps", iface_(text.RUNNING), iface_(text.RUNNING_WHY, maps=plural_(files, "{count} map",
                                                                                    "{count} maps"),
                                                     objects=", ".join(card.held.label(key)
                                                                       for key in card.objects[:3])),
                [iface_("{percent}%", percent=percent), names])
    if card.phase == "done":
        receipt = record.get("receipt", {})
        folder = receipt.get("output") or record.get("request", {}).get("output", "")
        count = receipt.get("maps", 0)
        return ("check", iface_(text.DONE), iface_(text.DONE_WHY, count=count, folder=folder_text(folder)),
                [plural_(count, "{count} map", "{count} maps"), names])
    if card.phase in {"stopping", "stopped"}:   # Stopping: at once, until the job says what it kept.
        stopped = card.phase == "stopped"
        note = record.get("receipt", {}).get("note", "") if stopped else ""
        return ("maps", iface_(text.STOPPED if stopped else STATUS_LABELS["stopping"]),
                iface_(note) if note else "", [names])
    # A job's reason is English for the agent; a fixed, catalogued one (a node's outputs changed since approval) is
    # shown in the interface language, any other as it is (iface_ without fields only looks the text up).
    reason = iface_(record["reason"]) if record.get("reason") else iface_(STATUS_LABELS.get(record.get("status"), ""))
    from . import bake_maps_writers as writers   # A queued start that found the file busy: its jobs, translated.
    busy = writers.busy_jobs(record.get("receipt") or {})
    return "alert", iface_(text.FAILED), writers.shown(busy) if busy else reason, [names]


def result(card, view, scale, region_w, ui, folded=False):
    """The corner card's Builder; ``folded``, only its title bar."""
    from . import bake_maps_card as text
    b = kit.Builder(view, scale, min(text.CORNER_WIDTH * scale, region_w - 40 * scale), ui, padding=22)
    icon, title, subtitle, parts = phase_text(card)
    if folded:
        b.heading(card_fold.title(title, parts), 17, width=b.inner - (TITLE_BUTTONS * 32 + 8) * b.s)
        b.title_handle(card.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("close")
        return b
    top = b.y
    heading(b, icon, title, subtitle, TITLE_BUTTONS)
    b.title_handle(card.drag_action, b.y - top)
    b.collapse_button("collapse", False)
    record = card.record or {}
    if card.phase == "running":
        b.progress(record.get("progress", 0.0))
        b.gap(14)
        b.buttons([("stop", None, iface_(text.STOP), "ghost", True),
                   ("close", None, iface_(text.CLOSE), "secondary", True)])
    elif card.phase == "done":
        if card.error:   # Use Baked Material's refusal (a target or material deleted since), or Open Folder's.
            b.notice(text.ERROR, card.error)
            b.gap(10)
        buttons = [("open", None, iface_(text.OPEN), "secondary", True)]
        if any(isinstance(name, str) for name in record.get("receipt", {}).get("materials") or []):
            buttons.append(("use", None, iface_(text.USE), "primary", True))
        b.buttons(buttons)
    elif card.phase == "failed" and retries(record):   # An image changed while it baked: the same bake again.
        b.buttons([("close", None, iface_(text.CLOSE), "secondary", True),
                   ("again", None, iface_("Try Again"), "primary", True)])
    else:
        b.buttons([("close", None, iface_(text.CLOSE), "primary", True)])
    b.close_button("close")
    return b


def retries(record):
    """Whether a failed job ended for a reason the same bake can clear: an image it bakes into changed while it baked
    (``bake_maps_steps.DESTINATION_CHANGED``), or its queued start found the file busy (WRITER_BUSY: once that job
    ends); the person's Try Again bakes the card's choices again."""
    from .bake_maps_spec import DESTINATION_CHANGED
    receipt = record.get("receipt") or {}
    return record.get("status") == "failed" and (record.get("reason") == DESTINATION_CHANGED
                                                 or receipt.get("error_code") == "WRITER_BUSY")
