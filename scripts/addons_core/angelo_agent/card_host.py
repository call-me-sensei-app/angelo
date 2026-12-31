# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shows one Angelo notice card at a time over the largest 3D view, and owns its input.

A *card* (``update_card``, ``crash_card``, ``whatsnew_card``) lays itself out with ``card_kit`` and reacts to actions;
this module draws it (``card_draw``) from a POST_PIXEL handler on the 3D view and runs one modal operator for events.
A card's ``grants`` take only an aimed click (``card_input``). Modal cards own input over the 3D view; corner cards
take pointer presses and wheel on themselves; timers, motionless hover refreshes and quit always pass through.
One card is visible at a time; others wait in a priority queue. The not-connected showcase yields beneath the card.
"""

import sys
import time
from dataclasses import dataclass, field
import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.types import Operator
from .input_policy import modal_options
from . import approval_arming, canvas_rtl, card_draw, card_host_input as card_input, card_kit as kit, card_tips
from . import card_host_area, card_scene, font_watch, input_policy, library_overlay_ghost, live_windows, scissor_rect
from . import card_list_input, grant_focus, ui_tokens, view_overlap
from .card_view import View as _View   # Other canvases draw cards with it too (card_host._View).
from .card_host_query import active_card, context_of, is_active, queued, refresh, shown_on, takes_input, takes_keys  # noqa: F401

_handlers = {}            # Space type (bpy.types.Space subclass) -> its POST_PIXEL draw handler.
_active = None            # HostState of the visible card.
_queue = []               # [(-priority, sequence, card)]
_sequence = 0
_pending = _nudge = None  # Card about to be invoked; (window, timer) waking a closed card's operator.
opened = 0                # Cards shown this session; window fixtures read it.
history = []              # The kinds shown, newest last (bounded), for fixtures.
ANIMATION_STEP = 0.07
POINTER_EVENTS = frozenset({'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE', 'BUTTON4MOUSE', 'BUTTON5MOUSE', 'WHEELUPMOUSE',
                            'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE', 'MOUSESMARTZOOM'})


@dataclass
class HostState:
    card: object
    window: int
    area: int
    token: object
    ui: kit.UiState = field(default_factory=kit.UiState)
    plan: object = None
    plan_key: object = None
    keyboard: bool = False    # Focus ring visible.
    cursor: str = "DEFAULT"
    arming: object = None     # Its grants' arming (card_host_input, approval_arming).
    axis: float = None        # What its last draw mirrored it about (card_host_input.sync), None: unmirrored.
    host: str = 'VIEW_3D'     # Its area's type: what input it takes there (card_host_input.takes).
    locked_stop: object = None   # The job a Stop press under the interface lock was for (card_host_locked).


class Host:
    """What a card's ``act`` may do."""

    def __init__(self, state):
        self.state = state

    def redraw(self):
        _redraw()

    def close(self, how="done"):
        close(how)

    def after(self, seconds, function):
        """Call ``function`` after ``seconds`` on the main thread, again after each number it returns, never once
        this card has closed."""
        token = self.state.token

        def run():
            if _active is None or _active.token is not token:
                return None
            return function()

        bpy.app.timers.register(run, first_interval=seconds)

    def window(self):
        return live_windows.find(bpy.context.window_manager, live_windows.session(self.state.window))

    def origin(self):
        """Where the card shows, for work it leaves to a timer (which runs with the first window as context): pass
        it to ``context_of`` there."""
        return self.state.window, self.state.area


def request(card, scene=None, scope=None):
    """Show ``card`` when nothing else shows, else queue it (one card of each kind active or waiting)."""
    global _sequence
    _queue[:] = [item for item in _queue if item[2].kind != card.kind]   # One card of each kind waits at most.
    if _active is not None and _active.card.kind == card.kind:
        if _active.card.modal:
            return
        close("replaced")
    card_scene.bind(card, scene, scope)   # The window a person's event asked from, and its scene (card_scene).
    _sequence += 1
    _queue.append((-card.priority, _sequence, card))
    _queue.sort(key=lambda item: item[:2])
    if _active is not None and not _active.card.modal and card.priority > _active.card.priority:
        close("replaced", requeue=True)

def check_area():
    """Close the visible card as lost when its area went away without an event reaching it (a layout change: the
    chat hint's own Hide chat closes the chat it stands over). Its modal operator would notice only at the next
    input; a card that asks (``retry_when_lost``) waits again and the next pump shows it where it belongs now."""
    if _active is None:
        return False
    if any(area.session_uid == _active.area for _window, area in live_windows.window_areas(bpy.context.window_manager)):
        return False
    window = live_windows.find(bpy.context.window_manager, live_windows.session(_active.window))
    if not card_host_area.move(_active.card, window):   # Shown where it now belongs, the same card.
        close("lost")
    return True

def withdraw(kind):
    """Drop a waiting card of ``kind`` that no longer applies (a visible one is closed with ``close``)."""
    _queue[:] = [item for item in _queue if item[2].kind != kind]


def pump(ready):
    """Show the best waiting card when the window is ready (``ready()`` is the caller's condition). Never while the
    start-up still builds Manual's tabs (``studio_workspaces.startup_build_pending``): that build switches the
    window's workspace, which a card over the 3D view would not survive, and a card would hold the build back."""
    if _active is not None or not _queue or not ready() or _tabs_pending():
        return False
    # A card that can never show (its window closed, its scene gone: card_scene.can_show) leaves the queue. One that
    # has no place yet waits, and the cards behind it may show meanwhile.
    _queue[:] = [item for item in _queue if card_scene.can_show(item[2], bpy.context.window_manager)]
    for index, item in enumerate(_queue):
        window = _window_for(item[2])
        if window is not None:
            _queue.pop(index)
            return _show(item[2], window)
    return False


def _tabs_pending():
    try:
        from . import studio_workspaces
        return studio_workspaces.startup_build_pending()
    except (AttributeError, ImportError):   # bpy.data restricted (registration) or a stand-in: nothing to wait for.
        return False


def _window_for(card):
    """The window ``card`` shows in: the one holding the area it asks for (``target_area``), whichever window that is,
    a temporary one included (Preferences'); only when no window holds it, the first non-temporary one with a 3D view.
    A card asked for over Media Studio in its own window opened over the main window's 3D view instead, behind Studio,
    and its confirm never came (the Turn off card, studio-disc-full on 6ceaef365ff); the question asked after the
    library was removed in Preferences did too, its window skipped for its temporary screen (d-round line,
    d8e801755eb)."""
    every = card_scene.order(card, live_windows.windows(bpy.context.window_manager))   # Its own first (card_scene).
    windows = card_scene.order(card, live_windows.windows(bpy.context.window_manager, temporary=False))
    chosen = getattr(card, "target_area", None)
    if chosen is not None:   # Wherever it is: Preferences opens in a window with a temporary screen.
        held = next((w for w in every if chosen(w) is not None), None)
        if held is not None:
            return held
        if getattr(card, "bound_window", False):
            return None   # A card bound to the window it was opened in never shows in another (scatter_card).
    return next((w for w in windows if card_host_area.target_area(w, card) is not None), None)


def _show(card, window):
    global _pending, opened
    _pending = card
    try:
        with bpy.context.temp_override(window=window):
            bpy.ops.angelo.card_host('INVOKE_DEFAULT')
    except RuntimeError:
        _pending = None
        _queue.append((-card.priority, _sequence, card))
        _queue.sort(key=lambda item: item[:2])
        return False
    if _active is None or _active.card is not card:
        return False
    opened += 1
    history.append(card.kind)
    del history[:-32]
    return True


def close(how="done", requeue=False, wake=True):
    """Hide the visible card. ``wake=False`` when its operator is already gone (a file is being opened)."""
    global _active
    state, _active = _active, None
    if state is None:
        return
    for window in live_windows.every_window(bpy.context.window_manager):   # The cursor and the wake need no screen.
        if window.session_uid == state.window:
            try:
                window.cursor_set('DEFAULT')
            except (RuntimeError, TypeError):
                pass
            if wake:
                _wake(window)
        for area in live_windows.areas(window):
            if area.session_uid == state.area:
                area.tag_redraw()
                card_input.released(window, area)   # Its C regions and cover go with it.
    kit.closed(state.card, how)   # And its pictures let go (card_kit.closed).
    if requeue or (how == "lost" and getattr(state.card, "retry_when_lost", False)):
        _queue.append((-state.card.priority, _sequence, state.card))
        _queue.sort(key=lambda item: item[:2])


def _wake(window):
    """A one-shot timer event, so the closed card's modal operator ends now rather than at the next input.

    Until it ends, Blender lists it among the window's modal operators, and everything that waits for the
    window to be free of interactions (the welcome screen, the next card) would wait for the person to move.
    """
    global _nudge
    _end_nudge()
    try:
        _nudge = (window, bpy.context.window_manager.event_timer_add(0.05, window=window))
    except (RuntimeError, TypeError, ValueError):
        _nudge = None
        return
    # Window timers repeat: removed by the operator it wakes, and in any case half a second later.
    if bpy.app.timers.is_registered(_end_nudge):
        bpy.app.timers.unregister(_end_nudge)
    bpy.app.timers.register(_end_nudge, first_interval=0.5)


def _end_nudge():
    """Remove the wake-up timer (idempotent). Returns None, so it also ends as an app timer."""
    global _nudge
    if _nudge is not None:
        try:
            bpy.context.window_manager.event_timer_remove(_nudge[1])
        except (RuntimeError, TypeError, ValueError, ReferenceError):
            pass
        _nudge = None


def _has_active_spotlight(card_kind):
    vg_mod = sys.modules.get(__package__ + ".learn_viewport_guide")
    if vg_mod is None:
        return False
    return vg_mod.active_control_spotlight(card_kind) is not None


def _redraw():
    if _active is None:
        return
    if (_active.card.animated or _has_active_spotlight(_active.card.kind)) and not bpy.app.timers.is_registered(_animate):
        bpy.app.timers.register(_animate, first_interval=ANIMATION_STEP)
    for _window, area in live_windows.window_areas(bpy.context.window_manager):
        if area.session_uid == _active.area:
            area.tag_redraw()


_view = None

def _language():
    """What card text is translated with: the interface locale and whether interface text is translated at all."""
    view = bpy.context.preferences.view
    return bpy.app.translations.locale, view.use_translate_interface


@scissor_rect.hosted   # The showcase before the card and the tooltips after it too (scissor_rect).
def _draw():
    global _view
    state = _active
    area, region = bpy.context.area, bpy.context.region
    if state is None or area is None or region is None or area.session_uid != state.area:
        return
    if region.session_uid != next(r for r in area.regions if r.type == 'WINDOW').session_uid:
        return   # Quad View: only the region ``modal`` hit-tests (the first), never four copies with one live.
    if _view is None:
        _view = _View()
    with ui_tokens.themed() as variant:   # Laid out and drawn in the theme's variant (ui_kit.rst).
        ui, card = state.ui, state.card
        ui.focus = ui.focus if state.keyboard else None
        scale = bpy.context.preferences.system.ui_scale
        # Font reload count, interface language, and theme variant invalidate cached layouts immediately.
        key = (region.width, region.height, card_input.measure(ui, area, region), scale, ui.hover, ui.pressed, ui.focus,
               tuple(sorted(ui.scroll.items())), tuple(sorted((getattr(ui, "list_highlights", None) or {}).items())),
               tuple(sorted((k, v) for k, v in (getattr(ui, "list_keys", None) or {}).items() if k != "closed")),
               card.version(), int(ui.time * 12) if card.animated else 0, _view._font, font_watch.checks["reloads"],
               _language(), variant)
        if state.plan is None or key != state.plan_key:
            state.plan, state.plan_key = card.layout(_view, region.width, region.height, scale, ui), key
            library_overlay_ghost.card_placed(state.window, state.token, region, state.plan.card)
        card_input.sync(state, region)   # Where its grants are drawn now (a moved one arms again), in C too.
        card_host_area.recheck(state, bpy.context.window, area)   # Its view lost its room: shown where there is.
        from . import connect_hero
        connect_hero.paint_beneath(area, region, canvas_rtl.region_rect(state.plan.card, region.width))   # Under it.
        canvas_rtl.begin(state.axis or 0)   # Mirrored about itself right to left (card_room); ended in ``finally``.
        try:
            card_draw.draw(_view, state.plan)
            vg_mod = sys.modules.get(__package__ + ".learn_viewport_guide")
            if vg_mod is not None:
                spot = vg_mod.active_control_spotlight(card.kind)
                if spot is not None:
                    card_draw.draw_spotlight(_view, state.plan, spot, scale, time.monotonic(), region.width, region.height)
                    if not bpy.app.timers.is_registered(_animate):
                        bpy.app.timers.register(_animate, first_interval=ANIMATION_STEP)
            card_tips.draw(_view, state.plan, ui, region.width, region.height)   # An icon-only control's tooltip.
        finally:
            canvas_rtl.end()
    gpu.state.blend_set('NONE')


def _animate():
    """Keeps a spinning card redrawing; the timer ends as soon as no card animates, after one more redraw: what stopped
    it (a check or download finishing on a worker thread) is drawn at once, not at the person's next event (2026-11-30:
    the In-between card stayed on "Checking this computer..." in a window nobody touched)."""
    if _active is None:
        return None
    _active.ui.time = time.monotonic()
    for _window, area in live_windows.window_areas(bpy.context.window_manager):
        if area.session_uid == _active.area:
            area.tag_redraw()
    return ANIMATION_STEP if (_active.card.animated or _has_active_spotlight(_active.card.kind)) else None


class ANGELO_OT_card_host(Operator):
    bl_idname = "angelo.card_host"
    bl_label = "Angelo Notice"
    bl_description = "Shows an Angelo notice card (update, What's New or crash report) over the 3D view"
    # Auto-save never waits for it (input_policy). LOCK_BYPASS: a card's own Stop reaches it while a job locks the
    # interface; everything else passes through then (card_host_locked).
    bl_options = {'INTERNAL', 'LOCK_BYPASS'} | modal_options(bl_idname)

    def invoke(self, context, event):
        global _active, _pending
        card, _pending = _pending, None
        if _active is not None and card is _active.card:   # Ahead of a chat handler made again: the same state.
            self.token = _active.token = object()
            context.window_manager.modal_handler_add(self)
            return {'RUNNING_MODAL'}
        window = context.window
        area = card_host_area.target_area(window, card) if window else None
        if card is None or area is None:
            return {'CANCELLED'}
        space = type(area.spaces.active)
        if space not in _handlers:   # Added after the editor's own drawing (the chat's canvas), so drawn above it.
            _handlers[space] = space.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL')
        self.token = object()
        _active = HostState(card, window.session_uid, area.session_uid, self.token, host=area.type)
        card_input.opened(_active)
        _active.ui.time = time.monotonic()
        kit.opened(card, Host(_active))   # Its pictures read first, outside drawing (card_kit.opened).
        context.window_manager.modal_handler_add(self)
        # Drawn, and animating from the start when it opens spinning (a check on a worker thread): its next state shows
        # without the person's next event (2026-11-30: the In-between card opened checking and stayed so).
        _redraw()
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        state = _active
        if state is None or state.token is not self.token:
            _end_nudge()
            return {'FINISHED', 'PASS_THROUGH'}   # Closed: whatever this event is, it belongs to what is below.
        if getattr(context.window_manager, "is_interface_locked", False):   # A job locks it: only its Stop.
            from . import card_host_locked
            return card_host_locked.modal(state, context, event, self._act)
        if event.type == 'LEFTMOUSE':
            state.locked_stop = None   # A gesture begun under the lock never ends out of it (card_host_locked).
        if input_policy.overlay_passes(event, context.window_manager):
            return {'PASS_THROUGH'}   # Timers are not input: they belong to whoever set them; the quit key quits.
        if context.window.session_uid != state.window:
            return {'PASS_THROUGH'}
        area = next((a for a in live_windows.areas(context.window) if a.session_uid == state.area), None)
        region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
        if region is None:
            close("lost")
            return {'FINISHED', 'PASS_THROUGH'}
        card, plan, ui = state.card, state.plan, state.ui
        card_input.tell_cramped(self, state)   # No area with room: the status bar says how to free it, once.
        over = view_overlap.owns(area, region, event.mouse_x, event.mouse_y)   # Never under the sidebar, header...
        if not over or plan is None:
            inside = 0 <= event.mouse_x - region.x < region.width and 0 <= event.mouse_y - region.y < region.height
            if plan is not None and inside and self._list_keys(event, state):   # Its sidebar or header: the list's.
                _redraw()
                return {'RUNNING_MODAL'}
            if plan is not None and card_input.keeps_key(state, event, Host(state), region, POINTER_EVENTS,
                                                         lambda a, v: self._act(a, v, state)):
                _redraw()   # Over the sidebar or header, an open select or active text field still takes its keys.
                return {'RUNNING_MODAL'}
            if event.type == 'MOUSEMOVE':
                card_input.moved(state, None)
            if ui.hover is not None or ui.pressed is not None or getattr(ui, "hover_hit", None) is not None:
                ui.hover = ui.pressed = ui.hover_hit = ui.pressed_select = None
                area.tag_redraw()
            return {'PASS_THROUGH'}
        screen = (event.mouse_x - region.x, event.mouse_y - region.y)   # On screen; a drag moves by it (card_input).
        x, y = canvas_rtl.layout_x(event.mouse_x - region.x, state.axis), event.mouse_y - region.y   # As drawn.
        hit = kit.hit_test(plan, x, y, raw=True)
        target = (hit[1], hit[2]) if hit is not None else None
        modal, moving = bool(card.modal), event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}
        kind = "pointer" if event.type in POINTER_EVENTS else "move" if moving else "key"
        captures = card_input.takes(card, area.type, plan, x, y, kind, ui)   # The one rule (takes_input, takes_keys).
        if event.type == 'MOUSEMOVE':
            if card_input.moved(state, (x, y), area=area, screen=screen):   # Arms a grant; True while it is dragged.
                return {'RUNNING_MODAL'}
            muted = getattr(ui, "list_hover_muted", None)
            if muted is not None and (x, y) != muted:
                ui.list_hover_muted = muted = None
            if not (muted is not None and getattr(plan, "open_select", None)):
                if card_list_input.moved(plan, ui, target, event):   # Moving on a list's row lights it, drawn at once.
                    area.tag_redraw()
                if (nh := card_tips.hover_key(plan, ui, target, hit=hit)) != ((ui.hover, getattr(ui, "hover_hit", None)) if ui.hover is not None else None):
                    ui.hover, ui.hover_hit = target, (nh[1] if nh is not None else None)
                    card_input.cursor(context.window, state, card_input.pointer_for(card, target))
                    area.tag_redraw()
            return {'RUNNING_MODAL'} if captures and not input_policy.refresh_move(event) else {'PASS_THROUGH'}
        if kit.turn(plan, ui, event, x, y):   # The innermost scroll box that moves that way takes it.
            grant_focus.forget(context.window, "card")
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            card_list_input.pressed(plan, ui, target, lambda: card_input.end_editing(card))   # Queued keys: stale.
            grant_focus.forget(context.window, "card")
            refused = target is not None and not card_input.lands(state, target, x, y)   # An unarmed grant, or a
            target = None if refused else target   # control that moved there just now: the press lands on nothing,
            ui.pressed, state.keyboard, ui.focus, state.pointer = target, False, None, screen
            ui.pressed_select = getattr(hit, "select_key", None) if target is not None else None
            area.tag_redraw()
            if target is not None or refused:   # and is the card's, never what lies beneath it.
                return {'RUNNING_MODAL'}
            if kit.has_live_popover(plan, ui) and not any(kit.inside(c, x, y) for c in plan.covers):
                kit.dismiss_popover(plan, ui, lambda a, v: self._act(a, v, state))
                return {'RUNNING_MODAL'} if (captures or kit.inside(plan.card, x, y)) else {'PASS_THROUGH'}
            if modal and card.outside_dismisses and not kit.over(plan, x, y):
                self._act(card.cancel_action, None, state)
            return {'RUNNING_MODAL'} if captures else {'PASS_THROUGH'}
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            pressed, p_sel = ui.pressed, getattr(ui, "pressed_select", None)
            ui.pressed = ui.pressed_select = None
            card_list_input.pressed(plan, ui)   # Released on a plan laid out since the press: stale too.
            area.tag_redraw()
            if pressed is not None or captures:
                from . import chat_input_routing
                chat_input_routing.overlay_release(context.window)
            h_sel = getattr(hit, "select_key", None) if hit is not None else None
            if pressed is not None and (done := card_input.release_action(state, pressed, target, p_sel, h_sel)):
                self._act(done[0], done[1], state)   # The title bar: its click without a drag (card_input).
                return {'RUNNING_MODAL'}
            return {'RUNNING_MODAL'} if pressed is not None or captures else {'PASS_THROUGH'}
        if self._list_keys(event, state):   # An open list takes its keys first, on every card (card_list_input).
            _redraw()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and card_list_input.card_key(card, event, Host(state), plan, ui):   # Lists stale.
            if event.type in {'ESC', 'TAB'}:
                ui.popover_swallow = event.type
            _redraw()   # A card that edits text (ui_kit_field) takes the key first; Tab and the rest fall through.
            return {'RUNNING_MODAL'}
        focused = card_input.editing(card) or (state.keyboard and ui.focus is not None)
        nav_ok = modal or ((focused or kit.over(plan, x, y)) and (focused or getattr(card, "keyboard_nav", False) or card.kind not in {"update", "chat_hint", "notice", "third_party_mcp"})
                           and (event.type in {'TAB', 'RET', 'NUMPAD_ENTER'} or (event.type == 'SPACE' and focused) or (event.type == 'ESC' and not (getattr(event, "is_repeat", False) or getattr(plan, "covers", None)))))
        if nav_ok and event.value == 'PRESS' and ((event.type != 'TAB' or card_input.end_editing(card) or True) and card_input.key(event, state, area, lambda a, v: self._act(a, v, state))):
            return {'RUNNING_MODAL'}
        return {'RUNNING_MODAL'} if captures else {'PASS_THROUGH'}

    def _list_keys(self, event, state):
        return card_list_input.popover_route(event, state.plan, state.ui, state.card, lambda a, v: self._act(a, v, state),
                                             card_input.end_editing, lambda t: card_input.key_lands(state, t),
                                             lambda t: card_input.key_refused(state, t))

    def cancel(self, context):
        """Blender ends this operator without an event (window closed / handlers dropped): close as lost."""
        if _active is not None and _active.token is getattr(self, "token", None):
            close("lost", wake=False)   # Nothing to wake: this operator is already ending.

    def _act(self, action, value, state):
        host = Host(state)
        if action in card_list_input.DISMISSALS and kit.has_live_popover(state.plan, state.ui):
            kit.dismiss_popover(state.plan, state.ui, lambda a, v: self._act(a, v, state))
            state.plan_key = None
            return _redraw()   # A dismissal with a list open closed the list only.
        with card_scene.asking(host.window()):
            if not card_scene.refused(state.card, action, host):   # A scene write in its scene only.
                card_input.act(state, action, value, host)   # A grant: in its press's C ticket (grant_guard).
                runner_mod = sys.modules.get(__package__ + ".learn_lessons_runner")
                if runner_mod is not None and hasattr(runner_mod, "notify_card_action"):
                    runner_mod.notify_card_action(state.card.kind, action, value)
        if kit.invalidate_popover(state.plan, state.ui, action=action, value=value,
                                  close=lambda a, v: card_input.act(state, a, v, host)):
            state.plan_key = None   # Rebuild layout on next draw only when picker input was invalidated.
        _redraw()


@persistent
def _load_pre(*_args):
    """Opening a file drops every modal operator: the visible card loses its input, so it is closed as lost
    (the crash dialog and What's New come back after the file is open; an update notice stays in the bars)."""
    close("lost", wake=False)


def register():
    bpy.utils.register_class(ANGELO_OT_card_host)
    bpy.app.handlers.load_pre.append(_load_pre)
    card_scene.register()
    card_input.keep_ahead_of_the_chat(True)

def unregister():
    global _active, _view
    card_scene.unregister()
    if _load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_load_pre)
    for timer in (_animate, _end_nudge):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    _end_nudge()
    card_input.release_all(_active)   # Its C regions and cover go too (an add-on reload, a quit).
    card_input.keep_ahead_of_the_chat(False)
    _active, _view = None, None
    _queue.clear()
    for space, handler in _handlers.items():
        space.draw_handler_remove(handler, 'WINDOW')
    _handlers.clear()
    bpy.utils.unregister_class(ANGELO_OT_card_host)
