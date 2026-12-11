# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat's welcome card and provider notices, drawn inside the native chat canvas.

An empty chat without a connection lists the connect options of
``first_run.connect_options`` (the Angelo team's row first, from
``team_account_ui.welcome_row``; then detected subscriptions and an API key,
unless the managed policy allows only team connections) and a quiet link to
Preferences.
A connected empty chat offers example prompts and, under them, one tip
(``first_run.TIP``) that links to the website's docs section explaining it. A
provider limit or connection failure gets a readable headline with Switch
connection.

Every choice is drawn the same way, as the console's ghost button: a faint
fill and a hairline (``ghost``). A sign-in in progress turns its row teal with a
spinner and a Cancel button; a failure keeps the row, says why in coral, and a
click tries again. Hover, pressed and focus states come from
``canvas_controls``; "More options in Preferences" and the tip are links, drawn
by one function (``_draw_link``).

Layout is measured with the real font: every string is translated first, rows
wrap instead of truncating, and button rows flow onto more lines, so longer
languages fit. Drawing reads only cached state (statuses, flows, the
transcript); it never touches disk, starts processes or changes Blender data.
"""

import math
import time

import bpy
import gpu

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard)
from . import canvas_controls, chat_welcome_scroll, first_run, quick_connect, ui_tokens as tk
from . import welcome_fit
from .chat_welcome_model import model_card, notice as _notice
from .display_text import shown
from .ui_text import iface_, join, n_

# Colours are ui_tokens roles read where they are drawn: a ghost row is veil(0.04) with a HAIRLINE rim, a row at
# work TEAL at these alphas, a failure CORAL.
GHOST_ALPHA = 0.04
WORKING_ALPHA = 0.10
WORKING_LINE_ALPHA = 0.55
PAD = 14
CEILING_GAP = chat_welcome_scroll.CEILING_GAP   # Header bottom (its token row) to the heading's first baseline.
MIN_EXAMPLES = 3   # A welcome that doesn't fit drops examples from the end down to these.


def _options(ui):
    from . import team_account_ui
    ready = {r["mode"] for r in ui.connections().records.values() if ui.connection_ready(r)}
    rows = first_run.connect_options(ui._authentication.status, ready, team=team_account_ui.welcome_row())
    return team_account_ui.team_only_options(rows)


def _width(view, text, size):
    return view.measure(text, size)  # As drawn.


_lines = welcome_fit.lines


def _option_status(option):
    item = quick_connect.flow(option["value"]) if option["action"] == "welcome_connect" else None
    working = (item is not None and item["phase"] not in {"failed", "done"}) or bool(option.get("busy"))
    return item, working, ("welcome_cancel" if item else option.get("cancel")) if working else None


def _option_lines(view, option, column, size):
    """Translated (label, note, note colour, working, cancel action) of one connect option.

    Working is a Connect flow in progress or a row marked ``busy`` (the team sign-in); its Cancel
    button runs ``welcome_cancel`` for a Connect flow, else the row's own ``cancel`` action, if any.
    """
    item, working, cancel = _option_status(option)
    feedback = quick_connect.feedback(option["value"], item)
    label = feedback if working and item else shown(option["label"])
    if item and item["phase"] == "failed":
        note, colour = feedback, tk.CORAL
    elif working and item:
        note, colour = "", tk.MUTED  # The label already says what is happening.
    else:   # A lost team sign-in reads as needing the person (team_chat: ``attention``), never as the invitation.
        note, colour = shown(option["note"]), tk.AMBER if option.get("attention") else tk.MUTED
    spinner_room = 20 if working else 0
    least = max(welcome_fit.word_width(view, label, size) + spinner_room,
                welcome_fit.word_width(view, note, size - 3))
    pad = welcome_fit.inset(column, PAD, least, 4)
    inner = column - 2 * pad
    return (_lines(view, label, inner - spinner_room, size), _lines(view, note, inner, size - 3), colour,
            working, cancel, pad, feedback or (note if working else ""))


def _option_height(lines, size):
    labels, notes, _, _, cancel, _, _ = lines
    return PAD + len(labels) * (size + 6) + len(notes) * (size + 2) + (size + 18 if cancel else 0) + PAD - 4


def _option_blocks(view, options, column, size, room):
    blocks, heights = [], []
    for option in options:
        lines = _option_lines(view, option, column, size)
        natural = _option_height(lines, size)
        compact = size + 4 <= room < natural
        blocks.append(("option", option, lines))
        heights.append(min(room, size + 12) if compact else natural)
        if compact and lines[-1]:  # Running or failed: the readable status scrolls with the Connect or Cancel row.
            feedback = _lines(view, lines[-1], column - 8, size - 3)
            blocks.append(("feedback", lines[2], feedback))
            heights.append(len(feedback) * (size + 2))
    return blocks, heights


def ghost(view, rect, radius, working=False):
    """The console's ghost button: a faint fill and a hairline; teal while something runs."""
    gpu.state.blend_set('ALPHA')  # Text drawing resets blending; the fill is translucent.
    view.shape(*rect, tk.alpha(tk.TEAL, WORKING_ALPHA) if working else tk.veil(GHOST_ALPHA), radius)
    canvas_controls.ring(*rect, radius, 1, tk.alpha(tk.TEAL, WORKING_LINE_ALPHA) if working else tk.HAIRLINE)


def spinner(view, cx, cy, radius=7):
    """Eight dots, the brightest turning; still with Reduce Motion."""
    still = getattr(bpy.context.preferences.view, "use_reduce_motion", False)
    head = 0 if still else int(time.monotonic() * 10) % 8
    gpu.state.blend_set('ALPHA')
    for index in range(8):
        angle = math.radians(90 - index * 45)
        alpha = 1 - ((head - index) % 8) * 0.11
        view.shape(cx + radius * math.cos(angle) - 1.6, cy + radius * math.sin(angle) - 1.6, 3.2, 3.2,
                   tk.alpha(tk.TEAL, alpha), 1.6)


def pill_button(view, hits, label, x, y, size, action, value, room=None):
    """A small ghost pill with a centred label; returns its width."""
    pad = 12 if room is None else welcome_fit.inset(room, 12, _width(view, label, size), 4)
    label = label if room is None else view.elide(label, room - 2 * pad, size)
    width = _width(view, label, size) + 2 * pad
    rect = (x, y, width, size + 12)
    ghost(view, rect, rect[3] / 2)
    view.text(label, x + pad, y + 7, size)
    hits.append((rect, action, value))
    return width


def draw_empty(state, ui, width, height, floor, size, connected):
    """Heading plus either the connect options or example prompts, between ``floor`` (the composer's top) and
    ``height`` (the header's bottom): fitted, then scrolled inside that room when nothing more can give way."""
    from . import chat_view as view
    hits = state["hits"]
    title, title_size = iface_("What would you like to make?"), min(21, size + 5)
    from . import connection_access, team_chat
    if connected:
        line = iface_("Try one of these, or describe anything. Your scene stays visible while the agent works.")
    elif not connection_access.personal_allowed():  # No personal account may be used now: the team is the way in.
        line = iface_("Angelo starts once your team's connection is ready. Your scene stays visible while the agent works.")
    else:
        line = iface_("Connect an AI account to start. Your scene stays visible while the agent works.")
    least = max(welcome_fit.word_width(view, title, title_size), welcome_fit.word_width(view, line, size - 1) + 2 * PAD)
    column = min(420, width - 2 * welcome_fit.inset(width, 24, least, 4))
    left = (width - column) / 2
    heading = _lines(view, title, column, title_size)
    subtitle = _lines(view, line, column, size - 1)
    # On the team's connection the chat says so, in one designed line.
    team_line = team_chat.ready_line(ui.connection_record()) if connected else None
    team_label = shown(team_line) if team_line else ""
    team_mark = bool(team_label) and welcome_fit.word_width(view, team_label, size - 1) <= column - 40
    team_inset = 36 if team_mark else min(PAD, column / 8)
    team_lines = _lines(view, team_label, column - team_inset - 4, size - 1)
    state["team_ready_line"] = str(team_line) if team_line else None  # For window fixtures.
    if connected:
        state["drawn_options"] = []
        example_pad = min(PAD, column / 8)
        blocks = [("example", index, _lines(view, iface_(prompt), column - 2 * example_pad, size - 1))
                  for index, prompt in enumerate(first_run.suggestions())]
        heights = [len(lines) * (size + 4) + 18 for _, _, lines in blocks]
    else:
        options = _options(ui)
        state["drawn_options"] = [(o["id"], o["label"], o["note"]) for o in options]  # For window fixtures.
        blocks, heights = _option_blocks(view, options, column, size, height - floor)
        if [option["id"] for option in options] == ["api_key"]:  # Say which CLI would enable one-click connect.
            blocks.insert(0, ("text", None, _lines(view, iface_(first_run.NO_CLI), column, size - 2)))
            heights.insert(0, len(blocks[0][2]) * (size + 4) + 10)
    # One tip under the examples, linked to the docs section that explains it.
    tip = _lines(view, iface_(first_run.TIP), column, size - 3) if connected else []
    banner = len(team_lines) * (size + 4) + 20 if team_lines else 0
    # Connected but no model: why, and the one action that fixes it (chat_start_states), above the examples.
    card = model_card(ui, ui.get_controller(), state) if connected else None
    state["drawn_model_card"] = card["title"] if card else None  # For window fixtures.
    card_height = _notice(view, card, left, 0, column, state, False)[0] + 14 if card else 0
    personal = connection_access.personal_allowed()   # The one rule (connection_access.personal_refusal_now).
    label = iface_("More options") if connected else iface_("More options in Preferences")
    more = _lines(view, label, column, size - 3) if not connected or (team_line and personal) else []
    if more and _link_height(len(more), size) > height - floor:
        more = [view.elide(label, column, size - 3)]   # Keep a whole keyboard stop in a one-row viewport.
        canvas_controls.label(state, "settings", None, label)

    def total():
        return (len(heading) * (size + 12) + len(subtitle) * (size + 6) + 14 + sum(h + 10 for h in heights)
                + (banner + 4 if banner else 0) + card_height + (_link_height(len(tip), size) if tip else 0)
                + (_link_height(len(more), size) if more else 0))

    # The block fits between the composer (``floor``) and the header (``height``: its token row's bottom), whatever
    # the window (uiux CW-5: at 1024 x 700 the heading drew over the token row). What gives way, in order: the tip,
    # examples from the end (three stay), the subtitle to its first sentence; what still doesn't fit scrolls inside
    # that room (wheel, trackpad, Tab), clipped to it, a scrollbar showing where (``chat_welcome_scroll``).
    room = height - CEILING_GAP - floor
    if total() > room and tip:
        tip = []
    while total() > room and connected and len(blocks) > MIN_EXAMPLES:
        blocks.pop()
        heights.pop()
    if total() > room and len(subtitle) > 1:   # Its first sentence whole (review W-S2: no sentence cut).
        subtitle = _lines(view, chat_welcome_scroll.first_sentence(line), column, size - 1)
    overflow = max(0, round(total() - room))
    viewport = state["welcome_viewport"] = (0, floor, width, max(0, height - floor))
    offset = chat_welcome_scroll.revealed(state, max(0, min(overflow, state.get("welcome_offset", 0))), overflow, viewport,
                                          (connected, card and card["title"], bool(team_line)))
    state["welcome_offset"], state["welcome_overflow"] = offset, overflow
    state["welcome_fit"] = dict(tip=bool(tip), blocks=len(blocks), subtitle_lines=len(subtitle), overflow=overflow)
    state["drawn_tip"] = (first_run.TIP, first_run.TIP_URL) if tip else None
    start = chat_welcome_scroll.first_baseline(height, floor, min(21, size + 5))
    y = start + offset if overflow else min(max(min(height * 0.62, start), floor + total() + 40), start)
    state["welcome_fit"].update(ceiling=height, top=y + min(21, size + 5), baseline=y, start=y - offset,
                                heading_size=min(21, size + 5), heading=heading[:1])   # start: unscrolled.
    first_hit = len(hits)
    with chat_welcome_scroll.clip(view, viewport):
        _draw_block(view, state, hits, heading, team_lines, team_inset, team_mark, banner, subtitle, card,
                    card_height, blocks, heights, tip, more, left, column, y, size)
        if overflow:
            from . import ui_kit_rows
            ui_kit_rows.draw_scrollbar(view, viewport, 1.0, viewport[3] + overflow, viewport[3], offset)
    hits[first_hit:] = chat_welcome_scroll.keep(state, hits[first_hit:], viewport, offset)   # Out of the room: Tab only.


def _draw_block(view, state, hits, heading, team_lines, team_inset, team_mark, banner, subtitle, card,
                card_height, blocks, heights, tip, more, left, column, y, size):
    for line in heading:
        view.text(line, left, y, min(21, size + 5))
        y -= size + 12
    if team_lines:  # Teal like a running row, with a check: the team is ready.
        rect = (left, y - banner + size + 2, column, banner - 6)
        ghost(view, rect, 12, working=True)
        if team_mark:
            view.icon("check", left + 20, rect[1] + rect[3] / 2, tk.TEAL)
        for index, line in enumerate(team_lines):
            view.text(line, left + team_inset, rect[1] + rect[3] - 10 - size + 2 - index * (size + 4), size - 1)
        y -= banner + 4
    for line in subtitle:
        view.text(line, left, y, size - 1, tk.MUTED)
        y -= size + 6
    y -= 14
    if card:
        _notice(view, card, left, y, column, state, True)
        y -= card_height
    for (kind, value, lines), block_height in zip(blocks, heights):
        if kind == "example":
            rect = (left, y - block_height, column, block_height)
            ghost(view, rect, 12)
            for index, line in enumerate(lines):
                view.text(line, left + min(PAD, column / 8), y - 22 - index * (size + 4), size - 1)
            hits.append((rect, "welcome_example", value))
        elif kind == "text":
            for index, line in enumerate(lines):
                view.text(line, left, y - 14 - index * (size + 4), size - 2, tk.MUTED)
        else:
            _draw_connect_block(view, state, kind, value, lines, (left, y - block_height, column, block_height), size)
        y -= block_height + 10
    if tip:
        y -= _draw_link(view, state, tip, y, size, "url", first_run.TIP_URL, left)
    if more:
        _draw_link(view, state, more, y, size, "settings", None, left)


def _link_height(count, size):
    return 22 + (count - 1) * (size + 1)


def _draw_link(view, state, lines, y, size, action, value, left=24):
    """The card's one link style, as in the console: mint and underlined, brighter on hover.

    Draws wrapped ``lines`` (already translated) from ``y`` down, one hit for all of them, and returns the
    height used.
    """
    lit = canvas_controls.state_of(state, action, value) in {"hover", "pressed"}
    colour = tk.LINK_HOVER if lit else tk.LINK
    widest = 0
    for index, line in enumerate(lines):
        width = _width(view, line, size - 3)
        widest = max(widest, width)
        baseline = y - 12 - index * (size + 1)
        view.text(line, left, baseline, size - 3, colour)
        view.stroke(left, baseline - 3, left + width, baseline - 3, colour, 1)
    height = _link_height(len(lines), size)
    state["hits"].append(((left - 4, y + 3 - height, widest + 8, height), action, value))
    canvas_controls.style(state, action, value, "link")
    return height


def _draw_option(view, state, option, lines, rect, size):
    labels, notes, colour, working, cancel, pad, feedback = lines
    hits = state["hits"]
    x, bottom, column, block_height = rect
    ghost(view, rect, 12, working)  # One style for every choice; the order says which comes first.
    if block_height < _option_height(lines, size):
        value = option["value"]
        action = cancel if working else option["action"]
        if cancel == "welcome_cancel":
            value = (value, quick_connect.flow(value)["token"])
        label = iface_("Cancel") if cancel else feedback if working else shown(option["label"])
        fitted = view.elide(label, column - 8, size)
        view.text(fitted, x + 4, bottom + (block_height - size) / 2 + 2, size)
        if action:
            hits.append((rect, action, value))
            if feedback or fitted != label:
                canvas_controls.label(state, action, value, join((label, feedback), "\n") if feedback else label)
        return
    y = bottom + block_height - PAD - size + 2
    if working:
        spinner(view, x + column - pad - 8, y + size / 2 - 1)
    for line in labels:
        view.text(line, x + pad, y, size)
        y -= size + 6
    for line in notes:
        view.text(line, x + pad, y + 2, size - 3, colour)
        y -= size + 2
    if cancel:
        value = (option["value"], quick_connect.flow(option["value"])["token"]) if cancel == "welcome_cancel" else option["value"]
        pill_button(view, hits, iface_("Cancel"), x + pad, y - 12, size - 3, cancel, value, room=column - 2 * pad)
    elif not working:
        hits.append((rect, option["action"], option["value"]))


def _draw_connect_block(view, state, kind, value, lines, rect, size):
    if kind == "option":
        _draw_option(view, state, value, lines, rect, size)
    else:
        x, bottom, _, height = rect
        for index, line in enumerate(lines):
            view.text(line, x + 4, bottom + height - size - index * (size + 2), size - 3, value)


def _flow(view, items, width, size, x0=16, gap=8, row_height=30):
    """Button rectangles placed left to right, wrapping to new rows; returns (placed, total height)."""
    placed, x, row = [], x0, 0
    for label, action, value in items:
        button = min(width - 2 * x0, _width(view, label, size - 2) + 24)
        if x > x0 and x + button > width - x0:
            x, row = x0, row + 1
        placed.append(((x, row, button), label, action, value))
        x += button + gap
    rows = row + 1 if placed else 0
    return placed, rows * (row_height + gap)


def _draw_flow(view, hits, placed, top, size, row_height=30, gap=8):
    for (x, row, button), label, action, value in placed:
        y = top - (row + 1) * (row_height + gap) + gap
        ghost(view, (x, y, button, row_height), row_height / 2)
        view.text(view.elide(label, button - 20, size - 2), x + 12, y + 10, size - 2)
        hits.append(((x, y, button, row_height), action, value))


def notice_for(message, latest):
    """The display-only notice for an error row; actions only on the latest row. Stored text is unchanged."""
    if message.get("role") != "error":
        return None
    found = first_run.notice(message.get("text"))
    if not found:
        return None
    return dict(found, actions=latest)


def _notice_items(ui, controller):
    """Switch connection, plus Connect/Use for each detected subscription this chat isn't using.

    Without a usable connection the row above the composer already offers the
    connect options, and a picker with nothing in it would be a dead button.
    """
    if not ui.connection_available() or not ui.ready_connections():
        return []
    current = controller.selection_provider
    return [(iface_("Switch connection"), "welcome_switch", None)] + [
        (shown(option["label"]), option["action"], option["value"]) for option in _options(ui)
        if option["action"] == "welcome_connect" and option["value"] != current]


notice_items = _notice_items  # The transcript's notice cards (chat_notices) draw these as kit buttons.


def _sign_in_flow(controller):
    return quick_connect.reconnect_flow(controller)


def sign_in_body(ui, controller, body):
    """The existing flow's visible progress or retry reason, only for this notice's chat and connection."""
    item = _sign_in_flow(controller)
    if item and item["phase"] == "failed":
        return iface_(item["reason"], **item["fields"])
    if item and item["phase"] in first_run.CONNECT[controller.selection_provider]["phases"]:
        return iface_(first_run.phase_text(item["phase"], controller.selection_provider))
    return body


def sign_in_items(ui, controller):
    """Reconnect this chat's exact subscription, even if the last status check still says connected."""
    current = controller.selection_provider
    record = ui.connections().records.get(controller.selection_connection_id)
    items = []
    item = _sign_in_flow(controller)
    for option in _options(ui):
        if option["action"] == "welcome_team":
            items.append((shown(option["label"]), option["action"], option["value"]))
        elif (option["action"] == "welcome_connect" and option["value"] == current
              and record and record["mode"] == current
              and __import__(f"{__package__}.provider_registry", fromlist=["is_native_signin"]).is_native_signin(record["mode"])):
            # A request can expose an expired token before the cached status does. "Use" only rebinds;
            # AI Providers' reconnect operator starts login for this record's actual native/private profile.
            if item and item["phase"] not in {"failed", "done"}:
                items.append((iface_("Cancel"), "welcome_reconnect_cancel", item["token"]))
            else:
                label = first_run.CONNECT[current]["connect"] if item and item["phase"] == "failed" else n_("Sign in again")
                items.append((iface_(label), "welcome_reconnect", record["id"]))
    return items


def actions_height(notice, ui, controller, width, size):
    """Vertical space an error row reserves for its notice actions."""
    from . import chat_view as view
    if not notice or not notice["actions"]:
        return 0
    return _flow(view, _notice_items(ui, controller), width, size)[1] + 8


def draw_notice_actions(state, ui, controller, bottom, width, size):
    from . import chat_view as view
    placed, flow_height = _flow(view, _notice_items(ui, controller), width, size)
    _draw_flow(view, state["hits"], placed, bottom + 8 + flow_height, size)


def dispatch(context, controller, state, action, value):
    from . import ui
    if action == "welcome_connect":
        grant_guard.clicked(bpy.ops.angelo).quick_connect(mode=value)   # The person's click (grant_guard).
    elif action == "welcome_reconnect":
        if controller.selection_connection_id != value:
            return  # The chat changed since these notice hits were drawn.
        if 'FINISHED' in grant_guard.clicked(bpy.ops.angelo).connection_signin('EXEC_DEFAULT', connection_id=value):
            quick_connect.watch_reconnect(ui, controller, value)
    elif action == "welcome_reconnect_cancel":
        quick_connect.cancel_reconnect(ui, controller, value)
    elif action == "welcome_cancel":
        if isinstance(value, tuple) and len(value) == 2:
            bpy.ops.angelo.quick_connect_cancel(mode=value[0], flow_token=value[1])
    elif action == "welcome_team":
        from . import team_account_ui
        team_account_ui.welcome_action(value)
    elif action == "welcome_team_cancel":
        bpy.ops.angelo.team_cancel_sign_in()
    elif action == "welcome_api_key":
        quick_connect.watch_key_form(ui, controller)
        from .providers_sheet import open_over_chat  # The connection sheet over the 3D view (never Preferences).
        open_over_chat(method='API_KEY')
    elif action == "welcome_example":
        bpy.ops.angelo.chat_example(index=value)
        state["focus_request"] = True
    elif action == "welcome_choose_model":   # The model card's action: the model list, as from the composer.
        from . import chat_view
        if open_models(ui, controller):
            chat_view.show_popover(context, "models")
    elif action == "welcome_retry_models":
        bpy.ops.angelo.refresh_models()
    elif action == "welcome_switch":
        from . import chat_view
        if ui.ready_connections():
            chat_view.show_popover(context, "models")
    elif action == "welcome_continue_file":   # A waiting chat's offer to continue on its file's copy elsewhere.
        from . import document_offer
        document_offer.continue_with_open_file(controller, ui)


def open_models(ui, controller):
    """Bind the chat and load its models before the model list opens; a failure becomes the chat's notice row."""
    if not (ui.connection_available() or ui.ready_connections()):
        return False
    try:
        if not controller.busy and ui.connection_available():
            ui.prepare_controller()
            controller = ui.get_controller()
        if not controller.models and not controller.models_loading:
            controller.refresh_models()
        ui.refresh_connected_models()
    except (RuntimeError, ValueError, OSError) as error:
        from .display_text import error_notice
        controller.emit("message", {"role": "error", **error_notice(error)})
        return False
    return True
