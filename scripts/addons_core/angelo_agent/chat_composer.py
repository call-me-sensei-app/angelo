# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat's composer: the draft, a held goal's chip, attachments, chosen tools and the toolbar (+, approval mode,
model, voice, send).

Drawn by ``chat_view.draw`` only once the chat can be used: while an empty chat
has no connection the connect options are the only call to action and there is
no composer; when a connection becomes ready it appears
with keyboard focus. Moved out of ``chat_view`` unchanged otherwise.

In a right-to-left interface the composer is mirrored like the rest of the chat,
except the typed text, its selection and the caret: they are a left-to-right text
field, like every Blender text field (``canvas_rtl.unmirrored``).
"""

import math
import sys
import time

from . import canvas_controls, canvas_rtl, chat_goal, chat_layout, composer_edit, composer_scroll  # noqa: F401
from . import composer_chips, planning_card, ui_tokens
from .text_layout import sentence_ends  # noqa: F401  (hint_rows; the hint suites read it here)
from .composer_fit import (APPROVAL_ICON_END, APPROVAL_TEXT_X, CHIP_GLYPH, CHIP_MAX, GAP, PLUS_END,  # noqa: F401
                           chip_glyph, footer_fit)   # The toolbar's fit (its size): callers read them here.
from .ui_text import iface_, n_

DRAFT_LEFT = 28   # The typed text's left edge, in the chat's layout units.
TEXT_RECT = 24   # The draft's viewport (``composer_scroll.place``) starts here and ends this far from the right.

# An attachment chip's second line, translated whole: its kind (a label per ``ReferenceStore.import_images`` kind, never
# the raw key) and its size, in the case the catalogue writes them (no upper-casing: it breaks Turkish and means
# nothing in caseless scripts).
CHIP_META = n_("{kind} · {size}")
KIND_LABELS = {"image": n_("Image"), "text": n_("Text"), "pdf": n_("PDF"), "gis": n_("GIS"), "asset": n_("3D asset"), None: n_("File")}
UNREADABLE = n_("Its text can't be read")   # The chip's line; its tooltip says why and what to do (``problem``).
# What each icon-only control is (``canvas_controls.label``): its tooltip, after a hover delay.
LABELS = {"attach": n_("Attach files and more"), "voice": n_("Talk with the agent by voice"),
          "voice_active": n_("End voice"), "send": n_("Send (Enter)"), "stop": n_("Stop"),
          "fast_on": n_("Fast mode is on: quicker replies that may cost more"),
          "fast_off": n_("Fast mode is off. Turn it on for quicker replies that may cost more."),
          "remove_reference": n_("Remove this attachment"), "remove_chosen": n_("Remove this tool"),
          "open_reference": n_("Mark up this picture")}


def kind_label(kind):
    """The message id naming an attachment's kind on its chip (``KIND_LABELS``; any other kind is a file)."""
    return KIND_LABELS.get(kind, KIND_LABELS[None])


def size_text(count_bytes):
    """An attachment's size, translated: whole kilobytes (at least 1) below a megabyte, else megabytes."""
    if count_bytes < 1024 * 1024:
        return iface_("{value} KB", value=str(max(1, math.ceil(count_bytes / 1024))))
    value = count_bytes / (1024 * 1024)
    return iface_("{value} MB", value=f"{value:.1f}" if value < 10 else f"{value:.0f}")


# The session-rail QA helper imports this bound. Hint fitting has no character limit.
WORD_MAX = math.inf
HEADER_GAP = 8   # Between the composer's top and the usage bar or history strip above it (``row_cap``).
HINT_ROWS = 8   # The draft's cap (``chat_layout.composer_layout``): a hint grows the composer as a draft does.


def hint(controller):
    """The composer's words while the draft is empty: why the chat waits and how back while its scene is not shown
    (``document_scene.notice``; R5-M-1, never a transcript row), else the field's own."""
    from .document_scene import notice
    return notice(controller) or (iface_("External client: approvals and Stop only")
                                  if getattr(controller, "external_client", "") else iface_("Do anything"))


def hint_width(width):
    """The width the draft and the hint wrap to in a chat ``width`` layout units wide (``chat_view.draw``): from
    ``DRAFT_LEFT`` to clear of the composer's scrollbar (``composer_scroll.BAR_CLEARANCE``)."""
    return max(40, width - TEXT_RECT - composer_scroll.BAR_CLEARANCE - DRAFT_LEFT)


def row_cap(height, attachment_rows, line_height, top):
    """The rows the composer may grow to in a chat ``height`` tall: ``HINT_ROWS`` (eight), fewer where the room under
    ``top`` (the usage bar and the history strip) holds fewer, never less than one; a longer draft scrolls inside them
    (``composer_scroll.cap``). 2.2.0 review C-S2: at 1024 x 700 and Resolution Scale 4 the composer grew under the
    chat's header."""
    _x, below, _width, least = chat_layout.composer_layout(400, 1, attachment_rows)["rect"]   # Its margin, first row and chips.
    room = height - top - HEADER_GAP - below - least
    return max(1, min(HINT_ROWS, 1 + int(room // max(1, line_height))))


def hint_rows(text, width, size, wrap, font, cap=HINT_ROWS):
    """``text`` as the composer shows it, every row, so no hint in any language is cut mid-sentence (the AWAY hint ran
    past a one-row clip: the session_rail GUI capture, 2026-10-25): wrapped as the chat wraps a message (``wrap``:
    ``chat_view.wrap`` in reading order, so Arabic rows come back visual, its first row first; break-it R5-L-1). In a
    chat too narrow for it within ``cap`` rows (``HINT_ROWS``, fewer in a short chat: ``row_cap``): the whole sentences
    that fit (the first, the fact, at least), then an ellipsis; else as much as fits with the ellipsis measured on its
    row (R5-L-2). A word is never broken inside: where a word is wider than the row (Resolution Scale 4: "anythi / ng",
    2.2.0 review C-S2), the hint is the whole words before it and an ellipsis, or that word shortened on one row."""
    from . import rtl_text
    # Sentences are read, not drawn; a filled-in unit keeps its isolate marks, so a cut sentence still lays it out
    # whole ("(old) Scene…", not "old) Scene)"; ``rtl_text.isolate``).
    visual = rtl_text.is_visual(text) or rtl_text.source_record(text) is not None
    logical = rtl_text.to_logical(text, isolates=True) if visual else text

    def rows(value):
        return [row.rstrip() for row, _ in wrap(value, hint_width(width), size, font, ordered=True)]

    def fits(cut):
        with rtl_text.probing():   # Only measured.
            return len(rows(logical[:cut].rstrip() + "\u2026")) <= cap
    from .text_layout import _tight, cluster_cut, word_spans
    spans = word_spans(logical)   # Words as the wrapper breaks them: at spaces and ZWSPs (Thai).

    def too_wide(start, end):
        word = logical[start:end]
        return not all(_tight(character) for character in word) and len(rows(word)) > 1

    with rtl_text.probing():
        wide = next((n for n, (start, end) in enumerate(spans) if too_wide(start, end)), None)
    if wide is not None:   # A word wider than a row: never broken inside it. The most whole words before it that fit.
        for start, end in reversed(spans[:wide]):
            with rtl_text.probing():
                last_fits = len(rows(logical[start:end] + "\u2026")) == 1
            if last_fits and fits(end):
                return rows(logical[:end].rstrip() + "\u2026")
        first = logical[slice(*spans[0])]   # Not even one whole word: the first, shortened on one row.
        low, high = 0, len(first)
        while low < high:
            middle = (low + high + 1) // 2
            cut = cluster_cut(first, middle, keep_first=False)
            with rtl_text.probing():
                one = len(rows(first[:cut] + "\u2026")) == 1
            low, high = (middle, high) if one else (low, middle - 1)
        return rows(first[:cluster_cut(first, low, keep_first=False)] + "\u2026")
    shown = rows(text)
    if len(shown) <= cap:
        return shown
    whole = [end for end in sentence_ends(logical) if fits(end)]
    if whole:
        return rows(logical[:whole[-1]] + "\u2026")
    low, high = 0, len(logical)   # The longest prefix that fits with its ellipsis (``fits(0)``: one row).
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if fits(middle) else (low, middle - 1)
    # Where the script allows a break at that end (``text_layout.line_break``: a space between spaced words, any
    # character in Chinese or Japanese), but never before the last row's own text: an earlier space keeps no less
    # than the rows above (break-it R4M1-R2-L-1: "Blender " and a long Chinese run kept only "Blender…").
    from .text_layout import line_break
    last = rows(logical[:low].rstrip() + "\u2026")[-1]
    shown_last = len(rtl_text.to_logical(last) if rtl_text.is_visual(last) else rtl_text.strip_isolates(last)) - 1
    first_on_last = rtl_text.marked_index(logical, len(rtl_text.strip_isolates(logical[:low])) - shown_last)
    cut = line_break(logical, low) if low else 0
    end = cut if first_on_last < cut <= low else cluster_cut(logical, low, keep_first=False)
    return rows(logical[:end].rstrip() + "\u2026")


def attachment_rows(controller, width=400):
    """The rows occupied by the retained composer content at this width."""
    return composer_chips.count(controller, width)


def composer_rows(draft, draft_lines, controller, width, size, wrap, font, cap=HINT_ROWS):
    """How many rows the composer holds: the draft's, or its hint's while the draft is empty (``chat_view.draw``)."""
    return len(draft_lines) if draft else len(hint_rows(hint(controller), width, size, wrap, font, cap))


def fit(view, state, controller, width, ceiling, draft, draft_lines, size, line_height, retained_rows, waiting):
    """Composer geometry below the room already reserved for the chat's other bands."""
    state["composer_cap"] = cap = row_cap(ceiling, retained_rows, line_height, 0)
    rows = min(cap, composer_rows(draft, draft_lines, controller, width, size, view.wrap, view._font, cap))
    geometry = chat_layout.composer_layout(width, rows, retained_rows)
    natural = geometry["rect"][3] + max(0, rows - 1) * (line_height - 22)
    height = composer_chips.fit_height(controller, geometry, ceiling, natural, retained_rows, rows, line_height, 0, waiting)
    return geometry, height


def cursor_position(line):
    """The caret as an index into ``line.body`` (a Python string). ``ConsoleLine.current_character`` is a character
    index already (RNA converts it from the native byte offset); only ``console.history_append`` takes bytes."""
    return max(0, min(len(line.body), line.current_character))


def set_draft(line, value, cursor):
    line.body = value[:32000]
    line.current_character = max(0, min(len(line.body), cursor))


def column_x(value, column, size, scale=None):
    """Where ``column`` of a draft row is drawn: the pen after ``value[:column]``, measured as ``chat_view.text``
    draws the row (``chat_view.measure``; ``scale``: the scale the row was drawn at, the draw's own by default).
    The caret, the selection and a click (``column_at``) all place columns here, so they agree with the glyphs."""
    from . import chat_view
    return DRAFT_LEFT + chat_view.measure(value[:max(0, column)], size, scale=scale, shaped=False)  # Drawn unshaped.


def column_at(value, x, size, scale=None):
    """The column of a draft row nearest ``x``: the inverse of ``column_x``."""
    return min(range(len(value) + 1), key=lambda column: abs(column_x(value, column, size, scale) - x))


def vertical_caret(rows, caret, up, size, scale=None, current=None, x=None):
    """The caret one wrapped row up (``up``) or down in ``rows`` ((text, offset), ...) from row ``current`` (the row
    the caret is drawn on; by default the last row starting at or before it): the column nearest the same x (``x``,
    the goal a run of Up and Down keeps, else the caret's own), as drawn at ``size`` and ``scale``. A row wrapped at
    a space ends before it (``composer_edit.line_end``)."""
    if current is None:
        current = max((i for i, (_, offset) in enumerate(rows) if offset <= caret), default=0)
    target = max(0, min(len(rows) - 1, current + (-1 if up else 1)))
    here = column_x(rows[current][0], caret - rows[current][1], size, scale) if x is None else x
    row, start = rows[target]
    # A row wrapped at a space ends before it; one wrapped inside a word or CJK text keeps its last character.
    space = target + 1 < len(rows) and rows[target + 1][1] == start + len(row) and row[-1:].isspace()
    return start + min(column_at(row, here, size, scale), len(row) - 1 if space else len(row))

def draw(state, ui, controller, *, geometry, composer_bottom, composer_height, line, draft, draft_lines, size,
         line_height, width, attachment_rows, connected, waiting=False):
    """The composer. ``waiting``: no account yet, so the field is dimmed without a caret and only the toolbar (the +
    menu, Angelo's navigation) acts."""
    from . import chat_view as view
    from .chat_settings import clean_options, selected_model
    from .chat_popovers import compact_name, effective_effort, effort_name, model_name, supports_fast
    cx, _, cw, _ = geometry["rect"]
    view.shape(cx, composer_bottom, cw, composer_height, ui_tokens.RAISED, geometry["radius"])
    state["composer_card"] = (cx, composer_bottom, cw, composer_height)   # Tooltips open clear of its text.
    if geometry.get("compact"):
        state.update(composer=(0, 0, 0, 0), draft_rows=[], draft_lines=draft_lines, font_size=size,
                     hint=hint(controller), hint_rows=[], text_scale=view._scale, caret_active=False)
        composer_scroll.place(state, (0, 0, 0, 0), 0, line_height, 0)
        if line:
            from . import composer_ime
            composer_ime.place(state, 0, 0, 0, False)
    else:
        chip_height = geometry.get("chip_height", attachment_rows * chat_layout.CHIP_PITCH)
        _draw_field(view, state, controller, composer_bottom, composer_height, line, draft, draft_lines,
                    size, line_height, width, chip_height, waiting, geometry)
    composer_chips.draw(view, state, controller, geometry, composer_height, width, attachment_rows)
    state["add_bottom"] = composer_bottom + composer_height + 8   # The + menu opens above the composer.
    options = clean_options(controller.state.get("options"))
    model = selected_model(controller)
    fast_supported = supports_fast(model)
    team = ui.connection_record(controller) if not (model or options["model"]) else None  # A team connection names itself.
    from .chat_start_states import default_label
    label = model_name(model) if model else options["model"] or (team["name"] if team and team.get("method") == "TEAM"
                                                                  else default_label(controller.selection_models))
    short_label = label
    label += " " + effort_name(effective_effort(model, options["effort"])) if model and model["efforts"] else ""
    label_inset = 21 if fast_supported else 9
    from .voice_ui import mic_visible
    show_mic = connected and mic_visible(controller)  # Off by default at 1.0; never shown where voice can't work.
    # During a turn a typed message has its own send arrow beside Stop: steered in, or queued (chat_pending).
    hold_send = controller.busy and bool(draft.strip() or controller.attachments) and controller.voice is None
    show_mic = show_mic and not hold_send   # Voice can't start during a turn; the arrow takes its place.
    show_chip = bool(connected or ui.ready_connections())  # With nothing connected, the Connect card replaces it.
    label_approval = {"ASK": n_("Ask for approval"), "READ_ONLY": n_("Read only"), "AUTO_BOUNDED": n_("Approve for me")}[options["approval"]]
    if options.get("planning"):   # Plan mode is Read only with its own name (plan_mode.rst).
        label_approval = planning_card.T.APPROVAL_LABEL
    elif controller.trusted_scripts:
        label_approval = n_("Trusted scripts")
    elif controller.always_allow_scripts:   # Auto with the person's Always allow scripts: say scripts run unasked.
        label_approval = n_("Approve for me · scripts allowed")
    full_label = label
    lead = geometry["plus_x"] - 36   # How far a narrow chat moved + (and the approval control) toward its edge.
    voice_active = controller.voice is not None or controller.status == "Starting voice"
    wanted_mic, wanted_hold, fit = show_mic, hold_send, None
    # The voice slot (the mic, or a turn's steer arrow) folds before the chip. Where no third button fits between +
    # and Send (``chat_layout.slot_fits``), it folds at once, and End voice takes Send's place while voice is on (Send
    # returns when it ends); nothing is ever drawn over + or Send (2.2.0 review C-M1).
    slot_room = chat_layout.slot_fits(geometry)
    places, slot_folded = chat_layout.kept_controls(geometry, voice_active, show_mic, hold_send)
    end_in_send = "send" not in places   # End voice in Send's place.
    for voice in ((slot_room,) if voice_active else (True, False) if (show_mic or hold_send) and slot_room else (False,)):
        chip_right = (geometry["mic_x"] if voice else geometry["send_x"] - 10) - 24
        fit = footer_fit(view, iface_(label_approval), label, short_label, label_inset, chip_right, show_chip, lead=lead,
                         compact=compact_name(model))
        if fit[2] or not show_chip:
            break
    approval_text, approval_shown, model_width, label = fit
    show_mic, hold_send = show_mic and voice, hold_send and voice
    # The voice slot folds where it has no room (``kept_controls``' list) or the chip needed its room (the loop above).
    chip_took_slot = slot_room and not voice_active and not voice
    # The shown names first, apart from the control keys: the extractor reads literals beside an iface_ call as text.
    approval_name, voice_name = iface_(label_approval), iface_(LABELS["voice"])
    send_name = draft.strip() or iface_(LABELS["send"])   # A turn's typed message.
    folded = [(control, shown) for control, shown, gone in (
        ("approval", approval_name, not approval_shown),
        ("voice", voice_name, "voice" in slot_folded or (wanted_mic and chip_took_slot)),
        ("send", send_name, "send" in slot_folded or (wanted_hold and chip_took_slot)),
        ("model", full_label, show_chip and not model_width)) if gone]
    send_value = (state.get("rules_sheet") or {}).get("shown")   # The rules text drawn on this frame, if editing it.
    state["composer_folded"] = tuple(folded)   # In the + menu instead (chat_destinations.folded_rows), in this order.
    state["composer_send_value"] = send_value
    state["model_label"] = full_label  # For window fixtures: the model and effort, as chosen.
    room = model_width - label_inset - 14   # Elided, down to the chip's glyph alone (its tooltip names the model).
    label = view.elide(label, room, 13) if label and view.measure(label[:1] + "…", 13) <= room else ""
    # For window fixtures: the widest the chip can be beside the approval icon alone, and its label's inset.
    state["model_chip_room"], state["model_label_inset"] = chip_right - APPROVAL_ICON_END - lead - GAP - 4, label_inset
    if model_width and not label:   # Its glyph alone: the chip hugs it (an empty capsule reads as a broken control).
        model_width = chip_glyph(label_inset)
    model_x = chip_right - model_width
    state["model_label_shown"] = label   # For window fixtures: what the chip draws.
    cy = geometry["toolbar_y"]
    plus = (geometry["plus_x"] - 14, cy - 14, 28, 28)
    view.icon("plus", geometry["plus_x"], cy, ui_tokens.TEXT)
    state["hits"].append((plus, "attach", None))
    canvas_controls.label(state, "attach", None, LABELS["attach"])
    state["approval_anchor"] = plus   # Folded into the + menu: its Approvals popover opens above + (chat_view).
    if approval_shown:
        view.icon("approval", geometry["approval_x"] + 5, cy, ui_tokens.MUTED)
        if approval_text:
            view.text(approval_text, APPROVAL_TEXT_X + lead, cy - 5, 13, ui_tokens.MUTED)
        # The control is its icon and its label: hover and focus outline what is drawn, never the empty run up to the
        # model chip (1.0.5 review: a ~470 px outline around a ~100 px label).
        approval_hit = APPROVAL_TEXT_X - 59 + (view.measure(approval_text, 13) + 10 if approval_text else 0)
        state["hits"].append(((59 + lead, cy - 14, approval_hit, 28), "approval", None))
        state["approval_anchor"] = (59 + lead, cy - 14, approval_hit, 28)   # Its Approvals popover opens above it.
        if not approval_text:   # Its icon alone in a narrow chat: the tooltip names the mode.
            canvas_controls.label(state, "approval", None, label_approval)
    state["picker_anchor"] = (model_x - 4, cy - 14, model_width + 10, 28) if model_width else plus
    if show_chip and model_width:
        view.shape(*state["picker_anchor"], ui_tokens.HIGHLIGHT, 14)
        if fast_supported:
            view.icon("fast", model_x + 7, cy, ui_tokens.TEAL if options["fast"] else ui_tokens.TEXT)
            state["hits"].append(((model_x - 4, cy - 14, 25, 28), "fast", None))
            canvas_controls.label(state, "fast", None, LABELS["fast_on" if options["fast"] else "fast_off"])
        if label:
            view.text(label, model_x + label_inset, cy - 5, 13, ui_tokens.MUTED)
        if label:
            view.icon("chevron", model_x + model_width - 4, cy, ui_tokens.MUTED)
        else:   # No room for a letter: the model's spark, the chevron its badge (uiux CW-8: a bare "⌄" read as expand).
            mark = model_x + model_width - 8   # Centred in the outline; beside Fast's icon where the model offers Fast.
            view.icon("model", mark, cy + 1, ui_tokens.MUTED)
            view.shape(mark + 3, cy - 10, 9, 7, ui_tokens.RAISED, 3.5)
            view.icon("chevron", mark + 7.5, cy - 6.5, ui_tokens.TEXT)
        state["hits"].append((state["picker_anchor"], "model", None))
        if label != full_label:   # Shortened or its glyph alone: the tooltip (and accessible name) is the whole name.
            canvas_controls.label(state, "model", None, full_label)
    if show_mic or voice_active:
        mx = places.get("voice", geometry["mic_x"])
        view.icon("mic", mx, cy, ui_tokens.RECORDING if voice_active else ui_tokens.TEXT)
        state["hits"].append(((mx - 14, cy - 14, 28, 28), "voice", None))
        canvas_controls.label(state, "voice", None, LABELS["voice_active" if voice_active else "voice"])
    if end_in_send:   # Dictating in a chat with room for two buttons: End voice is in Send's place.
        return
    if hold_send:
        view.shape(geometry["mic_x"] - 14, cy - 14, 28, 28, view.TEXT, 14)
        view.icon("arrow", geometry["mic_x"], cy, view.BG)
        state["hits"].append(((geometry["mic_x"] - 14, cy - 14, 28, 28), "send", send_value))
        canvas_controls.label(state, "send", None, LABELS["send"])
    enabled = bool(draft.strip() or controller.attachments or controller.busy)
    sx = geometry["send_x"]
    view.shape(sx - 14, cy - 14, 28, 28, ui_tokens.TEXT if enabled else ui_tokens.CONTROL_OFF, 14)
    if controller.busy:
        view.shape(sx - 4, cy - 4, 8, 8, ui_tokens.CANVAS, 2)
    else:
        view.icon("arrow", sx, cy, ui_tokens.CANVAS if enabled else ui_tokens.MUTED)
    state["hits"].append(((sx - 14, cy - 14, 28, 28), *(("stop" if controller.busy else "send", send_value) if enabled else (canvas_controls.DISABLED, canvas_controls.SEND_EMPTY))))
    if enabled:
        action = "stop" if controller.busy else "send"
        canvas_controls.label(state, action, None, LABELS[action])


def _draw_field(view, state, controller, composer_bottom, composer_height, line, draft, draft_lines, size,
                line_height, width, chip_height, waiting, geometry):
    """Place the scrollable draft or its hint between the chips and the toolbar."""
    from . import composer_ime
    caret = composer_ime.caret(state, line) if line else 0   # Inside a composition while an input method composes.
    from .composer_input import adopt, keep
    adopt(state, controller.state["id"])   # This chat's own scroll, from its first frame in this area.
    # The row the caret is drawn on: the earlier one at a wrap inside a word when the caret is upstream there.
    upstream = state.get("composer_upstream") == (draft, caret)
    caret_row = composer_edit.caret_row(draft_lines, caret, upstream)
    total = len(draft_lines) if draft else 0
    # Its own scroll: the caret's row only when the caret or the draft changed (composer_scroll; 1.0.9 report).
    first = composer_scroll.shown_first(state, draft_lines if draft else (), caret_row, (draft, caret, upstream),
                                        (width, size, view._scale))
    keep(state, controller.state["id"])   # As drawn here: another area showing this chat later starts from it.
    field_top = composer_bottom + composer_height - chip_height
    tight = geometry.get("tight_field")
    field_bottom = composer_chips.tray_bottom(geometry) if tight else composer_bottom + 48
    start_y = field_top - line_height - (0 if tight else 13)
    state["composer"] = (24, field_bottom, width - 48, field_top - 2 - field_bottom)
    rows = composer_scroll.cap(state)
    composer_scroll.place(state, (TEXT_RECT, start_y - (rows - 1) * line_height - 3, width - 2 * TEXT_RECT,
                                  rows * line_height),
                          start_y, line_height, total)
    state["draft_rows"] = [(value, offset, start_y - i * line_height)
                           for i, (value, offset) in enumerate(draft_lines[first:first + rows])]
    state["draft_lines"], state["font_size"] = draft_lines, size
    if not draft:
        state["hint"] = hint(controller)   # What a GUI check reads: the hint and its rows as drawn.
        state["hint_rows"] = hint_rows(state["hint"], width, size, view.wrap, view._font, composer_scroll.cap(state))
        state["hint_width"] = hint_width(width)   # The rows' width, so a check knows what this chat could hold.
        for index, row in enumerate(state["hint_rows"]):
            view.text(row, DRAFT_LEFT, start_y - index * line_height, size,
                      ui_tokens.DISABLED_TEXT if waiting else ui_tokens.MUTED)
    else:
        with canvas_rtl.unmirrored():
            _draw_draft(view, state, size, line_height, width)
            composer_ime.draw_marks(view, state, size, line_height)
            composer_scroll.draw_bar(view, state)   # With the text: a left-to-right field in every language.
    state["text_scale"] = view._scale  # The draft is measured, clicked and drawn at this one scale (view.measure).
    caret_shown = first <= caret_row < first + rows   # Scrolled away from it: no caret drawn over another row.
    state["caret_active"] = False
    if line and not waiting and state.get("focused", True) and caret_shown:
        state["caret_active"] = True
        if _caret_state[1]: _wake_caret_blink()
        value, offset = draft_lines[caret_row]
        _paint_caret(view, state, column_x(value, caret - offset, size),
                     start_y - (caret_row - first) * line_height, line_height)
    if line:   # The input method's candidate window at the caret, blinking or not (its row, scrolled away).
        value, offset = draft_lines[caret_row] if caret_shown and draft_lines else ("", caret)
        composer_ime.place(state, column_x(value, caret - offset, size) if caret_shown else DRAFT_LEFT,
                           start_y - ((caret_row - first) * line_height if caret_shown else 0) - 3, line_height - 3,
                           not waiting, line)


def _draw_draft(view, state, size, line_height, width):
    """The typed text and its selection, as laid out (never shaped or mirrored: the caret follows the characters)."""
    for value, offset, y in state["draft_rows"]:
        selected = None if state.get("composer_ime_shown") else state.get("selection")   # A composition takes its place.
        if selected:
            begin, end = max(offset, selected[0]), min(offset + len(value), selected[1])
            if end > begin:
                left = column_x(value, begin - offset, size)
                # An exact-fit wrap may consume a separator beyond the drawn row's width.
                right = min(column_x(value, end - offset, size), DRAFT_LEFT + hint_width(width))
                if right > left:
                    view.shape(left, y - 3, right - left, line_height, ui_tokens.SELECTION)
        view.text(value.rstrip(), DRAFT_LEFT, y, size, shaped=False)


_caret_state = [0, False]   # [reset generation, True while animate_popovers is in its 1.0 s idle sleep].


def _paint_caret(view, state, x, y, line_height):
    """Draw the caret now or, during a kept marble frame, replay it live over the blitted texture."""
    def draw_caret(_now=None):
        visible = caret_visible(state)
        state["_caret_blink_token"] = (_caret_state[0], visible)
        if visible:
            view.shape(x, y - 3, 1, line_height - 3, ui_tokens.TEXT)
    with canvas_rtl.unmirrored():
        marble = sys.modules.get(__package__ + ".marble_draw")
        marble.paint(state, draw_caret, mark=False) if marble and getattr(marble, "placing", None) else draw_caret()


def reset_caret_blink():
    """Forget stored caret blink phases when the chat view registers or unregisters."""
    _caret_state[:] = [_caret_state[0] + 1, False]


def caret_visible(state, now=None):
    """Whether ``state``'s caret is in its visible half-second phase (anchored to the last focus or edit)."""
    now = time.monotonic() if now is None else now
    anchor = state.get("caret_blink_at") if isinstance(state, dict) else None
    elapsed = now - anchor[0] if isinstance(anchor, tuple) and len(anchor) == 2 and anchor[1] is time.monotonic and now >= anchor[0] else now
    return (elapsed % 1.0) < 0.5


def _wake_caret_blink():
    """Switch ``animate_popovers`` out of its 1.0 s idle sleep when a caret becomes active."""
    _caret_state[1] = False
    timers = getattr(getattr(sys.modules.get("bpy"), "app", None), "timers", None)
    callback = getattr(sys.modules.get(__package__ + ".chat_view"), "animate_popovers", None)
    if timers is not None and callback is not None and timers.is_registered(callback):
        timers.unregister(callback); timers.register(callback, first_interval=0.1, persistent=True)


def touch_caret(state):
    """Reset the caret blink to visible right after focus or input, waking the blink timer if idle."""
    if isinstance(state, dict):
        state["caret_blink_at"] = (time.monotonic(), time.monotonic)
        state.pop("_caret_blink_token", None)
    if _caret_state[1]: _wake_caret_blink()


def _caret_blinking(state):
    """Whether ``state`` currently displays an active blinking composer caret."""
    if not isinstance(state, dict) or state.get("composer_hidden") or state.get("popover"):
        return False
    return (bool(state["focused"]) and state.get("caret_active", True)) if "focused" in state else bool(state.get("caret_active"))


def caret_blink_interval(manager, views):
    """Invalidate focused chat regions on half-second caret phase flips; return 0.1 s while active, else None."""
    from . import live_windows
    if not any(_caret_blinking(v) for v in views.values()):
        _caret_state[1] = True; return None
    _caret_state[1] = False
    now, frames = time.monotonic(), sys.modules.get(__package__ + ".marble_frames")
    for window in live_windows.windows(manager):
        for area in live_windows.areas(window):
            state = views.get(area.session_uid)
            if _caret_blinking(state) and state.get("_caret_blink_token") != (token := (_caret_state[0], caret_visible(state, now))):
                state["_caret_blink_token"] = token
                if (region := next((r for r in area.regions if r.type == 'WINDOW'), None)) is not None:
                    if frames is not None and not getattr(frames, "bypass", False) and area.session_uid in getattr(frames, "_kept", ()):
                        frames.request(area)
                    region.tag_redraw()
    return 0.1
