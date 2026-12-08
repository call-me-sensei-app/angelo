# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat input handler's side of ``chat_covers``: on a live cover only the cover answers, a frame's tooltip and
timed covers, the open @ list's first refusal on its keys, and a failed frame's withdrawal from C (2.2.0 final
audit and its reviews). ``chat_view`` calls each in one line; Blender only where a function says so."""

from . import canvas_focus, chat_covers

MOVES = frozenset({'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'})


def gate(op, state, event, point, window, area, region, mouse_event, captured):
    """``(covered, result)`` for an event at canvas ``point`` (layout points). Covered: a pointer event (a file drop
    too) on a live cover of this region's frame, no popover open (it takes every event itself). A gesture in progress
    (a text, transcript-bar or draft-bar drag, a captured pointer) keeps its own motion and its release, which go on
    to its owner; anything else on a cover only the cover answers: a press goes on to its hits (its own controls, else
    its inert hit) and a release to the press it ends; a move hovers its hits and no transcript row; a stray release,
    a double-click, a drop, the wheel, the trackpad and every other button are consumed (``result``), so nothing
    beneath scrolls, selects, hovers, attaches or reaches the Console."""
    if event.type in MOVES and chat_covers.exited(state, point):   # A grant left once is a control again.
        area.tag_redraw()
    if not (mouse_event and not state.get("popover") and state.get("hit_region") == (region.width, region.height)
            and chat_covers.at(state, *point)):
        return False, None
    held = captured or op.dragging or state.get("scroll_drag") or state.get("composer_bar_drag")
    if held and (event.type in MOVES or event.type == 'LEFTMOUSE' and event.value == 'RELEASE'):
        return False, None   # The gesture's own: its owner handles it, as beside the cover.
    if not held and event.type == 'LEFTMOUSE' and (event.value == 'PRESS' or event.value == 'RELEASE'
                                                    and op.pending_click):
        return True, None
    if event.type in MOVES:
        from . import canvas_controls
        if state.pop("hover_message", None) is not None:   # No transcript row is hovered through it.
            area.tag_redraw()
        canvas_controls.pointer(window, area.tag_redraw, state, *point, state.get("hits", []))
    return True, {'RUNNING_MODAL'}


def after_canvas(state, area, region, scale, rtl):
    """After the canvas's hover, focus and tooltip drew (``canvas_controls.draw_canvas``): the tooltip it painted is a
    cover (the disabled Send's over Changes); no grant lies on a pixel a cover paints, nor anywhere while a renewed
    card's shield lasts (``chat_covers.grants_clear_of_covers``); a key held on a control this frame no longer shows is
    let go; the frame's first timed cover schedules its lapse redraw."""
    from . import chat_key_arming
    area_uid = area.session_uid
    if state.get("tip_rect"):
        chat_covers.cover(state, state["tip_rect"], tip=True)   # A tooltip holds no grant: the pixel rule applies.
    chat_covers.grants_clear_of_covers(state, scale, rtl, getattr(region, "x", 0), region.width,
                                       getattr(region, "height", 1e9), region_y=getattr(region, "y", 0))
    chat_key_arming.gone(state, [(hit[1], hit[2]) for hit in state.get("hits", ())])   # After every cover.
    def owns(area):   # The area still shows this chat view when the lapse fires.
        from . import chat_view, console
        return console.is_chat(area) and chat_view._views.get(area_uid) is state
    chat_covers.redraw_at_lapse(state, area_uid, owns)


def after_popover(state, region, scale, rtl):
    """After an open popover drew: apply the same device-pixel, cover and cap rules to its shielded controls."""
    if state.get("popover"):
        chat_covers.grants_clear_of_covers(state, scale, rtl, getattr(region, "x", 0), region.width,
                                           getattr(region, "height", 1e9), region_y=getattr(region, "y", 0),
                                           key="popup_hits")
    else:
        state.pop("popup_under_pointer", None)


def close_popover(state):
    """Close the chat's popover from outside its own handler (a file drop, a session or connection that changed): what
    it painted stays a cover until the next frame (``keep_closed``)."""
    shown = painted_popover(state) if state.get("popover") else []
    state.pop("popover", None)
    keep_closed(state, shown)


def popover_tip(state, rect):
    """The Fast mode or folded-row tip painted over the popover: a tooltip cover of the popover's hits, its rectangle
    kept in case this frame's event closes the popover (``popover_event``)."""
    chat_covers.cover(state, rect, key="popup_hits", tip=True)
    state["popup_tip_rect"] = rect


def popover_event(handler, context, controller, state, event, x, y, window=None):
    """``handler`` (``chat_view.popover_event``) for an open popover, with three rules: a key that activates acts only
    on a fresh press of a control the popover still shows (its cursor row wheeled out of view: nothing, as C mints
    nothing for it, ``chat_covers.shown_focus``); when the event closes the popover, its panel and tip stay covers
    until the next frame; and a key press that closes the popover keeps owning its repeats and key-up so a held Return
    never submits a draft the dismissed row meant to edit."""
    if event.type in MOVES:
        state["pointer"] = (x, y)
        chat_covers.exited(state, (x, y))
    from . import composer_input
    owner = window if window is not None else getattr(context, "window", None)
    activates = event.value == 'PRESS' and _popover_activates_on(state, event.type)
    if activates and not composer_input.fresh(event, owner):
        return None   # An activation key's auto-repeat acts on no popover control (including held Space on Fast or
        # Approval); repeated Space still types in a popover's search or rename field (reviews of 7c4037a1718, f8ae04bea8b).
    if activates:
        if chat_covers.shown_focus(state) == ("", None) and _focus_named(state):
            if (state.get("popover") or {}).get("kind") == "add":
                from . import chat_add_nav
                chat_add_nav.reveal(state["popover"])
            canvas_focus.refuse(state, event)   # Owned through its key-up, as every refused activation is.
            return None
    shown = painted_popover(state)
    result = handler(context, controller, state, event, x, y)
    if not state.get("popover"):
        keep_closed(state, shown)
        if (event.value == 'PRESS' and event.type not in canvas_focus.MODIFIERS
                and 'MOUSE' not in event.type and event.type not in {'TRACKPADPAN', 'TRACKPADZOOM', 'EVT_DROP'}):
            canvas_focus._swallow(state, event.type)
    return result


def painted_popover(state):
    """The rectangles the open popover painted this frame: its panel and its tip."""
    return [rect for rect in (state.get("popup_rect"), state.get("popup_tip_rect")) if rect]


def keep_closed(state, shown):
    """A popover just closed (its own event, or a press outside it, ``chat_input_routing.target``): what it painted
    stays a full cover until the next frame (the canvas hits beneath lose those rectangles, an inert hit takes them), so
    a press, release or wheel queued before the redraw reaches nothing beneath what is still on screen."""
    for rect in shown:
        chat_covers.cover(state, rect)


def _popover_activates_on(state, kind):
    """Whether ``kind`` activates a popover control: Return always; Space whenever the popover does not take it as
    typed text in a rename or search field."""
    if kind in {'RET', 'NUMPAD_ENTER'}:
        return True
    if kind != 'SPACE':
        return False
    popup = state.get("popover") or {}
    return (popup.get("kind") not in {"models", "conversations", "add", "rename"}
            and not popup.get("rename") and not popup.get("search_focus"))


def _focus_named(state):
    from .chat_popovers import key_focus
    focus = key_focus(state)
    return bool(focus and focus[0])


def mention_first(event, state, area, controller, window=None):
    """The open @ list has first refusal on its own keys (``composer_mention_ui.KEYS``: Tab picks its row, never moves
    the canvas's focus). Only a key it takes lets go of an armed key on a canvas control and the canvas's focus; one
    it declines (Shift+Tab) goes on with both. True when the list took ``event``."""
    from . import chat_key_arming, composer_input, composer_mention_ui, rules_sheet
    if canvas_focus.swallowing(state, event.type) and (event.value == 'RELEASE' or getattr(event, "is_repeat", False)):
        return False
    if event.value == 'PRESS' and event.type in {'RET', 'NUMPAD_ENTER'} and not composer_input.fresh(event, window):
        modified = event.shift or any(getattr(event, n, False) for n in ("ctrl", "alt", "oskey"))
        if modified and state.get("armed") is not None and state.get("armed_key", event.type) == event.type:
            canvas_focus.leave(state, area.tag_redraw)   # A modifier added to a held activation ends it, as in 2.2.0:
            # its key-up fires nothing (review of a752da541db); its ring goes at once (review of 145916b4a21).
        return True   # A Return's auto-repeat does nothing else in the chat: never a send, a newline or an @ row; nor
        # does it touch the post-send state (review of 620dc5965df). The chat acts on Return's own press only.
    if (event.value == 'PRESS' and event.type == 'TAB' and not event.shift and state.get("mention")
            and not composer_input.fresh(event, window)):
        return True   # Nor does a held Tab commit an @ row (a Tab held in another editor and brought back over the chat);
        # Shift+Tab, which the list declines, keeps moving the focus on its repeats (review of c2e7165242d, MUST).
    if not state.get("mention") or event.value != 'PRESS' or event.type not in composer_mention_ui.KEYS:
        return False

    def typed(state_, line, text):
        return composer_input.insert(state_, line, text, session=controller.state["id"], controller=controller)
    if composer_mention_ui.key(event, state, rules_sheet.line_of(state, area.spaces.active), controller, typed):
        chat_key_arming.leave(state)
        area.tag_redraw()
        return True
    return False


class withdrawing:
    """Around the chat's whole draw (its offscreen frame included, ``marble_frames.keep``): a draw that fails anywhere
    leaves no trustworthy controls, so C forgets the chat's regions and focus (``withdraw``); the error goes on."""

    def __init__(self, area, region):
        self.area, self.region = area, region

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        if kind is not None:
            import bpy
            from . import chat_view
            withdraw(chat_view._views.get(self.area.session_uid, {}), bpy.context.window, self.region,
                     "chat:%d" % self.area.session_uid)
        return False


def for_c(state):
    """The hits C gets this frame: the open popover's, else the canvas's, without a grant the frame without covers
    might have left past C's cap (``consent_cap.base_bounded``, with the controls covers took)."""
    from . import consent_cap, grant_guard
    if state.get("popover"):
        return consent_cap.base_bounded(state["popup_hits"], state.get("popup_covered_controls", 0),
                                        grant_guard.SHIELDED, grant_guard.MAX_REGIONS)
    return consent_cap.base_bounded(state["hits"], state.get("covered_controls", 0), grant_guard.SHIELDED,
                                    grant_guard.MAX_REGIONS)


def forget(views):
    """The add-on goes: every view's pending lapse redraw is unregistered and per-window key state is cleared."""
    from . import canvas_focus
    canvas_focus.forget_window()
    for state in views.values():
        chat_covers.cancel_lapse(state)


def withdraw(state, window, region, surface):
    """A frame that failed to draw has no trustworthy controls: no hits, covers or held key in Python, and C forgets
    the surface's regions and focus too (Blender: ``grant_guard.canvas_regions``)."""
    from . import chat_key_arming, grant_guard
    state["hits"], state["popup_hits"] = [], []
    state.pop("hit_region", None)
    chat_key_arming.gone(state, [])
    chat_covers.begin(state)
    try:
        grant_guard.canvas_regions(window, region, surface, [], 1.0, False)
    except Exception as error:   # noqa: BLE001 - the draw's own failure is what the chat reports.
        print("Angelo: the chat's controls could not be withdrawn from C:", error)
