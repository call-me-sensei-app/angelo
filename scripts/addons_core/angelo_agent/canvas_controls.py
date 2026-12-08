# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hover, pressed, keyboard-focus and disabled states for clickables on Angelo's custom-drawn canvases.

The rule: everything clickable must look and feel
clickable. Canvases keep registering clickables as ``(rect, action, value)``
hits; this module draws the states on top in one visual language, taken from
the console's buttons (``.btn--ghost``, ``:focus-visible``):

* hover lays a faint mint-white layer and a brighter hairline over the control,
  and the pointer becomes a hand;
* pressing darkens it from mouse-down until release;
* keyboard focus (Tab, Shift+Tab; Return or Space activates) draws the
  console's 2 px mint ring 3 px outside the control;
* a disabled control is registered as a hit whose action is ``DISABLED`` and
  whose value is the reason, a message id: it gets the not-allowed pointer, no
  layer, no focus, and hovering it shows the reason;
* an ``INERT`` hit takes a press and does nothing (``approval_wait``'s shield
  over a pill just clicked): no layer, no focus, no hand, nothing drawn. Its
  value is when it lapses (``time.monotonic()``); lapsed, it is no hit at all
  (``live``), for hover and press alike, though no redraw removed it yet.
* a control that draws no words of its own (an icon) names itself: ``label(state, action, value, message)``
  registers a message id that its tooltip shows once the pointer has rested on it for ``TIP_DELAY`` (the pointer
  asks for that one redraw), as Blender's own tooltips do;
* an ``INFO`` hit is no control: its value is an explanation (a message id) shown the same way, with the ordinary
  pointer and no focus (an attachment chip saying why its text can't be read).

The layers follow each control's own corners and fill: ``note_shape`` records
the radius and colour of every rounded rectangle the canvas draws, and a hit
drawn with the same rectangle reuses them. A light control (the primary
Approve) darkens on hover and gains the console primary's mint outline, since a
light layer would not show on it. Text links (``style(state, action, value, "link")``)
get no layer; their draw site reads ``state_of`` and brightens itself.

Drawing reads only the canvas state. Input updates it and tags one redraw when
something changed, so hovering never polls. The input side imports no GPU
module, so host tests exercise it without Blender.
"""

import math
import time
from itertools import islice

from . import canvas_focus, live_windows, ui_tokens as tk, window_tips
from .canvas_focus import DISABLED, INFO, INERT, focus_order, focused_hit, hover_shown, move_focus  # noqa: F401 (the API)
from .canvas_tips import _inside, _tip_size, tip_fits, tip_rect, tip_row_limit, tip_wrap_width  # noqa: F401 (the API)
from .ui_text import iface_, is_rtl, n_

TIP_DELAY = 0.5   # Seconds the pointer rests on a labelled control before its tooltip shows.
# The states' colours are ui_tokens roles read as they draw (ui_tokens.themed): a hovered control gets veil(0.07) and a
# HAIRLINE_HOVER ring, a pressed one PRESSED_LAYER; a control whose fill stands out from the canvas (``is_light``)
# gets INVERSE_HOVER and the FOCUS ring at 0.75; tooltips are TIP_*; the keyboard ring is FOCUS.
HOVER_ALPHA, INVERSE_RING_ALPHA = 0.07, 0.75
SEND_EMPTY = n_("Type a message or attach a file to send")
_radii = {}
_shader = None


def note_shape(x, y, width, height, radius, color=None):
    """Remember a drawn rounded rectangle's corner radius and fill, so its states match it."""
    if len(_radii) > 4096:  # Canvases that never draw states (no chat open) must not grow this.
        _radii.clear()
    _radii[(x, y, width, height)] = (radius, color)


def _tone(color):
    return 0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2]


def is_light(rect):
    """Whether the control was drawn with an opaque fill that stands out from the canvas's own tone (a light fill on
    the dark variant's canvas, a dark one on the light variant's): its hover is the inverse layer and a ring, since the
    canvas's veil would not show on it."""
    color = (_radii.get(tuple(rect)) or (0, None))[1]
    return bool(color) and len(color) == 4 and color[3] > 0.5 and abs(_tone(color) - _tone(tk.CANVAS)) > 0.5


def radius_for(rect, style=None):
    if isinstance(style, (int, float)) and not isinstance(style, bool):
        return style
    drawn = _radii.get(tuple(rect))
    if drawn is not None:
        return min(drawn[0], rect[2] / 2, rect[3] / 2)
    w, h = rect[2], rect[3]
    return h / 2 if abs(w - h) <= 4 and h <= 36 else min(12, h / 2)  # Icon buttons are round.


def live(hit):
    """Whether a hit takes the pointer now: an ``INERT`` hit only until its value, the moment it lapses."""
    return hit[1] != INERT or time.monotonic() <= hit[2]


def takes(hit, x, y):
    """Whether ``hit`` takes a pointer event at (x, y): the one test hover, press and release share. A control by the
    half-open rule its release is checked with (``chat_hit_testing.contains``: a control drawn over [x, x + w) never
    takes x + w); an ``INERT`` hit (a cover, a reveal's shield) with its edges, as it owns them in every test
    (``canvas_focus.occlude``, ``chat_covers.at``), so no edge of a cover hovers or presses what lies beneath it."""
    from .chat_hit_testing import contains
    rect = hit[0]
    if hit[1] == INERT:
        return rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]
    return contains(rect, x, y)


def hit_at(hits, x, y):
    """The control under the pointer: the first live hit that takes the pointer there (``takes``), so hover never
    lights a control a click there would miss."""
    return next((hit for hit in hits if takes(hit, x, y) and live(hit)), None)


def style(state, action, value, kind):
    state.setdefault("hit_style", {})[(action, value)] = kind


def label(state, action, value, message):
    """Name the control ``(action, value)`` for its tooltip: a message id, translated where drawn. For controls that
    draw no words of their own; the canvas registers it with the hit, each draw. The first label of a draw after
    ``draw_canvas`` replaces the last draw's, so the pointer reads the labels of the hits it moves over."""
    if state.pop("labels_drawn", False):
        state["hit_labels"] = {}
    state.setdefault("hit_labels", {})[(action, value)] = message


def label_of(state, key):
    """The message id a hovered ``key`` explains itself with: an ``INFO`` hit's own value, else its label, or None."""
    if key is None:
        return None
    return key[1] if key[0] == INFO else (state.get("hit_labels") or {}).get(key)


def hover_tip(state, now):
    """The label to show for the hovered control at ``now`` (``time.monotonic``), once it rested ``TIP_DELAY``; none
    while Preferences > Interface > Tooltips is off, as for Blender's own (a hint a press asks for still shows)."""
    if not tooltips_on():
        return None
    message = label_of(state, state.get("hover"))
    since = state.get("hover_since")
    return message if message and since is not None and now - since >= TIP_DELAY else None


def tip_message(state, now):
    """The tooltip the chat would draw now. A disabled control explains itself right away."""
    hover = state.get("hover")
    if hover:
        return hover[1] if hover[0] == DISABLED else hover_tip(state, now)
    return None


def tooltips_on():
    """Preferences > Interface > Tooltips (on without Blender)."""
    try:
        import bpy
        return bool(bpy.context.preferences.view.show_tooltips)
    except (AttributeError, ImportError):
        return True


def _redraw_later(delay, still):
    """One redraw after ``delay`` seconds, while ``still()`` holds (Blender's timers; nothing without Blender)."""
    try:
        import bpy
    except ImportError:
        return

    def fire():
        try:
            still()
        except ReferenceError:   # Its area went away meanwhile.
            pass
        return None   # Once.
    bpy.app.timers.register(fire, first_interval=delay)


def state_of(state, action, value):
    """``"pressed"``, ``"hover"``, ``"focus"`` or None, for draw sites that style themselves (links)."""
    key = (action, value)
    if state.get("pressed") == key and state.get("hover") == key:
        return "pressed"
    if state.get("hover") == key:
        return "hover"
    return "focus" if state.get("focus") == key else None


def pointer(window, redraw, state, x, y, hits):
    """Track the pointer over a canvas; True while it is over a control.

    The caller then consumes the move: Blender's console region resets its
    text cursor on every unconsumed move, which would replace the hand.
    """
    state["pointer"] = (x, y)
    if state.get("keyboard_pointer") not in (None, (x, y)):
        state.pop("keyboard_pointer")   # The pointer moved: its hover shows again.
    hit = hit_at(hits, x, y)
    hit = None if hit and hit[1] == INERT else hit   # Nothing to show over an inert hit: no hover, no hand.
    key = (hit[1], hit[2]) if hit else None
    if key != state.get("hover"):
        state["hover"] = key
        state["hover_since"] = time.monotonic()
        redraw()
        if label_of(state, key):   # Its tooltip shows once the pointer rests: one redraw then, if still there.
            _redraw_later(TIP_DELAY, lambda: state.get("hover") == key and (redraw() or True))
    if hit:
        state["cursor"] = {DISABLED: 'STOP', INFO: 'DEFAULT'}.get(hit[1], 'HAND_POINT')  # For window fixtures to read.
        window.cursor_set(state["cursor"])
    else:
        state["cursor"] = None
    return hit is not None


def leave(redraw, state):
    """The pointer left the canvas: no hover, and a press that left with it no longer shows."""
    state.pop("pointer", None)
    # The transcript's and the composer's scrollbars show while hovered: they fade once the pointer has left.
    bars = [state.pop(key) for key in ("scroll_hover", "composer_hover") if state.get(key)]
    if state.get("hover") is not None or state.get("pressed") is not None or bars:
        state["hover"] = state["pressed"] = None
        redraw()


def _pending_reveal(state):
    identity = state.get("session")
    if identity:
        from .approval_wait import pending_shield
        return pending_shield(identity)
    return False


def press(redraw, state, hit):
    if _pending_reveal(state):
        state["hits"] = []
        return  # A release can no longer activate this hidden canvas hit.
    state["pressed"] = (hit[1], hit[2])
    state["focus"] = None  # A pointer click ends keyboard focus, as :focus-visible does.
    redraw()


def release(redraw, state):
    if state.pop("pressed", None) is not None:
        redraw()


def _shader_get():
    global _shader
    if _shader is None:
        import gpu
        _shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    return _shader


def _contour(x, y, w, h, radius):
    radius = max(0.0, min(radius, w / 2, h / 2))
    points = []
    for cx, cy, start in ((x + radius, y + radius, 180), (x + w - radius, y + radius, 270),
                          (x + w - radius, y + h - radius, 0), (x + radius, y + h - radius, 90)):
        for step in range(7):
            angle = math.radians(start + step * 15)
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle), 0))
    return points


def ring(x, y, w, h, radius, thickness, color):
    """A rounded-rectangle outline of ``thickness`` drawn inward from the given bounds."""
    import gpu
    from gpu_extras.batch import batch_for_shader
    outer = _contour(x, y, w, h, radius)
    inner = _contour(x + thickness, y + thickness, w - 2 * thickness, h - 2 * thickness, radius - thickness)
    count = len(outer)
    vertices = outer + inner
    indices = []
    for i in range(count):
        j = (i + 1) % count
        indices += [(i, j, count + i), (j, count + j, count + i)]
    shader = _shader_get()
    batch = batch_for_shader(shader, 'TRIS', {"pos": vertices}, indices=indices)
    gpu.state.blend_set('ALPHA')
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def key(event, state, redraw, window=None):
    """Keyboard focus over the chat canvas's controls: ``canvas_focus.key``, the rule every Angelo surface uses.

    None: not a focus key (the text field takes it); False: handled; ``(action, value)``: activate that control.
    Tab and Shift+Tab move focus (past either end back to the text field), the arrows move it while a control has it,
    Return or Space activates on its release (``on_release``: a held key never confirms a dialog the action opened),
    Escape or typing returns to the text field. The canvas mirrors right to left.
    """
    if _pending_reveal(state):
        canvas_focus.refuse(state, event)   # Its held key's repeats and key-up reach nothing either (an activation
        canvas_focus.cancel_arm(state)      # pressed now too); when this is that key-up, the gesture ends here and
        canvas_focus.end_swallowed(state, event)   # nothing stays swallowed.
        return False
    from . import chat_focus_reach   # Tab reaches the transcript's controls out of view too, and scrolls to them.
    # Return or Space aimed at a focused control that went away (a call cancelled between Tab and Return, a Connect
    # button a late row moved) does nothing through its key-up, whatever the control: never the composer's send.
    # The pointer's controls and the stops it can't reach (a welcome's or the chip tray's controls laid out outside
    # their room: Tab to one reveals it, never activates it unseen; chat_welcome_scroll.keep, composer_chips).
    hits = state.get("hits", [])
    from . import chat_welcome_scroll
    reach = chat_welcome_scroll.tab_order(state, hits)
    hits = chat_welcome_scroll.activation_hits(state, hits)
    redraw = chat_welcome_scroll.focus_redraw(state, redraw)
    return canvas_focus.key(event, state, redraw, hits=hits, mirrored=is_rtl(), on_release=True,
                            guarded=lambda _action: True,
                            gestures=True, window=window,   # The chat's window records its keys: an arm is one physical press's.
                            reach=reach, drawn=reach is not None,
                            reveal=lambda rect: chat_focus_reach.reveal(state, rect))


def releases(event, state):
    """The release of Return or Space that activates the control its press armed, or any swallowed key's release."""
    return event.value == 'RELEASE' and (
        event.type in canvas_focus.ACTIVATE and state.get("armed") is not None
        and state.get("armed_key", event.type) == event.type
        or canvas_focus.swallowing(state, event.type))


def draw_canvas(state, region_width):
    """The chat canvas's states, after its hits were rebuilt: hover follows the content under a still pointer."""
    from . import chat_view as view
    hits = state.get("hits", [])
    if state.get("pointer"):
        hit = hit_at(hits, *state["pointer"])
        key = (hit[1], hit[2]) if hit and hit[1] != INERT else None
        if key != state.get("hover"):   # The content moved under a still pointer: its rest starts now.
            state["hover_since"] = time.monotonic()
        state["hover"] = key
    state["hover"] = hover_shown(state)
    global last_tip_layout, last_window_request
    last_tip_layout = last_window_request = None
    state["tip_message"] = tip_message(state, time.monotonic())
    draw(view, hits, state.get("hover"), state.get("pressed"), state.get("focus"),
                               state.get("hit_style"), region_width=region_width, clear_of=state.get("composer_card"),
                               tip_message=state["tip_message"])
    state["labels_drawn"] = True   # The next draw's labels replace these (``label``); the pointer reads them meanwhile.
    # The accepted window request and the painted rectangle are separate values (window tooltip r7): a cached
    # waiting frame renews the request (marble_frames), a cover takes the rectangle.
    state["window_tip"] = last_window_request
    state["tip_rect"] = last_tip_layout   # Where a tooltip was painted, in the canvas's layout (a cover, chat_covers).
    _radii.clear()


def draw(view, hits, hover=None, pressed=None, focus=None, styles=None, scale=1.0, layers=True, region_width=None,
         clear_of=None, tip_message=None, region_height=None):
    """Draw the state layers over a canvas already drawn: call it last, before popovers.

    ``layers=False`` keeps only the focus ring and the pressed layer, for
    canvases that already colour their own hover (the welcome screen). ``clear_of``: a card holding text (the
    composer); a tooltip for a control inside it opens outside it (``tip_rect``). ``tip_message``: the hovered
    control's label or explanation, due now (``hover_tip``). Return the painted tooltip rectangle (``tip``); the
    window's accepted request, if it took the tip, is ``last_window_request``.
    """
    import gpu
    styles = styles or {}
    for rect, action, value in hits:   # Every visible fragment of a split control gets its hover/pressed fill.
        key = (action, value)
        if action in {DISABLED, INERT, INFO} or styles.get(key) in {"link", "kit"}:   # kit: ui_kit draws its own
            continue
        radius = radius_for(rect, styles.get(key))
        if key == pressed and key == hover:
            gpu.state.blend_set('ALPHA')
            view.shape(*rect, tk.PRESSED_LAYER, radius)
            ring(*rect, radius, max(1, round(scale)), tk.HAIRLINE_HOVER)
        elif key == hover and layers and is_light(rect):
            gpu.state.blend_set('ALPHA')
            view.shape(*rect, tk.INVERSE_HOVER, radius)
            gap = 1.5 * scale
            ring(rect[0] - gap, rect[1] - gap, rect[2] + 2 * gap, rect[3] + 2 * gap, radius + gap, max(1, round(scale)),
                 tk.alpha(tk.FOCUS, INVERSE_RING_ALPHA))
        elif key == hover and layers:
            gpu.state.blend_set('ALPHA')
            view.shape(*rect, tk.veil(HOVER_ALPHA), radius)
            ring(*rect, radius, max(1, round(scale)), tk.HAIRLINE_HOVER)
    targets = [hit for hit in hits if (hit[1], hit[2]) == focus] if focus and styles.get(focus) != "kit" else []
    target_rect = canvas_focus.control_rect(targets) if targets else None
    if target_rect is not None:   # The one ring (canvas_focus) around the focused control (unioned only across its fragments).
        canvas_focus.ring_around(target_rect, radius_for(target_rect, styles.get(focus)) if styles.get(focus) != "link"
                                 else 6 * scale, scale)
    disabled = [hit for hit in hits if hit[1] == DISABLED and (hit[1], hit[2]) == hover]
    if (disabled or tip_message) and region_height is None and region_width is not None:
        height = getattr(view, "layout_height", None)
        if height is not None:
            region_height = height()
    if disabled:
        return tip(view, canvas_focus.control_rect(disabled), iface_(disabled[0][2]), scale, region_width,
                   region_height, clear_of=clear_of, keep_anchor=True)
    elif tip_message:
        named = [hit for hit in hits if (hit[1], hit[2]) == hover]
        if named:
            return tip(view, canvas_focus.control_rect(named), iface_(tip_message), scale, region_width,
                       region_height, clear_of=clear_of, keep_anchor=True)
    return None


last_tip = None   # (x, y, w, h) of the last tooltip drawn, in region pixels; window fixtures read it.
last_tip_layout = None   # The same in the caller's layout (unmirrored), for a canvas that covers it.
last_window_request = None   # The request the window accepted from the last tip() (window_tips), else None.


def tip(view, rect, message, scale=1.0, region_width=None, region_height=None, clear_of=None, *, keep_anchor=False,
        allow_window=True):
    """A small explanation bubble above ``rect``, kept inside the region (``tip_rect``). Drawn mirrored about the
    region (``canvas_rtl.about``): inside a surface mirrored about its own rect it still stays in view and reads from
    the reading start; inside the region's own mirrored draw (the chat), or a caller's ``about``, it is the same.
    A region too small for the bubble whole and readable (``tip_fits``) gets the window's own tooltip instead
    (``window_tips``), beside the control wherever it is. ``keep_anchor`` fits an in-region bubble to the space above
    or below an interactive anchor. Returns the painted rectangle in the caller's layout; None when the window took
    the tip or no row fits (nothing painted here to cover)."""
    global last_tip, last_tip_layout, last_window_request
    last_window_request = None
    if region_width is None or region_height is None:
        width, height = window_tips.layout_size()
        region_width = width if region_width is None else region_width
        region_height = height if region_height is None else region_height
    if allow_window and region_width and not tip_fits(view, message, scale, region_width, region_height, rect,
                                                       keep_anchor):
        request = window_tips.in_window(rect, message, region_width, region_height)
        if request is not None:
            last_tip = last_tip_layout = None   # The window owns this tip.
            last_window_request = request
            return None
    if not region_width:
        last_tip_layout = _tip(view, rect, message, scale, region_width, region_height, clear_of, keep_anchor)
    else:
        from . import canvas_rtl
        with canvas_rtl.about(region_width) as place:
            painted = _tip(view, place(tuple(rect)), message, scale, region_width, region_height,
                           place(tuple(clear_of)) if clear_of else clear_of, keep_anchor)
            last_tip_layout = place(painted) if painted else None   # Mirroring is its own inverse.
    return last_tip_layout


def _tip(view, rect, message, scale, region_width, region_height, clear_of, keep_anchor):
    global last_tip
    last_tip = None
    size = round(11 * scale)
    pad, leading = 8 * scale, 4 * scale
    pitch = size + leading
    limit = tip_row_limit(scale, region_height, rect, keep_anchor)   # The budget tip_fits judged by.
    if (limit is not None and limit < 1) or (region_width is not None and region_width < 5 * pad):
        return None
    room = tip_wrap_width(scale, region_width)
    stream = getattr(view, "iter_wrap", None)
    rows = (stream(message, room, size, view._font, scale=getattr(view, "_scale", 1.0)) if stream
            else view.wrap(message, room, size, view._font))
    lines = [value.rstrip() for value, _ in islice(rows, None if limit is None else limit + 1)]
    if not lines:
        return None
    import gpu
    from . import canvas_rtl, rtl_text, ui_text
    from .ui_kit import measure
    if limit is not None and len(lines) > limit:
        lines = lines[:limit]
        logical, spans = rtl_text.logical_for_cut(lines[-1])
        lines[-1] = rtl_text.cut_visual(logical, spans, suffix="…")

    def advance(line):
        return measure(view, line, size)

    lines = [canvas_rtl.elide(line, advance, room) if advance(line) > room else line for line in lines]
    width = max(map(advance, lines)) + 2 * pad
    height = len(lines) * pitch + 2 * pad - leading
    x, y, width, height = last_tip = tip_rect(rect, width, height, scale, region_width, region_height, clear_of)
    gpu.state.blend_set('ALPHA')
    view.shape(x, y, width, height, (*tk.TIP_FILL[:3], 1.0), 8 * scale)   # Opaque: nothing under it shows (CW-11).
    ring(x, y, width, height, 8 * scale, 1, tk.TIP_LINE)
    # A right-to-left language reads each line from the right. A mirrored canvas already places text so
    # (canvas_rtl.upright); an unmirrored one (a 3D-view overlay) aligns it here.
    align_right = ui_text.is_rtl() and not canvas_rtl.mirrored()
    for index, line in enumerate(lines):
        lx = x + width - pad - advance(line) if align_right else x + pad
        view.text(line, lx, y + height - pad - size + 1 - index * pitch, size, tk.TIP_TEXT)
    return last_tip


def leave_areas(window, views, is_canvas):
    """The pointer is over none of the window's canvases: clear any hover they still show."""
    for area in live_windows.areas(window):
        state = views.get(area.session_uid)
        if state and is_canvas(area):
            leave(area.tag_redraw, state)
