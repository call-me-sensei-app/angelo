# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex-style native chat canvas in its own editor, never over the 3D viewport.

Uses Blender's GPU/font API, not a browser, embedded terminal or screenshot UI.
Console remains the native text-input backing store and a readable fallback.
"""

from collections import OrderedDict
import functools
import math
import sys
import time
import traceback
from pathlib import Path

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from .input_policy import modal_options, refresh_move
from .overlay_holds import holds_covered, keep_ahead
from . import canvas_controls, canvas_pixels, canvas_rtl, canvas_wrap, chat_card_draw, chat_cards, chat_composer, chat_goal, chat_welcome, scissor_rect, text_layout
from . import chat_fast_confirm, connect_settle, grant_gestures, grant_guard  # noqa: E402  (only the person grants: a click, a drag, a focused key)
from . import approval_arming, approval_wait, chat_rows, chat_blocks, chat_history, chat_guard, chat_notices, review_again, chat_replies, chat_scrollbar, live_windows, marble_draw, scroll_input, ui_tokens
from . import chat_reconnect, composer_chips, composer_ime, composer_input, composer_scroll
from . import chat_pending, chat_start_states, composer_mention_ui, rules_sheet  # Pending, progress rows; @ list; Rules page.
from . import chat_cover_input, chat_covers, chat_overlays_ahead  # What the canvas paints over its controls takes all.
from . import canvas_focus, chat_focus_reach, chat_key_arming, chat_welcome_scroll, ui_tokens as tk
from . import chat_changes, chat_selection, composer_keys, learn_card_draw, message_time
from .chat_icons import icon  # noqa: F401  The chat's line icons (chat_icons): chat_view.icon, as before.
from .ui_text import iface_, is_rtl, plural_
from .chat_changes import change_counts, file_counts
from .chat_titles import tool_title  # Re-exported: console and ui read titles through this module.
from .chat_hit_testing import clip_rect, clipped_hits, contains, release_active
from .chat_drop import defer_console_drop  # Re-exported for window fixtures.
from .chat_input_blocked import clear_blocked_notice, note_blocked_click, over_overlay  # The modal calls them.
from .chat_composer import cursor_position, set_draft  # Re-exported: drop, quick connect and fixtures use them.

_handler = None
_shader = None
_font = 0
_mono = 0
_views = {}
_scroll = {}
_modals = set()
_enabled = False
_scale = 1.0  # The canvas's one scale factor while it draws (ui_scale); layout is in unscaled pixels.
_input_generation = 0
_caret_phase = None  # half-second caret phase last invalidated for (blink redraw; chat_composer draws it)
last_error = None
_errors = {}   # area number -> its latest draw's failures (chat_guard), so one chat's clean draw hides no other's.
draw_count = 0
draw_seconds = 0.0  # The last whole draw's time: marble_host keeps its redraws to a share of the main thread.

# Colours are ui_tokens roles read as drawn (``themed``); old names forward for chat_guard and flow_menu.
TOKEN_NAMES = {"BG": "CANVAS", "CARD": "RAISED", "USER": "BUBBLE", "TEXT": "TEXT", "MUTED": "MUTED",
               "LINE": "HIGHLIGHT", "POPOVER": "MENU", "BLUE": "TEAL"}
__getattr__ = tk.forward(TOKEN_NAMES, __name__)


_SHAPE_BATCH_LIMIT = _STROKE_BATCH_LIMIT = 256
_shape_batches = OrderedDict()
_stroke_batches = OrderedDict()


def shape(x, y, width, height, color, radius=0):
    if width <= 0 or height <= 0:
        return
    canvas_controls.note_shape(x, y, width, height, radius, color)
    if min(width, height) < 4:   # A hairline (the caret, a divider) covers a device pixel (canvas_pixels).
        x, y, width, height = canvas_pixels.covered(x, y, width, height, gpu.matrix.get_model_view_matrix())
    if color[3] < 1:
        gpu.state.blend_set('ALPHA')  # Text drawing resets blending; a translucent fill needs it back.
    radius = max(0.0, min(radius, width / 2, height / 2))
    win = getattr(getattr(globals().get("bpy"), "context", None), "window", None)
    key = (win.session_uid if win is not None else 0, width, height, radius)
    batch = _shape_batches.get(key)
    if batch is not None:
        _shape_batches.move_to_end(key)
    else:
        vertices, indices = canvas_pixels.rounded_rect_mesh(width, height, radius)
        batch = batch_for_shader(_shader, 'TRIS', {"pos": vertices}, indices=indices)
        _shape_batches[key] = batch
        if len(_shape_batches) > _SHAPE_BATCH_LIMIT:
            _shape_batches.popitem(last=False)
    with gpu.matrix.push_pop():
        gpu.matrix.translate((x, y))
        _shader.bind()
        _shader.uniform_float("color", color)
        batch.draw(_shader)


def ui_scale():
    """The chat's one scale factor: the interface scale with the display's pixel size (Preferences > Interface)."""
    return max(0.5, min(4.0, getattr(bpy.context.preferences.system, "ui_scale", 1.0) or 1.0))


def restore_link(width, label_width):
    """A user row's "Restore snapshot" link, right-aligned under the bubble by the label's drawn width:
    ``(text x, (hit x, hit width))``, the hit covering the label with 16 px either side."""
    x = width - 16 - label_width
    return x, (x - 16, label_width + 32)


def measure(value, size=14, font=None, scale=None, shaped=True):
    """``value``'s width in layout units as ``text`` draws it: shaped as ``text`` shapes it (``shaped``), rasterised
    at ``size * scale`` (``_scale`` while the chat draws), then scaled back. Glyph advances are whole pixels at the
    drawn size, so a width measured at the unscaled size drifts from the drawn text by up to half a pixel per glyph:
    every caret, selection, click-to-caret and wrap measures here, never with ``blf`` at the unscaled size."""
    font, scale = _font if font is None else font, _scale if scale is None else scale
    blf.size(font, size * scale)
    return blf.dimensions(font, canvas_rtl.visual(value, remember=False) if shaped else value)[0] / scale


def text(value, x, y, size=14, color=None, font=None, shaped=True):
    font, scale = _font if font is None else font, _scale
    value = canvas_rtl.visual(value) if shaped else value
    width = measure(value, size, font, shaped=False) if canvas_rtl.mirrored() else 0  # Already shaped above.
    blf.size(font, size * scale)  # Glyphs rasterised at the scaled size stay sharp under the scaled matrix.
    with canvas_rtl.upright(x, width) as x, gpu.matrix.push_pop():   # Popped even when drawing raises.
        gpu.matrix.scale((1 / scale, 1 / scale))
        blf.position(font, x * scale, y * scale, 0)
        blf.color(font, *(tk.TEXT if color is None else color))
        blf.draw(font, value)


def wrap(value, width, size, font, ordered=True):
    """Measured wrapping with source offsets for drafts (``ordered=False``); right-to-left rows come back visual.
    Measured as ``text`` draws (``measure``), so a row that fits when wrapped fits when drawn."""
    return _wrap(value, width, size, font, ordered, _scale)


_wrap = canvas_wrap.wrap


def _clear_wrap():
    _wrap.cache_clear()
    canvas_wrap.wrap_prefix.cache_clear()


wrap.cache_clear = _clear_wrap


def iter_wrap(value, width, size, font, ordered=True, *, scale=None):
    """Streaming rows at the supplied draw scale, or the chat's scale for off-frame preparation."""
    return canvas_wrap.iter_wrap(value, width, size, font, ordered, ui_scale() if scale is None else scale)


def wrap_prefix(value, width, size, font, limit, ordered=True, *, scale=None):
    """Cached prefix of at most ``limit`` rows at the draw scale (pending bubbles during steady streaming frames)."""
    return canvas_wrap.wrap_prefix(value, width, size, font, ordered, ui_scale() if scale is None else scale, limit)


def _scissor(*rect):
    """``canvas_rtl.scissor`` in window pixels: the canvas lays out unscaled (``_scale``), a scissor is not."""
    return canvas_rtl.scissor(*rect, scale=_scale)   # Mirrored, then scaled, then each edge to its nearest pixel.


def layout_height():
    """The current chat's region height in the units used by its hits and canvas tooltips."""
    return bpy.context.region.height / _scale


def inside(rect, x, y):   # Half-open, as a release is checked (chat_hit_testing.contains).
    return contains(rect, x, y)


def stroke(x1, y1, x2, y2, color=None, thickness=1.2):
    color = tk.MUTED if color is None else color
    vx, vy = x2 - x1, y2 - y1
    length = math.hypot(vx, vy)
    if not length:
        return
    if color[3] < 1:
        gpu.state.blend_set('ALPHA')
    thickness = canvas_pixels.thick(thickness, gpu.matrix.get_model_view_matrix())   # At least a pixel thick.
    win = getattr(getattr(globals().get("bpy"), "context", None), "window", None)
    key = (win.session_uid if win is not None else 0, round(vx, 3), round(vy, 3), round(thickness, 3))
    batch = _stroke_batches.get(key)
    if batch is not None:
        _stroke_batches.move_to_end(key)
    else:
        dx, dy = -vy * thickness / length / 2, vx * thickness / length / 2
        points = [(dx, dy, 0), (vx + dx, vy + dy, 0), (vx - dx, vy - dy, 0), (-dx, -dy, 0)]
        batch = batch_for_shader(_shader, 'TRIS', {"pos": points}, indices=[(0, 1, 2), (0, 2, 3)])
        _stroke_batches[key] = batch
        if len(_stroke_batches) > _STROKE_BATCH_LIMIT:
            _stroke_batches.popitem(last=False)
    with gpu.matrix.push_pop():
        gpu.matrix.translate((x1, y1))
        _shader.bind()
        _shader.uniform_float("color", color)
        batch.draw(_shader)


def elide(value, width, size=14):
    return canvas_rtl.elide(value, lambda part: measure(part, size), width)


def elide_name(value, width, size=14):
    """``elide`` for a line that quotes a name: the name loses its middle before the line loses its end."""
    return canvas_rtl.elide_name(value, lambda part: measure(part, size), width)


def _flow_wrap(value, width, size):
    return wrap(value, width, size, _font)


def _this_module():
    import sys
    return sys.modules[__name__]


def show_popover(context, kind="controls"):
    """Keep the entire picker in the chat's reserved native editor."""
    from . import console, ui
    from .chat_popovers import model_rows
    if not context.area or not console.is_chat(context.area):
        return False
    controller = ui.get_controller()
    from .chat_settings import clean_options
    for view in _views.values():
        view.pop("popover", None)
    state = _views.setdefault(context.area.session_uid, {})
    rows = model_rows(ui.model_choices(controller), clean_options(controller.state.get("options"))["model"], controller.selection_connection_id)
    state["popover"] = {"kind": kind, "session": controller.state["id"],
                        "connection": controller.selection_connection_id, "scroll": 0, "query": "", "collapsed": set(),
                        "cursor": next((i for i, row in enumerate(rows) if row["selected"]), 0)}
    state["focused"] = False; grant_guard.opened(context.window, "chat:%d" % context.area.session_uid)   # Theirs only in their press's scope.
    if bpy.app.timers.is_registered(animate_popovers): bpy.app.timers.unregister(animate_popovers); bpy.app.timers.register(animate_popovers, first_interval=0.0, persistent=True)
    context.area.tag_redraw(); return True


def draw_popover(state, controller, width, height):
    from . import chat_picker_draw, ui
    state["popup_hits"], state["popup_tip_rect"] = [], None
    chat_covers.begin_popover(state)
    popup = state.get("popover")
    if not popup:
        return
    if popup["session"] != controller.state["id"] or popup["connection"] != controller.selection_connection_id:
        state.pop("popover", None)
        return
    kind = popup["kind"]
    if kind == "add":   # The composer's + menu (chat_add_menu).
        from . import chat_add_menu, chosen_tools_host
        target = chosen_tools_host.fit_target(ui.main_window())
        return chat_add_menu.draw(_this_module(), state, controller, width, height, chosen_tools_host.shown_name(target))
    if kind in ("usage", "goal"):   # A card its own module draws (chat_usage; chat_goal, goal_mode.rst).
        from . import chat_usage
        return (chat_usage if kind == "usage" else chat_goal).draw(_this_module(), state, controller, width, height)
    if kind == "conversations":   # The header title's chats list (conversations_popover).
        from . import conversations_popover
        return conversations_popover.draw(_this_module(), state, controller, width, height)
    chat_picker_draw.draw(_this_module(), state, controller, width, height, ui, bpy.context)


def draw():
    """The chat region's draw handler. While a turn waits, a frame the marble timer asked for redraws only the
    marks over the chat's kept picture (``marble_frames``); every other draw is the full one, kept for it."""
    from . import console, marble_frames
    area, region = bpy.context.area, bpy.context.region
    if not _enabled or not area or not region or not console.is_chat(area):
        return
    with scissor_rect.host() as region_host, chat_cover_input.withdrawing(area, region), tk.themed():
        marble_frames.run(area, region, region_host, _draw_chat)   # A failed frame withdraws its controls.


def _draw_chat():
    global last_error, draw_count, draw_seconds
    from . import console, ui
    from .chat_layout import composer_layout, transcript_reserve
    global _scale
    area, region = bpy.context.area, bpy.context.region
    if not _enabled or not area or not region or not console.is_chat(area):
        return
    _scale = ui_scale()
    started = time.perf_counter()
    gpu.matrix.push()
    gpu.matrix.scale((_scale, _scale))  # Everything below lays out in unscaled pixels; scissors are scaled back.
    clip_host = scissor_rect.host().begin()   # Blender's scissor as found; put back exactly in ``finally``.
    try:
        chat_guard.begin_draw()
        controller = ui.get_controller()
        from .agent_workspace_ui import native_cards, control_lines, preview_available, draw_native_preview
        workspace_cards = [card for card in chat_guard.call("The workspace cards", native_cards, controller) or ()
                           if isinstance(card, dict)]
        width, height = region.width / _scale, region.height / _scale
        canvas_rtl.begin(width)  # Mirrored in a right-to-left language; ``end`` in ``finally``.
        size = max(12, int(area.spaces.active.font_size * 0.8))
        line_height = size + 8
        state = _views.setdefault(area.session_uid, {})
        if _shape_batches and len(every := live_windows.every_window(bpy.context.window_manager)) < len({k[0] for k in _shape_batches if k[0]}):
            live_wins = {w.session_uid for w in every}   # Every window, one between screens included: live_windows.
            for stale_key in [k for k in _shape_batches if k[0] and k[0] not in live_wins]:
                _shape_batches.pop(stale_key, None)
        state["hits"], state["focus_only"] = [], []
        chat_covers.begin(state)
        state["message_rects"] = {}
        expanded = state.setdefault("expanded", set())
        line = rules_sheet.line_of(state, area.spaces.active)   # The Rules page's own line while it is open.
        shown_ime = composer_ime.preview(state, line, controller.state["id"])
        draft = shown_ime.value if shown_ime else line.body if line else ""
        draft_lines = wrap(draft, chat_composer.hint_width(width), size, _font, ordered=False)
        # The same wrapping for a draft edited between draws (composer_input), at this draw's scale.
        state["draft_wrap"] = lambda value, w=chat_composer.hint_width(width), s=size, f=_font, k=_scale: _wrap(value, w, s, f, False, k)
        with chat_changes.bound(controller):
            changed, added, removed = chat_guard.call("The change summary", change_counts, controller.state["messages"], default=(0, 0, 0))
            changed_files, written_files, deleted_files = chat_guard.call("The file summary", file_counts, controller.state["messages"], default=(0, 0, 0))
        gpu.state.blend_set('ALPHA')
        shape(0, 0, width, height, tk.CANVAS)
        scroll_key = state["scroll_key"] = chat_history.prepare_scroll(state, _scroll, area, controller.state["id"])
        from . import learn_chip
        state["learn_mode"] = learn_chip.current_mode(controller)
        blocks = chat_blocks.build(controller, ui, expanded, state, width, size, line_height, composer_layout(width)["bubble_max_width"])
        blocks = chat_guard.call("The chat's row groups", lambda: marble_draw.with_hero(chat_history.group_blocks(blocks, expanded, controller.busy, state), controller), default=blocks)
        blocks = chat_guard.checked(list(blocks) + chat_blocks.cards(controller, area, workspace_cards, expanded, state, width,
                                    size, line_height, _flow_wrap, preview_available), width, size, line_height)
        connected = ui.connection_available()
        waiting = not (connected or blocks)  # No account: the bar still navigates (+); its field waits (1.0.5).
        reconnect_plan = chat_reconnect.plan(_this_module(), ui, width, size) if blocks and not connected else None
        reconnect_full = reconnect_plan.height if reconnect_plan else 0
        consent = chat_cards.standing_line(controller)
        changes = bool(changed or changed_files)
        pill_heights = [0] + [chat_card_draw.PILL_TOP + index * chat_card_draw.PILL_STEP + chat_card_draw.PILL_H
                              for index in range(int(changes) + int(bool(consent)))]
        padding = chat_card_draw.pills_room(changes, consent) - pill_heights[-1] if blocks else 0
        attachment_rows = chat_composer.attachment_rows(controller, width)
        minimum = composer_chips.minimum_top(attachment_rows, line_height)
        from . import chat_usage
        history_bar = chat_history.height(state)
        usage_bar = chat_usage.bar_height(controller, blocks, connected)
        bands = transcript_reserve(height - minimum, line_height if blocks else 0, history_bar,
                                   usage_bar, reconnect_full,
                                   min(reconnect_full, chat_reconnect.compact_height(size)), pill_heights, padding)
        state["usage_bar_height"] = bands.usage
        ceiling = height - bands.usage - bands.history
        reserved = bands.gap + bands.reconnect + bands.transcript
        geometry, composer_height = chat_composer.fit(_this_module(), state, controller, width, ceiling - reserved,
                                                      draft, draft_lines, size, line_height, attachment_rows, waiting)
        cx, composer_bottom, cw, _ = geometry["rect"]
        composer_top = composer_bottom + composer_height
        reconnect_floor = composer_top + bands.gap
        message_bottom = reconnect_floor + bands.reconnect
        free = max(0, ceiling - message_bottom)
        pending_room, preferred = max(0, free - bands.transcript), free * 0.4
        tray = chat_pending.tray_height(controller, width, size, line_height, pending_room, preferred)
        message_bottom += tray
        shown_consent = consent if bands.pill_count else None
        shown_changes = changes and bands.pill_count > int(bool(consent))
        state["band_overflow"] = dict(usage=bool(usage_bar and not bands.usage),
                                      history=bool(history_bar and not bands.history),
                                      changes=changes and not shown_changes, consent=consent if not shown_consent else None,
                                      reconnect=reconnect_plan if not bands.reconnect else None)
        total = sum(block[3] for block in blocks)
        if blocks and not bands.transcript and ceiling - message_bottom < line_height:
            message_bottom = ceiling
        viewport_height = max(0, ceiling - message_bottom)
        visible = max(min(max(40, line_height), viewport_height), viewport_height - 20)
        identity = controller.state["id"]
        scroll = _scroll.get(scroll_key, 0)
        scroll = chat_history.scroll(state, blocks, scroll, approval_wait.max_scroll(state, total, visible, viewport_height), visible)
        state["history_visible"] = visible
        message_viewport = (0, message_bottom, width, viewport_height)
        chat_overlays_ahead.viewport(_this_module(), state, controller, message_viewport, composer_top)
        chat_selection.begin(state)
        scroll = chat_focus_reach.scrolled(state, scroll)   # Tab landed on a control out of view: bring it in.
        scroll = approval_wait.place(state, controller, blocks, scroll, visible, viewport_height)   # Judged on the painted clip.
        scroll = _scroll[scroll_key] = state["history_scroll"] = max(0, min(scroll, limit := approval_wait.max_scroll(state, total, visible, viewport_height)))
        state.update(session=identity, content_height=total, max_scroll=limit)
        top = message_bottom + approval_wait.layout_height(state, total, visible, viewport_height) - scroll
        # The transcript's rows, clipped to it and put back after (scissor_rect): no rectangle outlives this frame.
        with scissor_rect.clip(*_scissor(*message_viewport)) as band:
            shown = canvas_rtl.drawn(tuple(value / _scale for value in band.rect))   # Hits, covers: where it shows.
            saved = chat_guard.saved_state()
            # Controls are collected from intersecting blocks (wholly unseen blocks are discovered once scrolled in).
            block_bounds, block_hits, painted_blocks = {}, [], set()
            for role, message, rows, block_height, key, bubble_width in blocks:
                bottom = top - block_height
                block_bounds[key] = (bottom, block_height)
                chat_selection.block(state, role, message, rows, key)
                hits_at = len(state["hits"])
                if viewport_height and bottom < ceiling and top > message_bottom:
                    painted_blocks.add(key)
                    runs_at = len(state["transcript_runs"])
                    try:   # One row never stops the chat from drawing (chat_guard): it draws plainly, the rest as designed.
                        if role == "user":
                            x = width - 16 - bubble_width
                            shape(x, bottom + 40, bubble_width, block_height - 40, tk.BUBBLE, 18)
                            chat_selection.draw_rows(_this_module(), state, key, rows, x + 16, top - line_height - 8, size, line_height)
                            if message.get("checkpoint"):
                                # Right-aligned by its own translated width: a fixed offset fitted English only and ran
                                # the longer translations to the edge or past it (1.0.8 dogfood, ja/de).
                                label = iface_("Restore")   # Restores this message's snapshot (Restore Snapshot).
                                label_x, hit = restore_link(width, measure(label, 11))
                                text(label, label_x, bottom + 15, 11, tk.MUTED)
                                state["hits"].append(((hit[0], bottom + 4, hit[1], 28), "restore", message["checkpoint"]))
                                message_time.draw_user_clock(_this_module(), message, width, bottom, right_edge=label_x - 12)
                            else:   # Mid-turn steer caption (if any) and/or quiet timestamp on the same baseline.
                                message_time.draw_user_clock(_this_module(), message, width, bottom,
                                                             steer_caption=chat_pending.steer_caption(message))
                        elif role in chat_rows.ROLES:
                            chat_rows.draw(role, message, rows, block_height, key, top, bottom, width, size, line_height, state)
                        elif role in {"native_preview", "native_job", "approval"}:
                            chat_card_draw.draw(role, message, rows, key, top, bottom, {
                                "state": state, "controller": controller, "width": width, "size": size, "expanded": expanded,
                                "line_height": line_height, "band": (message_bottom, ceiling), "draw_image": draw_native_preview})
                        elif role == "flow_approval":
                            from . import flow_chat, studio
                            ops, _ = flow_chat.approval_layout(message["call"], 16, top, width - 32, _flow_wrap, line_height, message["details"],
                                                              message.get("note", ""), band=(message_bottom, ceiling),
                                                              covers=chat_covers.live(state), view=state)
                            flow_chat.draw(ops, state["hits"], elide, shape, text, studio.thumbnail)
                            flow_chat.offered(message["call"], state, ops, region, _scroll, ui_scale())   # Run binds this draw, once.
                        elif role == "approval_plain":
                            chat_guard.draw_approval(state, message["call"], message["approvable"], rows, top, bottom, size,
                                                     line_height)
                        elif role == "reply":
                            chat_replies.draw(state, message, key, top, bottom, width, size, line_height, (message_bottom, ceiling))
                        elif role == "notice_card":
                            chat_notices.draw(state, ui, controller, message, key, top, bottom, width, size, line_height)
                        else:  # Native notices and legacy tools (system and tool rows): quiet activity rows.
                            icon("pencil", 22, top - 15)
                            chat_selection.draw_rows(_this_module(), state, key, rows, 40, top - line_height, size, line_height, tk.MUTED)
                            if message.get("restore_checkpoint"):
                                label = iface_("Undo restore")
                                text(label, 40, bottom + 4, 11, tk.MUTED)
                                state["hits"].append(((32, bottom, measure(label, 11) + 16, 24), "restore",
                                                      message["restore_checkpoint"]))
                    except Exception as error:   # noqa: BLE001
                        del state["transcript_runs"][runs_at:]
                        state["transcript_documents"].pop(key, None)
                        chat_guard.draw_plain(state, saved, hits_at, role, message, rows, key, error, top, bottom, width,
                                              size, line_height, controller)
                    for rect, action, value in state["hits"][hits_at:]:
                        if action not in (canvas_focus.DISABLED, canvas_focus.INFO, canvas_focus.INERT):
                            block_hits.append(((action, value), key, (rect[0], top - (rect[1] + rect[3]), rect[2], rect[3])))
                top = bottom
            chat_selection.active(state)
            chat_scrollbar.draw(state, scroll)
            transcript = state["hits"]   # Before clipping: Tab reaches the transcript's controls out of view too.
            state["hits"] = chat_guard.shown_approvals(controller, clipped_hits(transcript, shown))
            chat_focus_reach.note(state, transcript, len(state["hits"]), block_hits=block_hits,
                                  block_bounds=block_bounds, painted_blocks=painted_blocks,
                                  viewport_height=viewport_height)
            approval_arming.view(state).drawn(approval_arming.granting(state["hits"]))   # Where each grant is now.
            state["message_rects"] = {key: visible for key, rect in state["message_rects"].items()
                if (visible := clip_rect(rect, shown)) is not None}
        if bands.usage:
            chat_usage.draw_bar_safely(_this_module(), state, controller, width, height, connected)
        else:
            state.pop("usage_anchor", None)
        if bands.history:
            chat_history.draw(_this_module(), state, width, height - bands.usage)
        # Connect card, examples or a reconnect row; never Preferences by itself.
        state["welcome_overflow"] = 0   # Only a welcome drawn now scrolls or keeps stops.
        if not blocks:
            chat_welcome.draw_empty(state, ui, width, ceiling, message_bottom + 8, size, connected)
        elif bands.reconnect:
            chat_reconnect.draw(_this_module(), state, reconnect_plan, width, reconnect_floor, bands.reconnect, size)
        else:
            state.pop("welcome_plan", None)
            state["welcome_offset"] = 0
        state["pending_drawn"] = {}
        if tray:   # The person's pending messages, pinned above the composer (chat_pending).
            chat_pending.draw_tray(controller, state, width, message_bottom - tray, size, line_height,
                                   pending_room, preferred)
        state.pop("standing_line", None)
        chat_card_draw.draw_pills(state, width, composer_top + chat_card_draw.PILL_TOP, ceiling,
                                 changed if shown_changes else 0, changed_files if shown_changes else 0,
                                 added + written_files, removed + deleted_files, consent=shown_consent)
        if not waiting and state.pop("composer_hidden", False):
            state["focus_request"] = state["focused"] = True  # The field takes the keyboard once it can be used.
        if waiting:
            state["composer_hidden"] = True   # Nothing to type into yet: Tab and Return choose a connect option.
        if rules_sheet.is_open(state):   # The Rules page over the transcript's top; the composer edits the rules.
            rules_sheet.draw(_this_module(), state, controller, message_viewport, width, height, shown=draft)
        chat_covers.paint_over(state, (cx, composer_bottom, cw, composer_height))   # Drawn over what came before.
        chat_composer.draw(state, ui, controller, geometry=geometry, composer_bottom=composer_bottom,
                           composer_height=composer_height, line=line, draft=draft, draft_lines=draft_lines, size=size,
                           line_height=line_height, width=width, attachment_rows=attachment_rows, connected=connected,
                           waiting=waiting)
        chat_start_states.draw_blocked(sys.modules[__name__], state, width, composer_bottom + composer_height + 8)
        composer_mention_ui.draw(_this_module(), state, 16, composer_bottom + composer_height + 4, width)
        state["geometry"] = geometry
        state["hits"] = clipped_hits(state["hits"], (0, 0, width, height))
        if len(controller.inbox):
            pending_drawn = state.get("pending_drawn")
            state["band_overflow"]["pending_shown"] = (
                frozenset(key for rect, action, value in state["hits"]
                          if (key := (action, value)) in pending_drawn and rect == pending_drawn[key])
                if pending_drawn else frozenset())
        if attachment_rows:
            state["band_overflow"]["tray_shown"] = composer_chips.reachable(state, width, height)
        connect_settle.tracker(state, connect_settle.CHAT).drawn(state["hits"])   # Where connection controls are now.
        state["hit_region"] = (region.width, region.height)
        canvas_controls.draw_canvas(state, width)
        chat_cover_input.after_canvas(state, area, region, ui_scale(), is_rtl())   # Its tooltip; grants; a lapse.
        draw_popover(state, controller, width, height)   # Then every control as C's regions (the popover's if open).
        chat_cover_input.after_popover(state, region, ui_scale(), is_rtl())   # Popover shielded controls clear of tips.
        grant_guard.canvas_regions(bpy.context.window, region, "chat:%d" % area.session_uid,
                                   chat_cover_input.for_c(state), ui_scale(), is_rtl(),   # The popover's, if open.
                                   focus=chat_covers.shown_focus(state),   # Only a control this frame still has.
                                   popover=bool(state.get("popover")),   # A key acts on the open popover's cursor;
                                   focus_moves=(state.get("popover") or {}).get("kind") == "controls")   # slider.
        gpu.state.blend_set('NONE')
        draw_count += 1
        _errors[area.session_uid] = chat_guard.errors()   # A part drawn plainly is still a failure (suites read it).
        last_error = "; ".join(error for error in _errors.values() if error) or None   # Every chat's, not the last's.
    except Exception as error:
        _errors[area.session_uid] = str(error)
        last_error = "; ".join(error for error in _errors.values() if error)
        # A failed/partial redraw has no trustworthy clickable geometry.
        state = _views.get(area.session_uid, {})
        state["hits"], state["focus_only"], state["popup_hits"], state["message_rects"] = [], [], [], {}
        chat_cover_input.withdraw(state, bpy.context.window, region, "chat:%d" % area.session_uid)   # C's too.
        chat_selection.begin(state)
        chat_selection.clear(state)
        state.pop("hit_region", None)
        # An open picker that failed to draw would take every click while showing nothing: close it, so the next
        # draw is the chat without it and its controls work.
        state.pop("popover", None)
        gpu.state.blend_set('NONE')
    finally:
        clip_host.end()
        canvas_rtl.end()
        gpu.matrix.pop()
        _scale = 1.0
        draw_seconds = time.perf_counter() - started


def _clicked(controller, action, value):
    """A click's dispatch: a granting control's runs in its C ticket's grant scope, or says why it did nothing."""
    try:
        grant_guard.by_click(action, value, dispatch_action, bpy.context, controller, action, value)
    except PermissionError as error:
        from .ui_text import notice
        controller.emit("message", {"role": "system", **notice(grant_guard.NOT_YOURS)})
        print("Angelo: a click was not taken as a grant:", error)


def dispatch_action(context, controller, action, value):
    from . import console
    from .chat_settings import clean_options
    state = _views.get(context.area.session_uid, {})
    if rules_sheet.is_open(state) and (action == "send" or action.startswith(rules_sheet.PREFIX)):
        return rules_sheet.dispatch(state, controller, action, value)   # Send saves the rules while the page is open.
    if action == composer_mention_ui.ACTION:   # A click on a row of the @ list.
        composer_mention_ui.pick(state, rules_sheet.line_of(state, context.area.spaces.active), controller, value,
                                 lambda s, l, t: composer_input.insert(s, l, t, session=controller.state["id"], controller=controller))
    elif action == "show_brought_in":   # A step line's Show: what a model brought in, selected and framed.
        from . import chat_rows_under
        chat_rows_under.show(context, value)
    elif action == "history":
        from . import chat_history
        chat_history.move(state, value)
        context.area.tag_redraw()
    elif action == "copy":
        context.window_manager.clipboard = value
    elif action == "send":
        if value is None:   # A Send drawn to save Rules cannot send the chat's draft if Rules closed in the meantime.
            console.execute(bpy.context)
    elif action.startswith("pending_"):   # A pending message's control (chat_pending).
        chat_pending.act(controller, context.space_data, action, value)
    elif action in {"stop", "stop_native_job"}:
        bpy.ops.angelo.stop(session_id=controller.state["id"] if action == "stop" else value)
    elif action == "accept_native_preview":
        bpy.ops.angelo.accept_native_preview('INVOKE_DEFAULT', session_id=value[0], preview_id=value[1])
    elif action == "discard_native_preview":
        bpy.ops.angelo.discard_native_preview(session_id=value[0], preview_id=value[1])
    elif action == "approve":   # A card asked again since its press, or still shielded, takes no click (review_again).
        from .approval_review import approve_current_review
        from .flow_chat import refused   # A Flow card's Run binds what this view drew, once (flow_chat.bind_view).
        if not refused(controller.pending.get(value), state, context) \
                and review_again.mark_click(controller, value, state.pop("pressed_generation", None)) and approve_current_review(controller, value, state):
            grant_guard.clicked(bpy.ops.angelo).approve('EXEC_DEFAULT', True, call_id=value, session_id=controller.state["id"])
    elif action == "decline":
        bpy.ops.angelo.decline(call_id=value, session_id=controller.state["id"])   # The card's own chat.
    elif action == "settings":
        bpy.ops.angelo.settings()
    elif action.startswith("welcome_"):
        chat_welcome.dispatch(context, controller, state, action, value)
    elif action in {"model", "fast"}:
        # The composer pill opens the compact reasoning/Fast card; its model
        # breadcrumb opens the separate Codex-style model list.
        from . import ui
        # Otherwise the chat's card offers Connect; a connection that can't be prepared says why in the chat.
        if chat_welcome.open_models(ui, controller):
            controller = ui.get_controller()
            show_popover(context, "controls")
            if action == "fast":
                was_enabled = clean_options(controller.state.get("options"))["fast"]
                if popup := state.get("popover"):
                    _popup_fast(controller, popup)
                if was_enabled:
                    state.pop("popover", None)
    elif action == "approval":
        show_popover(context, "approval")
    elif action == "attach":   # The + menu: attachments and tools the person chooses (chat_add_menu).
        show_popover(context, "add")
    elif action in ("usage", "goal", "goal_action"):   # The usage meter's card; the goal chip's card or pills (chat_goal).
        chat_goal.act(controller, value) if action == "goal_action" else show_popover(context, action)
    elif action == "remove_chosen":
        previous = list(getattr(controller, "chosen_tools", []) or [])
        if 0 <= value < len(previous) and previous[value].get("tool") == "base_mesh":
            from . import base_mesh_downloads
            base_mesh_downloads.cancel(previous[value].get("option") or "")
        controller.chosen_tools = [c for i, c in enumerate(previous) if i != value]
        controller.version += 1
    elif action in ("remove_reference", "open_reference"):   # A chip's x, or its picture (markup_ui).
        (bpy.ops.angelo.remove_reference if action == "remove_reference" else bpy.ops.angelo.markup_picture)(index=value)
    elif action == "voice":
        bpy.ops.angelo.voice('INVOKE_DEFAULT')
    elif action == "expand":
        if value in state.get("learn_taught", ()):
            collapsed = state.setdefault("learn_collapsed", set())
            collapsed.remove(value) if value in collapsed else collapsed.add(value)
        else:
            expanded = state.setdefault("expanded", set())
            if value in expanded:
                expanded.remove(value)
                state.get("learn_collapsed", set()).discard(value)
            else:
                expanded.add(value)
    elif action == "learn_toggle":
        collapsed = state.setdefault("learn_collapsed", set())
        collapsed.remove(value) if value in collapsed else collapsed.add(value)
    elif action.startswith("learn_chip_"):
        from . import learn_chip
        learn_chip.dispatch(context, controller, state, action, value)
    elif action == "changes":
        bpy.ops.angelo.changes('INVOKE_DEFAULT')
    elif action == "review":
        expanded = state.setdefault("expanded", set())
        if ("approval", value) in expanded:
            expanded.remove(("approval", value))
        else:   # Opening a script's text approves it (grant_guard: the press's ticket scope).
            grant_guard.clicked(bpy.ops.angelo).review_tool(call_id=value, session_id=controller.state["id"])
    elif action == "restore":
        bpy.ops.angelo.restore_checkpoint('INVOKE_DEFAULT', checkpoint_id=value)
    elif action == "step_report":   # A finished step's report card, opened again (step_reports).
        from . import step_reports
        step_reports.open_card(controller, value, context)
    elif action == "recover_one_file":
        checkpoint, transaction = value
        bpy.ops.angelo.restore_checkpoint('INVOKE_DEFAULT', checkpoint_id=checkpoint, recovery_transaction=transaction)
    elif action == "open_studio":   # A notice's way to its result (chat_rows.OPEN_LABELS).
        from . import studio_toggle   # A failure is said in the chat, idle or not (chat_cards.perform).
        chat_cards.perform(controller, action, lambda: studio_toggle.open_media_studio(value, context.window))
    elif action == "flow_details":
        expanded = state.setdefault("expanded", set())
        expanded.symmetric_difference_update({("approval", value)})
    elif action.startswith(("approval_",)):
        try:
            chat_cards.dispatch(context, controller, state, action, value)
        except (ValueError, OSError, RuntimeError) as error:
            controller.status = str(error)[:200]
    elif action.startswith(("flow_", "job_", "script_", "plan_")):
        chat_cards.perform(controller, action, lambda: chat_cards.dispatch(context, controller, state, action, value))
    elif action.startswith("notice_"):   # A notice card's own pill (chat_notices).
        chat_notices.dispatch(context, controller, state, action, value)
    elif action == "url":
        from .markdown_text import safe_url
        if safe_url(value):
            bpy.ops.wm.url_open(url=value)


def _popup_fast(controller, popup):
    from .chat_settings import clean_options, selected_model
    options = clean_options(controller.state.get("options"))
    model = selected_model(controller)
    if options["fast"]:
        grant_guard.clicked(bpy.ops.angelo).toggle_fast('EXEC_DEFAULT')
    elif model and model["fast_tier"]:
        popup.update(kind="fast_confirm", confirm_model=model["id"], hover=None, keyboard=False, fast_whole=False,
                     tab_focus=None, picker_stops=())


def dispatch_popup(context, controller, state, action, value=None):
    from .chat_settings import clean_options, selected_model
    popup = state.get("popover")
    if not popup:
        return
    if action.startswith("popup_add_") or (popup.get("kind") == "add" and action in grant_guard.SHIELDED):
        from . import chat_add_menu
        chat_add_menu.dispatch(context, controller, state, action, value)
    elif action.startswith(("popup_usage_", "popup_goal_")):   # The usage card's and the goal card's own.
        from . import chat_usage
        (chat_usage if action.startswith("popup_usage_") else chat_goal).dispatch(context, controller, state, action, value)
    elif action.startswith("popup_conversations_"):
        from . import conversations_popover
        conversations_popover.dispatch(context, controller, state, action, value)
    elif action == "popup_models":
        show_popover(context, "models")
    elif action == "popup_select_model":
        arguments = {"connection_id": value[0], "model": value[1]} if isinstance(value, (tuple, list)) else {"model": value}
        if 'FINISHED' in grant_guard.clicked(bpy.ops.angelo).select_model(**arguments):
            state.pop("popover", None)
    elif action == "popup_group":
        if popup.get("query"):
            return  # Search expands matching groups; don't hide the matches.
        collapsed = popup.setdefault("collapsed", set())
        collapsed.remove(value) if value in collapsed else collapsed.add(value)
        popup.update(scroll=0, cursor=0, cursor_key=None, hover=None, tab_focus=None)
        popup.pop("layout", None)
        popup.pop("pending", None)
        popup.pop("picker_stops", None)
        state["popup_hits"] = []
    elif action == "popup_search":
        popup["search_focus"] = True
    elif action == "popup_refresh":
        bpy.ops.angelo.refresh_models()
    elif action == "popup_custom_model":
        state.pop("popover", None)
        grant_guard.clicked(bpy.ops.angelo).custom_model('INVOKE_DEFAULT')
    elif action == "popup_effort":
        grant_guard.clicked(bpy.ops.angelo).set_effort(effort=value)
    elif action == "popup_reset":
        model = selected_model(controller)
        if model:
            grant_guard.clicked(bpy.ops.angelo).set_effort(effort="")   # No choice: the model's default (chat_settings.default_effort).
    elif action == "popup_fast":
        _popup_fast(controller, popup)
    elif action == "popup_cancel_fast":
        popup.update(kind="controls", hover=None)
    elif action == "popup_enable_fast":
        model = selected_model(controller)
        # Bind billing confirmation to exactly this chat, connection and model.
        # A catalog/account/session change may invalidate it, never widen it.
        if (popup["kind"] == "fast_confirm" and popup["session"] == controller.state["id"]
                and popup["connection"] == controller.selection_connection_id and model
                and model["id"] == value == popup.get("confirm_model") and model["fast_tier"]
                and not clean_options(controller.state.get("options"))["fast"]
                and popup.get("fast_whole")):   # This popover's last pass drew the whole charge warning.
            grant_guard.clicked(bpy.ops.angelo).toggle_fast('EXEC_DEFAULT')
        popup.update(kind="controls", hover=None)
    elif action == "popup_approval":
        if 'FINISHED' in grant_guard.clicked(bpy.ops.angelo).set_approval(mode=value):
            state.pop("popover", None)


def popover_event(context, controller, state, event, x, y):
    """Modal input shield: popup events must never send/type/scroll behind it."""
    from .chat_settings import clean_options, pinned_effort, selected_model
    from .chat_popovers import by_key, effort_choices, effective_effort, key_focus, reveal_model, slider_value, tab, wheel_scroll
    popup = state.get("popover")
    if not popup:
        return False
    tip = state.get("popup_tip_rect")
    if tip and inside(tip, x, y) and ("MOUSE" in event.type or event.type in {"TRACKPADPAN", "TRACKPADZOOM"}):
        if event.type == 'LEFTMOUSE':
            popup.pop("pending", None)
            popup.pop("drag_slider", None)
            if hold := popup.pop("drag_hold", None):
                grant_gestures.dragged(hold, lambda: None, final=True)
        return True

    def slide():
        model = selected_model(controller)
        choice = slider_value(popup["layout"]["slider"], x, effort_choices(model))
        if choice and choice != pinned_effort(controller.state.get("options")):
            dispatch_popup(context, controller, state, "popup_effort", choice)

    if event.type == 'MOUSEMOVE':
        if popup.get("drag_slider") and popup["kind"] == "controls":
            popup["drag_hold"] = grant_gestures.dragged(popup.get("drag_hold"), slide)   # The press's consent.
        else:
            hovered = next(((action, value) for rect, action, value in reversed(state.get("popup_hits", [])) if inside(rect, x, y)), None)
            if hovered != popup.get("hover"):
                popup["hover"] = hovered
                popup["hover_time"] = time.monotonic()
                popup["tooltip_shown"] = False
                popup["keyboard"] = False
                popup.pop("tab_focus", None)
        return True
    if event.type in scroll_input.SCROLL_EVENTS:
        if popup["kind"] in {"models", "approval", "controls", "add", "conversations", "usage"} and "layout" in popup:
            # Measured down from the list's top: the view moving up is a smaller scroll.
            delta = -scroll_input.view_up(event, 58, ui_scale())
            popup["scroll"] = wheel_scroll(popup, delta, event.type != 'TRACKPADPAN')
            popup["hover"] = None
            popup.pop("pending", None)
        return True
    if event.type == 'LEFTMOUSE':
        if chat_fast_confirm.stale(popup, context.region, ui_scale()):
            return True   # Laid out for another size or scale: no press or release lands on its old hits.
        if event.value == 'PRESS':
            if not inside(state.get("popup_rect", (0, 0, 0, 0)), x, y):
                state.pop("popover", None)
                return True  # Dismiss only; no surprise Send or scene edit.
            item = next((item for item in reversed(state.get("popup_hits", [])) if inside(item[0], x, y)), None)
            popup["pending"] = item
            if item and item[1] == "popup_slider":
                popup["drag_slider"] = True
                popup["pending"] = None
                popup["drag_hold"] = grant_gestures.press_hold("canvas.", "popup_slider", item[2], slide)
        elif event.value == 'RELEASE':
            if popup.pop("drag_slider", False):   # The release's value too, in the press's consent; then it ends.
                grant_gestures.dragged(popup.pop("drag_hold", None), slide, final=True)
            item = popup.pop("pending", None)
            if item and release_active(item, state.get("popup_hits", []), x, y):
                grant_guard.by_click(item[1], item[2], dispatch_popup, context, controller, state, item[1], item[2])
        return True
    if event.type == 'RIGHTMOUSE' and event.value == 'PRESS':
        state.pop("popover", None)
        return True
    if event.type == 'ESC' and event.value == 'PRESS' and not popup.get("esc_back"):   # The + menu's own Esc: back.
        if popup["kind"] == "fast_confirm":
            popup.update(kind="controls", hover=None)
        elif popup["kind"] == "models" and popup.get("query"):
            popup.update(query="", scroll=0, cursor=0, cursor_key=None, pending=None, hover=None, tab_focus=None,
                         picker_stops=())
            popup.pop("layout", None)
            popup["rows"] = []
            state["popup_hits"] = []
        else:
            state.pop("popover", None)
        return True
    if event.value == 'PRESS':
        if popup["kind"] in {"approval", "models", "controls"}:
            if event.type == 'TAB':
                tab(popup, getattr(event, "shift", False))
                return True
            target = popup.get("tab_focus")
            if target and (event.type in {'RET', 'NUMPAD_ENTER'} or event.type == 'SPACE' and popup["kind"] != "models"):
                if (not chat_fast_confirm.stale(popup, getattr(context, "region", None), ui_scale())
                        and target in [(action, value) for _, action, value in state["popup_hits"]]):
                    by_key(context, target, dispatch_popup, controller, state, *target)
                return True
        if popup["kind"] == "add":
            from . import chat_add_menu
            focus, row = key_focus(state), chat_add_menu.key(popup, event)   # Focus as it was before the key moved it:
            if row is not None:   # a key grants only on what the person focused.
                by_key(context, focus, dispatch_popup, controller, state, row["action"], row["value"])
        elif popup["kind"] == "conversations":
            from . import conversations_popover
            conversations_popover.key(context, controller, state, event)
        elif popup["kind"] == "models":
            from . import ui
            from .chat_popovers import model_rows

            def search(value):
                popup.update(query=value[:80], scroll=0, keyboard=False, hover=None, pending=None, search_all=False,
                             tab_focus=None, picker_stops=())
                popup["rows"] = model_rows(ui.model_choices(controller), clean_options(controller.state.get("options"))["model"],
                                           controller.selection_connection_id, popup["query"], popup.get("collapsed", ()))
                popup["cursor"] = next((i for i, row in enumerate(popup["rows"]) if row["kind"] in {"model", "default"}), 0)
                popup["cursor_key"] = None   # A new search: the first model, not the row before it.
                popup.pop("layout", None)
                state["popup_hits"] = []

            modifier = composer_keys.primary_only(event)
            if modifier and event.type == 'A':
                popup["search_all"] = True
                return True
            if composer_keys.clipboard_action(event) == "paste":
                search(("" if popup.get("search_all") else popup.get("query", "")) + context.window_manager.clipboard)
                return True
            if event.type in {'BACK_SPACE', 'DEL'}:
                search("" if modifier or popup.get("search_all") or event.type == 'DEL' else popup.get("query", "")[:-1])
                return True
            if event.unicode and event.unicode.isprintable() and not (event.ctrl or event.oskey):
                search(("" if popup.get("search_all") else popup.get("query", "")) + event.unicode)
                return True
            rows = popup.get("rows", [])
            if rows and event.type in {'UP_ARROW', 'DOWN_ARROW', 'HOME', 'END'}:
                cursor = popup["cursor"] if isinstance(popup.get("cursor"), int) else -1   # None: dropped (N3).
                cursor = 0 if event.type == 'HOME' else len(rows) - 1 if event.type == 'END' else max(0, min(len(rows) - 1, cursor + (-1 if event.type == 'UP_ARROW' else 1)))
                popup.update(cursor=cursor, keyboard=True, hover=None, tab_focus=None,
                             cursor_key=(rows[cursor]["kind"], rows[cursor].get("value")))
                if "layout" in popup:
                    popup["scroll"] = reveal_model(popup["layout"], cursor, popup["scroll"])
            elif rows and event.type in {'RET', 'NUMPAD_ENTER'} and isinstance(popup.get("cursor"), int):
                row = rows[min(popup["cursor"], len(rows) - 1)]
                if row["kind"] != "empty":
                    by_key(context, key_focus(state), dispatch_popup, controller, state, ("popup_select_model", "popup_group")[row["kind"] == "provider"], row["value"])
        elif popup["kind"] == "controls" and event.type in {'LEFT_ARROW', 'RIGHT_ARROW', 'HOME', 'END'}:
            if key_focus(state) != ("popup_slider", None):
                return True
            model = selected_model(controller)
            choices = effort_choices(model)
            if choices:
                index = choices.index(effective_effort(model, clean_options(controller.state.get("options"))["effort"]))
                index = 0 if event.type == 'HOME' else len(choices) - 1 if event.type == 'END' else max(0, min(len(choices) - 1, index + (-1 if event.type == 'LEFT_ARROW' else 1)))
                by_key(context, key_focus(state), dispatch_popup, controller, state, "popup_effort", choices[index])
        # Swallow typing/Enter while a picker is open, especially during billing
        # confirmation. Enable Fast requires its explicit button, not Enter.
        return True
    return True


def _kept_alive(modal):
    """One failed event never ends the chat's input. Blender removes a Python modal that raises without calling its
    cancel, so the chat would stay drawn and dead until a restart; the event is logged and passed on instead."""
    @functools.wraps(modal)
    def kept(self, context, event):
        try:
            return modal(self, context, event)
        except Exception as error:   # A grant refused to input no person made is said in one line, not a fault.
            grant_guard.said_refusal(error) or traceback.print_exc()
            return {'PASS_THROUGH'}
    return kept


class ANGELO_OT_chat_input(bpy.types.Operator):
    bl_idname = "angelo.chat_input"
    bl_label = "Native Chat Input"
    bl_options = {'INTERNAL'} | modal_options(bl_idname)   # Auto-save never waits for it (input_policy).

    @classmethod
    def poll(cls, context):
        from . import console
        return bool(_enabled and context.area and console.is_chat(context.area) and context.region and context.region.type == 'WINDOW')

    def invoke(self, context, event):
        from .input_policy import handler_running
        if handler_running(context.window, self.bl_idname):
            return {'PASS_THROUGH'}   # The running handler has already seen this key.
        self.input_generation = _input_generation
        self.window_pointer = context.window.session_uid
        self.selected_all = False
        self.anchor = None
        self.dragging = False
        self.session = None
        self.pending_click = None
        from . import chat_input_routing, console
        self.focused_area = chat_input_routing.startup_focus(live_windows.areas(context.window), _views,
                                                            console.is_chat, context.area)
        canvas_focus.forget_window(self.window_pointer)
        _modals.add(self.window_pointer)
        context.window_manager.modal_handler_add(self)
        keep_ahead(context.window)
        if composer_keys.clipboard_action(event):   # An add-on keymap press can start input before its timer does.
            self.modal(context, event)
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        if getattr(self, "input_generation", _input_generation) == _input_generation:
            _modals.discard(self.window_pointer)
            canvas_focus.forget_window(self.window_pointer)

    def release_keyboard(self, areas):
        from . import chat_input_routing
        self.focused_area = self.just_sent = None
        composer_ime.release(self.window_pointer)
        chat_input_routing.drop_focus(areas, _views)

    @holds_covered   # Nothing handed on reaches an editor an Angelo overlay covers.
    @_kept_alive
    def modal(self, context, event):
        from . import chat_input_routing as routing, console, ui
        if not _enabled or getattr(self, "input_generation", _input_generation) != _input_generation:
            self.cancel(context)
            return {'CANCELLED', 'PASS_THROUGH'}  # A retired handler: its last event belongs to what is below.
        window = context.window
        if not window or window.session_uid != self.window_pointer:
            return {'PASS_THROUGH'}
        ui.team_account_ui.note_window_event(event.type)  # Focus coming back re-checks the team's providers.
        routing.note_event(event, self.window_pointer)  # The window's keys (canvas_focus.note_key); the marble wait pauses while navigating.
        approval_wait.note_event(event.type, event.value, not refresh_move(event))  # A card being read keeps its time.
        areas = live_windows.areas(window)
        routing.requests(self, areas, _views, console.is_chat)
        if event.type == 'LEFTMOUSE' and getattr(self, "refused_press", False):   # A press the chat refused owns its
            self.refused_press = False   # gesture to the release, wherever and whatever came between (connect_settle);
            if event.value == 'RELEASE':   # a new press, or an overlay that took the release, ends it.
                return {'RUNNING_MODAL'}
        if event.type == 'WINDOW_DEACTIVATE':   # Leaving the window ends every gesture, a held key's on a control too.
            routing.window_left(self, areas, _views)
        from .input_policy import canvas_blocking, edits_field, overlay_passes
        if overlay_passes(event, context.window_manager):
            return {'PASS_THROUGH'}  # Timers, window events and the quit key, even while a picker is open.
        blocking = canvas_blocking(window)
        if blocking:
            routing.cancel_pointer(self, areas, _views, clear_completed=True)
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                note_blocked_click(window, event, blocking)  # Never a silent click: the chat says what holds it.
            return {'PASS_THROUGH'}
        clear_blocked_notice(window)
        mouse_event = routing.pointer_event(event)
        if not mouse_event and over_overlay(window, event):
            return {'PASS_THROUGH'}  # Keys over the welcome or a card are theirs (Tab, Return, Esc, a card's field).
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self.dragging = False
            if routing.end_draft_drag(areas, _views, event=event):   # Pages only in the chat it lands in.
                for chat in (a for a in areas if console.is_chat(a)):
                    chat.tag_redraw()
                if self.pending_click is None:   # A pressed button still gets its release.
                    return {'RUNNING_MODAL'}
        area, pointer, captured, readonly = routing.target(self, areas, _views, console.is_chat, event, ui.get_controller)
        over_chat = pointer is not None
        region = routing.window_region(area)
        if readonly and (not mouse_event or event.type == 'RIGHTMOUSE'):
            if event.type == 'ESC' and event.value == 'PRESS':
                routing.cancel_pointer(self, areas, _views)
                self.release_keyboard(areas)
                return {'RUNNING_MODAL'}
            if region and chat_selection.key(_views.get(area.session_uid, {}), event, context.window_manager):
                area.tag_redraw()
                return {'RUNNING_MODAL'}
            return {'RUNNING_MODAL'} if routing.readonly_key(event, context.window_manager, over_chat) else {'PASS_THROUGH'}
        if not region or (mouse_event and not captured and not routing.under_pointer(region, event)):
            if event.type == 'MOUSEMOVE':
                canvas_controls.leave_areas(window, _views, console.is_chat)
                approval_arming.left(_views.values())   # A return into a grant is a move into it.
            return {'PASS_THROUGH'}
        state = _views.get(area.session_uid, {})
        state["input_serial"] = state.get("input_serial", 0) + 1  # This chat's picture may change (marble_frames).
        scale = ui_scale()  # Hits are laid out unscaled (draw).
        x, y = canvas_rtl.pointer_x(event.mouse_x - region.x, region.width) / scale, (event.mouse_y - region.y) / scale
        if event.type == 'MOUSEMOVE':
            approval_arming.view(state, window.session_uid).moved((x, y))   # A move into a grant arms it.
        controller = ui.get_controller()
        covered, taken = chat_cover_input.gate(self, state, event, (x, y), window, area, region, mouse_event, captured)
        if taken:   # On a cover only the cover answers (chat_cover_input): nothing beneath moves, no drop lands.
            return taken
        if event.type == 'EVT_DROP':
            chat_cover_input.close_popover(state)   # Still on screen until the redraw: a cover.
            # Installed-binary compatibility: stock Console inserts a quoted
            # dropped path. Observe ONLY a real native drop event, then turn
            # that inserted path into an attachment and restore the draft.
            # The compiled fork uses the native multi-file FileHandler route.
            defer_console_drop(window, area, controller)
            return {'PASS_THROUGH'}
        if self.session != controller.state["id"]:
            self.session = controller.state["id"]
            self.pending_click = None
            chat_key_arming.leave(state)   # A key armed in another chat cannot activate this chat's control.
            self.anchor, self.selected_all = None, False
        composer_input.adopt(state, self.session)   # The area owns the draft range across handler restarts.
        if state.get("popover"):
            routing.cancel_pointer(self, areas, _views); chat_selection.blur(state)
            canvas_focus.tab_taken(window, "chat:%d" % area.session_uid, event)   # A popover's Tab is the chat's.
            with context.temp_override(window=window, area=area, region=region):
                chat_cover_input.popover_event(popover_event, bpy.context, controller, state, event, x, y, window=self.window_pointer)
            if not state.get("popover") and not state.get("blur_request"):   # A surface the row opened keeps it.
                self.release_keyboard(areas)
                self.focused_area = area.session_uid
                state["focused"] = True
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        plain = canvas_rtl.pointer_x(x, region.width / scale)  # The composer's text field is never mirrored.
        if captured and chat_selection.handle(state, event, plain, y, _this_module(), self, area):
            return {'RUNNING_MODAL'}
        if event.type == 'MOUSEMOVE' and self.dragging and area.spaces.active.history:
            composer_input.drag(state, rules_sheet.line_of(state, area.spaces.active), plain, y, area.session_uid)
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if not covered and composer_scroll.handle(event, state, area, plain, y, scale):   # The draft's wheel, trackpad and bar.
            self.pending_click = None
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':   # Its bar is the field's: editing goes on.
                self.focused_area, state["focused"] = area.session_uid, True
            return {'RUNNING_MODAL'}
        if not covered and composer_chips.wheel(event, state, area, x, y, scale):
            self.pending_click = None
            return {'RUNNING_MODAL'}
        if not covered and chat_welcome_scroll.handle(event, state, area, x, y, scale):   # A welcome taller than its room.
            self.pending_click = None
            return {'RUNNING_MODAL'}
        if not covered and chat_scrollbar.handle(event, state, area, x, y, chat_history.scroll_key(area, controller.state["id"]), _scroll, scale):  # Bar, wheel, trackpad.
            self.pending_click = None
            return {'RUNNING_MODAL'}
        if event.type == 'MOUSEMOVE':
            hovered = next((key for key, rect in state.get("message_rects", {}).items() if inside(rect, x, y)), None)
            if hovered != state.get("hover_message"):
                state["hover_message"] = hovered
                area.tag_redraw()
            hits = state.get("hits", []) if state.get("hit_region") == (region.width, region.height) else []
            if canvas_controls.pointer(window, area.tag_redraw, state, x, y, hits):
                return {'RUNNING_MODAL'}  # Unconsumed, the console would put its text cursor back.
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE' and self.dragging:
            self.dragging = False
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            # Composer input owns its visible surface, not transcript controls
            # that happen to have obsolete geometry beneath it.
            if not covered and inside(state.get("composer", (0, 0, 0, 0)), x, y) and area.spaces.active.history:
                # Caret, word (double-click), paragraph (triple-click) or Shift's extension, on the scrolled rows.
                caret = composer_input.press(state, rules_sheet.line_of(state, area.spaces.active), plain, y, time.monotonic(),
                                             composer_input.double_click_seconds(context), event.shift)
                self.focused_area = area.session_uid
                state["focused"] = True
                self.anchor, self.dragging = caret, True
                self.pending_click = None
                self.selected_all = False
                area.tag_redraw()
                return {'RUNNING_MODAL'}
            hits = state.get("hits", []) if state.get("hit_region") == (region.width, region.height) else []
            select = (not covered and not rules_sheet.is_open(state) and state.get("session") == controller.state["id"]
                      and state.get("hit_region") == (region.width, region.height))
            for rect, action, value in hits:
                if canvas_controls.takes((rect, action, value), x, y) and canvas_controls.live((rect, action, value)):
                    if not connect_settle.tracker(state, connect_settle.CHAT).lands(x, y, action=action):
                        self.refused_press = True   # Moved there just now: on nothing, never what is beneath,
                        return {'RUNNING_MODAL'}      # and its release is the chat's too.
                    if not approval_arming.press_lands(state, (rect, action, value)):   # Not armed: on nothing.
                        return approval_arming.refused(window, region, rect, {'RUNNING_MODAL'})
                    # Activate on RELEASE like an ordinary desktop button. A
                    # popup created on PRESS inherits Blender's held-button
                    # menu gesture and incorrectly closes/selects on release.
                    self.pending_click = (rect, action, value, area.session_uid)
                    if select and action == "url":
                        chat_selection.press(state, plain, y, measure)   # A drag selects a link's label.
                    if action == "approve":
                        state["pressed_approval_review"], state["pressed_generation"] = state.get("approval_review"), (value, review_again.drawn(controller, value))
                    canvas_controls.press(area.tag_redraw, state, (rect, action, value))
                    return {'RUNNING_MODAL'}
            if select and chat_selection.press(state, plain, y, measure):
                area.tag_redraw()
                return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE' and self.pending_click:
            rect, action, value, pointer = self.pending_click
            self.pending_click = None
            canvas_controls.release(area.tag_redraw, state)
            if (pointer == area.session_uid and state.get("hit_region") == (region.width, region.height)
                    and release_active((rect, action, value), state.get("hits", []), x, y, approval_arming.view(state).stayed((action, value)))):
                with context.temp_override(window=window, area=area, region=region):
                    _clicked(controller, action, value)
                if state.pop("focus_request", False):
                    self.focused_area, state["focused"] = area.session_uid, True
                area.tag_redraw()
            return {'RUNNING_MODAL'}
        if (event.value != 'PRESS' and not canvas_controls.releases(event, state)) or not area.spaces.active.history:
            return {'PASS_THROUGH'}
        from .live_target import window_ref
        held_window = window_ref(window)

        def activate_control(action, value):
            target = held_window()
            if target is None:
                return
            with context.temp_override(window=target, area=area, region=region):
                _clicked(controller, action, value)   # A granting one takes only a press (grant_guard.by_click).

        if composer_ime.handle(event, window, state, rules_sheet.line_of(state, area.spaces.active), controller.state["id"], controller,
                               accepts=not state.get("composer_hidden")):   # Composition, commit, the IME's own keys.
            composer_mention_ui.refresh(state, rules_sheet.line_of(state, area.spaces.active), controller)
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if chat_cover_input.mention_first(event, state, area, controller, window=window):   # The open @ list's keys are its own.
            return {'RUNNING_MODAL'}
        handled = chat_key_arming.key(event, state, area.tag_redraw, controller, activate_control, region, window, area)
        if handled is not None:
            canvas_focus.tab_taken(window, "chat:%d" % area.session_uid, event)   # The person's Tab: the chat's.
            return {'RUNNING_MODAL'}
        if event.type == 'ESC' and state.pop("mention", None) is not None:   # Closes the @ list; editing goes on.
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'ESC':
            # Escape ends editing, as in Blender's own text fields and a chat app's composer: the draft stays as typed
            # and the next key goes to the editor under the pointer (a Tab-focused control's Escape, above, returns to
            # the field first). In 1.0.6 it only cleared the selection, so the chat kept the keyboard: Z over the
            # 3D view typed "z" instead of opening the shading pie (C11, 1.0.6 dogfood).
            self.selected_all, self.anchor, self.dragging = False, None, False
            state["selection"] = None
            routing.cancel_pointer(self, areas, _views)
            self.release_keyboard(areas)
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if state.get("composer_hidden"):
            # The field waits (Tab, Return pick a connect option); its Console keymap must not type in (edits_field).
            return {'RUNNING_MODAL'} if over_chat and edits_field(event) else {'PASS_THROUGH'}
        line = rules_sheet.line_of(state, area.spaces.active)
        self.selected_all = False   # Select all is a selection like any other (state["selection"]).
        typed = lambda s, l, t: composer_input.insert(s, l, t, session=controller.state["id"], controller=controller)  # noqa: E731
        if composer_mention_ui.key(event, state, line, controller, typed):   # The @ list's Up, Down, Return, Tab, Esc.
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type in {'RET', 'NUMPAD_ENTER'} and not event.shift and not rules_sheet.is_open(state):
            with context.temp_override(window=window, area=area, region=region):
                self.just_sent = (event.mouse_x, event.mouse_y) if 'FINISHED' in console.execute(bpy.context) else None
            state["selection"] = None
        elif event.type in {'RET', 'NUMPAD_ENTER'}:   # Shift+Enter: a line of its own, one Undo step.
            composer_input.insert(state, line, "\n", "newline", session=controller.state["id"], controller=controller)
        elif not composer_input.key(event, state, line, context.window_manager, scale, session=controller.state["id"], controller=controller):
            # The platform's text-field keys (composer_keys), typing, and the draft's own Undo; anything else, and
            # Undo with no draft history, is Blender's, except what the Console keymap under the chat would type.
            return {'RUNNING_MODAL'} if over_chat and edits_field(event) else {'PASS_THROUGH'}
        composer_mention_ui.refresh(state, line, controller)   # An @ word at the caret opens the list; else it closes.
        area.tag_redraw()
        return {'RUNNING_MODAL'}


def ensure_input(window, area):
    """Start the chat's input handler (even while a tool holds the window: it passes every event on until then)."""
    if bpy.app.background:
        return
    from .input_policy import handler_running
    if window.session_uid in _modals and not handler_running(window, "angelo.chat_input"):
        _modals.discard(window.session_uid)  # Ended without its cancel (it raised): start it again.
    if window.session_uid not in _modals:
        region = next((r for r in area.regions if r.type == 'WINDOW'), None)
        if region:
            with bpy.context.temp_override(window=window, area=area, region=region):
                bpy.ops.angelo.chat_input('INVOKE_DEFAULT')


def animate_popovers():
    """Redraw only the chat region, and only while its animated card is open."""
    if not _enabled:
        return None
    from . import marble_host
    marble_host.poll()  # Starts the marble wait's own timer when the drawn chat runs a turn.
    from .approval_review import prepare_canvas_reviews
    animated = prepare_canvas_reviews()
    from . import chat_history
    manager = bpy.context.window_manager
    # The composer paints its caret from time.monotonic() % 1; Blender does not redraw an idle
    # chat, so switching the half-second phase must invalidate the focused chat region ourselves.
    from time import monotonic as _monotonic
    phase = int(_monotonic() * 2) & 1
    if phase != globals().get("_caret_phase"):
        globals()["_caret_phase"] = phase
        for window in live_windows.windows(manager):
            for area in live_windows.areas(window):
                state = _views.get(area.session_uid)
                if isinstance(state, dict) and state.get("focused"):
                    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                    if region is not None:
                        region.tag_redraw()
    if live_windows.settled(manager):
        # A screenless window's area inventory is unknown, not closed. Preserve its editor state until complete.
        windows = live_windows.every_window(manager)
        chat_history.prune(_views, _scroll, {area.session_uid for window in windows
                                           for area in live_windows.areas(window)})
        live_numbers = {window.session_uid for window in windows}   # _shape_batches' keys (draw_box).
        for key in [key for key in _shape_batches if key[0] and key[0] not in live_numbers]:
            _shape_batches.pop(key)
    if not any(isinstance(v, dict) and v.get("popover") for v in _views.values()):
        focused = any(isinstance(v, dict) and v.get("focused") for v in _views.values())
        return 1 / 60 if animated else (0.1 if focused else 1.0)
    reduce_motion = getattr(bpy.context.preferences.view, "use_reduce_motion", False)
    for window in live_windows.windows(bpy.context.window_manager):
        for area in live_windows.areas(window):
            popup = _views.get(area.session_uid, {}).get("popover")
            if not popup or popup["kind"] != "controls":
                continue
            moving = popup.get("animated") and not reduce_motion
            tooltip_due = (popup.get("hover") == ("popup_fast", None) and not popup.get("tooltip_shown")
                           and time.monotonic() - popup.get("hover_time", 0) > 0.45)
            if moving or tooltip_due:
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                if region:
                    region.tag_redraw()
                    animated = animated or moving
    return 1 / 60 if animated else 0.1


def reload_fonts():
    """File loading invalidates custom BLF IDs; rebind outside draws. With the fill shader: all a card-only launch needs."""
    global _font, _mono, _shader
    bundled_mono = bpy.utils.system_resource('DATAFILES', path="fonts/DejaVuSansMono.woff2")  # Windows and Linux.
    _font = next((blf.load(p) for p in ("/System/Library/Fonts/SFNS.ttf",) if Path(p).is_file()), 0)  # 0: Blender's Inter.
    _mono = next((blf.load(p) for p in ("/System/Library/Fonts/Menlo.ttc", bundled_mono) if p and Path(p).is_file()), 0)
    wrap.cache_clear()
    chat_selection.fonts_changed()
    chat_replies._layout.cache_clear()  # Font ids are part of a reply's cached layout.
    learn_card_draw.forget()
    _shader = gpu.shader.from_builtin('UNIFORM_COLOR') if not bpy.app.background else None


def register():
    global _handler, _enabled, _input_generation, _caret_phase
    _input_generation += 1
    _caret_phase = None
    reload_fonts()
    bpy.utils.register_class(ANGELO_OT_chat_input)
    chat_selection.register_keymap(bpy.context.window_manager.keyconfigs.addon, ANGELO_OT_chat_input.bl_idname)
    _enabled = True
    if not bpy.app.background:
        _handler = bpy.types.SpaceConsole.draw_handler_add(draw, (), 'WINDOW', 'POST_PIXEL')
        bpy.app.timers.register(animate_popovers, first_interval=0.1, persistent=True)
        from . import voice
        voice.prime()  # Finds ffmpeg/ffplay once, outside drawing.


def unregister():
    global _handler, _enabled, _caret_phase
    _enabled = False
    _caret_phase = None
    if bpy.app.timers.is_registered(animate_popovers):
        bpy.app.timers.unregister(animate_popovers)
    from . import marble_host
    marble_host.stop()
    if _handler:
        bpy.types.SpaceConsole.draw_handler_remove(_handler, 'WINDOW')
        _handler = None
    bpy.utils.unregister_class(ANGELO_OT_chat_input)
    chat_selection.unregister_keymap()
    _modals.clear()
    chat_cover_input.forget(_views)   # No lapse redraw outlives the add-on.
    _views.clear()
    _scroll.clear()
    _shape_batches.clear()
    _stroke_batches.clear()
    chat_rows.clear_cache()
    chat_changes.invalidate()
    composer_input.forget()
    composer_ime.clear()
    wrap.cache_clear()
